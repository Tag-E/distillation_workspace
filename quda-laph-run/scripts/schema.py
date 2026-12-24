"""YAML loading, defaults, and validation for run_details/*.yaml.

The rules about paths (placeholders, the production layout) live in scripts/path_policy.py; validate_config()
applies them together with all the other checks.
"""

import math
import re
import sys
from pathlib import Path

# Type annotations only: Optional[X] is "an X or None" (the shorter X | None needs Python 3.10, and the job tools
# support 3.9); NoReturn marks a function that never returns, since it always exits (_fail()).
from typing import NoReturn, Optional

import yaml

from . import path_policy

# cluster.userid: the user's login name on the cluster (e.g. doe1). It is the {userid} of the yaml's paths and part
# of the production home folder, /p/scratch/{account}/{userid}/production (see scripts/path_policy.py).
REQUIRED_CLUSTER_KEYS = ["account", "partition", "userid"]

# The keys of `paths` every yaml must have. homefolder is the folder {homefolder} stands for; production (true or
# false) switches the production layout of scripts/path_policy.py on or off. The config numbers (cfg or
# cfg_range) are checked separately, by resolve_cfg_list(). The six job-file keys (input_xml_file,
# submit_script_file, slurm_job_file, slurm_out_file, quda_laph_log_file, run_log_stub) are optional: their defaults
# are in path_policy.PRODUCTION_LAYOUT, and _validate_paths() checks them. (So is the per-job key
# laph_eigenvalues_file_name of perams and gen_perams jobs, the file of the LapH eigenvalues.)
REQUIRED_PATHS_KEYS = ["gauge_config_file", "output_dir", "homefolder", "production"]

# The optional cluster key of the HDF5 check (see wiki/HDF5-files.md#the-check-at-the-end-of-a-job):
#   h5_modules          the environment modules the check loads after quda_laph has finished, to get a Python with
#                       numpy and h5py on the compute node (the job script starts from `module --force purge`, see
#                       quda-laph-build/aux_scripts/setup_env.sh). The JSC module names by default.
DEFAULT_H5_MODULES = ("Python", "SciPy-bundle", "h5py")
# The optional cluster key of the perambulator analysis that `run_jobs.py --analyze` adds after the check (see
# wiki/Perambulator-analysis.md):
#   analysis_modules    the environment modules loaded on top of h5_modules, so that python3 can also import
#                       matplotlib. The JSC module name by default; may be an empty list, where h5_modules already
#                       provide matplotlib.
DEFAULT_ANALYSIS_MODULES = ("matplotlib",)
# A module name such as "h5py", "SciPy-bundle/2025.06" or "Python/3.13.5": letters, digits and . _ + - /. They go
# into a line of the generated job script, so nothing the shell would interpret is allowed.
_MODULE_NAME_RE = re.compile(r"[A-Za-z0-9_.+/-]+")


def h5_modules(cluster: dict) -> list:
    """Return the modules the HDF5 check loads: cluster.h5_modules, or DEFAULT_H5_MODULES."""
    return list(cluster.get("h5_modules", DEFAULT_H5_MODULES))


def analysis_modules(cluster: dict) -> list:
    """Return the modules the perambulator analysis loads: cluster.analysis_modules, or DEFAULT_ANALYSIS_MODULES."""
    return list(cluster.get("analysis_modules", DEFAULT_ANALYSIS_MODULES))


# The value run_details/example.yaml ships with for cluster.account (and for mail_user). An account
# that still has it was never filled in, so _validate_cluster_account() refuses it. mail_user is not
# checked: a yaml that keeps CHANGE_ME there gets "#SBATCH --mail-user=CHANGE_ME".
ACCOUNT_PLACEHOLDER = "CHANGE_ME"

# Characters allowed in cluster.account. The value goes verbatim into `#SBATCH --account=...`
# and into a double-quoted bash string (RUN_LOG_CLUSTER_ACCOUNT="..."), both in the generated
# SLURM script (jinja_templates/slurm_job.sh.jinja, which inserts values without any quoting).
# A space would cut the #SBATCH directive short, and a quote, `$` or backtick would break or
# alter that bash line. Slurm account (JSC budget) names only use letters, digits, `_`, `.`
# and `-`, so anything else is rejected. Used with re.fullmatch(), which only succeeds if the
# WHOLE string matches (not just a prefix).
_ACCOUNT_RE = re.compile(r"[A-Za-z0-9_.-]+")

REQUIRED_ENSEMBLE_KEYS = [
    "name",
    "lattice_extents",
    "file_format",
    "config_type",
    "cpu_precision",
    "cuda_precision",
    "cuda_sloppy_precision",
    "gluon_stout_smearing",
    "quark_laph_smearing",
    "action",
]

# The keys inside three of the ensemble blocks above, mapped from block name to key list. The XML
# templates write every one of them unconditionally (jinja_templates/input_file_xml_imports/
# info_blocks.xml.jinja). Every job type has at least one perambulator task (LAPH_QUARK_ or
# LAPH_GENER_PERAMBULATORS), and each of those writes
# <GluonStoutSmearingInfo>, <QuarkLaphSmearingInfo>, <QuarkActionInfo> and the FermionTimeBC of
# <GaugeConfigurationInfo>, so these keys are required for every yaml. Without this check a
# missing key would pass validation and only stop generation later, with a template error.
# Optional keys (action.exponential_clover) are not listed.
REQUIRED_ENSEMBLE_BLOCK_KEYS = {
    "gluon_stout_smearing": ["link_iterations", "link_staple_weight"],
    "quark_laph_smearing": ["laph_sigma_cutoff", "number_laph_eigvecs"],
    "action": ["name", "flavor", "kappa", "clover_coeff", "fermion_time_bc"],
}

# ensemble.eigensolver: settings of the eigensolver that computes the LapH eigenvectors, written to
# <LaphEigenSolverInfo>. Only the SMEAR_QUARK_FIELD task reads them, so the block is required only
# when the yaml has a job that runs the smearing (path_policy.runs_smearing()). All six keys are
# written unconditionally, so all six are required.

# The job types of a run_details yaml (each job's `type`), in the order the messages name them:
#   eigvecs     SMEAR_GAUGE_FIELD and SMEAR_QUARK_FIELD only: the LapH eigenvectors and eigenvalues of a config
#   perams      the smearing (unless run_smearing is false), then LAPH_QUARK_PERAMBULATORS tasks
#   gen_perams  the smearing (unless run_smearing is false), then LAPH_GENER_PERAMBULATORS tasks
JOB_TYPES = ("eigvecs", "perams", "gen_perams")

# The keys of a job that belong to its smearing tasks: a job without the smearing (run_smearing false) may not have
# them, since nothing would read them - left in the yaml they would suggest a smearing that never happens.
SMEARING_ONLY_KEYS = ("smeared_gauge_file_name", "laph_eigenvalues_file_name", "smear_gauge_field", "smear_quark_field")

# The job types that no longer exist, mapped to the message that refuses them. checks and merge jobs ran quda_laph's
# LAPH_CHECK_PERAMBULATORS and LAPH_MERGE_PERAMBULATORS, which the fork removed after its commit 73138ba (the HDF5
# files are checked by the workspace, at the end of every job: wiki/HDF5-files.md). Workspace commit 5f70b9d is the
# last one that generated them.
REMOVED_JOB_TYPES = {
    job_type: (
        f"'type: {job_type}' is no longer a job type: quda_laph removed {task} after its commit 73138ba, and workspace "
        f"commit 5f70b9d is the last one that generated such jobs. {what} - see wiki/Job-types.md#removed-job-types"
    )
    for job_type, task, what in (
        ("checks", "LAPH_CHECK_PERAMBULATORS",
         "Every job checks its HDF5 files at its end (wiki/HDF5-files.md#the-check-at-the-end-of-a-job)"),
        ("merge", "LAPH_MERGE_PERAMBULATORS",
         "Let jobs that write the same perambulator files run one after the other"),
    )
}  # fmt: skip
REQUIRED_EIGENSOLVER_KEYS = [
    "residual_tolerance",
    "max_iterations",
    "krylov_dimension",
    "chebyshev_order",
    "max_eigenvalue",
    "cutoff_eigenvalue",
]


def testing_mode(config: dict) -> bool:
    """Return the yaml's top-level `testing_mode` switch: optional, default false.

    Since quda_laph commit 5a27c74, LAPH_QUARK_PERAMBULATORS and LAPH_GENER_PERAMBULATORS compute the FULL set by
    default: all source LapH eigenvectors and, for the generalized perambulators, also every insertion time between
    source and sink and all 16 inserted Dirac matrices. Selecting less (a subset of eigenvectors, insertion times or
    Dirac matrices) is only honoured in quda_laph's testing mode, switched on by <TestingMode>true</TestingMode> in
    the <Task>. This switch is the yaml side of it:
      - false (the default, and the only value allowed with paths.production true): the selection keys may be left
        out, and when given they must select exactly the full set (validate_config() refuses anything else);
      - true: subsets are allowed, and the templates write <TestingMode>true</TestingMode> into every perambulator
        task (jinja_templates/input_file_xml_imports/task_laph_*_perambulators.xml.jinja).

    This function is the one place where the default lives: validate_config(), the XML rendering
    (render.render_input_xml()) and generate_jobs.py all read the switch through it. Only call it on a yaml that
    passed validate_config(), which makes sure the value is a real boolean.
    """
    return config.get("testing_mode", False)


def load_yaml(path: Path) -> dict:
    """Load a run_details yaml file and return its top-level mapping.

    yaml.safe_load() only builds plain dicts, lists and scalars (it never constructs arbitrary
    Python objects), and returns None for an empty file. That None is turned into {} so the
    caller can always treat the result as a dict; validate_config() then reports what's missing.
    """
    with open(path) as f:
        return yaml.safe_load(f) or {}


# The example yamls that the repository ships in run_details/ (tracked, see .gitignore): everything in one yaml, and
# the two jobs of the production workflow. They are templates to copy, never a run of their own.
EXAMPLE_YAMLS = ("example.yaml", "example_compute_eigvec.yaml", "example_compute_genper.yaml")


def resolve_yaml_path(explicit: Optional[Path], run_details_dir: Path) -> Path:
    """Return the yaml file to use: `explicit` (the --yaml argument, None when not given) if set.

    Otherwise picks the only *.yaml in `run_details_dir`, never one of the shipped examples (EXAMPLE_YAMLS). Exits with
    a message if there is no candidate, or more than one: guessing could run the wrong ensemble.
    """
    if explicit:
        return explicit
    candidates = sorted(p for p in run_details_dir.glob("*.yaml") if p.name not in EXAMPLE_YAMLS)
    if not candidates:
        print(
            f"No yaml file found in {run_details_dir}.\n"
            "Copy run_details/example.yaml (or the two production examples, example_compute_eigvec.yaml and\n"
            "example_compute_genper.yaml), fill in your account/ensemble/paths, and re-run.",
            file=sys.stderr,
        )
        sys.exit(1)
    if len(candidates) > 1:
        names = ", ".join(p.name for p in candidates)
        print(
            f"Multiple yaml files found in {run_details_dir}: {names}\nPass --yaml to pick one.",
            file=sys.stderr,
        )
        sys.exit(1)
    return candidates[0]


def _fail(yaml_path: Path, message: str) -> NoReturn:
    """Print "<yaml_path>: <message>" to stderr and exit with status 1; never returns.

    Every check in this module stops through here, so a bad yaml gives one readable line
    instead of a Python traceback.
    """
    print(f"{yaml_path}: {message}", file=sys.stderr)
    sys.exit(1)


# ---------------------------------------------------------------------------
# Generic value checks, shared by every validator in this module
#
# yaml hands back whatever type was typed: `4` is an int, `4.0` a float, `"4"` a string, and
# unquoted yes/no/true/false become bools. Values that end up in range(), in arithmetic, or
# verbatim in the generated XML / SLURM script must really be integers, so these helpers check
# that up front. A bad value then gives a one-line "<yaml>: <key> must be ..." message (via
# _fail()) instead of a Python traceback, or a quda_laph error after the job has waited in the
# queue.
# ---------------------------------------------------------------------------


def _is_int(value) -> bool:
    """Return True for a yaml integer.

    bool is a subclass of int in Python, so `isinstance(True, int)` is True; yaml turns
    unquoted true/false/yes/no into bools, which must not pass as numbers here.
    """
    return isinstance(value, int) and not isinstance(value, bool)


def _require_int_in_range(value, low: int, high: int, label: str, yaml_path: Path) -> None:
    """Fail unless `value` is an integer with low <= value < high (`high` is exclusive)."""
    if not _is_int(value) or not low <= value < high:
        _fail(yaml_path, f"{label} must be an integer in [{low}, {high - 1}], got {value!r}")


def _require_positive_int(value, label: str, yaml_path: Path) -> None:
    """Fail unless `value` is an integer >= 1.

    Used for counts and sizes (nodes, GPUs per node, lattice extents, partitions per
    dimension, number of LapH eigenvectors), where 0 or a negative number is never valid.
    Bools are rejected, as in _is_int(), since yaml makes them from unquoted yes/no/true/false.
    """
    if not _is_int(value) or value < 1:
        _fail(yaml_path, f"{label} must be a positive integer, got {value!r}")


def padded_cfg(cfg: int) -> str:
    """Return the config number zero-padded to at least 4 digits (42 -> "0042", 2000 -> "2000").

    Used in every job, run-directory and XML file name, so that names sort by config number.
    """
    return f"{cfg:04d}"


def run_dir_name(cfg: int) -> str:
    """Return the name of config `cfg`'s run directory under paths.output_dir, e.g. "cfg2000".

    All jobs of one config share this directory: it is the working directory of their SLURM job
    scripts (#SBATCH --chdir), the submit script creates it, and quda_laph writes its output there
    (the files of relative stubs). The job files themselves (input XML, scripts, .out, .log, run
    log) are elsewhere: see scripts/path_policy.py:JOB_FILE_FIELDS.
    """
    return f"cfg{padded_cfg(cfg)}"


def xml_filename(job: dict, cfg: int) -> str:
    """Return the name of the link to `job`'s quda_laph input XML in its job folder, for config `cfg`.

    The job folder is jobs/<name>_timestamp<timestamp>/ (job_folder_name()), or jobs/<name>/ for jobs generated
    before the folders got the timestamp.

    E.g. "in_params_perams_cfg2000.xml": built from the job's type, not its name. The input XML itself is
    written at paths.input_xml_file; this was its name before the job files had their own paths, and still
    is in the run directory of jobs generated by older code (see run_jobs.py).
    """
    return f"in_params_{job['type']}_cfg{padded_cfg(cfg)}.xml"


def sh_filename(name: str) -> str:
    """Return the name of the link to the SLURM job script of the job `name` in its job folder (see xml_filename()).

    The script itself is written at paths.slurm_job_file (as for xml_filename()).

    `name` is the job's resolved name from resolve_job_dir_name(), e.g. "perams_cfg2000",
    giving "in_job_perams_cfg2000.sh".
    """
    return f"in_job_{name}.sh"


def out_filename(name: str) -> str:
    """Return the name of SLURM's output file (#SBATCH --output) in the run directory of a job generated by older
    code, for the run-log header run_jobs.py writes for it. Current jobs use paths.slurm_out_file."""
    return f"{name}.out"


def log_filename(name: str) -> str:
    """Return the name of quda_laph's log (stdout and stderr) in the run directory of a job generated by older
    code, as for out_filename(). Current jobs use paths.quda_laph_log_file."""
    return f"{name}.log"


def resolve_cfg_list(config: dict, yaml_path: Path, cli_cfg, cli_cfg_range) -> list:
    """Return the list of gauge-configuration numbers to generate or submit jobs for.

    The numbers come from the command line when --cfg N or --cfg-range MIN MAX STEP was given
    (argparse has already turned those into ints), otherwise from the yaml: paths.cfg (one
    number) or paths.cfg_range ({min, max, step}). A range follows Python's range(): `max` is
    EXCLUSIVE and a negative step counts down. The resolved list is printed.

    Exits via _fail() (message + sys.exit(1)) on bad input: both CLI overrides given, a step of
    0, neither or both of cfg/cfg_range in the yaml, a missing or non-integer cfg/min/max/step,
    or an empty resulting list.
    """
    if cli_cfg is not None and cli_cfg_range is not None:
        _fail(yaml_path, "--cfg and --cfg-range cannot both be given")

    if cli_cfg is not None:
        print(f"Warning: overriding yaml's cfg/cfg_range with --cfg {cli_cfg}", file=sys.stderr)
        cfg_list = [cli_cfg]
    elif cli_cfg_range is not None:
        cmin, cmax, cstep = cli_cfg_range
        print(
            f"Warning: overriding yaml's cfg/cfg_range with --cfg-range {cmin} {cmax} {cstep}",
            file=sys.stderr,
        )
        if cstep == 0:
            _fail(yaml_path, "--cfg-range step must not be 0")
        cfg_list = list(range(cmin, cmax, cstep))
    else:
        has_cfg = "cfg" in config.get("paths", {})
        has_range = "cfg_range" in config.get("paths", {})
        if has_cfg and has_range:
            _fail(yaml_path, "paths: exactly one of 'cfg' or 'cfg_range' is allowed, not both")
        if not has_cfg and not has_range:
            _fail(yaml_path, "paths: exactly one of 'cfg' or 'cfg_range' is required")
        if has_cfg:
            cfg = config["paths"]["cfg"]
            # Must be a real integer: a float such as 2000.0 would get through here but crash
            # later with a ValueError, when padded_cfg() formats it into the job/file names.
            if not _is_int(cfg):
                _fail(yaml_path, f"paths.cfg must be an integer, got {cfg!r}")
            cfg_list = [cfg]
        else:
            cfg_range = config["paths"]["cfg_range"]
            # Checked first so that the `key not in cfg_range` test below can't crash on e.g.
            # `cfg_range: 2000`.
            if not isinstance(cfg_range, dict):
                _fail(yaml_path, f"paths.cfg_range must be a mapping {{min, max, step}}, got {cfg_range!r}")
            for key in ("min", "max", "step"):
                if key not in cfg_range:
                    _fail(yaml_path, f"paths.cfg_range: missing required key '{key}'")
                # range() below only accepts integers: a float such as 2100.0 makes it raise a
                # TypeError, and a bool (yaml's `true`, which Python treats as 1) would silently
                # be used as a number.
                if not _is_int(cfg_range[key]):
                    _fail(yaml_path, f"paths.cfg_range.{key} must be an integer, got {cfg_range[key]!r}")
            if cfg_range["step"] == 0:
                _fail(yaml_path, "paths.cfg_range.step must not be 0")
            cfg_list = list(range(cfg_range["min"], cfg_range["max"], cfg_range["step"]))

    if not cfg_list:
        _fail(
            yaml_path,
            "resolved config number list is empty - check min/max/step ('max' is EXCLUSIVE, like Python's range())",
        )
    print(f"Resolved config numbers: {cfg_list}")
    return cfg_list


def require(d: dict, dotted_key: str, yaml_path: Path, label: Optional[str] = None):
    """Return the value at `dotted_key` (e.g. "cluster.account") in the nested mapping `d`.

    Walks one level per dot-separated part. If a level is missing, or the value above it is not
    a mapping, it exits via _fail() with "missing required key '<key>'". `label` replaces the
    key in that message, e.g. to name the full yaml location "jobs[0].slurm.nodes" when `d` is
    a single job.
    """
    node = d
    for part in dotted_key.split("."):
        if not isinstance(node, dict) or part not in node:
            _fail(yaml_path, f"missing required key '{label or dotted_key}'")
        node = node[part]
    return node


def _validate_cluster_account(config: dict, yaml_path: Path) -> None:
    """Fail unless cluster.account names a real budget to bill the job's core hours to.

    On the JSC systems every batch job is charged to a budget (compute project), selected with
    Slurm's -A/--account option. The generated SLURM script carries it as
    `#SBATCH --account=<cluster.account>` (jinja_templates/slurm_job.sh.jinja). Checking only
    that the key exists, as require() does, is not enough. These would all get through and give
    a job script that sbatch rejects (or that bills nothing sensible):
      - `account: CHANGE_ME`, the example.yaml placeholder, never filled in;
      - `account:` with nothing after it, which yaml loads as None, so `--account=None`;
      - `account: ""`, which gives an empty `--account=`;
      - unquoted yes/no/true/false or a number, which yaml loads as a bool or int, so e.g.
        `--account=True`;
      - a name with spaces or shell characters, which breaks the generated script (see
        _ACCOUNT_RE).

    Exits via _fail() (message + sys.exit(1)) on the first problem found.
    """
    # require() walks cluster -> account and fails with "missing required key 'cluster.account'"
    # if either level is absent (or `cluster` isn't a mapping).
    account = require(config, "cluster.account", yaml_path)

    # Only a string is a valid name. yaml turns `account:` (no value) into None, unquoted
    # yes/no/true/false into bools, and digits into ints, so say how to fix those.
    if not isinstance(account, str):
        _fail(
            yaml_path,
            f"cluster.account must be the name of the budget to bill (Slurm --account), "
            f"got {account!r} - fill it in, and quote it if it is a number or yes/no/true/false",
        )
    if not account.strip():
        _fail(yaml_path, "cluster.account is empty - set it to the budget to bill (Slurm --account)")

    # Compared case-insensitively, so a half-edited `change_me` is caught too.
    if account.strip().upper() == ACCOUNT_PLACEHOLDER:
        _fail(
            yaml_path,
            f"cluster.account is still the placeholder {account!r} - replace it with the budget "
            "to bill the core hours to (written to the job script as #SBATCH --account)",
        )

    if not _ACCOUNT_RE.fullmatch(account):
        _fail(
            yaml_path,
            f"cluster.account {account!r} contains characters a Slurm account name can't have - "
            "use only letters, digits, '_', '.' and '-' (no spaces or quotes)",
        )


def _validate_cluster_userid(config: dict, yaml_path: Path) -> None:
    """Fail unless cluster.userid is a plausible login name (e.g. doe1).

    The value is the {userid} placeholder of the paths, and in production the user folder of
    /p/scratch/{account}/{userid}/production. It therefore has to be one folder name: a non-empty string of letters,
    digits, '_', '.' and '-' (path_policy.is_safe_path_component()). As for cluster.account, yaml turns an unquoted
    number or yes/no into a non-string, which gets its own hint. The key itself was already required by
    validate_config() (REQUIRED_CLUSTER_KEYS).
    """
    userid = config["cluster"]["userid"]
    if not isinstance(userid, str) or not userid.strip():
        _fail(
            yaml_path,
            f"cluster.userid must be your login name on the cluster (e.g. doe1), got {userid!r} - quote it if it "
            "is a number or yes/no/true/false",
        )
    if not path_policy.is_safe_path_component(userid):
        _fail(
            yaml_path,
            f"cluster.userid {userid!r} must be a login name: only letters, digits, '_', '.' and '-' "
            "(no spaces, quotes or '/')",
        )


def _validate_h5_cluster_keys(config: dict, yaml_path: Path) -> None:
    """Fail unless the optional cluster keys of the HDF5 check and of the analysis, when given, are usable.

    cluster.h5_modules must be a non-empty list of module names (_MODULE_NAME_RE: they are written into a line of
    the job script), cluster.analysis_modules a list of module names that may be empty (matplotlib may come with
    h5_modules already). They are checked whether or not a job is checked, so that a wrong value never waits for the
    day it is used. The key cluster.h5_tasks_per_node of the earlier conversion is ignored, with a warning
    (warn_obsolete_keys()).
    """
    cluster = config["cluster"]
    for key, may_be_empty in (("h5_modules", False), ("analysis_modules", True)):
        if key not in cluster:
            continue
        modules = cluster[key]
        if not isinstance(modules, list) or (not modules and not may_be_empty):
            kind = "a list" if may_be_empty else "a non-empty list"
            _fail(yaml_path, f"cluster.{key} must be {kind} of module names, got {modules!r}")
        for k, module in enumerate(modules):
            if not isinstance(module, str) or not _MODULE_NAME_RE.fullmatch(module):
                _fail(
                    yaml_path,
                    f'cluster.{key}[{k}] must be a module name such as "h5py" or "Python/3.13.5" (letters, '
                    f"digits, '.', '_', '+', '-' and '/'), got {module!r}",
                )


def _validate_paths(config: dict, yaml_path: Path) -> None:
    """Check every path of the yaml against the rules of scripts/path_policy.py.

    Called after every job has been validated, so that all the path keys the field tables of path_policy.py walk
    exist. In order:
      - each path on its own (path_policy.check_field()): a non-empty string, with only known placeholders, used
        where they make sense; the home folder absolute;
      - paths.gauge_config_file contains the literal text {cfg} (a gauge configuration per config number);
      - the values of {account}, {userid}, {ensemble_name}, {flavor} and {job}, when a path uses them (the
        default job files use {ensemble_name} and {job}), are plain folder names
        (path_policy.check_component_values());
      - paths.slurm_out_file (or its default) can be written into #SBATCH --output (path_policy.check_job_files());
      - with paths.production true, the production layout and job types (path_policy.check_production()).
    The first problem is reported through _fail(), like every other check of this module. The six job-file keys
    of `paths` are optional: a key that is left out is checked with its default value. So is the
    laph_eigenvalues_file_name of each perams and gen_perams job.
    """
    try:
        for path_field in path_policy.iter_path_fields(config):
            path_policy.check_field(path_field)
        if "{cfg}" not in config["paths"]["gauge_config_file"]:
            _fail(yaml_path, "paths.gauge_config_file must contain a '{cfg}' placeholder")
        path_policy.check_component_values(config)
        path_policy.check_job_files(config)
        if config["paths"]["production"]:
            path_policy.check_production(config)
    except path_policy.PathPolicyError as err:
        _fail(yaml_path, str(err))


# ---------------------------------------------------------------------------
# Selections and testing mode
#
# Since quda_laph commit 5a27c74, a perambulator task computes the FULL set unless its input
# selects less: every source LapH eigenvector (LAPH_QUARK_PERAMBULATORS and
# LAPH_GENER_PERAMBULATORS), and for the generalized perambulators also every insertion time
# between source and sink and all 16 inserted Dirac matrices. Selecting less is only allowed in
# quda_laph's testing mode (the yaml's top-level testing_mode, see testing_mode()); without it,
# quda_laph still accepts the selection tags when they select exactly the full set, and aborts
# otherwise (require_full_selection() in perambulator_handler.cc). The helpers below compute the
# set a selection gives, exactly as quda_laph does, so that the same decision is taken here,
# before the job waits in the queue.
# ---------------------------------------------------------------------------


def _require_full_unless_testing(
    is_full: bool, testing: bool, where: str, problem: str, keys: str, yaml_path: Path
) -> None:
    """Fail unless a selection is the full set, or testing mode is on (mirrors quda_laph's require_full_selection()).

    Args:
        is_full: True if the selection read from the yaml equals the full default set.
        testing: the yaml's testing_mode (validated to be a bool before this is called).
        where: yaml location of the selection, for the message.
        problem: what the selection does instead, e.g. "selects 3 of the 32 source LapH eigenvectors".
        keys: the yaml keys that make the selection, named in the hint (e.g. "'indices'/'index_min'/'index_max'").
        yaml_path: the run_details yaml, for the message.
    """
    # Nothing to enforce: either the full set is computed, or subsets were explicitly asked for.
    if is_full or testing:
        return
    _fail(
        yaml_path,
        f"{where}: {problem} - that is only allowed with the top-level 'testing_mode: true' (without these keys "
        f"the full set is computed, the default); remove {keys}, or set testing_mode: true for a test run",
    )


def _selected_source_eigvecs(entry: dict, where: str, yaml_path: Path, n_eigs: int):
    """Validate the source LapH eigenvector selection of one entry; return the selected indices, or None if none.

    The selection is either an explicit `indices` list (-> <SourceLaphEigvecIndices>) or an inclusive
    `index_min`/`index_max` range (-> <SourceLaphEigvecIndexMin>/<...Max>), never both. It may also be left out
    completely (the function then returns None): quda_laph then uses all n_eigs eigenvectors.

    The returned set is the one quda_laph itself computes from the tags:
      - an explicit list: its indices, without repetitions (quda_laph stores them in a std::set). Each index must be
        in [0, n_eigs): quda_laph aborts on any other ("Invalid src laph eigvec index"), so it is checked here;
      - a range, clamped as check_srcev_index_range() in perambulator_handler.cc does it: index_min < 0 becomes 0,
        index_max >= n_eigs becomes n_eigs-1 (example.yaml's `index_max: 32` with 32 eigenvectors relies on this),
        and index_max < index_min selects index_min alone. Only index_min >= n_eigs is an error: there is no such
        eigenvector, and quda_laph aborts ("SourceLaphEigvecIndexMin = ... is not a valid index").

    Args:
        entry: the yaml mapping of the computation.
        where: dotted yaml location used in error messages.
        yaml_path: the run_details yaml, for error messages.
        n_eigs: number of LapH eigenvectors.

    Exits via _fail() (message + sys.exit(1)) on the first invalid value.
    """
    has_indices = "indices" in entry
    has_range = "index_min" in entry or "index_max" in entry
    if has_indices and has_range:
        _fail(
            yaml_path,
            f"{where}: has both 'indices' and 'index_min'/'index_max' - use at most one",
        )
    if not has_indices and not has_range:
        return None  # no selection: quda_laph uses all n_eigs eigenvectors

    if has_indices:
        indices = entry["indices"]
        # A yaml list of ints, e.g. [12, 17, 23]. quda_laph aborts on an empty index set
        # ("Empty src laph eigvec indices set"), and a string such as "12 17" would be written
        # into the XML unchecked.
        if not isinstance(indices, list) or not indices:
            _fail(
                yaml_path,
                f"{where}.indices must be a non-empty list of integers, got {indices!r} (omit it to use all "
                "eigenvectors)",
            )
        for k, index in enumerate(indices):
            _require_int_in_range(index, 0, n_eigs, f"{where}.indices[{k}]", yaml_path)
        return set(indices)

    # The range: both ends are needed (quda_laph aborts on a lone Min or Max tag since commit 5a27c74; before, it
    # silently used all eigenvectors), and both must be integers.
    if "index_min" not in entry or "index_max" not in entry:
        _fail(yaml_path, f"{where}: needs both 'index_min' and 'index_max'")
    for key in ("index_min", "index_max"):
        if not _is_int(entry[key]):
            _fail(yaml_path, f"{where}.{key} must be an integer, got {entry[key]!r}")
    index_min, index_max = entry["index_min"], entry["index_max"]
    if index_min >= n_eigs:
        _fail(
            yaml_path,
            f"{where}.index_min ({index_min}) must be below number_laph_eigvecs ({n_eigs}): there is no eigenvector "
            "with that index (index_max, on the other hand, may reach past the last one: it is clamped)",
        )
    # The clamping of check_srcev_index_range() (see the docstring).
    low = max(index_min, 0)
    high = min(index_max, n_eigs - 1)
    if high < low:
        high = low
    return set(range(low, high + 1))  # range() excludes its end, hence the + 1


def validate_source_eigvec_entry(entry: dict, where: str, yaml_path: Path, n_time: int, n_eigs: int):
    """Validate one perams `computations` entry; return its selected eigenvectors.

    Each entry becomes one <Computation> in the XML: a source time plus, optionally, the source LapH eigenvector
    indices, given either as an explicit `indices` list or as an inclusive `index_min`/`index_max` range (see
    _selected_source_eigvecs()). Without them quda_laph computes all eigenvectors. Whether a given subset is allowed
    depends on testing mode, which the caller decides from the returned set.

    The limits are the ones quda_laph itself enforces when it parses these tags
    (PerambulatorHandler::setComputationSet in perambulator_handler.cc). It aborts
    on a source time outside [0, T) and on an explicit index outside [0, n_eigs) - but only after
    the job has waited in the queue and run both smearing tasks, so both are checked here.

    Args:
        entry: the yaml mapping for this computation.
        where: dotted yaml location used in error messages.
        yaml_path: the run_details yaml, for error messages.
        n_time: temporal lattice extent T; source_time must be in [0, T).
        n_eigs: number of LapH eigenvectors; every explicit index must be in [0, n_eigs).

    Returns:
        The set of selected eigenvector indices as quda_laph computes it, or None if the entry selects none.

    Exits via _fail() (message + sys.exit(1)) on the first invalid value.
    """
    if not isinstance(entry, dict):
        _fail(yaml_path, f"{where} must be a mapping, got {entry!r}")
    if "source_time" not in entry:
        _fail(yaml_path, f"{where}: missing required key 'source_time'")
    _require_int_in_range(entry["source_time"], 0, n_time, f"{where}.source_time", yaml_path)
    return _selected_source_eigvecs(entry, where, yaml_path, n_eigs)


def _validate_job_slurm(job: dict, extents, i: int, yaml_path: Path) -> None:
    """Validate the `slurm:` block of jobs[i] against the (already validated) lattice extents.

    nodes, gpus_per_node and the four npartitions entries must be positive integers: they are
    multiplied together, used as divisors of the lattice extents, and written verbatim into the
    generated SLURM script (srun -n, --gres=gpu:N, -npartitions). Each npartitions entry must
    divide the lattice extent of its dimension, and their product must equal the number of MPI
    ranks, nodes * gpus_per_node (one rank per GPU). gpu_monitor, if given, must be a bool.
    """
    where = f"jobs[{i}].slurm"
    nodes = require(job, "slurm.nodes", yaml_path, label=f"{where}.nodes")
    _require_positive_int(nodes, f"{where}.nodes", yaml_path)
    gpus = require(job, "slurm.gpus_per_node", yaml_path, label=f"{where}.gpus_per_node")
    _require_positive_int(gpus, f"{where}.gpus_per_node", yaml_path)
    npart = require(job, "slurm.npartitions", yaml_path, label=f"{where}.npartitions")
    # The list check comes first so that len() can't crash on e.g. `npartitions: 4`.
    if not isinstance(npart, list) or len(npart) != 4:
        _fail(yaml_path, f"{where}.npartitions must be a list of exactly 4 entries (X Y Z T), got {npart!r}")
    # Every entry is checked before the divisibility loop below: a 0 there would raise a
    # ZeroDivisionError, and a float such as 1.0 would pass `extent % part` but end up as "1.0"
    # in the generated -npartitions argument.
    for k, (dim_name, part) in enumerate(zip("XYZT", npart)):
        _require_positive_int(part, f"{where}.npartitions[{k}] ({dim_name})", yaml_path)
    for dim_name, extent, part in zip("XYZT", extents, npart):
        if extent % part != 0:
            _fail(
                yaml_path,
                f"{where}.npartitions: {dim_name}={part} does not evenly divide lattice extent {extent}",
            )
    product = npart[0] * npart[1] * npart[2] * npart[3]
    if product != nodes * gpus:
        _fail(
            yaml_path,
            f"{where}.npartitions product ({product}) must equal nodes*gpus_per_node ({nodes}*{gpus}={nodes * gpus})",
        )

    gpu_monitor = job["slurm"].get("gpu_monitor", False)
    if not isinstance(gpu_monitor, bool):
        _fail(yaml_path, f"{where}.gpu_monitor must be a boolean (true/false), got {gpu_monitor!r}")


def _validate_mg_preconditioner(mg: dict, where: str, yaml_path: Path) -> None:
    """Validate a task's optional `inverter.mg_preconditioner` block (QUDA multigrid settings).

    The block must be a mapping with
      - `num_levels`: a positive integer (the number of multigrid levels, <NumLevels>);
      - `levels`: a list with one mapping of settings per level (<Level0>, <Level1>, ...), with
        no more entries than num_levels.
    The types are checked because these values are used in Python operations, here and in the
    template (jinja_templates/input_file_xml_imports/inverter_info.xml.jinja): len(levels) is
    compared with num_levels, the template loops over `levels`, and it looks up keys in each
    entry with `in`. A value of the wrong type, such as `num_levels: "2"` (a quoted string),
    `levels: 5` or a level that is a plain number, used to stop generation with a Python
    TypeError instead of a one-line message. The optional keys of the block and of its levels
    are written to the XML as given and are not checked here.

    Exits via _fail() (message + sys.exit(1)) on the first problem found.
    """
    # The caller only passes a non-empty value (it tests `inverter.get("mg_preconditioner")`
    # first), but yaml may still have made it a string, a number or a list. Only a mapping (a
    # Python dict) has the keys looked up below.
    if not isinstance(mg, dict):
        _fail(yaml_path, f"{where} must be a mapping with the keys 'num_levels' and 'levels', got {mg!r}")
    if "num_levels" not in mg or "levels" not in mg:
        _fail(yaml_path, f"{where}: mg_preconditioner needs 'num_levels' and 'levels'")

    # A count of levels: 0, a negative number, a float, a quoted string or a yaml bool
    # (unquoted yes/no/true/false) is refused, as for every other count in this module.
    num_levels = mg["num_levels"]
    _require_positive_int(num_levels, f"{where}.num_levels", yaml_path)

    # `levels` must be a yaml list. `levels:` with nothing after it is loaded as None, and a
    # single mapping written without the leading "-" as a dict: neither is a list of levels.
    levels = mg["levels"]
    if not isinstance(levels, list):
        _fail(
            yaml_path,
            f"{where}.levels must be a list with one entry per multigrid level, e.g. "
            f"[{{xyzt_block_extents: [4, 4, 4, 4]}}], got {levels!r}",
        )
    # Each entry holds the settings of one level, read by key in the template. A number or an
    # empty "- " entry (None) would make the template's `in` lookup raise a TypeError, and a
    # string would silently give an empty <LevelN> block, so only mappings are accepted.
    for k, level in enumerate(levels):
        if not isinstance(level, dict):
            _fail(
                yaml_path,
                f"{where}.levels[{k}] must be a mapping of that level's settings, e.g. "
                f"{{xyzt_block_extents: [4, 4, 4, 4]}}, got {level!r}",
            )

    # Levels not given explicitly fall back to quda_laph's own built-in defaults (all
    # MGPreconditioner tags except <NumLevels> are optional), so fewer "levels" entries
    # than num_levels is normal - only reject more entries than levels that could exist.
    if len(levels) > num_levels:
        _fail(
            yaml_path,
            f"{where}: mg_preconditioner.levels has {len(mg['levels'])} entries but num_levels={mg['num_levels']}",
        )


def _validate_perambulator_task(
    task: dict, where: str, yaml_path: Path, n_time: int, n_eigs: int, testing: bool
) -> None:
    """Validate one `perambulator_tasks` entry (one LAPH_QUARK_PERAMBULATORS task).

    n_time (T) and n_eigs (number of LapH eigenvectors) bound each computation's source time
    and explicit eigenvector indices - see validate_source_eigvec_entry().

    The source eigenvectors of a computation are optional: without them quda_laph computes the
    full perambulator of the source time (all n_eigs eigenvectors). A selection that is not the
    full set is only allowed with `testing` (the yaml's testing_mode) true, as in quda_laph since
    commit 5a27c74; a selection of exactly all eigenvectors (e.g. index_min 0, index_max
    n_eigs-1) is accepted either way, as quda_laph accepts it.
    """
    require(task, "file_list.file_name_stub", yaml_path, label=f"{where}.file_list.file_name_stub")
    require(task, "inverter.name", yaml_path, label=f"{where}.inverter.name")
    if task["inverter"].get("mg_preconditioner"):
        _validate_mg_preconditioner(
            task["inverter"]["mg_preconditioner"], f"{where}.inverter.mg_preconditioner", yaml_path
        )
    comp_set = task.get("computation_set")
    if not comp_set:
        _fail(yaml_path, f"{where}: missing required key 'computation_set'")
    # The keys of computation_set are looked up below (`key not in comp_set`, comp_set.get()),
    # which only works as intended on a mapping. A number such as `computation_set: 4` used to
    # raise a TypeError there, and a string or a list gave a misleading "missing required key"
    # message; both now get this message instead. (gen_perams tasks check the same in
    # _validate_gen_perambulator_task().)
    if not isinstance(comp_set, dict):
        _fail(
            yaml_path,
            f"{where}.computation_set must be a mapping (num_sinks_before_project, num_sinks_in_project_batch, "
            f"num_eigs_in_project_batch and computations), got {comp_set!r}",
        )
    for key in ("num_sinks_before_project", "num_sinks_in_project_batch", "num_eigs_in_project_batch"):
        if key not in comp_set:
            _fail(yaml_path, f"{where}.computation_set: missing required key '{key}'")
    # Each entry of `computations` becomes one <Computation> in the XML. The value must be a yaml
    # list: a number would make enumerate() below raise a TypeError, and a mapping or a string
    # would be walked key by key or character by character, giving a confusing message about
    # computations[0]. Same check and message as for gen_perams tasks.
    computations = comp_set.get("computations")
    if not isinstance(computations, list) or not computations:
        _fail(yaml_path, f"{where}.computation_set: 'computations' must be a non-empty list")
    for k, entry in enumerate(computations):
        entry_where = f"{where}.computation_set.computations[{k}]"
        selected = validate_source_eigvec_entry(entry, entry_where, yaml_path, n_time, n_eigs)
        # None: no selection keys, i.e. all eigenvectors - always fine. Otherwise the selected
        # set must be all of 0..n_eigs-1 unless testing mode is on.
        if selected is not None:
            _require_full_unless_testing(
                selected == set(range(n_eigs)),
                testing,
                entry_where,
                f"selects {len(selected)} of the {n_eigs} source LapH eigenvectors",
                "'indices'/'index_min'/'index_max'",
                yaml_path,
            )


# ---------------------------------------------------------------------------
# gen_perams (LAPH_GENER_PERAMBULATORS) validation
#
# These checks reproduce the input errors quda_laph's own parser for this task raises at run
# time (doLaphGenerPerambulators in task_quark_perambulators.cc, and
# GenPerambulatorHandler::setPerambulatorFileList, ::setComputationSet and
# ::parseInsertionGammas in perambulator_handler.cc, on the generalized-perambulator branch).
# quda_laph only reaches that parser after the job has waited in the queue and run
# SMEAR_GAUGE_FIELD and SMEAR_QUARK_FIELD, so catching the same mistakes here saves that whole
# round trip.
#
# Since quda_laph commit beacecc the task also computes the ORDINARY perambulators with the
# same inversions (tau(.,t_i) for the computed source eigvecs, and tau(.,t_f) for all eigvecs
# whenever the sink leg is inverted) and writes them in the LAPH_QUARK_PERAMBULATORS format.
# That is why each task now needs a second file list (`perambulator_file_list`) and the two
# LapH-projection batch sizes (`num_sinks_in_project_batch`, `num_eigs_in_project_batch`)
# that ordinary perambulator tasks already have.
#
# Since quda_laph commit 5a27c74 each computation (t_i, t_f) covers the FULL set by default,
# which costs no extra inversion:
#   - all 16 inserted Dirac matrices gamma1^i gamma2^j gamma3^k gamma4^l (DEFAULT_INSERTION_GAMMAS),
#   - all insertion times min(t_i,t_f) .. max(t_i,t_f) (both ends included, no wrap-around),
#   - all source LapH eigenvectors.
# So `insertion_gammas`, the insertion times and the source indices are all optional now. Any
# other choice is honoured only in testing mode (the yaml's testing_mode); without it the keys
# must select exactly the default set, as quda_laph requires (see _require_full_unless_testing()).
#
# Since quda_laph commit 5bec64d the inserted current also carries a three-momentum: the
# optional <InsertionMomentumSquaredMax> of <ComputationSet> (the yaml's
# computation_set.insertion_momentum_squared_max, q^2max, an integer >= 0, default 0) selects all
# integer n with n^2 <= q^2max, q = 2 pi n / L, and every record then holds all N_q momenta.
# This is a physics choice, not a subset: it is allowed in every mode, but REQUIRED in production
# mode, so that a production run always states it. quda_laph aborts when a component could alias
# (2 floor(sqrt(q^2max)) >= L in a spatial direction), and when an existing file of the stub was
# written with another q^2max (the momenta are part of the header): both are refused here too
# (_validate_insertion_momentum_squared_max(), _check_gen_momenta_per_stub()).
# ---------------------------------------------------------------------------

# Factor names allowed inside one <Gamma> of <InsertionGammas>, mapped to the basic Dirac
# matrix each one means (0 = identity, 1..4 = gamma1..gamma4, 5 = gamma5). Copied from
# gamma_factor_index() in quda_laph's perambulator_handler.cc; quda_laph rejects any other
# factor. gammax/y/z/t and gamma0 are aliases (gamma0 = gammat = gamma4).
_GAMMA_FACTOR_INDEX = {
    "1": 0,
    "identity": 0,
    "gamma1": 1,
    "gammax": 1,
    "gamma2": 2,
    "gammay": 2,
    "gamma3": 3,
    "gammaz": 3,
    "gamma4": 4,
    "gammat": 4,
    "gamma0": 4,
    "gamma5": 5,
}


def _canonical_gamma_name(name, where: str, yaml_path: Path) -> str:
    """Validate one insertion_gammas entry and return its canonical name.

    The canonical form is what quda_laph's canonicalGammaName() produces: aliases resolved
    to gamma1..gamma5, identity factors dropped, and "1" when only identities remain. So
    "gamma0" and "gammat" both become "gamma4", and "1 gamma5" becomes "gamma5". Two entries
    with the same canonical name are the same matrix, which quda_laph rejects as a repeat.

    yaml loads an unquoted `1` as the integer 1, so integers are turned back into strings,
    which makes `- 1` mean the identity just like `- "1"`. Bools are rejected rather than
    stringified, since yaml turns unquoted yes/no/true/false into them.
    """
    if isinstance(name, bool) or not isinstance(name, (str, int)):
        _fail(yaml_path, f'{where} must be a string such as "gamma3 gamma5", got {name!r}')
    factors = str(name).split()
    if not factors:
        _fail(yaml_path, f'{where} is empty - give at least one factor ("1" for the identity)')
    indices = []
    for factor in factors:
        if factor not in _GAMMA_FACTOR_INDEX:
            allowed = ", ".join(_GAMMA_FACTOR_INDEX)
            _fail(yaml_path, f"{where}: invalid Dirac matrix factor {factor!r} in {name!r}; allowed: {allowed}")
        index = _GAMMA_FACTOR_INDEX[factor]
        if index != 0:  # identity factors don't change the product
            indices.append(index)
    return " ".join(f"gamma{i}" for i in indices) or "1"


def _default_insertion_gammas() -> tuple:
    """Return the canonical names of the 16 default inserted Dirac matrices, in the order of their gamma index g.

    A copy of GenPerambulatorHandler::defaultInsertionGammas() in quda_laph's perambulator_handler.cc (commit
    5a27c74): Gamma_g = gamma1^i gamma2^j gamma3^k gamma4^l with i, j, k, l in {0, 1} and g = i + 2j + 4k + 8l, so
    bit mu-1 of g tells whether gamma_mu is a factor. The factors are written in increasing mu order and separated by
    single spaces, with "1" for the identity (g = 0): exactly the canonical form _canonical_gamma_name() produces.
    So g = 3 is "gamma1 gamma2", g = 8 is "gamma4", and g = 15 is "gamma1 gamma2 gamma3 gamma4".

    These 16 products are a basis of the 4x4 complex matrices, so every local Dirac structure (gamma5, gamma_mu gamma5,
    sigma_munu, ...) is +-1 or +-i times one of them: the default set covers any Gamma at no extra inversion cost.
    """
    names = []
    for g in range(16):
        # (g >> (mu - 1)) & 1 is bit mu-1 of g: 1 if gamma_mu is a factor of Gamma_g.
        factors = [f"gamma{mu}" for mu in range(1, 5) if (g >> (mu - 1)) & 1]
        names.append(" ".join(factors) or "1")  # an empty product is the identity
    return tuple(names)


# The list a LAPH_GENER_PERAMBULATORS task uses when the yaml gives no insertion_gammas. Without testing mode, an
# insertion_gammas list must be exactly this one, in this order (the position is the gamma index in the record keys).
DEFAULT_INSERTION_GAMMAS = _default_insertion_gammas()


def insertion_gamma_names(computation_set: dict) -> list:
    """Return the canonical names of the Dirac matrices a validated gen_perams computation_set inserts, in the
    order of their gamma index g: its insertion_gammas (canonicalized, e.g. "gamma0 gamma5" -> "gamma4 gamma5"),
    or the 16 DEFAULT_INSERTION_GAMMAS when the key is absent. These are the names quda_laph writes into the
    <InsertionGammas> header of the output files; scripts/h5_manifest.py records them for the job's HDF5 check.
    Only for a computation_set that passed validate_config() (an invalid name would stop the program).
    """
    if "insertion_gammas" not in computation_set:
        return list(DEFAULT_INSERTION_GAMMAS)
    where, yaml_path = "computation_set.insertion_gammas", Path("<validated yaml>")
    return [_canonical_gamma_name(name, where, yaml_path) for name in computation_set["insertion_gammas"]]


def insertion_times_of(computation: dict) -> list:
    """Return the sorted insertion times of one validated gen_perams computation, as quda_laph computes them.

    An explicit insertion_times list (repeats count once), an inclusive insertion_time_min..insertion_time_max
    range, or - the default - every time from min(source_time, sink_time) to max(source_time, sink_time), both
    included, without wrap-around (also for a backward computation, sink_time < source_time). So the default has
    |sink_time - source_time| + 1 times. Only for a computation that passed validate_config().
    """
    if "insertion_times" in computation:
        return sorted(set(computation["insertion_times"]))
    if "insertion_time_min" in computation:
        return list(range(computation["insertion_time_min"], computation["insertion_time_max"] + 1))
    low = min(computation["source_time"], computation["sink_time"])
    high = max(computation["source_time"], computation["sink_time"])
    return list(range(low, high + 1))


def insertion_momentum_squared_max(computation_set: dict) -> int:
    """Return q^2max of a validated gen_perams computation_set: its insertion_momentum_squared_max, or 0 when the key
    is left out - quda_laph's own default for a <ComputationSet> without <InsertionMomentumSquaredMax> (zero momentum
    only, the generalized perambulators as computed before commit 5bec64d). The one place that knows this default:
    the HDF5 manifest (scripts/h5_manifest.py), the per-stub check below and generate_jobs.py all ask here. The
    momenta themselves follow from it: h5_manifest.insertion_momentum_list()."""
    return computation_set.get("insertion_momentum_squared_max", 0)


def _validate_insertion_momentum_squared_max(
    comp_set: dict, cs_where: str, yaml_path: Path, spatial_extents: list, production: bool
) -> None:
    """Validate the optional insertion_momentum_squared_max of a gen_perams computation_set (q^2max).

    It becomes <InsertionMomentumSquaredMax> (quda_laph commit 5bec64d): the momenta of the inserted current are all
    integer n = (nx, ny, nz) with n^2 <= q^2max, q = 2 pi n / L. The checks are quda_laph's own, which it would only
    make after the queue wait and the smearing (selectInsertionMomentumSqMax() in perambulator_handler.cc and
    insertionMomentumList() in gen_perambulator_kernels.cc):
      - an integer >= 0 (a yaml bool is refused, although Python counts True as the integer 1);
      - no aliasing: the components run from -nmax to nmax, nmax = floor(sqrt(q^2max)), and n and n - L give the same
        phase exp(-2 pi i n X / L), so 2 nmax < L is needed in each spatial direction X, Y, Z.
    In production mode (paths.production) the key is required: a production run must state which momenta it
    computes, rather than silently get quda_laph's default of zero momentum only. Elsewhere it may be left out, and
    the template then writes no tag (quda_laph's default, 0, applies).

    Args:
        comp_set: the computation_set mapping.
        cs_where: its yaml location, e.g. "jobs[2].gen_perambulator_tasks[0].computation_set", for the messages.
        yaml_path: the run_details yaml, for the messages.
        spatial_extents: ensemble.lattice_extents[0:3], the (already validated) extents X, Y, Z.
        production: paths.production.
    """
    key = "insertion_momentum_squared_max"
    if key not in comp_set:
        if production:
            _fail(
                yaml_path,
                f"{cs_where}: missing required key '{key}' - it is required in production mode (paths.production: "
                "true): the maximum n^2 of the momenta of the current, q = 2 pi n / L, written as "
                "<InsertionMomentumSquaredMax> (0 for zero momentum only) - see "
                "wiki/Generalized-perambulators.md#momenta-of-the-current",
            )
        return
    value = comp_set[key]
    # _is_int() refuses bools, which yaml makes of unquoted true/false/yes/no.
    if not _is_int(value) or value < 0:
        _fail(yaml_path, f"{cs_where}.{key} must be an integer >= 0 (0 for zero momentum only), got {value!r}")
    nmax = math.isqrt(value)  # the largest momentum component: floor(sqrt(q^2max)), exact for integers
    for dim_name, extent in zip("XYZ", spatial_extents):
        if 2 * nmax >= extent:
            _fail(
                yaml_path,
                f"{cs_where}.{key} = {value} is too large for the lattice: momentum components up to {nmax} would "
                f"alias (n and n - L give the same phase) in direction {dim_name} of extent {extent}; quda_laph needs "
                f"2 * {nmax} < {extent}",
            )


def _validate_gen_computation(entry, where: str, yaml_path: Path, n_time: int, n_eigs: int, testing: bool) -> None:
    """Validate one gen_perams `computations` entry (one <Computation> in the XML).

    Only source_time and sink_time are required. The insertion times and the source eigenvectors are optional: by
    default quda_laph uses every time from min(t_i, t_f) to max(t_i, t_f) and all eigenvectors. When given, they
    must select exactly that default set, unless `testing` is true (then any times in [0, T) and any eigenvectors
    are allowed, as in quda_laph's testing mode).

    Args:
        entry: the yaml mapping for this computation.
        where: dotted yaml location used in error messages.
        yaml_path: the run_details yaml, for error messages.
        n_time: temporal lattice extent T; every time must be in [0, T).
        n_eigs: number of LapH eigenvectors; every explicit source index must be in [0, n_eigs).
        testing: the yaml's testing_mode.
    """
    if not isinstance(entry, dict):
        _fail(yaml_path, f"{where} must be a mapping, got {entry!r}")
    for key in ("source_time", "sink_time"):
        if key not in entry:
            _fail(yaml_path, f"{where}: missing required key '{key}'")
        _require_int_in_range(entry[key], 0, n_time, f"{where}.{key}", yaml_path)

    # The default insertion times of quda_laph's defaultInsertionTimes(): every time between source and sink, both
    # included, without wrap-around through the time boundary - also when sink_time < source_time (backward).
    t_low = min(entry["source_time"], entry["sink_time"])
    t_high = max(entry["source_time"], entry["sink_time"])
    default_times = set(range(t_low, t_high + 1))

    # Insertion times (optional): an explicit list, or an inclusive min/max range, or neither (the default times).
    has_list = "insertion_times" in entry
    has_range = "insertion_time_min" in entry or "insertion_time_max" in entry
    if has_list and has_range:
        _fail(
            yaml_path,
            f"{where}: has both 'insertion_times' and 'insertion_time_min'/'insertion_time_max' - use at most one",
        )
    selected_times = None  # stays None when no insertion-time key is given
    if has_list:
        times = entry["insertion_times"]
        if not isinstance(times, list) or not times:
            _fail(yaml_path, f"{where}.insertion_times must be a non-empty list (omit it to use the default times)")
        for k, t in enumerate(times):
            _require_int_in_range(t, 0, n_time, f"{where}.insertion_times[{k}]", yaml_path)
        selected_times = set(times)  # quda_laph also stores them in a std::set: repeats count once
    elif has_range:
        if "insertion_time_min" not in entry or "insertion_time_max" not in entry:
            _fail(yaml_path, f"{where}: needs both 'insertion_time_min' and 'insertion_time_max'")
        tmin, tmax = entry["insertion_time_min"], entry["insertion_time_max"]
        _require_int_in_range(tmin, 0, n_time, f"{where}.insertion_time_min", yaml_path)
        _require_int_in_range(tmax, 0, n_time, f"{where}.insertion_time_max", yaml_path)
        if tmin > tmax:
            _fail(yaml_path, f"{where}: insertion_time_min ({tmin}) is larger than insertion_time_max ({tmax})")
        selected_times = set(range(tmin, tmax + 1))
    if selected_times is not None:
        _require_full_unless_testing(
            selected_times == default_times,
            testing,
            where,
            f"selects {len(selected_times)} insertion time{'' if len(selected_times) == 1 else 's'}, not exactly the "
            f"{len(default_times)} times from {t_low} to {t_high} (between source_time and sink_time)",
            "'insertion_times'/'insertion_time_min'/'insertion_time_max'",
            yaml_path,
        )

    # Source LapH eigenvector indices (optional): the same forms and checks as for perams.
    selected = _selected_source_eigvecs(entry, where, yaml_path, n_eigs)
    if selected is not None:
        _require_full_unless_testing(
            selected == set(range(n_eigs)),
            testing,
            where,
            f"selects {len(selected)} of the {n_eigs} source LapH eigenvectors",
            "'indices'/'index_min'/'index_max'",
            yaml_path,
        )


def _validate_gen_perambulator_task(
    task: dict,
    where: str,
    yaml_path: Path,
    n_time: int,
    n_eigs: int,
    testing: bool,
    spatial_extents: list,
    production: bool,
) -> None:
    """Validate one `gen_perambulator_tasks` entry (one LAPH_GENER_PERAMBULATORS task).

    The file_list/inverter part is checked exactly as for a `perams` task; the
    computation_set part follows this task's own <ComputationSet> rules. `testing` is the yaml's
    testing_mode: only with it may insertion_gammas, the insertion times and the source
    eigenvectors select other than the full default set (see the section comment above).
    `spatial_extents` (the lattice's X, Y, Z) and `production` (paths.production) are for
    insertion_momentum_squared_max: see _validate_insertion_momentum_squared_max().

    Two file lists are required:
      - `file_list`: the generalized perambulator files (the <FileListInfo> that is a direct
        child of <QuarkPerambulatorInfo>);
      - `perambulator_file_list`: the ordinary perambulator files computed alongside (the
        <FileListInfo> inside <PerambulatorFileListInfo>). quda_laph stops with an error if
        this block is missing, because the ordinary perambulators are always computed.
    That the two stubs differ is checked later, across all jobs, by
    _check_gen_perams_stubs_distinct().
    """
    require(task, "file_list.file_name_stub", yaml_path, label=f"{where}.file_list.file_name_stub")
    # The ordinary perambulator file list needs its stub too; require() walks the dotted path and
    # fails with the full yaml location if any level is missing.
    require(
        task,
        "perambulator_file_list.file_name_stub",
        yaml_path,
        label=f"{where}.perambulator_file_list.file_name_stub",
    )
    require(task, "inverter.name", yaml_path, label=f"{where}.inverter.name")
    if task["inverter"].get("mg_preconditioner"):
        _validate_mg_preconditioner(
            task["inverter"]["mg_preconditioner"], f"{where}.inverter.mg_preconditioner", yaml_path
        )

    comp_set = task.get("computation_set")
    if not comp_set or not isinstance(comp_set, dict):
        _fail(yaml_path, f"{where}: missing required key 'computation_set'")
    cs_where = f"{where}.computation_set"

    # Number of sources inverted together before contracting and projecting; quda_laph allows
    # 1..4*n_eigs (4 spins times n_eigs eigenvectors is the largest set of sources there can be).
    if "num_sinks_before_project" not in comp_set:
        _fail(yaml_path, f"{cs_where}: missing required key 'num_sinks_before_project'")
    num_sinks_before_project = comp_set["num_sinks_before_project"]
    _require_int_in_range(
        num_sinks_before_project, 1, 4 * n_eigs + 1, f"{cs_where}.num_sinks_before_project", yaml_path
    )

    # Tile sizes of the LapH projection of the ordinary perambulators (QUDA's laphSinkProject
    # handles this many solutions and this many eigenvectors at a time on the GPU). Same
    # meaning as in a `perams` task. quda_laph requires both and checks them right after
    # NumSinksBeforeProject, in this order: eigenvectors per tile in 1..n_eigs, then solutions
    # per tile in 1..NumSinksBeforeProject (a tile can't hold more solutions than one
    # inversion batch produces). The upper bound passed to _require_int_in_range is exclusive,
    # hence the "+ 1".
    for key in ("num_sinks_in_project_batch", "num_eigs_in_project_batch"):
        if key not in comp_set:
            _fail(yaml_path, f"{cs_where}: missing required key '{key}'")
    _require_int_in_range(
        comp_set["num_eigs_in_project_batch"], 1, n_eigs + 1, f"{cs_where}.num_eigs_in_project_batch", yaml_path
    )
    _require_int_in_range(
        comp_set["num_sinks_in_project_batch"],
        1,
        num_sinks_before_project + 1,
        f"{cs_where}.num_sinks_in_project_batch (at most num_sinks_before_project)",
        yaml_path,
    )

    # Must be a real bool: the XML builder writes it as yes/no, the only spelling quda_laph
    # understands (any other text silently means "no").
    multi_src = comp_set.get("use_multi_src_inverter", True)
    if not isinstance(multi_src, bool):
        _fail(
            yaml_path,
            f"{cs_where}.use_multi_src_inverter must be a boolean (true/false), got {multi_src!r}",
        )

    # The momenta of the current (optional, required in production): <InsertionMomentumSquaredMax>, which quda_laph
    # reads right after the batch sizes.
    _validate_insertion_momentum_squared_max(comp_set, cs_where, yaml_path, spatial_extents, production)

    # Inserted Dirac matrices (optional): without the key, quda_laph uses the 16 of DEFAULT_INSERTION_GAMMAS and the
    # template writes no <InsertionGammas>. A given list is validated as quda_laph's parseInsertionGammas() does it
    # (known factors, no repeated matrix), and must then be exactly the default list unless in testing mode.
    if "insertion_gammas" in comp_set:
        gammas = comp_set["insertion_gammas"]
        if not isinstance(gammas, list) or not gammas:
            _fail(
                yaml_path,
                f"{cs_where}.insertion_gammas must be a non-empty list (omit it to use the 16 default matrices)",
            )
        seen = {}  # canonical Dirac-matrix name -> index of the first entry that produced it
        canonical_names = []  # the canonical names in list order, compared with the default list below
        for k, name in enumerate(gammas):
            canonical = _canonical_gamma_name(name, f"{cs_where}.insertion_gammas[{k}]", yaml_path)
            if canonical in seen:
                _fail(
                    yaml_path,
                    f"{cs_where}.insertion_gammas[{k}] ({name!r}) is the same Dirac matrix as "
                    f"insertion_gammas[{seen[canonical]}] ({gammas[seen[canonical]]!r}) - quda_laph "
                    "rejects repeated matrices",
                )
            seen[canonical] = k
            canonical_names.append(canonical)
        # The ORDER matters too, not only the set: the position in the list is the gamma index g of the record keys
        # (quda_laph compares the two lists element by element).
        _require_full_unless_testing(
            tuple(canonical_names) == DEFAULT_INSERTION_GAMMAS,
            testing,
            f"{cs_where}.insertion_gammas",
            f"lists {len(gammas)} Dirac matri{'x' if len(gammas) == 1 else 'ces'}, not the 16 default ones "
            "gamma1^i gamma2^j gamma3^k gamma4^l in the default order",
            "insertion_gammas",
            yaml_path,
        )

    computations = comp_set.get("computations")
    if not isinstance(computations, list) or not computations:
        _fail(yaml_path, f"{cs_where}: 'computations' must be a non-empty list")
    for k, entry in enumerate(computations):
        _validate_gen_computation(entry, f"{cs_where}.computations[{k}]", yaml_path, n_time, n_eigs, testing)


def _check_gen_perams_stubs_distinct(config: dict, yaml_path: Path) -> None:
    """Fail if a gen_perams output stub is also used for ordinary perambulator files.

    Generalized and ordinary perambulator files are HDF5 files of different layouts (datasets
    genperamb and peram), so quda_laph needs them under different FileNameStubs: it refuses a task
    whose two stubs are equal (GenPerambulatorHandler::setPerambulatorFileList), and opening one
    kind of file with the other kind's handler aborts the job. Called after _validate_paths(), so
    every stub is a well-formed path.

    The stubs are found through the field tables of scripts/path_policy.py: every path whose
    content is "perambulators" is an ordinary stub - the file lists of perams jobs and, since
    gen_perams jobs also write ordinary perambulators, every gen_perams task's
    `perambulator_file_list` - and every path whose content is "gen_perambulators" a
    generalized one. So this also catches a task whose two stubs are equal (quda_laph's own
    setPerambulatorFileList check), as well as a generalized stub that clashes with another
    gen_perams task's ordinary stub. Ordinary stubs may be shared freely: a gen_perams task
    can write its ordinary perambulators into the same file list as a perams job (same file
    format).

    Stubs are compared in path_policy.comparable() form: {homefolder}, {account}, {userid},
    {ensemble_name} and {flavor} filled in and the path normalized, but {cfg} (the same for every job of a
    config), {date} and {timestamp} kept as written. So "{homefolder}/p_{cfg}" and the same path
    written out in full are recognized as one stub.
    """
    values = path_policy.placeholder_values(config)  # no clock: {date}/{timestamp} stay as written
    ordinary = {}  # comparable form of an ordinary stub -> yaml location of its first use
    generalized = []  # PathFields of the generalized stubs
    for path_field in path_policy.iter_path_fields(config):
        if path_field.spec.content == "perambulators":
            ordinary.setdefault(path_policy.comparable(path_field.value, values), path_field.label)
        elif path_field.spec.content == "gen_perambulators":
            generalized.append(path_field)

    for path_field in generalized:
        clash = ordinary.get(path_policy.comparable(path_field.value, values))
        if clash is not None:
            _fail(
                yaml_path,
                f"{path_field.label} ({path_field.value!r}) is also used by {clash} for ordinary "
                "perambulators - generalized perambulators need their own stub",
            )


def _check_gen_momenta_per_stub(config: dict, yaml_path: Path) -> None:
    """Fail if two gen_perams tasks write the same generalized-perambulator stub with different momenta.

    The header of every generalized-perambulator file holds the momenta of the current (<InsertionMomenta> of its
    attribute header_xml: q^2max and the list of momenta, since quda_laph commit 5bec64d). When a task opens an existing
    file of its stub, quda_laph checks that header against its own, and aborts on a mismatch ("... cannot be used:
    ..."). So all the tasks that write one stub must use the same insertion_momentum_squared_max; a left-out key counts
    as 0, as in quda_laph (insertion_momentum_squared_max()). In production mode the stub is fixed by the production
    layout, so this means one value for all the gen_perams tasks of the yaml.

    The stubs are compared in path_policy.comparable() form, as in _check_gen_perams_stubs_distinct(). Files already
    on disk (e.g. from an earlier yaml with another value) are not looked at: this check reads the yaml only, and
    quda_laph still refuses those at run time (see wiki/Troubleshooting.md). Called after _validate_paths(), so
    every stub is a well-formed path.
    """
    values = path_policy.placeholder_values(config)  # no clock: {date}/{timestamp} stay as written
    first_of_stub = {}  # comparable stub -> (yaml location of the first task that writes it, its q^2max)
    for index, job in enumerate(config["jobs"]):
        if job["type"] != "gen_perams":
            continue
        for j, task in enumerate(job["gen_perambulator_tasks"]):
            where = f"jobs[{index}].gen_perambulator_tasks[{j}]"
            stub = task["file_list"]["file_name_stub"]
            value = insertion_momentum_squared_max(task["computation_set"])
            # setdefault() stores this task as the stub's first user unless one is known already, and returns it.
            first_where, first_value = first_of_stub.setdefault(path_policy.comparable(stub, values), (where, value))
            if first_value != value:
                _fail(
                    yaml_path,
                    f"{where}.computation_set.insertion_momentum_squared_max is {value}, but {first_where} writes the "
                    f"same generalized-perambulator stub {stub!r} with {first_value} (a left-out key counts as 0) - "
                    "the momenta are part of the file headers, so quda_laph aborts on the second; give both tasks the "
                    "same value, or the second its own stub",
                )


def _check_gen_pairs_per_file(config: dict, yaml_path: Path) -> None:
    """Fail if one generalized-perambulator file would be computed with two different sets of insertion times or of
    Dirac matrices.

    quda_laph writes one HDF5 file per pair (source time, sink time) of a stub, and the file holds the insertion times
    and the Dirac matrices of its computation (its data sets ins_times and gamma_names, and its header). When a task
    opens the file of a pair that exists already - written by an earlier computation of the same pair, in the same
    task, another task or another job - quda_laph refuses it if those differ ("... cannot be used: ..."), after the
    queue wait. So every computation of one pair of one stub must select the same insertion times and Dirac matrices.
    In testing mode the selections may differ; without it every computation computes the full default set, so they
    agree anyway. (The momenta of the current are compared per stub by _check_gen_momenta_per_stub().)

    The stubs are compared in path_policy.comparable() form, as in _check_gen_perams_stubs_distinct(), so the same
    stub written with placeholders or spelled out is one. Called after _validate_paths(), so every stub is a
    well-formed path.
    """
    values = path_policy.placeholder_values(config)  # no clock: {date}/{timestamp} stay as written
    first_of_pair = {}  # (comparable stub, tsrc, tsnk) -> (yaml location, insertion times, Dirac matrices)
    for index, job in enumerate(config["jobs"]):
        if job["type"] != "gen_perams":
            continue
        for j, task in enumerate(job["gen_perambulator_tasks"]):
            stub = task["file_list"]["file_name_stub"]
            gammas = insertion_gamma_names(task["computation_set"])
            for k, computation in enumerate(task["computation_set"]["computations"]):
                where = f"jobs[{index}].gen_perambulator_tasks[{j}].computation_set.computations[{k}]"
                pair = (computation["source_time"], computation["sink_time"])
                times = sorted(insertion_times_of(computation))
                key = (path_policy.comparable(stub, values),) + pair
                first_where, first_times, first_gammas = first_of_pair.setdefault(key, (where, times, gammas))
                for what, mine, theirs in (("insertion times", times, first_times),
                                           ("Dirac matrices", gammas, first_gammas)):  # fmt: skip
                    if mine != theirs:
                        _fail(
                            yaml_path,
                            f"{where} computes the pair {pair[0]} -> {pair[1]} of the generalized-perambulator stub "
                            f"{stub!r} with the {what} {mine}, but {first_where} computes it with {theirs} - quda_laph "
                            "writes one file per pair, which holds one set of them, and refuses the second; select the "
                            "same ones, or give one of them its own stub - see wiki/Generalized-perambulators.md",
                        )


def _check_eigenvalue_files(config: dict, yaml_path: Path) -> None:
    """Fail if the LapH eigenvalue file of a perams or gen_perams job cannot work as written.

    Each such job's SMEAR_QUARK_FIELD task writes the eigenvalues into laph_eigenvalues_file_name (its default when the
    key is left out: path_policy.PRODUCTION_LAYOUT["eigenvalues"]), next to the eigenvectors of
    smeared_quark_file_stub. Two rules, checked here before the job waits in the queue:

      1. quda_laph aborts (before the eigensolve, but after the queue wait and the gauge smearing) if the eigenvalue
         file is the smeared gauge file (smeared_gauge_file_name) or the job's eigenvector file
         (smeared_quark_file_stub), each compared as the HDF5 file quda_laph writes, i.e. with ".h5" appended where
         quda_laph appends it (path_policy.h5_file_name(); prepareLaphEigenvaluesOutput() in quda_laph's
         quark_smearing_handler.cc). Both are refused here too.
      2. Jobs that share an eigenvector file must share the eigenvalue file. quda_laph writes the eigenvalues only in
         the job that runs the eigensolve, and that is only the first job of the eigenvector file: the others find it
         on disk and skip the eigensolve. A second eigenvalue path would therefore never get a file (and the job's
         HDF5 check would always report it "absent").

    The paths are compared in path_policy.comparable() form ({homefolder}, {account}, {userid}, {ensemble_name} and
    {flavor} filled in, the path normalized, {cfg} kept as written), then through path_policy.h5_file_name(), as in
    _check_gen_perams_stubs_distinct(), so a
    path written with placeholders and the same path spelled out are recognized as one (quda_laph compares the
    names as written, so "./a" and "a" are refused here but not there). Not recognized as one are paths that
    only coincide once {cfg} is filled in differently ({cfg} and {cfg:04d}), and a relative path and the same
    path spelled out absolutely: such rare clashes are still left to quda_laph. Called after _validate_paths(),
    so every path is a well-formed string.
    """
    values = path_policy.placeholder_values(config)  # no clock: {date}/{timestamp} stay as written
    # Comparable file name of an eigenvector file -> (description of the first eigenvalue path seen with it, its
    # comparable file name), for rule 2.
    eigenvalues_of_stub = {}

    def file_of(path_field) -> str:
        """The HDF5 file quda_laph writes for the path, in comparable form."""
        return path_policy.h5_file_name(path_policy.comparable(path_field.value, values))

    for index, job in enumerate(config["jobs"]):
        # Only a job that runs the smearing writes the eigenvalues.
        if not path_policy.runs_smearing(job):
            continue
        # The job's path fields by their content. A job has at most one field of each of these three contents (the
        # perambulator stubs, of which there may be several, are not looked at; the smeared gauge field only if the
        # yaml names it). PathField.value gives the default of a key that is left out, so a default eigenvalue path
        # is checked like a written one.
        fields = {field.spec.content: field for field in path_policy.iter_job_path_fields(job, f"jobs[{index}]")}
        eigenvalues, stub, gauge = fields["eigenvalues"], fields["eigenvectors"], fields.get("smeared_gauge")
        eigenvalues_path = file_of(eigenvalues)
        stub_path = file_of(stub)

        # Rule 1: not the smeared gauge file (if the job writes one) ...
        if gauge is not None and eigenvalues_path == file_of(gauge):
            _fail(
                yaml_path,
                f"{eigenvalues.description} ({eigenvalues.value!r}) is the same file as {gauge.label} - quda_laph "
                "aborts when the LapH eigenvalue file is the smeared gauge file; choose another eigenvalue file",
            )
        # ... and not the eigenvector file.
        if eigenvalues_path == stub_path:
            _fail(
                yaml_path,
                f"{eigenvalues.description} ({eigenvalues.value!r}) is the same file as the eigenvector file of "
                f"{stub.label} - quda_laph aborts when the LapH eigenvalue file is the eigenvector file; choose "
                "another eigenvalue file",
            )

        # Rule 2: one eigenvalue file per eigenvector stub.
        first = eigenvalues_of_stub.setdefault(stub_path, (eigenvalues.description, eigenvalues_path))
        if first[1] != eigenvalues_path:
            _fail(
                yaml_path,
                f"{eigenvalues.description} ({eigenvalues.value!r}) differs from {first[0]}, but both jobs share the "
                f"eigenvector file {stub.value!r} - quda_laph writes the eigenvalues only in the job that computes "
                "the eigenvectors (the other finds them on disk and skips the eigensolve), so the second eigenvalue "
                "file would never be written; give both jobs the same laph_eigenvalues_file_name",
            )


def _validate_smearing_keys(job: dict, where: str, yaml_path: Path) -> None:
    """Fail unless the keys of a job's smearing fit whether it runs the smearing (path_policy.runs_smearing()).

    `run_smearing` (perams and gen_perams jobs only, optional, default true) must be a real boolean: a quoted "false"
    would read as true. An eigvecs job has no such key: it is nothing but its smearing. A job with run_smearing false
    may not have the keys of SMEARING_ONLY_KEYS: it runs no SMEAR_GAUGE_FIELD and no SMEAR_QUARK_FIELD, so no smeared
    gauge field, eigenvalue file or smearing setting of the yaml would be used, and a yaml that names them would not
    do what it says. Its smeared_quark_file_stub names the eigenvector file it reads.
    """
    if "run_smearing" in job:
        if job["type"] not in path_policy.PERAMBULATOR_JOB_TYPES:
            _fail(
                yaml_path,
                f"{where}: an {job['type']} job has no 'run_smearing': it always runs the smearing (SMEAR_GAUGE_FIELD "
                "and SMEAR_QUARK_FIELD), which is all it does - remove the key",
            )
        if not isinstance(job["run_smearing"], bool):
            _fail(yaml_path, f"{where}.run_smearing must be a boolean (true/false), got {job['run_smearing']!r}")
    if path_policy.runs_smearing(job):
        return
    for key in SMEARING_ONLY_KEYS:
        if key in job:
            _fail(
                yaml_path,
                f"{where}.{key}: the job has run_smearing false, so it runs no smearing task and would not use this "
                "key - remove it (the job reads the eigenvectors of smeared_quark_file_stub, written by an eigvecs "
                "job) - see wiki/Job-types.md#the-two-jobs-of-production",
            )


def _validate_smear_gauge_field(job: dict, where: str, yaml_path: Path) -> None:
    """Fail unless the optional `smear_gauge_field` block of a job that runs the smearing is usable.

    It holds one optional key, remove_unsmeared_gauge_field: a real boolean (a quoted "false" would count as true).
    When true, the SMEAR_GAUGE_FIELD task gets the flag <RemoveUnsmearedGaugeField/> (quda_laph commit 3710ed8, ported
    from upstream cd1b5e7), which frees the unsmeared gauge field on the GPU and the host after the smearing; later
    tasks that need it read it again from the gauge configuration. Every quda_laph build the workspace accepts has
    the flag (scripts/repo_paths.py:require_supported_build()), so no build is probed for it.
    """
    block = job.get("smear_gauge_field")
    if block is None:
        return
    if not isinstance(block, dict):
        _fail(yaml_path, f"{where}.smear_gauge_field must be a mapping (remove_unsmeared_gauge_field), got {block!r}")
    value = block.get("remove_unsmeared_gauge_field", False)
    if not isinstance(value, bool):
        _fail(
            yaml_path,
            f"{where}.smear_gauge_field.remove_unsmeared_gauge_field must be a boolean (true/false), got {value!r}",
        )


def _require_eigensolver(config: dict, where: str, job_type: str, yaml_path: Path) -> None:
    """Fail unless ensemble.eigensolver holds every key that SMEAR_QUARK_FIELD needs.

    Called for each job that runs the smearing (path_policy.runs_smearing()). Its
    SMEAR_QUARK_FIELD task computes the LapH eigenvectors with these settings, which the
    template writes into <LaphEigenSolverInfo> (all of REQUIRED_EIGENSOLVER_KEYS, always). The
    message names the job that needs the block, so that it says why the block is required.

    Args:
        config: the whole yaml (its `ensemble` is already known to be a mapping).
        where: yaml location of the job, e.g. "jobs[1]", for the error message.
        job_type: the job's type, for the error message.
        yaml_path: the run_details yaml, for the error message.
    """
    # Why the block is needed, appended to every message below.
    reason = (
        f"needed by {where} ({job_type} job), whose SMEAR_QUARK_FIELD task computes the LapH "
        "eigenvectors with these settings"
    )
    solver = config["ensemble"].get("eigensolver")
    # None: the key is absent, or written as `eigensolver:` with nothing after it.
    if solver is None:
        _fail(yaml_path, f"missing required key 'ensemble.eigensolver' - {reason}")
    # Checked before the key loop below, because `key not in solver` would crash on e.g. 5.
    if not isinstance(solver, dict):
        _fail(
            yaml_path,
            f"ensemble.eigensolver must be a mapping with the keys "
            f"{', '.join(REQUIRED_EIGENSOLVER_KEYS)}, got {solver!r} - {reason}",
        )
    for key in REQUIRED_EIGENSOLVER_KEYS:
        if key not in solver:
            _fail(yaml_path, f"missing required key 'ensemble.eigensolver.{key}' - {reason}")


# ---------------------------------------------------------------------------
# Keys of the earlier binary output and its HDF5 conversion
#
# Until workspace commit 6816368, quda_laph wrote binary files (numbered <stub>.<n>, hence the file numbers of every
# file list) and the job converted them to HDF5 afterwards, into the files of four keys of `paths`. Since quda_laph
# writes HDF5 itself (commit 3710ed8 of the fork), the yaml names the HDF5 files directly, by the tags quda_laph
# reads (wiki/HDF5-files.md). The keys of the conversion that said where data goes are refused, so that an old yaml
# never sends data somewhere else than its author expects without a word; the others are harmless and only warned
# about.

# The keys of `paths` that named the HDF5 files of the conversion, and what replaces each of them.
OBSOLETE_H5_PATH_KEYS = {
    "h5_eigenvectors_file": "the job's smeared_quark_file_stub",
    "h5_eigenvalues_file": "the job's laph_eigenvalues_file_name",
    "h5_perambulators_file": "the file_name_stub of the perambulator file lists",
    "h5_gen_perambulators_file": "the file_name_stub of the generalized-perambulator file lists",
}


def refuse_obsolete_keys(config: dict, yaml_path: Path) -> None:
    """Fail if the yaml still has a key of the earlier HDF5 conversion that said where data goes or whether it was
    converted: the top-level h5_conversion, or one of OBSOLETE_H5_PATH_KEYS in `paths`.

    Ignoring them would be wrong without a word: a yaml with its own paths.h5_perambulators_file would get its
    perambulators where the file_name_stub says, not where that key said. So each is refused, with the key that
    replaces it. Called early in validate_config(), before the keys it would otherwise trip over.
    """
    if "h5_conversion" in config:
        _fail(
            yaml_path,
            "h5_conversion is no longer a key: quda_laph writes its output in HDF5 itself, so nothing is converted "
            "any more; remove the key - see wiki/HDF5-files.md",
        )
    paths = config.get("paths")
    if isinstance(paths, dict):
        for key, replacement in OBSOLETE_H5_PATH_KEYS.items():
            if key in paths:
                _fail(
                    yaml_path,
                    f"paths.{key} is no longer a key: quda_laph writes its HDF5 files itself, where {replacement} "
                    "says; move the path there (with {tsrc}/{tsnk} for the perambulators) and remove the key - see "
                    "wiki/HDF5-files.md",
                )


# The file-list keys of the earlier binary files, which quda_laph reads and ignores since it writes HDF5.
OBSOLETE_FILE_LIST_KEYS = ("min_file_number", "max_file_number")


def obsolete_key_locations(config: dict) -> list:
    """Return the yaml locations of the obsolete keys that are only warned about, in yaml order: the file numbers
    (OBSOLETE_FILE_LIST_KEYS) of every file list of every job, and cluster.h5_tasks_per_node.

    Only for a validated yaml (validate_config()), whose file lists are known to exist; every path field of a job
    whose key is "file_name_stub" is a file list, so path_policy's field tables find them all.
    """
    locations = []
    if "h5_tasks_per_node" in config["cluster"]:
        locations.append("cluster.h5_tasks_per_node")
    for index, job in enumerate(config["jobs"]):
        for path_field in path_policy.iter_job_path_fields(job, f"jobs[{index}]"):
            if path_field.key != "file_name_stub":
                continue
            # path_field.label ends in ".file_name_stub"; the file list is the mapping that holds it.
            file_list = path_field.label[: -len(".file_name_stub")]
            locations += [f"{file_list}.{key}" for key in OBSOLETE_FILE_LIST_KEYS if key in path_field.parent]
    return locations


def warn_obsolete_keys(config: dict) -> None:
    """Print one warning on stderr naming the obsolete keys that are ignored (obsolete_key_locations()), if any.

    The file numbers numbered the earlier binary files <stub>.<n>; quda_laph names its HDF5 files after the stub alone
    and ignores them (with a notice in its log), so the templates no longer write them. cluster.h5_tasks_per_node
    sized the earlier conversion. Neither changes what the jobs do, so they are only warned about. Called by
    generate_jobs.py after validate_config().
    """
    locations = obsolete_key_locations(config)
    if not locations:
        return
    shown = ", ".join(locations[:5]) + (f" and {len(locations) - 5} more" if len(locations) > 5 else "")
    print(
        f"Warning: ignored, since quda_laph writes HDF5 files (remove them from the yaml): {shown} - see "
        "wiki/HDF5-files.md",
        file=sys.stderr,
    )


def validate_config(config: dict, yaml_path: Path) -> None:
    """Check a loaded run_details yaml before anything is generated or submitted.

    Covers the cluster/paths/ensemble keys every job needs (down to the keys inside the ensemble's gluon_stout_smearing,
    quark_laph_smearing and action blocks, plus the eigensolver block when a job runs the smearing), each job's
    smearing keys (run_smearing, and no smearing key in a job without it; see _validate_smearing_keys()), that
    cluster.account names a real budget (not missing, empty or the CHANGE_ME placeholder - see
    _validate_cluster_account()), that cluster.userid is a login name, that paths.production and the optional
    testing_mode are booleans and not both true, that no key of the earlier HDF5 conversion that would change where data
    goes is left (refuse_obsolete_keys()), the optional cluster keys of the HDF5 check, the lattice extents and number
    of LapH eigenvectors, each job's slurm block and task parameters (per job type - including, for perams and
    gen_perams, that only testing mode selects less than the full set; see _require_full_unless_testing(); and for
    gen_perams the momenta of the current, required in production; see _validate_insertion_momentum_squared_max()),
    every path and its placeholders - and, in production, the production layout (see _validate_paths() and
    scripts/path_policy.py) -, that gen_perams output stubs differ from ordinary perambulator stubs and each is written
    with one set of momenta (see _check_gen_momenta_per_stub()) and each of its pairs with one set of insertion times
    and Dirac matrices (see _check_gen_pairs_per_file()), that each LapH eigenvalue file can be written (see
    _check_eigenvalue_files()), and that job names are unique.

    Every yaml key that the templates in jinja_templates/ read without a default is checked
    here, so a yaml that passes always renders: a missing key is reported as a one-line
    "missing required key" message, never as a template error halfway through generation. Every
    placeholder of every path is checked too, so filling them in (path_policy.resolve_job())
    cannot fail either.

    Pure: nothing on disk is looked at, and the clock is not read. Whether the gauge
    configurations exist and which folders must be created is decided by generate_jobs.py, which
    alone touches the file system.

    Returns nothing: the first problem found is printed as "<yaml>: <message>" and the program
    exits with status 1 (via _fail()), so a bad yaml never produces partial output. The
    config-number selection (paths.cfg / paths.cfg_range) is checked separately, by
    resolve_cfg_list().
    """
    for key in REQUIRED_CLUSTER_KEYS:
        require(config, f"cluster.{key}", yaml_path)
    # Both generate_jobs.py and run_jobs.py come through here, so a yaml without a real budget
    # can neither generate nor submit jobs.
    _validate_cluster_account(config, yaml_path)
    _validate_cluster_userid(config, yaml_path)
    refuse_obsolete_keys(config, yaml_path)
    _validate_h5_cluster_keys(config, yaml_path)
    # Only the presence of the path keys here; their content is checked by _validate_paths() at
    # the end, once the job keys it also looks at are known to exist.
    for key in REQUIRED_PATHS_KEYS:
        require(config, f"paths.{key}", yaml_path)
    # Must be a real yaml boolean: a quoted "false" is a non-empty string, which Python would
    # treat as true - switching the production rules on by accident.
    production = config["paths"]["production"]
    if not isinstance(production, bool):
        _fail(yaml_path, f"paths.production must be a boolean (true/false), got {production!r}")
    # The top-level testing_mode (optional, default false - see testing_mode()). It must be a real yaml boolean for
    # the same reason as paths.production: a quoted "false" is a non-empty string, which Python treats as true. A
    # `testing_mode:` with no value is loaded as None, and refused too.
    testing = config.get("testing_mode", False)
    if not isinstance(testing, bool):
        _fail(yaml_path, f"testing_mode must be a boolean (true/false), got {testing!r}")
    # Production runs must compute the full set of (generalized) perambulators, so testing mode is refused there.
    # Checked before the jobs, so that this, and not a message about one of their selections, is what the user
    # sees.
    if production and testing:
        _fail(
            yaml_path,
            "paths.production is true, so testing_mode must be false: production runs compute the full set of "
            "(generalized) perambulators - see wiki/The-run_details-yaml.md#production-mode",
        )
    for key in REQUIRED_ENSEMBLE_KEYS:
        require(config, f"ensemble.{key}", yaml_path)
    # The keys inside those blocks (see REQUIRED_ENSEMBLE_BLOCK_KEYS). require() also fails,
    # with the same "missing required key" message, if a block is not a mapping at all.
    for block, keys in REQUIRED_ENSEMBLE_BLOCK_KEYS.items():
        for key in keys:
            require(config, f"ensemble.{block}.{key}", yaml_path)
    extents = config["ensemble"]["lattice_extents"]
    # The list check comes first so that len() can't crash on e.g. `lattice_extents: 64`.
    if not isinstance(extents, list) or len(extents) != 4:
        _fail(yaml_path, f"ensemble.lattice_extents must be a list of exactly 4 entries (X Y Z T), got {extents!r}")
    # Every extent is a divisor target for the jobs' npartitions, T = extents[3] bounds every
    # source/sink/insertion time, and all four are written verbatim into <XYZTExtents> - so each
    # must be a positive integer (a string such as "64" would crash the `extent % part`
    # divisibility check in _validate_job_slurm()).
    for k, (dim_name, extent) in enumerate(zip("XYZT", extents)):
        _require_positive_int(extent, f"ensemble.lattice_extents[{k}] ({dim_name})", yaml_path)

    # The bounds that the perams and gen_perams validators below check times and eigenvector
    # indices against: every time in [0, T) with T = lattice_extents[3], every explicit LapH
    # eigenvector index in [0, n_eigs). number_laph_eigvecs is checked here once for the whole
    # yaml: every job type writes it into <QuarkLaphSmearingInfo>.
    n_time = extents[3]
    n_eigs = require(config, "ensemble.quark_laph_smearing.number_laph_eigvecs", yaml_path)
    _require_positive_int(n_eigs, "ensemble.quark_laph_smearing.number_laph_eigvecs", yaml_path)

    exp_clover = config["ensemble"]["action"].get("exponential_clover", False)
    if not isinstance(exp_clover, bool):
        _fail(
            yaml_path,
            f"ensemble.action.exponential_clover must be a boolean (true/false), got {exp_clover!r}",
        )

    # `jobs` must be a yaml list, one "- type: ..." entry per job. It is checked to be a list (not
    # only non-empty) before the loop below: a mapping such as `jobs: {perams: ...}` would be
    # walked over its keys, which are strings, and a string over its characters, and both used
    # to stop with a Python AttributeError (a string has no .get()) instead of a message.
    jobs = config.get("jobs")
    if not isinstance(jobs, list) or not jobs:
        _fail(yaml_path, "'jobs' must be a non-empty list")

    for i, job in enumerate(jobs):
        where = f"jobs[{i}]"
        # Each entry must be a mapping of the job's keys. A bare "- perams" entry is a string, an
        # empty "- " entry is None, and "- - ..." is a nested list. None of them has .get(),
        # used just below and by every check after it.
        if not isinstance(job, dict):
            _fail(
                yaml_path,
                f"{where} must be a mapping of the job's keys, starting with its type "
                f"(e.g. '- type: perams'), got {job!r}",
            )
        job_type = job.get("type")
        if job_type in REMOVED_JOB_TYPES:
            _fail(yaml_path, f"{where}: {REMOVED_JOB_TYPES[job_type]}")
        if job_type not in JOB_TYPES:
            _fail(yaml_path, f"{where}: 'type' must be one of {', '.join(repr(name) for name in JOB_TYPES)}")
        if "config_number" in job:
            _fail(
                yaml_path,
                f"{where}: 'config_number' is no longer a per-job field - "
                "use paths.cfg / paths.cfg_range instead (see run_details/example.yaml)",
            )

        _validate_job_slurm(job, extents, i, yaml_path)

        # The smearing: run_smearing, and the keys that only a job with the smearing may have. A job that runs it
        # computes the LapH eigenvectors, so it needs ensemble.eigensolver. Every job names the eigenvector file,
        # which it writes (with the smearing) or reads (without). The smeared gauge field is optional: left out, it is
        # not written (path_policy.FieldSpec.may_be_absent).
        _validate_smearing_keys(job, where, yaml_path)
        if path_policy.runs_smearing(job):
            _require_eigensolver(config, where, job_type, yaml_path)
            _validate_smear_gauge_field(job, where, yaml_path)
        require(job, "smeared_quark_file_stub", yaml_path, label=f"{where}.smeared_quark_file_stub")

        if job_type == "gen_perams":
            # One LAPH_GENER_PERAMBULATORS task per gen_perambulator_tasks entry, after the smearing (if any).
            require(job, "gen_perambulator_tasks", yaml_path, label=f"{where}.gen_perambulator_tasks")
            if not job["gen_perambulator_tasks"]:
                _fail(yaml_path, f"{where}: 'gen_perambulator_tasks' must be a non-empty list")
            for j, task in enumerate(job["gen_perambulator_tasks"]):
                _validate_gen_perambulator_task(
                    task,
                    f"{where}.gen_perambulator_tasks[{j}]",
                    yaml_path,
                    n_time,
                    n_eigs,
                    testing,
                    spatial_extents=extents[:3],
                    production=production,
                )
        elif job_type == "perams":
            # One LAPH_QUARK_PERAMBULATORS task per perambulator_tasks entry, after the smearing (if any).
            require(job, "perambulator_tasks", yaml_path, label=f"{where}.perambulator_tasks")
            if not job["perambulator_tasks"]:
                _fail(yaml_path, f"{where}: 'perambulator_tasks' must be a non-empty list")
            for j, task in enumerate(job["perambulator_tasks"]):
                _validate_perambulator_task(
                    task, f"{where}.perambulator_tasks[{j}]", yaml_path, n_time, n_eigs, testing
                )

    # Every job is valid now, so every path key the field tables of scripts/path_policy.py walk
    # exists: check the paths (placeholders, production layout), then compare the stubs and the
    # LapH eigenvalue files.
    _validate_paths(config, yaml_path)
    _check_gen_perams_stubs_distinct(config, yaml_path)
    _check_gen_momenta_per_stub(config, yaml_path)
    _check_gen_pairs_per_file(config, yaml_path)
    _check_eigenvalue_files(config, yaml_path)
    check_unique_job_names(jobs, yaml_path)


def _template_key(job: dict) -> str:
    """Return the job's `name`, or its `type` when no name (or an empty one) is given.

    The rule lives in scripts/path_policy.py:job_key(), since it is also the value of the {job} placeholder of the
    job-file paths.
    """
    return path_policy.job_key(job)


def resolve_job_dir_name(job: dict, cfg: int) -> str:
    """Return the job's resolved name for config `cfg`: "<name or type>_cfgNNNN".

    It is the default SLURM job name and the name the run log gives the job, it names the link to
    the job's SLURM script (sh_filename()), and - followed by the {timestamp} of the run of
    generate_jobs.py that wrote the job - the job's folder jobs/<name>_timestamp<timestamp>/
    (job_folder_name()). Jobs generated before the folders got that timestamp have their links in
    jobs/<name>/, and the .out and .log of older code still use it (out_filename() etc.).
    """
    return f"{_template_key(job)}_cfg{padded_cfg(cfg)}"


# What joins a job's resolved name and the {timestamp} of its generation in the name of its folder in jobs/.
JOB_FOLDER_TIMESTAMP_SEPARATOR = "_timestamp"


def job_folder_name(name: str, timestamp: str) -> str:
    """Return the name of the folder in jobs/ that holds the links to the files of ONE generation of a job.

    `name` is the job's resolved name (resolve_job_dir_name(), e.g. "perams_cfg2000") and `timestamp` the
    {timestamp} of the run of generate_jobs.py that wrote the job (path_policy.clock_values(), e.g.
    "20261203_101010"), which gives e.g. "perams_cfg2000_timestamp20261203_101010".

    Every run of generate_jobs.py therefore gets folders of its own, just as its job files get paths of their own
    (the {timestamp} in the job-file defaults of path_policy.PRODUCTION_LAYOUT): generating a job again, e.g. to
    compute more source times on a config, never replaces the links of an earlier run, which stay as a record of
    what that run submitted. The same name is used for the work folder of the job's HDF5 check
    (render.h5_work_dir()), for the same reason. run_jobs.py finds the generations of a job with
    job_folder_timestamp().
    """
    return f"{name}{JOB_FOLDER_TIMESTAMP_SEPARATOR}{timestamp}"


def job_folder_timestamp(folder_name: str, name: str) -> Optional[str]:
    """Return the {timestamp} in `folder_name` if it is the folder of a generation of the job `name`, else None.

    The inverse of job_folder_name(): job_folder_timestamp("perams_cfg2000_timestamp20261203_101010",
    "perams_cfg2000") is "20261203_101010". Anything else gives None: the folder of another job (also one whose
    name merely starts the same, e.g. "perams_cfg20000_timestamp..." for "perams_cfg2000", since the separator
    must follow `name` directly), a folder of the time before the timestamp (plain "perams_cfg2000"), or a
    timestamp that is not of the form path_policy.TIMESTAMP_RE. Plain string comparisons, so characters that mean
    something in a glob or a regular expression (e.g. "[" in a job's name) are taken literally.
    """
    prefix = name + JOB_FOLDER_TIMESTAMP_SEPARATOR
    if not folder_name.startswith(prefix):
        return None
    timestamp = folder_name[len(prefix) :]
    # fullmatch(): the whole rest of the name must be the timestamp, nothing before or after it.
    return timestamp if path_policy.TIMESTAMP_RE.fullmatch(timestamp) else None


def check_unique_job_names(jobs, yaml_path: Path) -> None:
    """Fail if two job templates would get the same name (explicit `name`, else `type`).

    Checked at the template level, independent of cfg: the same template list is applied to
    every resolved cfg, so a collision at one cfg is a collision at all of them.
    """
    seen = {}
    for job in jobs:
        key = _template_key(job)
        seen.setdefault(key, []).append(job)
    dupes = [key for key, js in seen.items() if len(js) > 1]
    if dupes:
        _fail(
            yaml_path,
            f"duplicate job names (add an explicit 'name:' to disambiguate): {dupes}",
        )

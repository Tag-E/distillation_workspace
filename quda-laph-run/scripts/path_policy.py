"""Paths of a run_details yaml: placeholders, folders, and the production layout.

Every yaml key that names a file or a folder is a *path field*. This module is the one place that knows them all,
and everything the tools do with paths goes through it:

  - **Placeholders.** A path may contain placeholders in curly braces, filled in when the jobs are generated:

        {cfg}            the config number of the job, unpadded (2000, 42)
        {date}           the day generate_jobs.py was started, YYYYMMDD
        {timestamp}      the moment generate_jobs.py was started, YYYYMMDD_HHMMSS
        {homefolder}     paths.homefolder (with its own placeholders filled in)
        {account}        cluster.account
        {userid}         cluster.userid
        {ensemble_name}  ensemble.name
        {flavor}         ensemble.action.flavor, the quark flavor of the action (e.g. "ud"): a different flavor
                         means other inversions, so the (generalized) perambulators carry it in their names
        {job}            the job's name: its `name` key, or its `type` (only in the job-file paths, see below)
        {tsrc}, {tsnk}   the source and sink time of one (generalized) perambulator file. Only in the file stubs of
                         (generalized) perambulators, and never filled in here: quda_laph replaces them itself, once
                         per file it writes (see h5_file_name())

    {date} and {timestamp} are taken ONCE per run of generate_jobs.py, so every job of a batch gets the same value.
    check_field() decides which placeholders each field may use, and rejects any other use of curly braces up
    front, so that filling them in can never fail halfway through generation.

  - **Job files.** Six optional keys of `paths` say where the files of each job go: its input XML, its submit
    script, its SLURM job script, SLURM's output (.out), quda_laph's log (.log) and its run log (JOB_FILE_FIELDS).
    They are written once, at that place: generate_jobs.py writes the first three there, SLURM and srun write the
    .out and the .log there, and the submit script starts the run log there. A key that is left out gets its
    PRODUCTION_LAYOUT entry as its default (PathField.value), so a yaml without them follows the production layout.
    They must be absolute, since generate_jobs.py writes them before the run directory exists. The defaults hold
    {timestamp} (all but the run-log stub), so that each run of generate_jobs.py gets files of its own and never
    overwrites those of an earlier run (see the comment of PRODUCTION_LAYOUT).

  - **The HDF5 files of quda_laph.** quda_laph (commit 3710ed8 or later of the fork) writes every output file in
    HDF5 (wiki/HDF5-files.md): the smeared gauge field, the LapH eigenvectors (one file, with their eigenvalues),
    the LapH eigenvalues, one perambulator file per source time and one generalized-perambulator file per pair of
    source and sink time. The yaml names them by the tags quda_laph reads (smeared_gauge_file_name,
    smeared_quark_file_stub, laph_eigenvalues_file_name, and the file_name_stub of each file list); h5_file_name()
    turns such a name into the file quda_laph writes, by quda_laph's own rule: ".h5" is appended unless the name
    ends in ".h5" or ".hdf5", and in a perambulator stub {tsrc} (and {tsnk}) are replaced by the times, or
    "_tsrc<t>" ("_tsrc<t>_tsnk<t>") is appended when the stub has no placeholder.

  - **The smearing.** An eigvecs job, and a perams or gen_perams job unless its `run_smearing` is false
    (runs_smearing()), runs SMEAR_GAUGE_FIELD and SMEAR_QUARK_FIELD: it WRITES the eigenvector file and the LapH
    eigenvalue file, and the smeared gauge field if smeared_gauge_file_name is given. A job without the smearing only
    READS the eigenvector file, written by an earlier job (job_path_specs()).

  - **The LapH eigenvalue file.** The SMEAR_QUARK_FIELD task also writes the eigenvalues of the Laplacian into a
    small file of their own, whose name is the tag <LaphEigenvaluesFileName> (the per-job key
    laph_eigenvalues_file_name; the eigenvector file holds the same numbers). It is optional: left out, it gets its
    PRODUCTION_LAYOUT entry as its default, like the job files (FieldSpec.layout_default). The smeared gauge field
    (smeared_gauge_file_name) is optional without a default: left out, no file is written (FieldSpec.may_be_absent).

  - **Folders.** generate_jobs.py creates the folder of every ABSOLUTE path a job writes to, the job files included
    (directories_to_create(), create_directories()), and submit_job.sh creates the folder of every RELATIVE one
    inside the run directory (relative paths are relative to the run directory, where the job runs). quda_laph
    creates the missing folders of its HDF5 files itself, but a folder that cannot be created is better found at
    generation time than after the queue wait. A folder that holds {tsrc} or {tsnk} (e.g. .../tsrc{tsrc}/) stands for
    one folder per time: only the part of the path before it is created here, and quda_laph creates the rest
    (static_folder()). The gauge configuration, which a job only reads, must already exist (missing_gauge_configs());
    a missing eigenvector file of a job without smearing is only warned about (missing_eigenvector_files()), since
    the job that writes it may still wait in the queue.

  - **Production layout.** With paths.production true, every path a job writes - the run directories
    (paths.output_dir), the smeared gauge field, the eigenvectors, the eigenvalues, the (generalized) perambulators
    and the job files - and the home folder they are built on must follow PRODUCTION_LAYOUT below. Only the inputs,
    which a job only reads, are left free: that is paths.gauge_config_file. Every job type is allowed (until
    workspace commit 5f70b9d, the checks and merge jobs of that time were not).

How the path fields are described: PATHS_FIELDS (the `paths` section) and job_path_specs() (per job) list each
one with its *content* (what the files hold, e.g. "perambulators") and its *access* (whether a job READs or WRITEs
it). iter_path_fields() walks these tables over a loaded yaml. A new path key is added by adding one line to a
table; the templates then receive it already filled in (resolve_job()).

This module is pure Python with no import of the other modules of the package: scripts/schema.py imports it for the
yaml checks, generate_jobs.py for the folders, run_jobs.py for the run directory. Its checks raise PathPolicyError
with a one-line message; the caller decides how to report it.
"""

import copy
import os
import re
import string
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

# Optional[X]: an X or None, for the type annotations (X | None needs Python 3.10; the job tools support 3.9).
from typing import Optional

# =================================================================================================================
# The production layout - EDIT HERE to change where production data goes
# =================================================================================================================
#
# The production layout is one structured file system under the home folder. The data is found by its ensemble,
# then its kind, then its config number:
#
#   {homefolder}/h5_data/<ensemble>/<kind>/cfg<cfg>/[tsrc<t>/[tsnk<t>/]]<name>_...h5      the HDF5 files of quda_laph
#   {homefolder}/run_folders/<ensemble>/cfg<NNNN>/                                        the run directories
#   {homefolder}/<kind>/<ensemble>/cfg<cfg>_<job>_timestamp<timestamp>_<kind>...          the files of each job
#
# The rule that decides what goes into a path and what into a file: the PATH names every parameter that needs
# inversions of its own - the ensemble, the config number, the quark flavor (another flavor is another Dirac
# operator) and, for the (generalized) perambulators, the source time (and the sink time) - and the FILE holds
# everything one such batch of inversions yields: the sink (or insertion) times, the eigenvector and spin indices,
# the Dirac matrices and the momenta of the current (quda_laph applies their phase in the contraction, after the
# inversions: all N_q momenta of a generalized perambulator are in its one file, never in its path). So every HDF5
# data set of (generalized) perambulators ends in the axes (times, Nev, Nev, 4, 4), and the per-source-time files of
# a config sit in tsrc<t>/ folders next to the place of a future file that merges them
# (cfg<cfg>/perambulator_<flavor>_ens<ensemble>_cfg<cfg>.h5; not written yet). The source eigenvectors and spins
# cost one inversion each too, but a job always computes all of them, so they are axes of the file.
#
# quda_laph writes one perambulator file per source time and one generalized-perambulator file per pair of times
# from ONE stub (<FileNameStub>), replacing {tsrc} and {tsnk} itself (h5_file_name()): so the entries of the
# (generalized) perambulators below are stubs with those placeholders, which this module never fills in. The same
# folders were the layout of the HDF5 files that the earlier conversion of the binary output wrote (workspace commit
# 6816368 and before), so files converted then are where quda_laph now looks for them, and it reads and completes
# them (same layout).
#
# The smeared gauge field and the LapH eigenvectors and eigenvalues do not depend on the quark action, so their names
# carry no flavor. The file names repeat the ensemble, the config number (and the flavor, source and sink time), so
# that a file still says what it holds once it is copied out of its folder. The config folders are named cfg<cfg>
# with the config number as it is (cfg42), like the job files; only the run directories are zero-padded (cfg0042).
#
# With paths.production true, every path field whose content (see PATHS_FIELDS and job_path_specs() below) is a
# key of this table must resolve to the same path as the template given here. Every path a production job writes
# has an entry, and so has the home folder; so has the eigenvector file that a job without smearing only reads (it is
# the file of the eigvecs job of its config). Only the gauge configuration (paths.gauge_config_file), an input that no
# job writes, is free. tests/quda_laph_run/test_path_policy.py (at the root of the repository) checks this: a new path
# key that jobs write needs an entry here too.
#
# The templates use the placeholders listed in PLACEHOLDERS. The comparison is made after filling in {homefolder},
# {account}, {userid}, {ensemble_name} and {flavor} and normalizing both sides (os.path.normpath: no doubled or
# trailing "/"), with {cfg}, {job}, {date}, {timestamp}, {tsrc} and {tsnk} kept as they are. So a yaml may write
# either "{homefolder}/h5_data/..." or the same path spelled out in full, but must keep {cfg}, {tsrc}, {tsnk} (and,
# in the job files, {job} and {timestamp}) exactly where the template has it.
#
# The entries of the six job files (input_xml ... run_log) and of the LapH eigenvalue file (eigenvalues) are also
# their DEFAULTS, in production or not: a yaml that leaves out e.g. paths.input_xml_file, or a job's
# laph_eigenvalues_file_name, gets the path given here (see JOB_FILE_FIELDS, FieldSpec.layout_default and
# PathField.value). Editing one of them therefore also moves the files of every yaml that relies on the default. The
# other entries have no such role: their yaml keys are required, in production too.
#
# To change the layout, edit the strings below. Then update the table in
# wiki/The-run_details-yaml.md#production-mode, the comment at the top of run_details/example.yaml (and the paths
# of its jobs, which follow the layout) and tests/quda_laph_run/fixtures/production.yaml (at the root of the
# repository); tests/quda_laph_run/test_path_policy.py checks that the first two list every entry of this table, and
# that example.yaml passes as a production yaml.
PRODUCTION_LAYOUT = {
    # paths.homefolder: the user's production folder on scratch. On the JSC systems the scratch folder of a project
    # is /p/scratch/<project>/<user>; here the project is the budget the jobs are billed to (cluster.account).
    # The last folder may also carry a suffix, production_<anything> (e.g. production_A653, for one production tree
    # per campaign): see PRODUCTION_HOMEFOLDER_SUFFIX_RE and check_production().
    "homefolder": "/p/scratch/{account}/{userid}/production",
    # paths.output_dir: the folder of the run directories. Each config gets its own run directory
    # <output_dir>/cfg<NNNN>/ (schema.run_dir_name(), zero-padded), the working directory of its jobs.
    "run_dirs": "{homefolder}/run_folders/{ensemble_name}",
    # smeared_gauge_file_name of the jobs that run the smearing (path_policy.runs_smearing()): the stout-smeared gauge
    # field (one file). Optional: left out, the field stays in memory and no file is written (it costs disk space, and
    # no job reads it); given, in production, it must be this path.
    "smeared_gauge": (
        "{homefolder}/h5_data/{ensemble_name}/smeared_gauge_field/cfg{cfg}/"
        "smeared_gauge_field_ens{ensemble_name}_cfg{cfg}.h5"
    ),
    # smeared_quark_file_stub of every job: the ONE file of the LapH eigenvectors (and their eigenvalues), written by a
    # job that runs the smearing, read by one that does not. quda_laph calls the tag a stub, but it names one file
    # (h5_file_name()).
    "eigenvectors": (
        "{homefolder}/h5_data/{ensemble_name}/eigenvectors/cfg{cfg}/eigenvector_ens{ensemble_name}_cfg{cfg}.h5"
    ),
    # laph_eigenvalues_file_name of the jobs that run the smearing: the ONE file of the LapH eigenvalues (tag
    # <LaphEigenvaluesFileName>). It is the eigenvector path above with eigenvector(s) -> eigenvalue(s), in the folder
    # and in the file name. Also the default of the key when it is left out (FieldSpec.layout_default).
    "eigenvalues": (
        "{homefolder}/h5_data/{ensemble_name}/eigenvalues/cfg{cfg}/eigenvalue_ens{ensemble_name}_cfg{cfg}.h5"
    ),
    # Ordinary perambulators: file_list of perams tasks, perambulator_file_list of gen_perams tasks. A stub: quda_laph
    # writes one file per source time, replacing {tsrc}. Each source time needs inversions of its own, so it is a
    # folder of the path, below the config (see the rule above).
    "perambulators": (
        "{homefolder}/h5_data/{ensemble_name}/perambulators/cfg{cfg}/tsrc{tsrc}/"
        "perambulator_{flavor}_tsrc{tsrc}_ens{ensemble_name}_cfg{cfg}.h5"
    ),
    # Generalized perambulators: file_list of gen_perams tasks. A stub: one file per pair of source time {tsrc} and
    # sink time {tsnk}.
    "gen_perambulators": (
        "{homefolder}/h5_data/{ensemble_name}/gen_perambulators/cfg{cfg}/tsrc{tsrc}/tsnk{tsnk}/"
        "gen_perambulator_{flavor}_tsrc{tsrc}_tsnk{tsnk}_ens{ensemble_name}_cfg{cfg}.h5"
    ),
    # The files of each job, each kind in a folder of its own and one sub-folder per ensemble. Keys of `paths`:
    # input_xml_file, submit_script_file, slurm_job_file, slurm_out_file, quda_laph_log_file and run_log_stub.
    #
    # There is one set of them per config number, job AND generation, told apart by {cfg}, {job} and {timestamp}:
    #   - {cfg} and {job} keep the jobs of one batch apart (generate_jobs.py refuses a batch whose jobs would share a
    #     file, see colliding_job_files());
    #   - {timestamp} - the moment generate_jobs.py was started, the same for every job of a batch - keeps the
    #     BATCHES apart. A production run that comes back to a config (e.g. the same perams job again, with more
    #     source times) is generated at another time, so it gets new files instead of overwriting the input XML,
    #     the scripts, the .out and the .log of the earlier run: every production run keeps its own record of what
    #     it ran, and when. The data the jobs write (above) carries no {timestamp}, on purpose: the results of a
    #     config must be found in the same place whichever run computed them.
    # The run logs need no {timestamp}: their names hold the time of submission and the SLURM job id, so they are
    # never overwritten anyway, and each one records the {timestamp} of its generation in its header.
    "input_xml": "{homefolder}/input_xml/{ensemble_name}/cfg{cfg}_{job}_timestamp{timestamp}_input_xml.xml",
    "submit_script": "{homefolder}/submit_script/{ensemble_name}/cfg{cfg}_{job}_timestamp{timestamp}_submit_script.sh",
    "slurm_job": "{homefolder}/slurm_job/{ensemble_name}/cfg{cfg}_{job}_timestamp{timestamp}_slurm_job.sh",
    # SLURM's output of the job script (#SBATCH --output).
    "slurm_out": "{homefolder}/slurm_out/{ensemble_name}/cfg{cfg}_{job}_timestamp{timestamp}_slurm_out.out",
    # quda_laph's own stdout and stderr (the srun line of the job script redirects them here).
    "quda_laph_log": (
        "{homefolder}/quda_laph_log/{ensemble_name}/cfg{cfg}_{job}_timestamp{timestamp}_quda_laph_log.log"
    ),
    # A STUB: each run log is <stub>_time_<YYYYmmdd_HHMMSS>_jobid_<jobid>.log, e.g. cfg2000_time_..._jobid_42.log.
    # It needs no {job}: the job id alone keeps the run logs of the jobs of a config apart (and no {timestamp}, see
    # above).
    "run_log": "{homefolder}/run_logs/{ensemble_name}/cfg{cfg}",
}

# What may follow the last folder of PRODUCTION_LAYOUT["homefolder"] in a production yaml: nothing, or "_" and any
# non-empty text without "/" (one folder, not a sub-folder), e.g. production_A653 or production_test_2. Several
# production trees can so live side by side under /p/scratch/{account}/{userid}/. Everything below the home folder
# keeps the layout. {date} and {timestamp} are refused in the production home folder (check_production()): each
# batch would get a tree of its own, so a rerun would not find the partial HDF5 files it has to complete.
PRODUCTION_HOMEFOLDER_SUFFIX_RE = re.compile(r"(_[^/]+)?")

# The job types whose HDF5 files are checked at the end of the job (scripts/h5_check.py): every job type, since each
# writes the eigenvectors or the (generalized) perambulators.
H5_CHECKED_JOB_TYPES = ("eigvecs", "perams", "gen_perams")


# =================================================================================================================
# Placeholders
# =================================================================================================================

# strftime() formats of {date} and {timestamp} (%Y = 4-digit year, %m month, %d day, %H hour, %M minute, %S
# second, all zero-padded). TIMESTAMP_FORMAT is the same format as the time in the run-log file names
# (scripts/run_log.py), so names built from either sort in time order.
DATE_FORMAT = "%Y%m%d"
TIMESTAMP_FORMAT = "%Y%m%d_%H%M%S"
# What a {timestamp} looks like as text: TIMESTAMP_FORMAT always writes 8 digits (the date), "_" and 6 digits (the
# time). Used to read the timestamp back from a name, e.g. from the job folders jobs/<name>_timestamp<timestamp>/
# (scripts/schema.py:job_folder_timestamp()) and from run_jobs.py's --timestamp option.
TIMESTAMP_RE = re.compile(r"\d{8}_\d{6}")

# Every placeholder a path may contain, mapped to what it is replaced by (used in error messages).
PLACEHOLDERS = {
    "cfg": "the config number, unpadded",
    "date": "the date generate_jobs.py was started, YYYYMMDD",
    "timestamp": "the time generate_jobs.py was started, YYYYMMDD_HHMMSS",
    "homefolder": "paths.homefolder",
    "account": "cluster.account",
    "userid": "cluster.userid",
    "ensemble_name": "ensemble.name",
    "flavor": "ensemble.action.flavor",
    "job": "the job's name (its `name`, or its `type`)",
    "tsrc": "the source time of one (generalized) perambulator file, filled in by quda_laph",
    "tsnk": "the sink time of one generalized-perambulator file, filled in by quda_laph",
}

# The placeholders that stand for a property of ONE file that quda_laph writes, not of the job: a perambulator task
# writes one file per source time from one stub. quda_laph replaces them itself (LaphH5Layout::fileName of
# tier3_io/laph_h5_layout.cc, mirrored by h5_file_name()), so they are written into the input XML as they are, and
# never filled in here: resolve_job() leaves them in place. They are only allowed in the stubs that quda_laph fills in
# (FieldSpec.unit_placeholders). quda_laph knows them only in exactly this spelling, and stops the run at any other
# "{...}" of a stub (LaphH5Layout::checkStub), so they may not carry a format spec.
UNIT_PLACEHOLDERS = ("tsrc", "tsnk")

# The placeholders that may carry a format spec (e.g. {cfg:04d}): the integer ones that this module fills in.
INTEGER_PLACEHOLDERS = ("cfg",)

# The placeholders that depend on the clock. A path that a job only READS may not use them: the run of
# generate_jobs.py that wrote the files had another time, so such a path could never find them.
CLOCK_PLACEHOLDERS = ("date", "timestamp")

# The placeholders whose value is a single folder or file name taken from the yaml, mapped to where the yaml holds
# the value (the keys to follow from the top of the yaml, e.g. ("ensemble", "action", "flavor") for
# config["ensemble"]["action"]["flavor"]). They must be a "safe path component" (see is_safe_path_component())
# whenever a path uses them: e.g. an ensemble name "a/b" would silently add a folder level.
COMPONENT_PLACEHOLDERS = {"account": ("cluster", "account"), "userid": ("cluster", "userid"),
                          "ensemble_name": ("ensemble", "name"),
                          "flavor": ("ensemble", "action", "flavor")}  # fmt: skip

# string.Formatter().parse() splits a str.format()-style template into its pieces: for "a_{cfg:04d}.x" it yields
# ("a_", "cfg", "04d", None) and (".x", None, None, None) - (literal text, field name, format spec, conversion).
_FORMATTER = string.Formatter()

# A safe path component: letters, digits, "_", "." and "-" (the characters of JSC user and project names).
_COMPONENT_RE = re.compile(r"[A-Za-z0-9_.-]+")


class PathPolicyError(ValueError):
    """A path of the yaml breaks one of the rules of this module. The message is one line, for the user."""


def is_safe_path_component(value) -> bool:
    """Return True if `value` can be used as one folder name: a non-empty string of letters, digits, "_", "." and
    "-", other than "." and ".." (which would mean "this folder" and "the parent folder")."""
    return isinstance(value, str) and bool(_COMPONENT_RE.fullmatch(value)) and value not in (".", "..")


def config_value(config: dict, location: tuple):
    """Return the value of the yaml at `location`, a tuple of keys followed from the top of the yaml (a location of
    COMPONENT_PLACEHOLDERS): e.g. config_value(config, ("ensemble", "action", "flavor")) is
    config["ensemble"]["action"]["flavor"]. Only for a validated yaml, in which every such key exists."""
    value = config
    for key in location:
        value = value[key]
    return value


def job_key(job: dict) -> str:
    """Return the name of a job template: its `name` key, or its `type` when it has no (or an empty) name.

    It is the value of the {job} placeholder, and the start of the job's resolved name "<job key>_cfg<NNNN>"
    (scripts/schema.py:resolve_job_dir_name()). schema.validate_config() makes sure that no two jobs of a yaml have
    the same key, so {job} tells the jobs of one config number apart.
    """
    return job.get("name") or job["type"]


def placeholder_names(template: str) -> list:
    """Return the names of the placeholders in `template`, in order (e.g. ["homefolder", "cfg"]).

    Only for a template that check_field() has accepted; raises ValueError on unbalanced braces.
    """
    return [name for _, name, _, _ in _FORMATTER.parse(template) if name is not None]


def substitute(template: str, values: dict) -> str:
    """Fill in the placeholders of `template` whose name is a key of `values`; leave the others as they are.

    E.g. substitute("{homefolder}/x/{cfg}", {"homefolder": "/h"}) == "/h/x/{cfg}". A {cfg:04d} with a value for
    cfg is formatted with its format spec, exactly as str.format() would do it. Leaving unknown placeholders in
    place is what lets the yaml checks compare paths before the config number and the clock are known (see
    comparable()). Only for a template that check_field() has accepted: it has no literal curly braces, so the
    placeholders written back are unambiguous.
    """
    pieces = []
    for literal, name, spec, _conversion in _FORMATTER.parse(template):
        pieces.append(literal)
        if name is None:  # trailing literal text, no placeholder after it
            continue
        if name in values:
            # format() applies the format spec ("" means plain str()), like str.format() does.
            pieces.append(format(values[name], spec))
        else:
            pieces.append("{" + name + (":" + spec if spec else "") + "}")
    return "".join(pieces)


def fill(template: str, values: dict) -> str:
    """Fill in EVERY placeholder of `template` from `values`; it is an internal error if one has no value."""
    missing = [name for name in placeholder_names(template) if name not in values]
    if missing:
        # validate_config() guarantees that every placeholder of a path has a value, so this is a bug.
        raise KeyError(f"no value for placeholder(s) {missing} in path {template!r}")
    return substitute(template, values)


def clock_values(generated_at: datetime) -> dict:
    """Return the values of {date} and {timestamp} for the moment `generated_at`."""
    return {"date": generated_at.strftime(DATE_FORMAT), "timestamp": generated_at.strftime(TIMESTAMP_FORMAT)}


def placeholder_values(config: dict, generated_at: Optional[datetime] = None) -> dict:
    """Return the value of every placeholder except {cfg}, for a validated yaml.

    With `generated_at` None, {date} and {timestamp} get no value, so substitute() leaves them in place: that is
    what the yaml checks use, since they run before (and without) a generation time.

    {homefolder} is resolved first, because paths.homefolder may itself contain {account}, {userid},
    {ensemble_name}, {flavor}, {date} and {timestamp}; it is then normalized (os.path.normpath drops a trailing "/"),
    so that "{homefolder}/x" never gives a doubled "/".
    """
    # str(): yaml may read a value such as `flavor: 1` as a number; in a path it is text.
    values = {name: str(config_value(config, location)) for name, location in COMPONENT_PLACEHOLDERS.items()}
    if generated_at is not None:
        values.update(clock_values(generated_at))
    values["homefolder"] = os.path.normpath(substitute(config["paths"]["homefolder"], values))
    return values


def comparable(template: str, values: dict) -> str:
    """Return the form of the path `template` used to compare two paths of the yaml.

    The placeholders with a value in `values` (from placeholder_values(config), i.e. without the clock) are filled
    in, {cfg}, {date} and {timestamp} are kept, and the result is normalized with os.path.normpath ("a//b/./c" ->
    "a/b/c"). So "{homefolder}/x/{cfg}" and "/p/scratch/proj/doe1/production/x/{cfg}" compare equal when the home
    folder is /p/scratch/proj/doe1/production.
    """
    return os.path.normpath(substitute(template, values))


# =================================================================================================================
# The path fields of a run_details yaml
# =================================================================================================================

# What a job does with a path:
READ = "read"  # the job reads files there: they must exist when it runs (written before, by this or another job)
WRITE = "write"  # the job writes files there: its folder must exist when the job runs
ANCHOR = "anchor"  # neither: a folder other paths are built on (paths.homefolder)

# What a path names:
FILE = "file"  # a file, or the stub of the files of a perambulator task: the folder that must exist is its parent
FOLDER = "folder"  # a folder itself


@dataclass(frozen=True)
class FieldSpec:
    """One path key of the yaml, as listed in PATHS_FIELDS and the job tables (job_path_specs()).

    key        dotted key inside its section or job; "name[]" means every entry of the list `name`
    content    what the files hold - the key of PRODUCTION_LAYOUT that constrains this field in production
    access     READ, WRITE or ANCHOR (see above)
    kind       FILE or FOLDER (see above)
    job_file   True for the six keys of `paths` that name the files of one job (JOB_FILE_FIELDS). They may use
               {job}, and they must be absolute.
    unit_placeholders
               the UNIT_PLACEHOLDERS the path may use, because quda_laph fills them in: ("tsrc",) for the stubs of
               perambulator files (one file per source time), ("tsrc", "tsnk") for the stubs of generalized
               perambulator files (one per pair of times); () for every other path. quda_laph appends
               "_tsrc<t>" ("_tsrc<t>_tsnk<t>") to a stub without them, so they are never required.
    layout_default
               True for a key of a JOB that may be left out, its PRODUCTION_LAYOUT entry being used instead: the LapH
               eigenvalue file (laph_eigenvalues_file_name). Apart from being optional it is an ordinary job path:
               the same placeholders as the other data paths of a job, and it may be relative to the run directory.
    may_be_absent
               True for a key of a JOB that may be left out WITHOUT a default: the file is then not written at all.
               That is the smeared gauge field (smeared_gauge_file_name), which quda_laph keeps in memory for the
               eigensolve and writes to a file only when the tag is given. A left-out key of this kind is not a path
               field of the job (iter_job_path_fields() skips it); given, it is an ordinary job path, and in
               production it must follow its PRODUCTION_LAYOUT entry like any other.

    The job files and the keys with `layout_default` are the OPTIONAL path keys with a default
    (`optional`): when one is left out, its PRODUCTION_LAYOUT entry is used instead (see `default`). The keys with
    `may_be_absent` are optional without a default. Every other path key is required.
    """

    key: str
    content: str
    access: str
    kind: str = FILE
    job_file: bool = False
    unit_placeholders: tuple = ()
    layout_default: bool = False
    may_be_absent: bool = False

    @property
    def optional(self) -> bool:
        """True if the key may be left out of the yaml (a job file or a key with layout_default): its default is
        used."""
        return self.job_file or self.layout_default

    @property
    def default(self):
        """The value used when the key is not in the yaml: its PRODUCTION_LAYOUT entry for an optional key, else
        None (every other path key is required, which scripts/schema.py checks before any path is looked at)."""
        return PRODUCTION_LAYOUT[self.content] if self.optional else None


# The six keys of `paths` that say where the files of each job go. Each is resolved once per (config number, job),
# so it may use {job} (and should use {cfg} and {job}, or the jobs would overwrite each other's files: see
# colliding_job_files()). Their defaults (PRODUCTION_LAYOUT) also use {timestamp}, the moment generate_jobs.py was
# started, so that a later run of generate_jobs.py for the same config and job writes new files instead of
# overwriting the earlier ones. All are WRITE: generate_jobs.py writes the first three, SLURM and srun write the
# .out and the .log when the job runs, and the submit script (or scripts/run_log.sh) starts the run log.
JOB_FILE_FIELDS = (
    # The quda_laph input XML of the job (srun ... -i <it>).
    FieldSpec("input_xml_file", "input_xml", WRITE, FILE, job_file=True),
    # The submit script: creates the run directory, submits the SLURM job script and starts the run log.
    FieldSpec("submit_script_file", "submit_script", WRITE, FILE, job_file=True),
    # The SLURM batch script that sbatch submits.
    FieldSpec("slurm_job_file", "slurm_job", WRITE, FILE, job_file=True),
    # SLURM's output of the job script (#SBATCH --output).
    FieldSpec("slurm_out_file", "slurm_out", WRITE, FILE, job_file=True),
    # quda_laph's own stdout and stderr.
    FieldSpec("quda_laph_log_file", "quda_laph_log", WRITE, FILE, job_file=True),
    # The stub of the run logs: each one is <stub>_time_<YYYYmmdd_HHMMSS>_jobid_<jobid>.log.
    FieldSpec("run_log_stub", "run_log", WRITE, FILE, job_file=True),
)

# The path keys of the `paths` section: three shared by all jobs, then the job files.
PATHS_FIELDS = (
    FieldSpec("homefolder", "homefolder", ANCHOR, FOLDER),
    FieldSpec("gauge_config_file", "gauge_config", READ, FILE),
    FieldSpec("output_dir", "run_dirs", WRITE, FOLDER),
) + JOB_FILE_FIELDS

# The path keys of each job, in two parts: those of its smearing, which depend on whether the job runs the smearing
# tasks (runs_smearing()), and those of its perambulator tasks, which depend on its type (TASK_PATH_FIELDS).
# job_path_specs() puts them together. Every key listed here is required by scripts/schema.py's per-type checks, which
# run before these tables are walked - except laph_eigenvalues_file_name, which may be left out (layout_default), and
# smeared_gauge_file_name, which may be left out and is then not written (may_be_absent).
#
# The data files are HDF5 files that quda_laph names after these values (h5_file_name()): the smeared gauge field,
# the eigenvectors (smeared_quark_file_stub names ONE file) and the eigenvalues are one file each; a file_name_stub
# stands for one file per source time ({tsrc}) or, for the generalized perambulators, per pair of times ({tsrc},
# {tsnk}). quda_laph only knows {tsnk} in the stub of generalized perambulators (LaphH5Layout::checkStub refuses it in
# any other stub), hence the different unit_placeholders.
_PERAMB_STUB = ("tsrc",)
_GEN_PERAMB_STUB = ("tsrc", "tsnk")

# The job types with perambulator tasks (LAPH_QUARK_PERAMBULATORS, LAPH_GENER_PERAMBULATORS): they write perambulator
# files (which the perambulator analysis reads), their action may need the exponentiated clover term, and they run the
# smearing tasks SMEAR_GAUGE_FIELD and SMEAR_QUARK_FIELD first unless their `run_smearing` is false. An eigvecs job has
# no perambulator task, and always runs the smearing: it is all it does.
PERAMBULATOR_JOB_TYPES = ("perams", "gen_perams")


def runs_smearing(job: dict) -> bool:
    """Return True if `job` (an entry of `jobs`) runs SMEAR_GAUGE_FIELD and SMEAR_QUARK_FIELD before its other tasks.

    An eigvecs job always does: the two tasks are the whole job, which computes the LapH eigenvectors (and their
    eigenvalues) of a config and writes them to their files. A perams or gen_perams job does unless its optional key
    `run_smearing` is false: then the job only reads the eigenvector file that an eigvecs job (or an earlier job with
    the smearing) wrote, and runs its perambulator tasks alone - the second of the two jobs per config of quda_laph's
    production workflow (its wiki, Tasks-and-input-XML.md#production-two-jobs-per-configuration). This is the one place
    of that rule: the yaml checks (scripts/schema.py), the paths (job_path_specs()), the templates
    (scripts/render.py) and the manifest of the HDF5 files (scripts/h5_manifest.py) all ask here.
    """
    if job["type"] not in PERAMBULATOR_JOB_TYPES:
        return True
    return job.get("run_smearing", True) is not False


# The paths of a job that runs the smearing tasks: it writes the eigenvectors (and their eigenvalues), and the smeared
# gauge field only if the yaml names a file for it.
SMEARING_PATH_FIELDS = (
    FieldSpec("smeared_gauge_file_name", "smeared_gauge", WRITE, may_be_absent=True),
    FieldSpec("smeared_quark_file_stub", "eigenvectors", WRITE),
    FieldSpec("laph_eigenvalues_file_name", "eigenvalues", WRITE, layout_default=True),
)

# The paths of a perams or gen_perams job with run_smearing false: it only READS the eigenvector file, which an
# earlier job wrote. In production it must still be the layout's eigenvector file (check_production() constrains a
# path by its content, whatever its access), so that the job reads the file of the eigvecs job of its config.
EIGENVECTOR_INPUT_PATH_FIELDS = (FieldSpec("smeared_quark_file_stub", "eigenvectors", READ),)

# The paths of the perambulator tasks of each job type.
TASK_PATH_FIELDS = {
    "eigvecs": (),
    "perams": (
        FieldSpec(
            "perambulator_tasks[].file_list.file_name_stub", "perambulators", WRITE, unit_placeholders=_PERAMB_STUB
        ),
    ),
    "gen_perams": (
        FieldSpec(
            "gen_perambulator_tasks[].file_list.file_name_stub",
            "gen_perambulators",
            WRITE,
            unit_placeholders=_GEN_PERAMB_STUB,
        ),
        FieldSpec(
            "gen_perambulator_tasks[].perambulator_file_list.file_name_stub",
            "perambulators",
            WRITE,
            unit_placeholders=_PERAMB_STUB,
        ),
    ),
}


def job_path_specs(job: dict) -> tuple:
    """Return the FieldSpecs of the path keys of `job` (an entry of `jobs`): those of its smearing, or of the
    eigenvector file it only reads when it runs no smearing (runs_smearing()), then those of its perambulator tasks."""
    smearing = SMEARING_PATH_FIELDS if runs_smearing(job) else EIGENVECTOR_INPUT_PATH_FIELDS
    return smearing + TASK_PATH_FIELDS[job["type"]]


@dataclass
class PathField:
    """One path of a loaded yaml: where it is, and the FieldSpec that describes it.

    label   its yaml location for messages, e.g. "jobs[1].perambulator_tasks[0].file_list.file_name_stub"
    parent  the mapping that holds the value (so that a copy can be filled in place, see resolve_job())
    key     the value's key in `parent`
    spec    the FieldSpec
    """

    label: str
    parent: dict
    key: str
    spec: FieldSpec

    @property
    def is_default(self) -> bool:
        """True if the key is not in the yaml and its default (the PRODUCTION_LAYOUT entry of a job file or of the
        LapH eigenvalue file) is used."""
        return self.spec.optional and self.key not in self.parent

    @property
    def value(self):
        """The path as written in the yaml (or as filled in, in a resolved copy), or its default if left out.

        The defaults are applied here, when a path is read, and never written into the loaded yaml: every check
        and resolve_job() read the paths through this property, so they all see the same value.
        """
        if self.is_default:
            return self.spec.default
        return self.parent[self.key]

    @property
    def description(self) -> str:
        """The label for messages: "paths.input_xml_file", or "paths.input_xml_file (its default)" if left out."""
        return f"{self.label} (its default)" if self.is_default else self.label


def _walk(node, parts: list, label: str):
    """Yield (label, parent, key) for the dotted key `parts` inside `node`, expanding "name[]" over a list.

    E.g. parts ["perambulator_tasks[]", "file_list", "file_name_stub"] with label "jobs[1]" yields
    ("jobs[1].perambulator_tasks[0].file_list.file_name_stub", <the file_list mapping>, "file_name_stub") for
    each task. The last part is the key itself, never a list.
    """
    head, rest = parts[0], parts[1:]
    if not rest:
        yield f"{label}.{head}", node, head
        return
    if head.endswith("[]"):
        name = head[:-2]
        for index, item in enumerate(node[name]):
            yield from _walk(item, rest, f"{label}.{name}[{index}]")
    else:
        yield from _walk(node[head], rest, f"{label}.{head}")


def iter_job_path_fields(job: dict, where: str):
    """Yield a PathField for every path of `job` (a validated entry of `jobs`); `where` is e.g. "jobs[1]".

    A key that may be absent (FieldSpec.may_be_absent) and is left out is no path of the job: it is skipped.
    """
    for spec in job_path_specs(job):
        for label, parent, key in _walk(job, spec.key.split("."), where):
            if spec.may_be_absent and key not in parent:
                continue
            yield PathField(label, parent, key, spec)


def iter_path_fields(config: dict):
    """Yield a PathField for every path of a validated yaml: first those of `paths`, then those of each job."""
    for spec in PATHS_FIELDS:
        yield PathField(f"paths.{spec.key}", config["paths"], spec.key, spec)
    for index, job in enumerate(config["jobs"]):
        yield from iter_job_path_fields(job, f"jobs[{index}]")


# =================================================================================================================
# Checks of the yaml (pure: no file system, no clock)
# =================================================================================================================


def allowed_placeholders(spec: FieldSpec) -> dict:
    """Return the placeholders `spec`'s field may use, mapped to why each of the others is refused."""
    refused = {}
    if spec.content == "homefolder":
        refused["cfg"] = "the home folder is the same for every config number"
        refused["homefolder"] = "it would refer to itself"
    if spec.access == READ:
        for name in CLOCK_PLACEHOLDERS:
            refused[name] = (
                "this path is only read, and the files were written by an earlier run of generate_jobs.py, at "
                "another time"
            )
    if not spec.job_file:
        job_files = ", ".join(f"paths.{job_spec.key}" for job_spec in JOB_FILE_FIELDS)
        refused["job"] = f"only the paths of the job files may use it ({job_files})"
    for name in UNIT_PLACEHOLDERS:
        if name not in spec.unit_placeholders:
            # quda_laph replaces {tsrc} only in the stubs of (generalized) perambulator files, and {tsnk} only in
            # those of generalized perambulator files; anywhere else it stops the run (LaphH5Layout::checkStub).
            where = "generalized perambulator files" if name == "tsnk" else "(generalized) perambulator files"
            refused[name] = f"it is {PLACEHOLDERS[name]}, only in the file_name_stub of {where}"
    return refused


# Any ASCII control character (codes 0-31 and 127): a newline, a tab, a carriage return, ...
_CONTROL_CHARACTER_RE = re.compile(r"[\x00-\x1f\x7f]")


def check_field(path_field: PathField) -> None:
    """Raise PathPolicyError unless the path is well formed. Pure syntax: nothing is filled in or looked up.

    A path must be a non-empty string without control characters (a newline would break the line of the generated shell
    script it is written into). Curly braces may only enclose a placeholder of PLACEHOLDERS, written {name}; only {cfg}
    may carry a format spec, e.g. {cfg:04d} for 4-digit zero padding ({tsrc} and {tsnk} are filled in by quda_laph,
    which knows no format spec). Everything else that str.format() would accept is refused, because it either failed
    halfway through generation before ({unknown}, {}, {0}) or cannot be handled consistently: conversions ({cfg!r}),
    attribute and index access ({cfg.real}, {cfg[0]}), nested specs ({cfg:{w}}) and literal braces ({{ and }}). On top
    of that:
      - allowed_placeholders() removes the placeholders that make no sense in this field;
      - a FILE may not end in "/" (it must name a file or a stub, not a folder);
      - paths.homefolder must be absolute, and so must the job files: they start with "/" or with {homefolder}
        (itself absolute). generate_jobs.py writes the input XML and the scripts before the run directory exists,
        so they cannot be relative to it, as the other relative paths are.
    """
    label, value, spec = path_field.description, path_field.value, path_field.spec
    if not isinstance(value, str) or not value.strip():
        raise PathPolicyError(f"{label} must be a non-empty path (a string), got {value!r}")
    if _CONTROL_CHARACTER_RE.search(value):
        raise PathPolicyError(f"{label} {value!r} contains a control character (e.g. a newline or a tab)")
    try:
        pieces = list(_FORMATTER.parse(value))
    except ValueError as err:  # a single "{" or "}"
        raise PathPolicyError(
            f"{label} {value!r} has unbalanced curly braces ({err}); braces may only enclose a placeholder such "
            "as {cfg}"
        ) from err
    refused = allowed_placeholders(spec)
    known = ", ".join("{" + name + "}" for name in PLACEHOLDERS)
    for literal, name, format_spec, conversion in pieces:
        # parse() turns "{{" into a literal "{" (and "}}" into "}") inside the literal text.
        if "{" in literal or "}" in literal:
            raise PathPolicyError(f"{label} {value!r}: literal curly braces ({{{{ or }}}}) are not allowed in a path")
        if name is None:
            continue
        if name not in PLACEHOLDERS:
            # Also catches {} and {0} (positional), {cfg.real} and {cfg[0]} (attribute/index access).
            raise PathPolicyError(f"{label} {value!r}: unknown placeholder {{{name}}}; the placeholders are {known}")
        if conversion is not None:
            raise PathPolicyError(f"{label} {value!r}: write the placeholder as {{{name}}}, without '!{conversion}'")
        if name in refused:
            raise PathPolicyError(f"{label} {value!r} may not use {{{name}}}: {refused[name]}")
        if format_spec:
            _check_format_spec(label, value, name, format_spec)
    if spec.kind == FILE and value.endswith("/"):
        raise PathPolicyError(f"{label} {value!r} ends in '/': it must name a file (or a file stub), not a folder")
    if spec.content == "homefolder" and not os.path.isabs(value):
        raise PathPolicyError(f"{label} must be an absolute path (starting with '/'), got {value!r}")
    if spec.job_file and not (os.path.isabs(value) or value.startswith("{homefolder}")):
        raise PathPolicyError(
            f"{label} must be an absolute path (starting with '/' or '{{homefolder}}'), got {value!r}: "
            "generate_jobs.py writes the job files before the run directory exists, so they cannot be relative to it"
        )


def _check_format_spec(label: str, value: str, name: str, format_spec: str) -> None:
    """Raise PathPolicyError unless `format_spec` is a valid integer format spec (e.g. "04d") of an integer
    placeholder ({cfg}, see INTEGER_PLACEHOLDERS)."""
    if name in UNIT_PLACEHOLDERS:
        raise PathPolicyError(
            f"{label} {value!r}: write {{{name}}} without a format spec: quda_laph fills it in itself and knows "
            "no format spec (it stops the run at any other spelling)"
        )
    if name not in INTEGER_PLACEHOLDERS:
        integers = ", ".join("{" + integer + "}" for integer in INTEGER_PLACEHOLDERS)
        raise PathPolicyError(f"{label} {value!r}: only {integers} may have a format spec, write {{{name}}}")
    if "{" in format_spec:
        raise PathPolicyError(f"{label} {value!r}: nested placeholders in a format spec are not allowed")
    try:
        format(2000, format_spec)  # what fill() will do with every config number
    except ValueError as err:
        raise PathPolicyError(f"{label} {value!r}: invalid format spec {format_spec!r} for {{{name}}} ({err})") from err


def placeholder_users(config: dict) -> dict:
    """Return each placeholder that a path of the validated yaml uses, mapped to the first path that uses it.

    The paths are described as in messages, e.g. "paths.input_xml_file (its default)" for a job file that is left
    out (its default is then the path that uses the placeholder). With paths.production true, the placeholders of
    the production layout count as used too (its paths are then the yaml's), described as "the production layout".
    """
    users = {}
    for path_field in iter_path_fields(config):
        for name in placeholder_names(path_field.value):
            users.setdefault(name, path_field.description)
    if config["paths"]["production"]:
        for template in PRODUCTION_LAYOUT.values():
            for name in placeholder_names(template):
                users.setdefault(name, "the production layout")
    return users


def placeholders_used(config: dict) -> set:
    """Return the names of the placeholders that any path of the validated yaml uses, including those of the
    default job files and, when paths.production is true, of the production layout (see placeholder_users())."""
    return set(placeholder_users(config))


# The rule shared by the messages of check_component_values().
_FOLDER_NAME_RULE = "only letters, digits, '_', '.' and '-' (not '.' or '..')"


def check_component_values(config: dict) -> None:
    """Raise PathPolicyError if a placeholder in use has a value that is not a safe folder name.

    {account}, {userid}, {ensemble_name}, {flavor} and {job} each stand for one folder (or a part of a file name)
    inside a path. A "/" in the value would add a folder level, ".." would climb out of one, and quotes or spaces
    would end up in the shell scripts. So whenever a path uses one of them (see placeholder_users()), its value must
    pass is_safe_path_component(). A placeholder no path uses is not checked, so e.g. an ensemble name with special
    characters stays allowed as long as it only goes into the XML. Note that the default job files use
    {ensemble_name} and {job}, and the default LapH eigenvalue file of perams and gen_perams jobs {ensemble_name}:
    those are only free when all six job-file keys (and the laph_eigenvalues_file_name of every perams and
    gen_perams job) are given without them.
    """
    users = placeholder_users(config)
    for name, location in COMPONENT_PLACEHOLDERS.items():
        value = config_value(config, location)
        if name in users and not is_safe_path_component(str(value)):
            raise PathPolicyError(
                f"{'.'.join(location)} {value!r} is used in a path ({{{name}}}, e.g. by {users[name]}), so it must "
                f"be a plain folder name: {_FOLDER_NAME_RULE}"
            )
    if "job" in users:
        for index, job in enumerate(config["jobs"]):
            if not is_safe_path_component(str(job_key(job))):
                raise PathPolicyError(
                    f"jobs[{index}]: the job's name {job_key(job)!r} is used in a path ({{job}}, e.g. by "
                    f"{users['job']}), so it must be a plain folder name: {_FOLDER_NAME_RULE}"
                )


# Characters that slurm_out_file may not contain. It is written into the line "#SBATCH --output=<path>" of the job
# script, where it cannot be quoted, and SLURM reads "%" as the start of one of its file-name patterns (%j is the
# job id, %x the job name, ...) and "\" as an escape character.
_SLURM_OUTPUT_FORBIDDEN = "%\\"


def check_job_files(config: dict) -> None:
    """Raise PathPolicyError if paths.slurm_out_file (or its default) cannot be written into #SBATCH --output.

    The path is checked as it will be written: with {homefolder}, {account}, {userid}, {ensemble_name} and {flavor}
    filled in from the yaml, and {cfg}, {job}, {date} and {timestamp} with sample values (their real values are digits,
    plain folder names and "_", which are always fine; {cfg} with the sample 1 shows the padding of a format spec
    such as {cfg:>8}). It may not contain whitespace, '%' or '\\'. Assumes check_field() and
    check_component_values() have passed.
    """
    path_field = next(field for field in iter_path_fields(config) if field.spec.key == "slurm_out_file")
    sample = dict(placeholder_values(config), cfg=1, job="job", **clock_values(datetime(2026, 1, 1)))
    filled = substitute(path_field.value, sample)
    bad = sorted({char for char in filled if char.isspace() or char in _SLURM_OUTPUT_FORBIDDEN})
    if bad:
        spelled_out = f" (here {filled!r})" if filled != path_field.value else ""
        raise PathPolicyError(
            f"{path_field.description} {path_field.value!r}{spelled_out} contains {''.join(bad)!r}: it is written "
            "unquoted into the job script's '#SBATCH --output=' line, so it may not contain whitespace, '%' (which "
            "starts a SLURM file-name pattern such as %j) or '\\'"
        )


def check_production(config: dict) -> None:
    """Raise PathPolicyError unless a yaml with paths.production true follows the production rules.

    The rule: every path field whose content is a key of PRODUCTION_LAYOUT resolves to the layout's path (compared with comparable(): {homefolder}, {account}, {userid},
    {ensemble_name} and {flavor} filled in, {cfg} kept, normalized). The one exception is paths.homefolder, whose last
    folder may carry a suffix, production_<anything> (_check_production_homefolder()). Assumes check_field() and
    check_component_values()
    have passed. Stops at the first violation, like the other yaml checks.
    """
    values = placeholder_values(config)  # no clock: {date} and {timestamp} stay as written
    for path_field in iter_path_fields(config):
        template = PRODUCTION_LAYOUT.get(path_field.spec.content)
        if template is None:  # not constrained in production
            continue
        if path_field.spec.content == "homefolder":
            # The home folder may carry a suffix (PRODUCTION_HOMEFOLDER_SUFFIX_RE), so it has a check of its own.
            _check_production_homefolder(path_field, template, values)
            continue
        expected = comparable(template, values)
        got = comparable(path_field.value, values)
        if got != expected:
            spelled_out = f" (= {got!r})" if got != path_field.value else ""
            raise PathPolicyError(
                f"paths.production is true, so {path_field.label} must be {template!r} (here {expected!r}), got "
                f"{path_field.value!r}{spelled_out} - see wiki/The-run_details-yaml.md#production-mode"
            )


def _check_production_homefolder(path_field, template: str, values: dict) -> None:
    """Raise PathPolicyError unless paths.homefolder is the layout's home folder, with an optional "_<suffix>".

    `template` is PRODUCTION_LAYOUT["homefolder"], e.g. /p/scratch/{account}/{userid}/production, and `values` the
    placeholder values of check_production(). Accepted: the template itself (filled in and normalized, like every
    other path of the layout), and the same path whose last folder is followed by "_<anything without '/'>"
    (PRODUCTION_HOMEFOLDER_SUFFIX_RE), e.g. .../production_A653. Refused: another parent folder, another name, a
    sub-folder, and the clock placeholders {date} and {timestamp} (one tree per batch would break the restarts).
    """
    value = path_field.value
    shown = template + "_*"  # how the rule is written in the messages and the docs
    clock = [name for name in placeholder_names(value) if name in CLOCK_PLACEHOLDERS]
    if clock:
        raise PathPolicyError(
            f"paths.production is true, so {path_field.label} may not use {{{clock[0]}}}: every batch would get a "
            f"production tree of its own, and a rerun would not find the files it has to complete. It must be "
            f"{template!r} or {shown!r} - see wiki/The-run_details-yaml.md#production-mode"
        )
    expected = comparable(template, values)
    got = comparable(value, values)
    parent, base = os.path.split(expected)
    got_parent, got_base = os.path.split(got)
    suffix_ok = got_base.startswith(base) and PRODUCTION_HOMEFOLDER_SUFFIX_RE.fullmatch(got_base[len(base) :])
    if got_parent != parent or not suffix_ok:
        spelled_out = f" (= {got!r})" if got != value else ""
        raise PathPolicyError(
            f"paths.production is true, so {path_field.label} must be {template!r} or {shown!r}, with * any name "
            f"without '/' (here {expected!r} or {expected + '_*'!r}), got {value!r}{spelled_out} - see "
            "wiki/The-run_details-yaml.md#production-mode"
        )


# =================================================================================================================
# Resolving the paths of one job for one config number
# =================================================================================================================


@dataclass
class ResolvedJob:
    """The paths of one job for one config number, with every placeholder filled in (see resolve_job()).

    config                 deep copy of the yaml whose `paths` are filled in (gauge_config_file, output_dir,
                           homefolder, and the six job files, with the defaults of those left out written in); the
                           input XML reads gauge_config_file from it
    job                    deep copy of the job with every path field filled in (except {tsrc} and {tsnk}, which
                           quda_laph fills in); the input XML is rendered from it
    cfg, where             the config number, and the job's place in the yaml (e.g. "jobs[2]"), for messages
    output_dir             paths.output_dir filled in, as written (relative to the current folder if relative); the
                           run directory is output_dir / schema.run_dir_name(cfg)
    job_files              the six job files, filled in: key of `paths` -> absolute path (e.g.
                           "input_xml_file" ->
                           "/p/scratch/.../input_xml/A653/cfg2000_perams_timestamp20261203_101010_input_xml.xml");
                           "run_log_stub" maps to the stub, not to a file
    job_file_dirs          the folders of job_files: created by generate_jobs.py (and again by the submit script,
                           for those the job writes when it runs)
    written_absolute_dirs  folders of the absolute paths the job's tasks write to: created by generate_jobs.py
    written_relative_dirs  folders, relative to the run directory, of the relative paths the job writes to that
                           have a folder part (e.g. "eigvecs/2000" for "eigvecs/2000/eigenvector.h5"): created by
                           submit_job.sh, inside the run directory
    read_absolute_dirs     (label, folder) of the absolute paths the job only reads (every job path field with access
                           READ): generate_jobs.py warns if one does not exist
    The folders are static_folder()s: a folder named after {tsrc} or {tsnk} is left out, with everything below it.
    """

    config: dict
    job: dict
    output_dir: Path
    cfg: Optional[int] = None
    where: str = "job"
    job_files: dict = field(default_factory=dict)
    job_file_dirs: list = field(default_factory=list)
    written_absolute_dirs: list = field(default_factory=list)
    written_relative_dirs: list = field(default_factory=list)
    read_absolute_dirs: list = field(default_factory=list)


def resolve_job(config: dict, job: dict, cfg: int, generated_at: datetime, where: str = "job") -> ResolvedJob:
    """Return the paths of `job` (an entry of config["jobs"]) for config number `cfg`, filled in.

    Every placeholder is replaced: {cfg} by `cfg`, {date}/{timestamp} by `generated_at` (pass the same value for every
    job of a batch), {job} by the job's name (job_key()), the others from the yaml - except {tsrc} and {tsnk} in the
    stubs of (generalized) perambulators, which quda_laph fills in itself (UNIT_PLACEHOLDERS). A job file (or a job's
    laph_eigenvalues_file_name) left out of the yaml gets its default (PathField.value), which is then written into the
    copy, so that the templates find every key. `config` and `job` are not modified; the result holds filled copies,
    which are what the templates must be rendered from. `where` (e.g. "jobs[2]") starts the labels of
    read_absolute_dirs. Only for a yaml that passed validate_config().
    """
    values = dict(placeholder_values(config, generated_at), cfg=cfg, job=job_key(job))

    resolved_config = copy.deepcopy(config)
    paths = resolved_config["paths"]
    for spec in PATHS_FIELDS:
        # Read through PathField, so that a job file left out of the yaml gets its default; the filled-in value is
        # then written into the copy, so the templates find every key there.
        paths[spec.key] = fill(PathField(f"paths.{spec.key}", paths, spec.key, spec).value, values)

    resolved_job = copy.deepcopy(job)
    result = ResolvedJob(
        config=resolved_config, job=resolved_job, output_dir=Path(paths["output_dir"]), cfg=cfg, where=where
    )
    result.job_files = {spec.key: paths[spec.key] for spec in JOB_FILE_FIELDS}
    # The folder of each job file (of the run logs, for the stub); sorted and without repeats, like the lists below.
    result.job_file_dirs = sorted({os.path.dirname(os.path.normpath(path)) for path in result.job_files.values()})
    for path_field in iter_job_path_fields(resolved_job, where):
        path_field.parent[path_field.key] = path = fill_keeping_units(path_field.value, values)
        # The folder the file (or the files of the stub) goes into, up to a folder named after {tsrc} or {tsnk};
        # "" for a bare file name.
        folder = static_folder(path)
        if path_field.spec.access == WRITE:
            if os.path.isabs(path):
                result.written_absolute_dirs.append(folder)
            elif folder:
                result.written_relative_dirs.append(folder)
        elif path_field.spec.access == READ and os.path.isabs(path):
            result.read_absolute_dirs.append((path_field.label, folder))
    # Sorted and without repeats, so that the generated submit_job.sh does not depend on the order of the keys.
    result.written_absolute_dirs = sorted(set(result.written_absolute_dirs))
    result.written_relative_dirs = sorted(set(result.written_relative_dirs))
    return result


def fill_keeping_units(template: str, values: dict) -> str:
    """Fill in every placeholder of `template` from `values`, except the UNIT_PLACEHOLDERS {tsrc} and {tsnk}.

    Those are left as they are, for quda_laph to fill in (check_field() has made sure that they appear only where
    quda_laph knows them, and without a format spec). It is an internal error if another placeholder has no value.
    """
    missing = [name for name in placeholder_names(template) if name not in values and name not in UNIT_PLACEHOLDERS]
    if missing:
        # validate_config() guarantees that every placeholder of a path has a value, so this is a bug.
        raise KeyError(f"no value for placeholder(s) {missing} in path {template!r}")
    return substitute(template, values)


def static_folder(path: str) -> str:
    """Return the folder of the file (or stub) `path` that exists for every file of it: its folder, normalized, cut
    before the first folder name that holds {tsrc} or {tsnk}.

    E.g. "/h/peram/cfg5/tsrc{tsrc}/peram_tsrc{tsrc}.h5" -> "/h/peram/cfg5", and "/h/peram/cfg5/p_{tsrc}" (the
    placeholder only in the file name) -> "/h/peram/cfg5". A folder named after a time stands for one folder per time,
    which quda_laph creates when it writes the file (HDF5Handler::makeParentFolders); "" for a bare file name.
    """
    parts = os.path.dirname(os.path.normpath(path)).split(os.sep)
    kept = []
    for part in parts:
        if any("{" + name + "}" in part for name in UNIT_PLACEHOLDERS):
            break
        kept.append(part)
    # A path starting with "/" splits into ["", ...]: joining keeps its leading "/". For "/{tsrc}/x" only [""] is
    # left, i.e. the root folder.
    folder = os.sep.join(kept)
    return folder or (os.sep if path.startswith(os.sep) else "")


# The file extensions after which quda_laph appends no ".h5" (LaphH5Layout::fileName).
H5_EXTENSIONS = (".h5", ".hdf5")


def h5_file_name(name: str, tsrc: Optional[int] = None, tsnk: Optional[int] = None) -> str:
    """Return the name of the HDF5 file quda_laph writes for the file name or stub `name` - a mirror of
    LaphH5Layout::fileName in quda_laph's tier3_io/laph_h5_layout.cc (quda_laph commit 3710ed8 or later).

    Without times (`tsrc` None): one file, `name` with ".h5" appended unless it ends in ".h5" or ".hdf5" - the
    smeared gauge field, the eigenvectors (smeared_quark_file_stub) and the eigenvalues. An empty name, or one ending
    in "/", is returned unchanged, as quda_laph does.

    With `tsrc` (perambulators) or `tsrc` and `tsnk` (generalized perambulators): the file of those times. If the stub
    holds {tsrc} or {tsnk}, the placeholders it has are replaced by the times, and a time without placeholder is
    appended ("_tsrc<t>", "_tsnk<t>", in that order) before the extension; a stub with neither gets "_tsrc<t>" (and
    "_tsnk<t>") appended before its extension, if it has one. Then ".h5" is appended as above. E.g.
        h5_file_name("/d/peram", 3)                   -> "/d/peram_tsrc3.h5"
        h5_file_name("/d/t{tsrc}/peram_{tsrc}.h5", 3) -> "/d/t3/peram_3.h5"
        h5_file_name("/d/gen_{tsnk}.hdf5", 3, 7)      -> "/d/gen_7_tsrc3.hdf5"
    The caller passes only stubs that check_field() accepted (the times appear as {tsrc}/{tsnk} only where quda_laph
    knows them), which quda_laph's own check of the stub (LaphH5Layout::checkStub) then accepts too.
    """
    if tsrc is not None:
        pairs = tsnk is not None
        has_tsrc = "{tsrc}" in name
        has_tsnk = pairs and "{tsnk}" in name
        filled = name.replace("{tsrc}", str(tsrc))
        if pairs:
            filled = filled.replace("{tsnk}", str(tsnk))
        missing = ("" if has_tsrc else f"_tsrc{tsrc}") + ("" if (has_tsnk or not pairs) else f"_tsnk{tsnk}")
        extension = next((ext for ext in H5_EXTENSIONS if filled.endswith(ext)), "")
        name = filled[: len(filled) - len(extension)] + missing + extension
    if not name or name.endswith("/"):
        return name
    if name.endswith(H5_EXTENSIONS):
        return name
    return name + ".h5"


def output_dir_without_clock(config: dict, cfg: int):
    """Return paths.output_dir filled in for config `cfg` as a Path, or None if it depends on the clock.

    run_jobs.py uses this only for jobs generated before submit_job.sh printed its run directory (RUN_DIR=...):
    it can rebuild the run directory from the yaml, unless output_dir (or the home folder it uses) contains
    {date} or {timestamp}, whose values at generation time are lost.
    """
    values = dict(placeholder_values(config), cfg=cfg)
    output_dir = substitute(config["paths"]["output_dir"], values)
    if placeholder_names(output_dir):  # a {date} or {timestamp} is left
        return None
    return Path(output_dir)


# =================================================================================================================
# The file system (generate_jobs.py only)
# =================================================================================================================


def missing_gauge_configs(resolved_jobs: list) -> list:
    """Return the absolute gauge configuration files of `resolved_jobs` that do not exist, without repeats.

    A relative gauge_config_file is relative to the run directory, which only exists once the job is submitted,
    so it cannot be checked here and is skipped.
    """
    missing = []
    for resolved in resolved_jobs:
        path = resolved.config["paths"]["gauge_config_file"]
        if os.path.isabs(path) and not os.path.exists(path) and path not in missing:
            missing.append(path)
    return missing


def missing_eigenvector_files(resolved_jobs: list) -> list:
    """Return (label, file) for the eigenvector files that jobs without smearing read and that do not exist yet.

    A perams or gen_perams job with run_smearing false reads the eigenvector file (smeared_quark_file_stub) of an
    earlier job, an eigvecs job of the same config usually. If the file is not there when the job starts, quda_laph
    stops it ("Could not load the LapH eigenvectors"). It may well be missing now and be there in time - the eigvecs
    job may still wait in the queue - so generate_jobs.py only warns. The file is the HDF5 file quda_laph reads
    (h5_file_name(): ".h5" appended where quda_laph appends it). Relative paths are relative to the run directory, which
    may not exist yet, so only absolute ones are checked. Each file is listed once, with the first label that names it.
    """
    missing = {}
    for resolved in resolved_jobs:
        for path_field in iter_job_path_fields(resolved.job, resolved.where):
            if path_field.spec.access != READ or path_field.spec.content != "eigenvectors":
                continue
            path = h5_file_name(path_field.value)
            if os.path.isabs(path) and not os.path.exists(path):
                missing.setdefault(path, f"{path_field.label} for cfg {resolved.cfg}")
    return [(label, path) for path, label in missing.items()]


def colliding_job_files(resolved_jobs: list) -> list:
    """Return the job files that two or more (config number, job) pairs - or two keys of one job - share.

    Each entry is (path, [description, ...]), e.g. ("/h/input_xml/A/cfg2000_input.xml", ["paths.input_xml_file of
    jobs[0] for cfg 2000", "paths.input_xml_file of jobs[1] for cfg 2000"]). Such files would overwrite each other:
    one job's input XML replacing another's, or SLURM and quda_laph writing into the same .out/.log. The paths are
    compared after os.path.normpath(), so "a//b" and "a/b" are the same file. run_log_stub is left out: all the jobs
    of a config may share it, since the job id in each run log's name keeps the files apart.
    """
    users = {}
    for resolved in resolved_jobs:
        for key, path in resolved.job_files.items():
            if key == "run_log_stub":
                continue
            users.setdefault(os.path.normpath(path), []).append(
                f"paths.{key} of {resolved.where} for cfg {resolved.cfg}"
            )
    return [(path, labels) for path, labels in sorted(users.items()) if len(labels) > 1]


def directories_to_create(resolved_jobs: list) -> list:
    """Return the folders generate_jobs.py must create for `resolved_jobs`: those that do not exist yet, sorted.

    They are paths.output_dir (made absolute: a relative one is relative to the current folder), the folders of
    the job files (input XML, scripts, .out, .log, run logs) and the folder of every absolute path a job writes to.
    Folders that a job only reads are never created: creating them would hide a typo. A folder named after {tsrc}
    or {tsnk} is not created either (only the part of the path before it, see static_folder()): quda_laph creates
    one such folder per time when it writes the file. paths.homefolder is not
    created for its own sake, only as the parent of a folder that is (with the default job files, it always is).
    Raises PathPolicyError if one of them exists as something other than a folder.
    """
    folders = set()
    for resolved in resolved_jobs:
        folders.add(os.path.abspath(resolved.output_dir))
        folders.update(resolved.job_file_dirs)
        folders.update(resolved.written_absolute_dirs)
    for folder in sorted(folders):
        if os.path.exists(folder) and not os.path.isdir(folder):
            raise PathPolicyError(f"{folder} should be a folder, but it is a file")
    return sorted(folder for folder in folders if not os.path.isdir(folder))


def missing_read_dirs(resolved_jobs: list, will_exist) -> list:
    """Return (label, folder) for the folders that jobs only read from which don't exist and won't be created.

    `will_exist` holds the folders that are about to be created (directories_to_create()). A missing folder is
    not necessarily a mistake - the job that writes it may belong to another yaml, generated later - so
    generate_jobs.py only warns about these.
    """
    reported = {}
    for resolved in resolved_jobs:
        for label, folder in resolved.read_absolute_dirs:
            if folder not in will_exist and not os.path.isdir(folder):
                reported.setdefault(folder, label)
    return [(label, folder) for folder, label in sorted(reported.items())]


def create_directories(folders: list) -> None:
    """Create every folder of `folders`, with its missing parents (like `mkdir -p`).

    Raises PathPolicyError with a one-line message if one cannot be created (no permission, a file in the way, a
    file system that is not mounted, ...). Folders created before the failing one stay.
    """
    for folder in folders:
        try:
            # parents=True creates missing parent folders; exist_ok=True accepts a folder that already exists.
            Path(folder).mkdir(parents=True, exist_ok=True)
        except OSError as err:
            raise PathPolicyError(f"cannot create the folder {folder}: {err.strerror or err}") from err

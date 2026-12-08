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
        {job}            the job's name: its `name` key, or its `type` (only in the job-file paths and the HDF5
                         output paths, see below)
        {tsrc}, {tsnk}   the source and sink time of one HDF5 output file (only in the HDF5 output paths)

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

  - **HDF5 output files.** With the yaml's top-level h5_conversion true (the default), every perams and gen_perams
    job converts its binary output to HDF5 when quda_laph is done (scripts/h5_convert.py, wiki/H5-conversion.md).
    Four optional keys of `paths` say where the HDF5 files go (H5_FIELDS): one file per eigenvector set, per
    eigenvalue file (both: one per config), per perambulator source time {tsrc} and per generalized-perambulator pair
    ({tsrc}, {tsnk}). Like the job files, a key that is left out gets its PRODUCTION_LAYOUT entry as its default.
    Their {tsrc} and {tsnk} are filled in per file by scripts/h5_manifest.py, not by resolve_job(), which leaves them
    in place (ResolvedJob.h5_paths). The fields only exist while some job converts (h5_paths_active()): with
    h5_conversion false, or without a perams or gen_perams job, the keys are ignored. They must be absolute and end
    in ".h5".

  - **The LapH eigenvalue file.** Since quda_laph commit 54bb727, the SMEAR_QUARK_FIELD task of perams and gen_perams
    jobs can also write the eigenvalues of the Laplacian into ONE binary file, whose full path is the tag
    <LaphEigenvaluesFileName> (the per-job key laph_eigenvalues_file_name). Unlike every other path key of a job, it
    is optional: left out, it gets its PRODUCTION_LAYOUT entry as its default, like the job files and the HDF5 output
    paths (FieldSpec.layout_default). Whether the tag is written at all depends on the installed quda_laph build,
    which generate_jobs.py probes (scripts/repo_paths.py:supports_laph_eigenvalues()); the path is checked either way.

  - **Folders.** quda_laph does not create folders: a stub such as /data/eigvecs/2000/eigenvector only works if
    /data/eigvecs/2000/ exists when the job runs. So generate_jobs.py creates the folder of every ABSOLUTE path a
    job writes to, the job files included (directories_to_create(), create_directories()), and submit_job.sh
    creates the folder of every RELATIVE one inside the run directory (relative paths are relative to the run
    directory, where the job runs). The gauge configuration, which a job only reads, must already exist
    (missing_gauge_configs()). The folders of the HDF5 output files are created by the converter itself, when the
    job runs, since one HDF5 path stands for many folders (one per {tsrc}, ...).

  - **Production layout.** With paths.production true, every path a job writes - the run directories
    (paths.output_dir), the smeared gauge field, the eigenvectors, the eigenvalues, the (generalized) perambulators,
    their HDF5 files and the job files - and the home folder they are built on must follow PRODUCTION_LAYOUT below.
    Only the inputs, which a job only reads, are left free: that is paths.gauge_config_file. Only the job types in
    PRODUCTION_JOB_TYPES are allowed (check_production()).

How the path fields are described: PATHS_FIELDS (the `paths` section), H5_FIELDS (the HDF5 output files, also in
`paths`) and JOB_PATH_FIELDS (per job type) list each one with its *content* (what the files hold, e.g.
"perambulators") and its *access* (whether a job READs or WRITEs it). iter_path_fields() walks these tables over a
loaded yaml. A new path key is added by adding one line
to a table; the templates then receive it already filled in (resolve_job()).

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
#   {homefolder}/binary_data/<ensemble>/<kind>/cfg<cfg>/<name>[_<flavor>]_ens<ensemble>_cfg<cfg>...  binary data
#   {homefolder}/h5_data/<ensemble>/<kind>/cfg<cfg>/[tsrc<t>/[tsnk<t>/]]<name>_...h5      its HDF5 conversion
#   {homefolder}/run_folders/<ensemble>/cfg<NNNN>/                                        the run directories
#   {homefolder}/<kind>/<ensemble>/cfg<cfg>_<job>_timestamp<timestamp>_<kind>...          the files of each job
#
# The rule that decides what goes into a path and what into a file: the PATH names every parameter that needs
# inversions of its own - the ensemble, the config number, the quark flavor (another flavor is another Dirac
# operator) and, for the HDF5 files, the source time (and the sink time) - and the FILE holds everything one such
# batch of inversions yields: the sink (or insertion) times, the eigenvector and spin indices, the Dirac matrices
# and the momenta of the current (quda_laph applies their phase in the contraction, after the inversions: all N_q
# momenta of a generalized perambulator are in its one file, never in its path). So every HDF5 data set of
# (generalized) perambulators ends in the axes (times, Nev, Nev, 4, 4), and the
# per-source-time files of a config sit in tsrc<t>/ folders next to the place of a future file that merges them
# (cfg<cfg>/perambulator_<flavor>_ens<ensemble>_cfg<cfg>.h5; not written yet). The source eigenvectors and spins
# cost one inversion each too, but a job always computes all of them, so they are axes of the file.
#
# The smeared gauge field and the LapH eigenvectors and eigenvalues do not depend on the quark action, so their names
# carry no flavor. The file names repeat the ensemble, the config number (and the flavor, source and sink time), so
# that a file still says what it holds once it is copied out of its folder. The config folders are named cfg<cfg>
# with the config number as it is (cfg42), like the job files; only the run directories are zero-padded (cfg0042).
#
# With paths.production true, every path field whose content (see PATHS_FIELDS and JOB_PATH_FIELDS below) is a
# key of this table must resolve to the same path as the template given here. Every path a production job writes
# has an entry, and so has the home folder; only the inputs, which a job only reads (paths.gauge_config_file), are
# free. tests/quda_laph_run/test_path_policy.py (at the root of the repository) checks this: a new path key that
# perams or gen_perams jobs write needs an entry here too.
#
# The templates use the placeholders listed in PLACEHOLDERS. The comparison is made after filling in {homefolder},
# {account}, {userid}, {ensemble_name} and {flavor} and normalizing both sides (os.path.normpath: no doubled or
# trailing "/"), with {cfg}, {job}, {date} and {timestamp} kept as they are. So a yaml may write either
# "{homefolder}/binary_data/..." or the same path spelled out in full, but must keep {cfg} (and, in the job files,
# {job} and {timestamp}) exactly where the template has it.
#
# The entries of the six job files (input_xml ... run_log), of the four HDF5 outputs (h5_eigenvectors ...
# h5_gen_perambulators) and of the LapH eigenvalue file (eigenvalues) are also their DEFAULTS, in production or not:
# a yaml that leaves out e.g. paths.input_xml_file, or a job's laph_eigenvalues_file_name, gets the path given here
# (see JOB_FILE_FIELDS, H5_FIELDS, FieldSpec.layout_default and PathField.value). Editing one of them therefore also
# moves the files of every yaml that relies on the default. The other entries have no such role: their yaml keys are
# required, in production too.
#
# To change the layout, edit the strings below. Then update the table in
# wiki/The-run_details-yaml.md#production-mode, the comment at the top of run_details/example.yaml (and the paths
# of its jobs, which follow the layout) and tests/quda_laph_run/fixtures/production.yaml (at the root of the
# repository); tests/quda_laph_run/test_path_policy.py checks that the first two list every entry of this table, and
# that example.yaml passes as a production yaml.
PRODUCTION_LAYOUT = {
    # paths.homefolder: the user's production folder on scratch. On the JSC systems the scratch folder of a project
    # is /p/scratch/<project>/<user>; here the project is the budget the jobs are billed to (cluster.account).
    "homefolder": "/p/scratch/{account}/{userid}/production",
    # paths.output_dir: the folder of the run directories. Each config gets its own run directory
    # <output_dir>/cfg<NNNN>/ (schema.run_dir_name(), zero-padded), the working directory of its jobs.
    "run_dirs": "{homefolder}/run_folders/{ensemble_name}",
    # smeared_gauge_file_name of perams and gen_perams jobs: the stout-smeared gauge field (one file).
    "smeared_gauge": (
        "{homefolder}/binary_data/{ensemble_name}/smeared_gauge_field/cfg{cfg}/"
        "smeared_gauge_field_ens{ensemble_name}_cfg{cfg}"
    ),
    # smeared_quark_file_stub of perams and gen_perams jobs: the stub of the LapH eigenvectors' files.
    "eigenvectors": (
        "{homefolder}/binary_data/{ensemble_name}/eigenvectors/cfg{cfg}/eigenvector_ens{ensemble_name}_cfg{cfg}"
    ),
    # laph_eigenvalues_file_name of perams and gen_perams jobs: the ONE file of the LapH eigenvalues (all levels and
    # time slices; quda_laph commit 54bb727 or later, tag <LaphEigenvaluesFileName>). It is the eigenvector path above
    # with eigenvector(s) -> eigenvalue(s): the folder eigenvectors/ -> eigenvalues/ and the name eigenvector_... ->
    # eigenvalue_..., but a full file name, not a stub: quda_laph appends nothing to it. Also the default of the key
    # when it is left out (FieldSpec.layout_default).
    "eigenvalues": (
        "{homefolder}/binary_data/{ensemble_name}/eigenvalues/cfg{cfg}/eigenvalue_ens{ensemble_name}_cfg{cfg}"
    ),
    # Ordinary perambulators: file_list of perams tasks, perambulator_file_list of gen_perams tasks (a stub: the
    # files are <stub>.<n>).
    "perambulators": (
        "{homefolder}/binary_data/{ensemble_name}/perambulators/cfg{cfg}/"
        "perambulator_{flavor}_ens{ensemble_name}_cfg{cfg}"
    ),
    # Generalized perambulators: file_list of gen_perams tasks (a stub, as above).
    "gen_perambulators": (
        "{homefolder}/binary_data/{ensemble_name}/gen_perambulators/cfg{cfg}/"
        "gen_perambulator_{flavor}_ens{ensemble_name}_cfg{cfg}"
    ),
    # The HDF5 files the conversion at the end of each perams and gen_perams job writes (scripts/h5_convert.py,
    # wiki/H5-conversion.md). Keys of `paths`: h5_eigenvectors_file, h5_eigenvalues_file, h5_perambulators_file and
    # h5_gen_perambulators_file. One file per eigenvector set (config), per eigenvalue file (config), per perambulator
    # source time {tsrc} and per generalized-perambulator pair of source time {tsrc} and sink time {tsnk}: each source
    # (and sink) time needs inversions of its own, so it is a folder of the path, below the config (see the rule above).
    "h5_eigenvectors": (
        "{homefolder}/h5_data/{ensemble_name}/eigenvectors/cfg{cfg}/eigenvector_ens{ensemble_name}_cfg{cfg}.h5"
    ),
    # The eigenvalues of a config in HDF5: the h5_eigenvectors path with eigenvector(s) -> eigenvalue(s), in the folder
    # and in the file name.
    "h5_eigenvalues": (
        "{homefolder}/h5_data/{ensemble_name}/eigenvalues/cfg{cfg}/eigenvalue_ens{ensemble_name}_cfg{cfg}.h5"
    ),
    "h5_perambulators": (
        "{homefolder}/h5_data/{ensemble_name}/perambulators/cfg{cfg}/tsrc{tsrc}/"
        "perambulator_{flavor}_tsrc{tsrc}_ens{ensemble_name}_cfg{cfg}.h5"
    ),
    "h5_gen_perambulators": (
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

# Job types allowed in a production yaml. checks and merge jobs are refused: production perambulators are only
# ever written to the single file list of PRODUCTION_LAYOUT["perambulators"], which leaves nothing to merge.
PRODUCTION_JOB_TYPES = ("perams", "gen_perams")

# The job types whose binary output is converted to HDF5 at the end of the job (when h5_conversion is on): the ones
# that compute eigenvectors and (generalized) perambulators. checks jobs write no data, and merge jobs only regroup
# perambulator files that their perams jobs converted already.
H5_CONVERTED_JOB_TYPES = ("perams", "gen_perams")


def h5_conversion_on(config: dict) -> bool:
    """Return the yaml's top-level `h5_conversion` switch: optional, default TRUE.

    This is the one place where the default lives: scripts/schema.py (which checks that the value is a boolean, and
    true in production), generate_jobs.py and the field tables below all read the switch through this function.
    """
    return config.get("h5_conversion", True)


def h5_paths_active(config: dict) -> bool:
    """True if some job of the yaml converts its output to HDF5, so that the HDF5 path keys of `paths` are used.

    That needs h5_conversion on and at least one job of a type in H5_CONVERTED_JOB_TYPES. Otherwise the four keys
    are not path fields at all (iter_path_fields() skips them): they are neither checked nor filled in, so e.g. a
    yaml with only checks jobs, or with h5_conversion false, is not bound by their rules.
    """
    jobs = config.get("jobs") or []
    return h5_conversion_on(config) and any(
        isinstance(job, dict) and job.get("type") in H5_CONVERTED_JOB_TYPES for job in jobs
    )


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
    "tsrc": "the source time of one HDF5 output file",
    "tsnk": "the sink time of one HDF5 output file",
}

# The placeholders that stand for a property of ONE output file of the HDF5 conversion, not of the job: a job writes
# one perambulator HDF5 file per source time, so its path must contain {tsrc}. They are only allowed in the HDF5
# output paths that require them (FieldSpec.required_placeholders), and are filled in per file by
# scripts/h5_manifest.py; resolve_job() leaves them in place. Like {cfg}, they may have an integer format spec.
UNIT_PLACEHOLDERS = ("tsrc", "tsnk")

# The placeholders that may carry a format spec (e.g. {cfg:04d}): the integer ones.
INTEGER_PLACEHOLDERS = ("cfg",) + UNIT_PLACEHOLDERS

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
FILE = "file"  # a file, or the stub of a set of numbered files: the folder that must exist is its parent
FOLDER = "folder"  # a folder itself


@dataclass(frozen=True)
class FieldSpec:
    """One path key of the yaml, as listed in PATHS_FIELDS and JOB_PATH_FIELDS.

    key        dotted key inside its section or job; "name[]" means every entry of the list `name`
    content    what the files hold - the key of PRODUCTION_LAYOUT that constrains this field in production
    access     READ, WRITE or ANCHOR (see above)
    kind       FILE or FOLDER (see above)
    job_file   True for the six keys of `paths` that name the files of one job (JOB_FILE_FIELDS). They may use
               {job}, and they must be absolute.
    h5_output  True for the four keys of `paths` that name the HDF5 output files (H5_FIELDS). They may use {job}
               and the placeholders of `required_placeholders`, and they must be absolute and end in ".h5".
    required_placeholders
               placeholders the path must contain, e.g. ("cfg", "tsrc") for the perambulator HDF5 files: without
               them, the files of different configs (or source times) would overwrite each other. Only these may
               use the UNIT_PLACEHOLDERS {tsrc} and {tsnk}.
    layout_default
               True for a key of a JOB that may be left out, its PRODUCTION_LAYOUT entry being used instead: the LapH
               eigenvalue file (laph_eigenvalues_file_name). Apart from being optional it is an ordinary job path:
               the same placeholders as the other data paths of a job, and it may be relative to the run directory.

    The job files, the HDF5 output paths and the keys with `layout_default` are the only OPTIONAL path keys
    (`optional`): when one is left out, its PRODUCTION_LAYOUT entry is used instead (see `default`). Every other path
    key is required.
    """

    key: str
    content: str
    access: str
    kind: str = FILE
    job_file: bool = False
    h5_output: bool = False
    required_placeholders: tuple = ()
    layout_default: bool = False

    @property
    def optional(self) -> bool:
        """True if the key may be left out of the yaml (a job file, an HDF5 output path or a key with
        layout_default): its default is used."""
        return self.job_file or self.h5_output or self.layout_default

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

# The four keys of `paths` that say where the HDF5 conversion of a job's binary output goes (see the module
# docstring). Kept out of PATHS_FIELDS on purpose: they are path fields only while some job converts
# (h5_paths_active()), and they hold {tsrc}/{tsnk}, which resolve_job() leaves for scripts/h5_manifest.py to fill
# in per output file - PATHS_FIELDS are filled in completely. All four are written by the job, so they are WRITE
# and fixed by the production layout. Each must contain the placeholders that tell its files apart.
H5_FIELDS = (
    # One file per config: the LapH eigenvectors of every time slice.
    FieldSpec("h5_eigenvectors_file", "h5_eigenvectors", WRITE, FILE, h5_output=True,
              required_placeholders=("cfg",)),  # fmt: skip
    # One file per config: the LapH eigenvalues of every time slice (converted from laph_eigenvalues_file_name).
    FieldSpec("h5_eigenvalues_file", "h5_eigenvalues", WRITE, FILE, h5_output=True,
              required_placeholders=("cfg",)),  # fmt: skip
    # One file per config and source time: the perambulator tau(t, tsrc) of every sink time t.
    FieldSpec("h5_perambulators_file", "h5_perambulators", WRITE, FILE, h5_output=True,
              required_placeholders=("cfg", "tsrc")),  # fmt: skip
    # One file per config and (source time, sink time) pair: the generalized perambulators of every insertion time.
    FieldSpec("h5_gen_perambulators_file", "h5_gen_perambulators", WRITE, FILE, h5_output=True,
              required_placeholders=("cfg", "tsrc", "tsnk")),  # fmt: skip
)  # fmt: skip

# The path keys of each job type. Every key listed here is required by scripts/schema.py's per-type checks, which
# run before these tables are walked - except laph_eigenvalues_file_name, which may be left out (layout_default).
#
# laph_eigenvalues_file_name: the file SMEAR_QUARK_FIELD writes the LapH eigenvalues into (<LaphEigenvaluesFileName>,
# quda_laph commit 54bb727 or later). The job WRITEs it, so its folder is created like that of the eigenvector stub
# (quda_laph does not create it, and aborts before the eigensolve when it is missing).
JOB_PATH_FIELDS = {
    "perams": (
        FieldSpec("smeared_gauge_file_name", "smeared_gauge", WRITE),
        FieldSpec("smeared_quark_file_stub", "eigenvectors", WRITE),
        FieldSpec("laph_eigenvalues_file_name", "eigenvalues", WRITE, layout_default=True),
        FieldSpec("perambulator_tasks[].file_list.file_name_stub", "perambulators", WRITE),
    ),
    "gen_perams": (
        FieldSpec("smeared_gauge_file_name", "smeared_gauge", WRITE),
        FieldSpec("smeared_quark_file_stub", "eigenvectors", WRITE),
        FieldSpec("laph_eigenvalues_file_name", "eigenvalues", WRITE, layout_default=True),
        FieldSpec("gen_perambulator_tasks[].file_list.file_name_stub", "gen_perambulators", WRITE),
        FieldSpec("gen_perambulator_tasks[].perambulator_file_list.file_name_stub", "perambulators", WRITE),
    ),
    "checks": (
        # A checks job reads the perambulators that perams/gen_perams jobs wrote, and writes its own logs.
        FieldSpec("check_tasks[].file_list.file_name_stub", "perambulators", READ),
        FieldSpec("check_tasks[].log_file_stub", "check_logs", WRITE),
    ),
    "merge": (
        FieldSpec("merge_tasks[].output_file_list.file_name_stub", "perambulators", WRITE),
        FieldSpec("merge_tasks[].input_file_lists[].file_name_stub", "perambulators", READ),
    ),
}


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
        """True if the key is not in the yaml and its default (the PRODUCTION_LAYOUT entry of a job file, of an HDF5
        output path or of the LapH eigenvalue file) is used."""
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
    """Yield a PathField for every path of `job` (a validated entry of `jobs`); `where` is e.g. "jobs[1]"."""
    for spec in JOB_PATH_FIELDS[job["type"]]:
        for label, parent, key in _walk(job, spec.key.split("."), where):
            yield PathField(label, parent, key, spec)


def iter_h5_path_fields(config: dict):
    """Yield a PathField for each HDF5 output path of `paths` (H5_FIELDS) - but only while some job converts to
    HDF5 (h5_paths_active()): otherwise the keys are not path fields at all, and nothing is yielded."""
    if not h5_paths_active(config):
        return
    for spec in H5_FIELDS:
        yield PathField(f"paths.{spec.key}", config["paths"], spec.key, spec)


def iter_path_fields(config: dict):
    """Yield a PathField for every path of a validated yaml: first those of `paths` (with the HDF5 output paths,
    while they are active), then those of each job."""
    for spec in PATHS_FIELDS:
        yield PathField(f"paths.{spec.key}", config["paths"], spec.key, spec)
    yield from iter_h5_path_fields(config)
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
    if not spec.job_file and not spec.h5_output:
        job_files = ", ".join(f"paths.{job_spec.key}" for job_spec in JOB_FILE_FIELDS)
        refused["job"] = f"only the paths of the job files may use it ({job_files}), and the HDF5 output paths"
    for name in UNIT_PLACEHOLDERS:
        if name not in spec.required_placeholders:
            # {tsrc} and {tsnk} have a value only per HDF5 output file (scripts/h5_manifest.py).
            users = ", ".join(f"paths.{h5_spec.key}" for h5_spec in H5_FIELDS if name in h5_spec.required_placeholders)
            refused[name] = f"it is {PLACEHOLDERS[name]}, filled in only in {users}"
    return refused


# Any ASCII control character (codes 0-31 and 127): a newline, a tab, a carriage return, ...
_CONTROL_CHARACTER_RE = re.compile(r"[\x00-\x1f\x7f]")


def check_field(path_field: PathField) -> None:
    """Raise PathPolicyError unless the path is well formed. Pure syntax: nothing is filled in or looked up.

    A path must be a non-empty string without control characters (a newline would break the line of the
    generated shell script it is written into). Curly braces may only enclose a placeholder of PLACEHOLDERS,
    written {name}; only the integer placeholders {cfg}, {tsrc} and {tsnk} may carry a format spec, e.g. {cfg:04d}
    for 4-digit zero padding. Everything else that str.format() would accept is refused, because it either failed
    halfway through generation before ({unknown}, {}, {0}) or cannot be handled consistently: conversions
    ({cfg!r}), attribute and index access ({cfg.real}, {cfg[0]}), nested specs ({cfg:{w}}) and literal braces
    ({{ and }}). On top of that:
      - allowed_placeholders() removes the placeholders that make no sense in this field;
      - the placeholders of spec.required_placeholders must be there (the HDF5 output paths: {cfg}, {tsrc}, ...);
      - a FILE may not end in "/" (it must name a file or a stub, not a folder);
      - paths.homefolder must be absolute, and so must the job files: they start with "/" or with {homefolder}
        (itself absolute). generate_jobs.py writes the input XML and the scripts before the run directory exists,
        so they cannot be relative to it, as the other relative paths are;
      - the HDF5 output paths must be absolute too (one path for every job of the yaml, whatever its run
        directory), and end in ".h5", so that they can never be mistaken for (or overwrite) a binary file.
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
    used = {name for _, name, _, _ in pieces if name is not None}
    for name in spec.required_placeholders:
        if name not in used:
            raise PathPolicyError(
                f"{label} {value!r} must contain {{{name}}}: without it, the HDF5 files of different "
                f"{'config numbers' if name == 'cfg' else 'source times' if name == 'tsrc' else 'sink times'} would "
                "overwrite each other"
            )
    if spec.kind == FILE and value.endswith("/"):
        raise PathPolicyError(f"{label} {value!r} ends in '/': it must name a file (or a file stub), not a folder")
    if spec.content == "homefolder" and not os.path.isabs(value):
        raise PathPolicyError(f"{label} must be an absolute path (starting with '/'), got {value!r}")
    if spec.job_file and not (os.path.isabs(value) or value.startswith("{homefolder}")):
        raise PathPolicyError(
            f"{label} must be an absolute path (starting with '/' or '{{homefolder}}'), got {value!r}: "
            "generate_jobs.py writes the job files before the run directory exists, so they cannot be relative to it"
        )
    if spec.h5_output:
        if not (os.path.isabs(value) or value.startswith("{homefolder}")):
            raise PathPolicyError(
                f"{label} must be an absolute path (starting with '/' or '{{homefolder}}'), got {value!r}: the HDF5 "
                "files of every job go to the same place, whatever the job's run directory"
            )
        if not value.endswith(".h5"):
            raise PathPolicyError(f"{label} {value!r} must end in '.h5' (it names an HDF5 file)")


def _check_format_spec(label: str, value: str, name: str, format_spec: str) -> None:
    """Raise PathPolicyError unless `format_spec` is a valid integer format spec (e.g. "04d") of an integer
    placeholder ({cfg}, {tsrc} or {tsnk}, see INTEGER_PLACEHOLDERS)."""
    if name not in INTEGER_PLACEHOLDERS:
        integers = ", ".join("{" + integer + "}" for integer in INTEGER_PLACEHOLDERS)
        raise PathPolicyError(f"{label} {value!r}: only {integers} may have a format spec, write {{{name}}}")
    if "{" in format_spec:
        raise PathPolicyError(f"{label} {value!r}: nested placeholders in a format spec are not allowed")
    try:
        format(2000, format_spec)  # what fill() will do with every config number (or source/sink time)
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
    {ensemble_name} and {job}, the default HDF5 output paths {ensemble_name} and {flavor}, and the default LapH
    eigenvalue file of perams and gen_perams jobs {ensemble_name}: those are only free when all six job-file keys
    (and, while a job converts to HDF5, the four HDF5 keys, and the laph_eigenvalues_file_name of every perams and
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

    The rules: every job's type is in PRODUCTION_JOB_TYPES, and every path field whose content is a key of
    PRODUCTION_LAYOUT resolves to the layout's path (compared with comparable(): {homefolder}, {account}, {userid},
    {ensemble_name} and {flavor} filled in, {cfg} kept, normalized). Assumes check_field() and check_component_values()
    have passed. Stops at the first violation, like the other yaml checks.
    """
    for index, job in enumerate(config["jobs"]):
        if job["type"] not in PRODUCTION_JOB_TYPES:
            raise PathPolicyError(
                f"paths.production is true, so jobs[{index}] (a {job['type']} job) is not allowed: production runs "
                f"may only have {' and '.join(PRODUCTION_JOB_TYPES)} jobs"
            )
    values = placeholder_values(config)  # no clock: {date} and {timestamp} stay as written
    for path_field in iter_path_fields(config):
        template = PRODUCTION_LAYOUT.get(path_field.spec.content)
        if template is None:  # not constrained in production
            continue
        expected = comparable(template, values)
        got = comparable(path_field.value, values)
        if got != expected:
            spelled_out = f" (= {got!r})" if got != path_field.value else ""
            raise PathPolicyError(
                f"paths.production is true, so {path_field.label} must be {template!r} (here {expected!r}), got "
                f"{path_field.value!r}{spelled_out} - see wiki/The-run_details-yaml.md#production-mode"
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
    job                    deep copy of the job with every path field filled in; the input XML is rendered from it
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
                           have a folder part (e.g. "eigvecs/2000" for "eigvecs/2000/eigenvector"): created by
                           submit_job.sh, inside the run directory
    read_absolute_dirs     (label, folder) of the absolute paths the job only reads (checks and merge inputs):
                           generate_jobs.py warns if one does not exist
    h5_paths               the four HDF5 output paths (key of `paths` -> path), filled in except for {tsrc} and
                           {tsnk}, which scripts/h5_manifest.py fills in per output file; empty while no job of the
                           yaml converts to HDF5 (h5_paths_active()). Their folders are created by the converter
                           when the job runs, so they are in none of the folder lists above.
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
    h5_paths: dict = field(default_factory=dict)


def resolve_job(config: dict, job: dict, cfg: int, generated_at: datetime, where: str = "job") -> ResolvedJob:
    """Return the paths of `job` (an entry of config["jobs"]) for config number `cfg`, filled in.

    Every placeholder is replaced: {cfg} by `cfg`, {date}/{timestamp} by `generated_at` (pass the same value for
    every job of a batch), {job} by the job's name (job_key()), the others from the yaml. A job file (or a job's
    laph_eigenvalues_file_name) left out of the yaml gets its default (PathField.value), which is then written into
    the copy, so that the templates find every key. `config` and `job` are not modified; the result holds filled
    copies, which are what the templates must be rendered from. `where` (e.g. "jobs[2]") starts the labels of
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
    # The HDF5 output paths, read from the ORIGINAL yaml (through PathField, for the defaults) and filled in with
    # substitute(), which keeps {tsrc}/{tsnk}: the only placeholders validate_config() allows to be left.
    for path_field in iter_h5_path_fields(config):
        path = substitute(path_field.value, values)
        left = set(placeholder_names(path)) - set(UNIT_PLACEHOLDERS)
        if left:  # validate_config() makes this impossible, so it is a bug
            raise KeyError(f"no value for placeholder(s) {sorted(left)} in path {path_field.value!r}")
        result.h5_paths[path_field.key] = os.path.normpath(path)
    for path_field in iter_job_path_fields(resolved_job, where):
        path_field.parent[path_field.key] = path = fill(path_field.value, values)
        # The folder the file (or the numbered files of the stub) goes into; "" for a bare file name.
        folder = os.path.dirname(os.path.normpath(path))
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
    Folders that a job only reads are never created: creating them would hide a typo. paths.homefolder is not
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

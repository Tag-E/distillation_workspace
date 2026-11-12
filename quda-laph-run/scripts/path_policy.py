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

    {date} and {timestamp} are taken ONCE per run of generate_jobs.py, so every job of a batch gets the same value.
    check_field() decides which placeholders each field may use, and rejects any other use of curly braces up
    front, so that filling them in can never fail halfway through generation.

  - **Folders.** quda_laph does not create folders: a stub such as /data/eigvecs/2000/eigenvector only works if
    /data/eigvecs/2000/ exists when the job runs. So generate_jobs.py creates the folder of every ABSOLUTE path a
    job writes to (directories_to_create(), create_directories()), and submit_job.sh creates the folder of every
    RELATIVE one inside the run directory (relative paths are relative to the run directory, where the job runs).
    The gauge configuration, which a job only reads, must already exist (missing_gauge_configs()).

  - **Production layout.** With paths.production true, the data paths must follow PRODUCTION_LAYOUT below, and
    only the job types in PRODUCTION_JOB_TYPES are allowed (check_production()).

How the path fields are described: PATHS_FIELDS (the `paths` section) and JOB_PATH_FIELDS (per job type) list each
one with its *content* (what the files hold, e.g. "perambulators") and its *access* (whether a job READs or
WRITEs it). iter_path_fields() walks these tables over a loaded yaml. A new path key is added by adding one line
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

# =================================================================================================================
# The production layout - EDIT HERE to change where production data goes
# =================================================================================================================
#
# With paths.production true, every path field whose content (see JOB_PATH_FIELDS below) is a key of this table
# must resolve to the same path as the template given here. The templates use the placeholders listed in
# PLACEHOLDERS. The comparison is made after filling in {homefolder}, {account}, {userid} and {ensemble_name} and
# normalizing both sides (os.path.normpath: no doubled or trailing "/"), with {cfg} kept as it is. So a yaml may
# write either "{homefolder}/binary_data/..." or the same path spelled out in full, but must keep {cfg} exactly
# where the template has it.
#
# To change the layout, edit the strings below. To constrain one more kind of file in production, add an entry
# whose key is that content, e.g. "smeared_gauge": "{homefolder}/binary_data/smeared_gauge/{ensemble_name}/{cfg}/sg".
# Then update the table in docs/The-run_details-yaml.md#production-mode and tests/fixtures/production.yaml.
PRODUCTION_LAYOUT = {
    # paths.homefolder: the user's production folder on scratch. On the JSC systems the scratch folder of a project
    # is /p/scratch/<project>/<user>; here the project is the budget the jobs are billed to (cluster.account).
    "homefolder": "/p/scratch/{account}/{userid}/production",
    # smeared_quark_file_stub of perams and gen_perams jobs: the LapH eigenvectors.
    "eigenvectors": "{homefolder}/binary_data/eigenvectors/{ensemble_name}/{cfg}/eigenvector",
    # Ordinary perambulators: file_list of perams tasks, perambulator_file_list of gen_perams tasks.
    "perambulators": "{homefolder}/binary_data/perambulators/{ensemble_name}/{cfg}/perambulators",
    # Generalized perambulators: file_list of gen_perams tasks.
    "gen_perambulators": "{homefolder}/binary_data/gen_perambulators/{ensemble_name}/{cfg}/gen_perambulators",
}

# Job types allowed in a production yaml. checks and merge jobs are refused: production perambulators are only
# ever written to the single file list of PRODUCTION_LAYOUT["perambulators"], which leaves nothing to merge.
PRODUCTION_JOB_TYPES = ("perams", "gen_perams")


# =================================================================================================================
# Placeholders
# =================================================================================================================

# strftime() formats of {date} and {timestamp} (%Y = 4-digit year, %m month, %d day, %H hour, %M minute, %S
# second, all zero-padded). TIMESTAMP_FORMAT is the same format as the time in the run-log file names
# (scripts/run_log.py), so names built from either sort in time order.
DATE_FORMAT = "%Y%m%d"
TIMESTAMP_FORMAT = "%Y%m%d_%H%M%S"

# Every placeholder a path may contain, mapped to what it is replaced by (used in error messages).
PLACEHOLDERS = {
    "cfg": "the config number, unpadded",
    "date": "the date generate_jobs.py was started, YYYYMMDD",
    "timestamp": "the time generate_jobs.py was started, YYYYMMDD_HHMMSS",
    "homefolder": "paths.homefolder",
    "account": "cluster.account",
    "userid": "cluster.userid",
    "ensemble_name": "ensemble.name",
}

# The placeholders that depend on the clock. A path that a job only READS may not use them: the run of
# generate_jobs.py that wrote the files had another time, so such a path could never find them.
CLOCK_PLACEHOLDERS = ("date", "timestamp")

# The placeholders whose value is a single folder or file name taken from the yaml. They must be a "safe path
# component" (see is_safe_path_component()) whenever a path uses them: e.g. an ensemble name "a/b" would silently
# add a folder level.
COMPONENT_PLACEHOLDERS = {"account": ("cluster", "account"), "userid": ("cluster", "userid"),
                          "ensemble_name": ("ensemble", "name")}  # fmt: skip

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


def placeholder_values(config: dict, generated_at: datetime = None) -> dict:
    """Return the value of every placeholder except {cfg}, for a validated yaml.

    With `generated_at` None, {date} and {timestamp} get no value, so substitute() leaves them in place: that is
    what the yaml checks use, since they run before (and without) a generation time.

    {homefolder} is resolved first, because paths.homefolder may itself contain {account}, {userid},
    {ensemble_name}, {date} and {timestamp}; it is then normalized (os.path.normpath drops a trailing "/"), so
    that "{homefolder}/x" never gives a doubled "/".
    """
    values = {name: str(config[section][key]) for name, (section, key) in COMPONENT_PLACEHOLDERS.items()}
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

    key      dotted key inside its section or job; "name[]" means every entry of the list `name`
    content  what the files hold - the key of PRODUCTION_LAYOUT that constrains this field in production
    access   READ, WRITE or ANCHOR (see above)
    kind     FILE or FOLDER (see above)
    """

    key: str
    content: str
    access: str
    kind: str = FILE


# The path keys of the `paths` section.
PATHS_FIELDS = (
    FieldSpec("homefolder", "homefolder", ANCHOR, FOLDER),
    FieldSpec("gauge_config_file", "gauge_config", READ, FILE),
    FieldSpec("output_dir", "run_dirs", WRITE, FOLDER),
)

# The path keys of each job type. Every key listed here is required by scripts/schema.py's per-type checks, which
# run before these tables are walked.
JOB_PATH_FIELDS = {
    "perams": (
        FieldSpec("smeared_gauge_file_name", "smeared_gauge", WRITE),
        FieldSpec("smeared_quark_file_stub", "eigenvectors", WRITE),
        FieldSpec("perambulator_tasks[].file_list.file_name_stub", "perambulators", WRITE),
    ),
    "gen_perams": (
        FieldSpec("smeared_gauge_file_name", "smeared_gauge", WRITE),
        FieldSpec("smeared_quark_file_stub", "eigenvectors", WRITE),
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
    def value(self):
        """The path as written in the yaml (or as filled in, in a resolved copy)."""
        return self.parent[self.key]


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
    return refused


def check_field(path_field: PathField) -> None:
    """Raise PathPolicyError unless the path is well formed. Pure syntax: nothing is filled in or looked up.

    A path must be a non-empty string. Curly braces may only enclose a placeholder of PLACEHOLDERS, written
    {name}; only {cfg} may carry a format spec, e.g. {cfg:04d} for 4-digit zero padding. Everything else that
    str.format() would accept is refused, because it either failed halfway through generation before
    ({unknown}, {}, {0}) or cannot be handled consistently: conversions ({cfg!r}), attribute and index access
    ({cfg.real}, {cfg[0]}), nested specs ({cfg:{w}}) and literal braces ({{ and }}). On top of that:
      - allowed_placeholders() removes the placeholders that make no sense in this field;
      - a FILE may not end in "/" (it must name a file or a stub, not a folder);
      - paths.homefolder must be absolute.
    """
    label, value, spec = path_field.label, path_field.value, path_field.spec
    if not isinstance(value, str) or not value.strip():
        raise PathPolicyError(f"{label} must be a non-empty path (a string), got {value!r}")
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


def _check_format_spec(label: str, value: str, name: str, format_spec: str) -> None:
    """Raise PathPolicyError unless `format_spec` is a valid format spec of {cfg} (an integer), e.g. "04d"."""
    if name != "cfg":
        raise PathPolicyError(f"{label} {value!r}: only {{cfg}} may have a format spec, write {{{name}}}")
    if "{" in format_spec:
        raise PathPolicyError(f"{label} {value!r}: nested placeholders in a format spec are not allowed")
    try:
        format(2000, format_spec)  # what fill() will do with every config number
    except ValueError as err:
        raise PathPolicyError(f"{label} {value!r}: invalid format spec {format_spec!r} for {{cfg}} ({err})") from err


def placeholders_used(config: dict) -> set:
    """Return the names of the placeholders that any path of the validated yaml uses, including those of the
    production layout when paths.production is true (its paths are then the yaml's)."""
    used = set()
    for path_field in iter_path_fields(config):
        used.update(placeholder_names(path_field.value))
    if config["paths"]["production"]:
        for template in PRODUCTION_LAYOUT.values():
            used.update(placeholder_names(template))
    return used


def check_component_values(config: dict) -> None:
    """Raise PathPolicyError if a placeholder in use has a value that is not a safe folder name.

    {account}, {userid} and {ensemble_name} each stand for one folder (or file name) inside a path. A "/" in the
    value would add a folder level, ".." would climb out of one, and quotes or spaces would end up in the shell
    scripts. So whenever a path uses one of them (see placeholders_used()), its value must pass
    is_safe_path_component(). A placeholder no path uses is not checked, so e.g. an ensemble name with special
    characters stays allowed as long as it only goes into the XML.
    """
    used = placeholders_used(config)
    for name, (section, key) in COMPONENT_PLACEHOLDERS.items():
        value = config[section][key]
        if name in used and not is_safe_path_component(str(value)):
            raise PathPolicyError(
                f"{section}.{key} {value!r} is used in a path ({{{name}}}), so it must be a plain folder name: "
                "only letters, digits, '_', '.' and '-' (not '.' or '..')"
            )


def check_production(config: dict) -> None:
    """Raise PathPolicyError unless a yaml with paths.production true follows the production rules.

    The rules: every job's type is in PRODUCTION_JOB_TYPES, and every path field whose content is a key of
    PRODUCTION_LAYOUT resolves to the layout's path (compared with comparable(): {homefolder}, {account}, {userid}
    and {ensemble_name} filled in, {cfg} kept, normalized). Assumes check_field() and check_component_values()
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
                f"{path_field.value!r}{spelled_out} - see docs/The-run_details-yaml.md#production-mode"
            )


# =================================================================================================================
# Resolving the paths of one job for one config number
# =================================================================================================================


@dataclass
class ResolvedJob:
    """The paths of one job for one config number, with every placeholder filled in (see resolve_job()).

    config                 deep copy of the yaml whose `paths` are filled in (gauge_config_file, output_dir,
                           homefolder); the input XML reads gauge_config_file from it
    job                    deep copy of the job with every path field filled in; the input XML is rendered from it
    output_dir             paths.output_dir filled in, as written (relative to the current folder if relative); the
                           run directory is output_dir / schema.run_dir_name(cfg)
    written_absolute_dirs  folders of the absolute paths the job writes to: created by generate_jobs.py
    written_relative_dirs  folders, relative to the run directory, of the relative paths the job writes to that
                           have a folder part (e.g. "eigvecs/2000" for "eigvecs/2000/eigenvector"): created by
                           submit_job.sh, inside the run directory
    read_absolute_dirs     (label, folder) of the absolute paths the job only reads (checks and merge inputs):
                           generate_jobs.py warns if one does not exist
    """

    config: dict
    job: dict
    output_dir: Path
    written_absolute_dirs: list = field(default_factory=list)
    written_relative_dirs: list = field(default_factory=list)
    read_absolute_dirs: list = field(default_factory=list)


def resolve_job(config: dict, job: dict, cfg: int, generated_at: datetime, where: str = "job") -> ResolvedJob:
    """Return the paths of `job` (an entry of config["jobs"]) for config number `cfg`, filled in.

    Every placeholder is replaced: {cfg} by `cfg`, {date}/{timestamp} by `generated_at` (pass the same value for
    every job of a batch), the others from the yaml. `config` and `job` are not modified; the result holds filled
    copies, which are what the templates must be rendered from. `where` (e.g. "jobs[2]") starts the labels of
    read_absolute_dirs. Only for a yaml that passed validate_config().
    """
    values = dict(placeholder_values(config, generated_at), cfg=cfg)

    resolved_config = copy.deepcopy(config)
    paths = resolved_config["paths"]
    for spec in PATHS_FIELDS:
        paths[spec.key] = fill(paths[spec.key], values)

    resolved_job = copy.deepcopy(job)
    result = ResolvedJob(config=resolved_config, job=resolved_job, output_dir=Path(paths["output_dir"]))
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


def directories_to_create(resolved_jobs: list) -> list:
    """Return the folders generate_jobs.py must create for `resolved_jobs`: those that do not exist yet, sorted.

    They are paths.output_dir (made absolute: a relative one is relative to the current folder) and the folder of
    every absolute path a job writes to. Folders that a job only reads are never created: creating them would hide
    a typo. paths.homefolder is not created for its own sake, only as the parent of a folder that is.
    Raises PathPolicyError if one of them exists as something other than a folder.
    """
    folders = set()
    for resolved in resolved_jobs:
        folders.add(os.path.abspath(resolved.output_dir))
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

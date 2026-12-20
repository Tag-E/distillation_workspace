"""The record of what development runs produce, and its deletion (wiki/Devel-data.md).

A run of generate_jobs.py on a yaml with paths.production true writes production data, which is kept for analysis:
nothing here concerns it. Every other run - a *development* run - writes a batch of files that is usually wanted
for a while and then not at all: the job files (input XML, scripts, .out, .log, run logs), the run directories,
the HDF5 data quda_laph writes, the links in quda-laph-run/jobs/, the copies of the run logs in
quda-laph-run/run_logs/ and the PDFs of the perambulator analysis. This module keeps track of them, so that
clean_devel_data.py can show them and delete them again, without searching for them by hand.

How it works, in three parts:

  - **The ledger.** generate_jobs.py appends one *generation* (one run of it with production false) to
    quda-laph-run/devel_data/devel_data.log: what it will write and where (plan_generation(), record_generation()).
    The file is JSON Lines - one JSON object per line, a "record" - so that any character of a path is escaped and
    no path can break a line. It is append-only: nothing ever rewrites it, the deletions are records too.

  - **Roots and items.** The unit of deletion is the folders a generation CREATED, i.e. the folders that did not
    exist before it ("roots"): with a fresh home folder, that is the home folder itself. walk_up() finds them, from
    every folder the generation creates (or its jobs create when they run), by climbing to the topmost one that does
    not exist yet. Everything inside a root was put there by development runs, so a root can be deleted whole. On
    top of the roots come the generation's own files ("items"): its job folders and job files, which hold its
    {timestamp}, the work folders of its HDF5 checks, and what its submitted jobs wrote outside the roots (run
    logs, their copies, the PDFs and GPU logs, found by discover_submissions()).

  - **Two tiers.** Generations that share a home folder share the folders the first of them created: the data
    folders carry no {timestamp}, so a later generation reuses them (e.g. its gen_perams job reads the eigenvectors
    of an earlier perams job). plan_deletion() therefore deletes a target (root or item) only when every generation
    still alive that has something inside it is selected; otherwise the target is kept, and its users are named. A
    generation's own items can always go with it: nobody else has anything inside them.

The safety rules (check_target(), queue_conflicts()) make sure that nothing is deleted that development runs did
not produce: production home folders (/p/scratch/<account>/<user>/production, at, inside or above), the repository
and its folders, the home folder of the user, paths that changed (a symbolic link on the way), files owned by
someone else, and anything a queued or running job still uses.

This module only uses the standard library and the stdlib-only modules path_policy and repo_paths, so that
clean_devel_data.py runs with any python3 >= 3.9 (no pyyaml or jinja2 needed). generate_jobs.py, which has them,
hands it the values it needs from scripts/render.py and scripts/schema.py.
"""

import errno
import fcntl
import getpass
import json
import os
import re
import shutil
import socket
import stat
import string
import subprocess
import sys
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

# Optional[X]: an X or None, for the type annotations (X | None needs Python 3.10; the job tools support 3.9).
from typing import Optional

from . import path_policy, repo_paths

# =================================================================================================================
# Where the record is kept
# =================================================================================================================

# quda-laph-run/devel_data/: the ledger, its lock file and the deletion logs. Git-ignored like every generated file
# of quda-laph-run/ (the /quda-laph-run/* rule of .gitignore).
DEVEL_DATA_DIRNAME = "devel_data"
LEDGER_NAME = "devel_data.log"
DELETION_LOGS_DIRNAME = "deletion_logs"
# The lock file of the ledger (see ledger_lock()). A dot file, so that a plain `ls` of the folder shows the log and
# the deletion logs only.
LOCK_NAME = ".lock"
# The other folders of quda-laph-run/ that hold generated files (see protected_folders()).
JOBS_DIRNAME = "jobs"
RUN_ANALYSIS_DIRNAME = "run_analysis"


def devel_data_dir(run_package_dir: Path) -> Path:
    """Return the folder of the record, <quda-laph-run>/devel_data.

    `run_package_dir` is the quda-laph-run/ folder (generate_jobs.HERE, clean_devel_data.HERE), passed in rather than
    derived from this file so that the tests can point it into a temporary folder, as for the run-log copies (see
    repo_paths.local_run_logs_dir()).
    """
    return run_package_dir / DEVEL_DATA_DIRNAME


def ledger_path(run_package_dir: Path) -> Path:
    """Return the path of the ledger, <quda-laph-run>/devel_data/devel_data.log."""
    return devel_data_dir(run_package_dir) / LEDGER_NAME


def deletion_logs_dir(run_package_dir: Path) -> Path:
    """Return the folder of the deletion logs, <quda-laph-run>/devel_data/deletion_logs."""
    return devel_data_dir(run_package_dir) / DELETION_LOGS_DIRNAME


def protected_folders(run_package_dir: Path) -> list:
    """Return the folders of the repository that must never be a root, nor be deleted (or contained in a target).

    They are the repository itself (the folder above quda-laph-run/), quda-laph-run/, and its folders of generated
    files shared by every run, production runs included: jobs/, run_logs/, run_analysis/ and devel_data/. Their
    contents may be targets (e.g. one job folder in jobs/), the folders themselves never: walk_up() treats them as
    existing, check_target() refuses them. As real paths (os.path.realpath), like every path of the ledger.
    """
    package = Path(os.path.realpath(run_package_dir))
    return [
        str(package.parent),
        str(package),
        str(package / JOBS_DIRNAME),
        str(repo_paths.local_run_logs_dir(package)),
        str(package / RUN_ANALYSIS_DIRNAME),
        str(devel_data_dir(package)),
    ]


# =================================================================================================================
# Paths
# =================================================================================================================


def real(path) -> str:
    """Return `path` as an absolute path with every symbolic link on the way resolved (os.path.realpath()).

    The ledger stores every path in this form, so that two spellings of one folder (e.g. through a link such as
    $SCRATCH) compare equal. os.path.realpath() also works for a path that does not exist (yet): it resolves the part
    that exists and keeps the rest as written.
    """
    return os.path.realpath(os.fspath(path))


def is_within(path: str, folder: str) -> bool:
    """Return True if `path` is `folder` or lies inside it (both absolute and normalized, e.g. real paths).

    os.path.commonpath() compares whole path components, so "/a/bc" is not inside "/a/b", which a comparison of
    strings ("/a/bc".startswith("/a/b")) would get wrong. It raises ValueError for a mix of absolute and relative
    paths, which then simply do not contain each other.
    """
    try:
        return os.path.commonpath([path, folder]) == folder
    except ValueError:
        return False


def depth(path: str) -> int:
    """Return the number of folder levels of an absolute path below "/": 0 for "/", 3 for "/p/scratch/proj"."""
    return len(Path(path).parts) - 1


# What os.lstat() can tell about a path: it exists, it does not, or it cannot be told (another error, e.g. a folder
# on the way that may not be read).
EXISTS, MISSING, UNKNOWN = "exists", "missing", "unknown"


def lstat_state(path: str) -> str:
    """Return EXISTS, MISSING or UNKNOWN for `path`, without following a symbolic link at its end.

    Only ENOENT ("no such file or directory") counts as MISSING. os.path.exists() would also answer False for a
    path it may not look at (EACCES, e.g. inside another project's folder), which would make an existing folder of
    someone else look like a folder still to be created: such paths are UNKNOWN here.
    """
    try:
        os.lstat(path)
        return EXISTS
    except FileNotFoundError:
        return MISSING
    except OSError:
        return UNKNOWN


def walk_up(folder, stop_at=()) -> Optional[tuple]:
    """Return (root, anchor) for a folder that does not exist yet, or None.

    The root is the topmost folder of `folder`'s path that does not exist (os.lstat() says ENOENT): creating
    `folder` with its parents (mkdir -p) creates the root, and everything below it. The anchor is the root's parent,
    which exists. E.g. for /scratch/me/devel/input_xml/A653, if /scratch/me exists and /scratch/me/devel does not, the
    root is /scratch/me/devel and the anchor /scratch/me.

    None is returned when there is no such root: `folder` exists already, or one of the folders on the way cannot be
    looked at (UNKNOWN: nothing is claimed for a path whose state is unknown). `stop_at` holds folders (real paths)
    that count as existing even if they do not exist yet (protected_folders()): the walk stops below them, so that
    e.g. a fresh clone's quda-laph-run/jobs/ is never taken for the root of one generation.

    Both are returned as real paths (real()): the anchor exists, so its real path is the folder itself, whatever
    links lead to it, and the root is a new name inside it.
    """
    stop_at = set(stop_at)
    path = os.path.normpath(os.path.abspath(os.fspath(folder)))
    if real(path) in stop_at or lstat_state(path) != MISSING:
        return None
    while True:
        parent = os.path.dirname(path)
        if parent == path:  # "/" itself is missing: impossible on a working system
            return None
        if real(parent) in stop_at:
            return real(path), real(parent)
        state = lstat_state(parent)
        if state == MISSING:
            path = parent
        elif state == EXISTS:
            return real(path), real(parent)
        else:
            return None


# =================================================================================================================
# Production home folders: never recorded, never deleted
# =================================================================================================================


def _component_pattern(component: str) -> "re.Pattern":
    """Return a regular expression matching one folder name of a path template, e.g. "{userid}" or "production".

    Each placeholder ({account}, {userid}, ...) stands for any one folder name ([^/]+), the rest is literal
    (re.escape() makes characters such as "." match themselves). string.Formatter().parse() splits the component into
    (literal text, placeholder name, format spec, conversion) pieces, as in path_policy.
    """
    pieces = []
    for literal, name, _spec, _conversion in string.Formatter().parse(component):
        pieces.append(re.escape(literal))
        if name is not None:
            pieces.append("[^/]+")
    return re.compile("".join(pieces))


def production_home_templates() -> list:
    """Return the production home folder as lists of per-component patterns, one list per spelling.

    The template is path_policy.PRODUCTION_LAYOUT["homefolder"] (/p/scratch/{account}/{userid}/production), read at
    every call, so that a change of the layout (or a test that patches it) is followed. Its placeholders match any
    folder name, so the production homes of EVERY account and user are covered, not only those of the yaml at hand.
    A second spelling has the literal start of the template (/p/scratch) replaced by its real path, in case that is
    a symbolic link: the paths compared with it are real paths.
    """
    template = path_policy.PRODUCTION_LAYOUT["homefolder"]
    components = [part for part in template.split("/") if part]
    spellings = [components]
    # The leading components without a placeholder: /p/scratch for the layout of JSC.
    literal = []
    for part in components:
        if "{" in part:
            break
        literal.append(part)
    if literal:
        prefix = "/" + "/".join(literal)
        resolved = [part for part in real(prefix).split("/") if part]
        if resolved != literal:
            spellings.append(resolved + components[len(literal) :])
    # re.escape() on a literal component only matters for characters such as "."; a resolved prefix is literal too.
    return [[_component_pattern(part) for part in spelling] for spelling in spellings]


def production_relation(path: str, extra_homes=()) -> Optional[str]:
    """Return how the absolute path `path` relates to a production home folder: "at", "inside", "above" or None.

    "above" means that `path` contains a production home (e.g. /p/scratch/proj/doe1 contains
    /p/scratch/proj/doe1/production): deleting it would delete the production data too. The production homes are
    those of the layout, for any account and user (production_home_templates()), and the folders of `extra_homes`
    (the production homes recorded with each generation, spelled out for its yaml). Both `path` as given and its
    real path are compared.
    """
    candidates = {os.path.normpath(path), real(path)}
    for candidate in candidates:
        parts = [part for part in candidate.split("/") if part]
        for patterns in production_home_templates():
            n = min(len(parts), len(patterns))
            if all(pattern.fullmatch(part) for pattern, part in zip(patterns[:n], parts[:n])):
                if len(parts) < len(patterns):
                    return "above"
                return "at" if len(parts) == len(patterns) else "inside"
        for home in extra_homes:
            home = os.path.normpath(home)
            if candidate == home:
                return "at"
            if is_within(candidate, home):
                return "inside"
            if is_within(home, candidate):
                return "above"
    return None


# =================================================================================================================
# The ledger: records, lock, reading and appending
# =================================================================================================================

# The kinds of record, the value of every record's "kind" key. Written by generate_jobs.py (plan_generation()):
KIND_GENERATION = "generation"  # first record of a generation: the yaml, the user, the home folder
KIND_ROOT = "root"  # a folder that did not exist before the generation: deleted whole
KIND_WRITES = "writes"  # a folder the generation writes into (created or not): decides who uses a root
KIND_JOB_FOLDER = "job_folder"  # quda-laph-run/jobs/<name>_timestamp<timestamp>/
KIND_JOB_FILE = "job_file"  # input XML, submit script, SLURM script, .out, .log of one job
KIND_RUN_LOG_STUB = "run_log_stub"  # the stub of a job's run logs (to find them, discover_submissions())
KIND_RUN_DIR = "run_dir"  # a job's run directory (where its GPU log goes)
KIND_H5_WORK_DIR = "h5_work_dir"  # the work folder of a job's HDF5 check (of its HDF5 conversion, before)
KIND_OUTPUT = "output"  # a data file or stub, or an HDF5 file, the job writes (reported if left in place)
KIND_COMPLETE = "complete"  # last record of a generation: all its files were written
# ... and by clean_devel_data.py (execute()):
KIND_DELETED = "deleted"  # a target that was deleted
KIND_GONE = "gone"  # a target that was already gone (e.g. purged by the scratch file system)

# Who creates a root (the "made_by" of a root record): generate_jobs.py itself (the folders of the job files and of
# the absolute paths the jobs write to), or the jobs when they run (the run directory and the folders inside it, and
# the folders of the HDF5 files that quda_laph creates, e.g. one per source time): a root of the second kind only
# exists once a job of the generation ran.
MADE_BY_GENERATE = "generate_jobs"
MADE_BY_RUNTIME = "runtime"

# The comment at the top of a new ledger. Lines starting with "#" are skipped when it is read.
LEDGER_HEADER = """\
# devel_data.log - the record of what development runs (paths.production: false) of generate_jobs.py produce.
# Written by generate_jobs.py, read by clean_devel_data.py, which also appends a record for every path it deletes.
# Append-only: never edit or reorder it by hand. See wiki/Devel-data.md.
#
# One JSON object per line (a "record"). Every record has "generation" (<timestamp>-<pid> of the run of
# generate_jobs.py), "timestamp" (its {timestamp}), "time" (when the record was written) and "kind":
#   generation    the yaml ("path"), "homefolder", "production_home", "user", "host"
#   root          a folder that did not exist before ("path"), its existing parent ("anchor"), and "made_by":
#                 generate_jobs (created by generate_jobs.py) or runtime (created by the jobs when they run)
#   writes        a folder the generation writes into
#   job_folder    the job's folder in quda-laph-run/jobs/ ("job" = its name, also in the records below)
#   job_file      one of the job's files ("key": the yaml key, e.g. input_xml_file; "spelled": the path as written)
#   run_log_stub  the stub of the job's run logs ("spelled": as written)
#   run_dir       the job's run directory
#   h5_work_dir   the work folder of the job's HDF5 check
#   output        a data file or stub the job writes ("h5": true for an HDF5 file of its manifest)
#   complete      every file of the generation was written
#   deleted/gone  clean_devel_data.py deleted the path, or found it gone ("log": the name of its deletion log)
"""


def make_record(generation: str, timestamp: str, kind: str, now: Optional[datetime] = None, **fields) -> dict:
    """Return one record of the ledger: a dict with the four keys every record has, then `fields`.

    `generation` is the id of the generation (<timestamp>-<pid>, see plan_generation()), `timestamp` its {timestamp}
    and `kind` one of the KIND_* values. `now` (the time the record is written, default the current time) is stored
    as text, YYYY-mm-dd HH:MM:SS.
    """
    now = now or datetime.now()
    return {"generation": generation, "timestamp": timestamp, "time": now.strftime("%Y-%m-%d %H:%M:%S"),
            "kind": kind, **fields}  # fmt: skip


@contextmanager
def ledger_lock(run_package_dir: Path, wait_message: Optional[str] = None):
    """Hold the lock of the ledger for the duration of a `with` block, waiting for it if needed.

    Two programs may want to change the record at the same time: generate_jobs.py, which works out which folders are
    new and appends them, and clean_devel_data.py, which decides from the ledger what may be deleted and deletes it.
    Without a lock, a generation could record a folder as one it writes into just after the cleanup decided that no
    one uses it. fcntl.lockf() takes an exclusive POSIX lock on devel_data/.lock (it works on the GPFS file systems of
    JSC, and on NFS): a second program waits until the first one closes the file. The kernel releases the lock when
    the program ends, however it ends, so a lock is never left behind. `wait_message` is printed (to stderr) if the
    lock is taken, before waiting. The folder devel_data/ is created if needed.
    """
    folder = devel_data_dir(run_package_dir)
    folder.mkdir(parents=True, exist_ok=True)
    # O_CREAT: create the lock file if needed; its content is never used. 0o644: rw-r--r--.
    fd = os.open(folder / LOCK_NAME, os.O_RDWR | os.O_CREAT, 0o644)
    try:
        try:
            # LOCK_NB: do not wait - fails with EACCES or EAGAIN if another program holds the lock.
            fcntl.lockf(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as err:
            if err.errno not in (errno.EACCES, errno.EAGAIN):
                raise
            if wait_message:
                print(wait_message, file=sys.stderr)
            fcntl.lockf(fd, fcntl.LOCK_EX)  # wait until the other program is done
        yield
    finally:
        os.close(fd)  # closing the file releases the lock


def append_records(run_package_dir: Path, records: list) -> Path:
    """Append `records` to the ledger, in one write; return the ledger's path.

    The records are encoded as JSON, one per line. json.dumps() escapes every character that could break a line
    (a newline in a path becomes \\n), and ensure_ascii=True writes anything outside ASCII as \\uXXXX, so that even a
    file name that is not valid UTF-8 (which Python keeps as "surrogate" characters) can be written and read back.
    A new ledger starts with LEDGER_HEADER. If the file does not end with a newline (a write was cut short, e.g. by
    a full disk), one is written first, so that the cut line stays a line of its own (skipped as malformed when read)
    and the new records are intact. The file is opened with O_APPEND: every write goes to the end of the file, even
    if another program appended in the meantime. Raises OSError if the ledger cannot be written; the callers decide
    what that means (generate_jobs.py only warns).
    """
    path = ledger_path(run_package_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    text = "".join(json.dumps(record, ensure_ascii=True) + "\n" for record in records)
    # O_RDWR rather than O_WRONLY: os.pread() below must read the last byte. 0o644: rw-r--r--.
    fd = os.open(path, os.O_RDWR | os.O_APPEND | os.O_CREAT, 0o644)
    try:
        size = os.fstat(fd).st_size
        if size == 0:
            text = LEDGER_HEADER + text
        elif os.pread(fd, 1, size - 1) != b"\n":  # pread: read at an offset, without moving the file position
            text = "\n" + text
        data = text.encode("ascii")
        while data:  # os.write() may write less than asked for (rare, e.g. on a signal): write the rest
            written = os.write(fd, data)
            data = data[written:]
    finally:
        os.close(fd)
    return path


def read_records(run_package_dir: Path) -> tuple:
    """Return (records, warnings): every record of the ledger in file order, and a message per line skipped.

    A missing ledger gives no records. Lines that are empty or start with "#" (the header) are skipped silently;
    a line that is not a JSON object with a text "generation" and "kind" (e.g. half-written) is skipped with a
    warning naming its line number.
    """
    path = ledger_path(run_package_dir)
    if not path.exists():
        return [], []
    records, warnings = [], []
    # errors="replace": a damaged byte becomes "?" instead of stopping the whole read.
    for number, line in enumerate(path.read_text(errors="replace").splitlines(), start=1):
        if not line.strip() or line.startswith("#"):
            continue
        try:
            record = json.loads(line)
        except ValueError:
            record = None
        if (
            not isinstance(record, dict)
            or not isinstance(record.get("generation"), str)
            or not isinstance(record.get("kind"), str)
            or not isinstance(record.get("path", ""), str)
        ):
            warnings.append(f"{path}: line {number} is not a record of the ledger - skipped")
            continue
        records.append(record)
    return records, warnings


# =================================================================================================================
# Recording a generation (generate_jobs.py)
# =================================================================================================================


@dataclass
class JobPaths:
    """The paths one job of a generation writes, as generate_jobs.py knows them (see job_paths()).

    folder        the job's folder name in jobs/, <name>_timestamp<timestamp> (schema.job_folder_name()): the key
                  that names the job in every record of the ledger ("job")
    job_dir       jobs/<folder>, the folder of the links to its files
    job_files     the six job files of path_policy.ResolvedJob.job_files (key of `paths` -> path, as written, i.e.
                  os.path.normpath'ed: the spelling the run logs use); "run_log_stub" is the stub of the run logs
    run_dir       its run directory <output_dir>/cfg<NNNN>, resolved (Path.resolve(), as the scripts hold it)
    write_dirs    every folder the job writes into: those of its job files and of the run-log stub, output_dir, the
                  run directory and the folders of its relative paths in it, those of its absolute paths, those of
                  its HDF5 files and the work folder of its HDF5 check
    runtime_dirs  the folders the job creates itself when it runs: its run directory (and the folders of relative
                  paths inside it, made by the submit script) and the folders of its HDF5 files (quda_laph creates
                  those that generate_jobs.py does not, e.g. one per source time); generate_jobs.py creates the others
    outputs       every data file or stub the job writes (absolute; a relative one inside the run directory); a stub
                  with {tsrc}/{tsnk} as output_pattern() gives it
    h5_outputs    the HDF5 files of its manifest (also in `outputs`): the PDFs of the analysis are named after them
    h5_work_dir   the work folder of its HDF5 check, or None if it has none
    """

    folder: str
    job_dir: str
    job_files: dict
    run_dir: str
    write_dirs: list
    runtime_dirs: list
    outputs: list
    h5_outputs: list
    h5_work_dir: Optional[str] = None


def output_pattern(path: str) -> str:
    """Return what left_in_place() looks for to find the files of the output path `path`: the path itself, or for a
    stub with {tsrc} or {tsnk} (one file per time, named by quda_laph) its static folder (path_policy.static_folder())
    joined with the start of the next name, up to the first placeholder.

    E.g. "/h/p/cfg5/tsrc{tsrc}/p_tsrc{tsrc}.h5" -> "/h/p/cfg5/tsrc" (matching the folders tsrc0, tsrc12, ...) and
    "/h/p/cfg5/p_{tsrc}" -> "/h/p/cfg5/p_" (matching p_0.h5, ...), since left_in_place() counts every name of the
    folder that starts with the given one. A name that starts with the placeholder would match every name of the
    folder: then the path is returned as it is, which matches nothing (such files are found through the manifest's
    HDF5 files, when the job has one).
    """
    if not any("{" + name + "}" in path for name in path_policy.UNIT_PLACEHOLDERS):
        return path
    folder = path_policy.static_folder(path)
    rest = os.path.relpath(os.path.normpath(path), folder) if folder else os.path.normpath(path)
    prefix = rest.split(os.sep)[0].split("{")[0]
    return os.path.join(folder, prefix) if prefix else path


def job_paths(resolved, run_dir: Path, job_folder: str, job_dir: Path, manifest, h5_work_dir) -> JobPaths:
    """Return the JobPaths of one job, from what generate_jobs.py computed for it.

    `resolved` is the job's path_policy.ResolvedJob (every path filled in), `run_dir` its run directory (resolved),
    `job_folder` its folder name in jobs/ and `job_dir` that folder, `manifest` the manifest of its HDF5 files
    (scripts/h5_manifest.py; None for a job without HDF5 check) and `h5_work_dir` the work folder of the check
    (render.h5_work_dir(); ignored without a manifest). Pure: nothing is looked up on disk.
    """
    run_dir = str(run_dir)
    files = {key: os.path.normpath(path) for key, path in resolved.job_files.items()}
    # The data the job writes: every WRITE path of the job (path_policy.job_path_specs()), a relative one taken
    # relative to the run directory, where the job runs.
    outputs = []
    for path_field in path_policy.iter_job_path_fields(resolved.job, resolved.where):
        if path_field.spec.access == path_policy.WRITE:
            path = path_field.value
            path = os.path.normpath(path if os.path.isabs(path) else os.path.join(run_dir, path))
            outputs.append(output_pattern(path))
    h5_outputs = [os.path.normpath(unit["output"]) for unit in manifest["units"]] if manifest else []
    h5_dirs = sorted({os.path.dirname(path) for path in h5_outputs})
    relative_dirs = [os.path.join(run_dir, folder) for folder in resolved.written_relative_dirs]
    work_dir = str(h5_work_dir) if manifest else None
    write_dirs = [
        *resolved.job_file_dirs,
        os.path.abspath(resolved.output_dir),
        run_dir,
        *relative_dirs,
        *resolved.written_absolute_dirs,
        *h5_dirs,
        *([work_dir] if work_dir else []),
    ]
    return JobPaths(
        folder=job_folder,
        job_dir=str(job_dir),
        job_files=files,
        run_dir=run_dir,
        write_dirs=sorted({os.path.normpath(path) for path in write_dirs}),
        runtime_dirs=sorted({run_dir, *relative_dirs, *h5_dirs}),
        outputs=sorted(set(outputs) | set(h5_outputs)),
        h5_outputs=h5_outputs,
        h5_work_dir=work_dir,
    )


@dataclass
class GenerationPlan:
    """What generate_jobs.py records for one generation (plan_generation()).

    generation  the id of the generation, <timestamp>-<pid>: the {timestamp} alone is not unique, since two runs of
                generate_jobs.py can start within the same second (e.g. in a shell loop over several yamls)
    timestamp   its {timestamp}
    records     the records to append, in order (without the final KIND_COMPLETE, see complete_record())
    warnings    messages for stderr: paths that are not recorded (see the module docstring), each line complete
    """

    generation: str
    timestamp: str
    records: list
    warnings: list = field(default_factory=list)


def plan_generation(*, run_package_dir: Path, timestamp: str, yaml_path: Path, homefolder: str,
                    production_home: str, folders_to_create: list, jobs: list, home: Optional[str] = None,
                    pid: Optional[int] = None, now: Optional[datetime] = None) -> GenerationPlan:  # fmt: skip
    """Work out what one development generation records, BEFORE generate_jobs.py creates any folder.

    Args (keyword-only, as most are paths):
        run_package_dir: the quda-laph-run/ folder (generate_jobs.HERE).
        timestamp: the {timestamp} of this run of generate_jobs.py.
        yaml_path: the run_details yaml (recorded resolved).
        homefolder: paths.homefolder, filled in.
        production_home: the production home folder spelled out for this yaml (PRODUCTION_LAYOUT["homefolder"] with
            its account and user), recorded so that the cleanup protects it even if the layout changes later.
        folders_to_create: path_policy.directories_to_create(): the folders generate_jobs.py is about to create.
        jobs: a JobPaths per job of the batch (job_paths()).
        home: the user's home folder (default: $HOME, expanded); pid: the process id in the generation's id
            (default: os.getpid()); now: the time written into the records. For the tests.

    The roots are found by walk_up() from every folder generate_jobs.py creates (made_by generate_jobs) and every
    folder the jobs create when they run (made_by runtime), which is why this must run before any of them exists:
    afterwards nothing tells a new folder from an old one. A root inside another one is dropped (the outer one holds
    it), and of two equal roots the one generate_jobs.py makes wins. Not recorded, with a warning:
      - every path at, inside or above a production home folder (production_relation()): with production false, a
        yaml may still point there, and the production data must never come within reach of the cleanup;
      - a root that is the user's home folder or above it, or shallower than 3 levels (e.g. /p/scratch): such a
        folder can only be new on a system that is not set up yet, and is far too much to delete whole.
    """
    pid = os.getpid() if pid is None else pid
    now = now or datetime.now()
    home = real(home or os.path.expanduser("~"))
    generation = f"{timestamp}-{pid}"
    protected = protected_folders(run_package_dir)
    warnings = []
    untracked = {}  # reason -> [paths], for the warnings at the end

    def record(kind: str, **fields) -> dict:
        """Return a record of this generation: make_record() with its id, timestamp and time, `kind` and `fields`."""
        return make_record(generation, timestamp, kind, now, **fields)

    if production_relation(real(homefolder)) in ("at", "inside"):
        warnings.append(
            f"Warning: paths.homefolder {homefolder} is inside a production home folder, but paths.production is "
            "false: nothing there is recorded for clean_devel_data.py, and these jobs may overwrite production files. "
            "Use a home folder of its own for development runs - see wiki/Devel-data.md."
        )

    # The roots: from the folders generate_jobs.py creates first, so that they win over an equal runtime one.
    candidates = [(folder, MADE_BY_GENERATE) for folder in folders_to_create]
    candidates += [(folder, MADE_BY_RUNTIME) for job in jobs for folder in job.runtime_dirs]
    roots = {}  # real path -> (anchor, made_by)
    for folder, made_by in candidates:
        found = walk_up(folder, protected)
        if found is None:
            continue
        root, anchor = found
        if root not in roots or (made_by == MADE_BY_GENERATE and roots[root][1] == MADE_BY_RUNTIME):
            roots[root] = (anchor, made_by)
    # Drop the roots inside another root: deleting the outer one deletes them. If an inner one is made by
    # generate_jobs.py, so is the outer one (it is created as its parent).
    for root in sorted(roots):
        outer = next((other for other in roots if other != root and is_within(root, other)), None)
        if outer is not None:
            if roots[root][1] == MADE_BY_GENERATE:
                roots[outer] = (roots[outer][0], MADE_BY_GENERATE)
            del roots[root]

    def untracked_reason(path: str, is_root: bool) -> Optional[str]:
        """Return why `path` must not be recorded (the text of the warning), or None if it may be.

        No path at, inside or above this yaml's production home folder; and no root (`is_root`) that is the user's
        home folder or above it, or fewer than 3 levels below / (see the rules in the docstring above).
        """
        relation = production_relation(path, [production_home])
        if relation is not None:
            return f"{relation} a production home folder"
        if is_root and is_within(home, path):
            return "your home folder or a folder above it"
        if is_root and depth(path) < 3:
            return "a folder so close to / that it is far too much to delete"
        return None

    records = [
        record(KIND_GENERATION, path=real(yaml_path), homefolder=real(homefolder),
               production_home=os.path.normpath(production_home), user=_login(), host=socket.gethostname()),
    ]  # fmt: skip
    for root in sorted(roots):
        reason = untracked_reason(root, is_root=True)
        if reason:
            untracked.setdefault(reason, []).append(root)
            continue
        anchor, made_by = roots[root]
        records.append(record(KIND_ROOT, path=root, anchor=anchor, made_by=made_by))

    def add(kind: str, path: str, **fields) -> None:
        """Append a record of a path of a job, unless that path is near a production home (then warn)."""
        path_real = real(path)
        reason = untracked_reason(path_real, is_root=False)
        if reason:
            untracked.setdefault(reason, []).append(path_real)
            return
        records.append(record(kind, path=path_real, **fields))

    for job in jobs:
        add(KIND_JOB_FOLDER, job.job_dir, job=job.folder)
        for key, path in job.job_files.items():
            if key == "run_log_stub":
                add(KIND_RUN_LOG_STUB, path, job=job.folder, spelled=path)
            else:
                add(KIND_JOB_FILE, path, job=job.folder, key=key, spelled=path)
        add(KIND_RUN_DIR, job.run_dir, job=job.folder)
        if job.h5_work_dir:
            add(KIND_H5_WORK_DIR, job.h5_work_dir, job=job.folder)
        h5_outputs = set(job.h5_outputs)
        for path in job.outputs:
            add(KIND_OUTPUT, path, job=job.folder, h5=path in h5_outputs)
    for path in sorted({real(path) for job in jobs for path in job.write_dirs}):
        add(KIND_WRITES, path)

    for reason, paths in untracked.items():
        unique = sorted(set(paths))
        shown = ", ".join(unique[:3]) + (f" and {len(unique) - 3} more" if len(unique) > 3 else "")
        warnings.append(f"Warning: not recorded for clean_devel_data.py ({reason}): {shown}")
    return GenerationPlan(generation=generation, timestamp=timestamp, records=records, warnings=warnings)


def complete_record(plan: GenerationPlan, now: Optional[datetime] = None) -> dict:
    """Return the record that closes a generation: appended once every file of it was written.

    A generation without it was interrupted (an error or Ctrl-C after its records were written): its folders may
    or may not exist, which the cleanup finds out when it looks at them.
    """
    return make_record(plan.generation, plan.timestamp, KIND_COMPLETE, now)


def _login() -> str:
    """Return the login name of the user (getpass.getuser(): $LOGNAME, $USER, ... or the password database)."""
    try:
        return getpass.getuser()
    except Exception:  # noqa: BLE001 - an unusual environment without a login name: record none
        return ""


# =================================================================================================================
# Reading the ledger back: generations ("entries") and what their jobs left behind
# =================================================================================================================

# The kinds of record that name a path of the generation (everything but the first, last and deletion records).
PATH_KINDS = (KIND_ROOT, KIND_WRITES, KIND_JOB_FOLDER, KIND_JOB_FILE, KIND_RUN_LOG_STUB, KIND_RUN_DIR,
              KIND_H5_WORK_DIR, KIND_OUTPUT)  # fmt: skip


# eq=False: entries compare by identity (each generation is one Entry object), not field by field.
@dataclass(eq=False)
class Entry:
    """One generation, as read back from the ledger (read_entries()).

    generation  its id, <timestamp>-<pid>; timestamp: its {timestamp}
    yaml, homefolder, production_home, user   from its KIND_GENERATION record ("" if that record is missing)
    complete    whether its KIND_COMPLETE record is there (False: interrupted)
    records     its records, except the deletion records, in file order
    done        the paths it recorded (or that were found for it) which are deleted or gone already
    ran_before  whether an earlier cleanup deleted a file that only exists once a job of it ran (a run log, its .out):
                the evidence ran() looks for, kept after the files themselves are gone
    found       what its submitted jobs wrote, found by discover_submissions() (filled in later)
    """

    generation: str
    timestamp: str
    yaml: str = ""
    homefolder: str = ""
    production_home: str = ""
    user: str = ""
    complete: bool = False
    records: list = field(default_factory=list)
    done: set = field(default_factory=set)
    ran_before: bool = False
    found: list = field(default_factory=list)

    def of_kind(self, *kinds: str) -> list:
        """Return the records of the given kinds, in file order."""
        return [record for record in self.records if record["kind"] in kinds]

    def jobs(self) -> list:
        """Return the names (job folders) of its jobs, in file order."""
        return list(dict.fromkeys(record["job"] for record in self.of_kind(KIND_JOB_FOLDER)))

    def recorded_paths(self) -> set:
        """Return every path it recorded or that was found for it: what makes it a user of a folder (plan_deletion())."""
        return {record["path"] for record in self.of_kind(*PATH_KINDS)} | {item.path for item in self.found}


def read_entries(records: list) -> dict:
    """Group the records of the ledger by generation; return {generation id: Entry}, in the order of the ledger.

    KIND_DELETED and KIND_GONE records mark a path of their generation as done; they are not kept in `records`. A
    KIND_DELETED record of a file that only a job that ran writes (EVIDENCE_KINDS, or its .out) sets `ran_before`.
    """
    entries = {}
    for record in records:
        generation = record["generation"]
        entry = entries.get(generation)
        if entry is None:
            entry = entries[generation] = Entry(generation=generation, timestamp=str(record.get("timestamp", "")))
        kind = record["kind"]
        if kind in (KIND_DELETED, KIND_GONE):
            entry.done.add(record.get("path", ""))
            if kind == KIND_DELETED and (
                record.get("target_kind") in EVIDENCE_KINDS or record.get("key") == "slurm_out_file"
            ):
                entry.ran_before = True
            continue
        if kind == KIND_GENERATION:
            entry.yaml = record.get("path", "")
            entry.homefolder = record.get("homefolder", "")
            entry.production_home = record.get("production_home", "")
            entry.user = record.get("user", "")
        elif kind == KIND_COMPLETE:
            entry.complete = True
        entry.records.append(record)
    return entries


@dataclass
class FoundItem:
    """A file that a submitted job of a generation wrote outside the generation's records (discover_submissions()).

    path    the file (real path); kind: "run_log", "run_log_copy", "most_recent_run_log", "analysis_pdf" or
            "gpu_log"; job: the job's folder name; job_id: the SLURM job id
    """

    path: str
    kind: str
    job: str
    job_id: str


# The kinds of FoundItem that only exist once a job ran (or at least was submitted): the evidence of ran().
EVIDENCE_KINDS = ("run_log", "run_log_copy", "most_recent_run_log", "analysis_pdf", "gpu_log")

# A run log's name after its stub and "_": time_<YYYYmmdd_HHMMSS>_jobid_<id>.log (submit_job.sh.jinja,
# scripts/run_log.sh). It is also the whole name of its copy in quda-laph-run/run_logs/.
RUN_LOG_TAIL_RE = re.compile(r"time_(" + path_policy.TIMESTAMP_RE.pattern + r")_jobid_(\d+)\.log")
# The line of a run log that names the run log itself ("This file   : <path>"), and the {timestamp} of the
# generation in its header (render.py:render_run_log_info(): "Generated   : ... {timestamp} = <timestamp>)").
THIS_FILE_PREFIX = "This file   : "
GENERATION_TIMESTAMP_RE = re.compile(r"\{timestamp\} = (" + path_policy.TIMESTAMP_RE.pattern + r")\)")
# The labels of the line that names the job's SLURM script: in the header the submit script writes
# (render.py:render_run_log_info(), padded with spaces), and in the shorter one of scripts/run_log.sh.
SLURM_SCRIPT_LABELS = ("SLURM job script (slurm_job_file)", "Script path")


def _read_text(path: str) -> Optional[str]:
    """Return the text of a file, or None if it cannot be read. errors="replace": a bad byte never stops it."""
    try:
        with open(path, errors="replace") as handle:
            return handle.read()
    except OSError:
        return None


def _this_file(text: str) -> Optional[str]:
    """Return the path a run log (or its copy) names on its "This file   : " line, or None if it has none."""
    for line in text.splitlines():
        if line.startswith(THIS_FILE_PREFIX):
            return line[len(THIS_FILE_PREFIX) :]
    return None


def run_log_matches(text: str, slurm_job_file: str, timestamp: str) -> bool:
    """Return True if the run log `text` belongs to the job whose SLURM script is `slurm_job_file`, generated at
    `timestamp`.

    The run log must name the SLURM script on one of its lines ("SLURM job script (slurm_job_file)   : <path>" in the
    header of the submit script, "Script path : <path>" in the shorter one scripts/run_log.sh writes for a job
    submitted with sbatch directly). If it also names the {timestamp} of its generation (the header of the submit
    script does), that must be `timestamp`: a SLURM script whose path has no {timestamp} (allowed outside production)
    is shared by the generations that wrote it, and the timestamp tells their run logs apart. Plain string
    comparisons: no character of a path is taken as a pattern.
    """
    lines = text.splitlines()
    names_script = any(line.endswith(" : " + slurm_job_file) and line.startswith(SLURM_SCRIPT_LABELS) for line in lines)
    if not names_script:
        return False
    match = GENERATION_TIMESTAMP_RE.search(text)
    return match is None or match.group(1) == timestamp


def discover_submissions(entries: dict, run_package_dir: Path) -> None:
    """Find, for every entry, the files its submitted jobs wrote outside its records; store them in `entry.found`.

    The jobs of a generation write files whose names hold their SLURM job id, which is only known once they are
    submitted: their run logs (<run_log_stub>_time_<ts>_jobid_<id>.log), the copies of those in
    quda-laph-run/run_logs/ (time_<ts>_jobid_<id>.log) and as quda-laph-run/most_recent_run_log.log, the PDFs of the
    perambulator analysis (quda-laph-run/run_analysis/<id>_<HDF5 file name without .h5>.pdf) and the GPU log
    (<run dir>/gpu_usage_<id>.csv). They are found here, by their content, rather than recorded at submission: so the
    job's submit script stays as it is (production jobs use the same template), and jobs submitted by hand, with
    sbatch directly, or whose run log scripts/run_log.sh had to start itself, are found all the same.

    How: every run log in the folder of a job's run-log stub, and every copy in run_logs/ (whose "This file" line names
    a run log in such a folder: the copy is found even when the run log itself was purged), is read, and given to
    the jobs whose SLURM script and {timestamp} it names (run_log_matches()). The other files then follow from the job
    ids. Only files that exist are found; everything is compared as plain strings, never as patterns.
    """
    # The jobs of every entry, grouped by the folder of their run-log stub: (entry, job folder name, stub's file-name
    # prefix "<stub name>_", the SLURM script as written).
    by_stub_dir = {}
    for entry in entries.values():
        entry.found = []
        slurm_scripts = {r["job"]: r.get("spelled", "") for r in entry.of_kind(KIND_JOB_FILE)
                         if r.get("key") == "slurm_job_file"}  # fmt: skip
        for record in entry.of_kind(KIND_RUN_LOG_STUB):
            spelled = record.get("spelled", record["path"])
            folder, name = os.path.split(spelled)
            by_stub_dir.setdefault(folder, []).append(
                (entry, record["job"], name + "_", slurm_scripts.get(record["job"], ""))
            )

    # Every run log (by its path as the run log spells it) -> [(entry, job, job id)], and its copies.
    owners = {}
    copies = {}

    def assign(run_log: str, text: str, job_id: str) -> None:
        """Give the run log at `run_log` (its content `text`, of the job `job_id`) to every job it belongs to.

        A job owns the run log when the log lies in the folder of the job's run-log stub, its name is the stub's name
        followed by "_time_<ts>_jobid_<id>.log", and its text names the job's SLURM script and {timestamp}
        (run_log_matches()). The owners are collected in `owners`, each (entry, job, job id) once.
        """
        folder, name = os.path.split(run_log)
        for entry, job, prefix, slurm_script in by_stub_dir.get(folder, []):
            if not name.startswith(prefix) or not RUN_LOG_TAIL_RE.fullmatch(name[len(prefix) :]):
                continue
            if slurm_script and run_log_matches(text, slurm_script, entry.timestamp):
                owners.setdefault(run_log, [])
                if (entry, job, job_id) not in owners[run_log]:
                    owners[run_log].append((entry, job, job_id))

    for folder, jobs in by_stub_dir.items():
        try:
            names = sorted(os.listdir(folder))
        except OSError:  # the folder is gone (purged, deleted) or cannot be read: nothing to find there
            continue
        prefixes = {prefix for _, _, prefix, _ in jobs}
        for name in names:
            for prefix in prefixes:
                tail = name[len(prefix) :] if name.startswith(prefix) else ""
                match = RUN_LOG_TAIL_RE.fullmatch(tail)
                if match:
                    run_log = os.path.join(folder, name)
                    text = _read_text(run_log)
                    if text is not None:
                        assign(run_log, text, match.group(2))
    # The copies in run_logs/: by the run log they name.
    copies_dir = repo_paths.local_run_logs_dir(run_package_dir)
    try:
        copy_names = sorted(os.listdir(copies_dir))
    except OSError:
        copy_names = []
    for name in copy_names:
        match = RUN_LOG_TAIL_RE.fullmatch(name)
        path = os.path.join(copies_dir, name)
        if not match or not os.path.isfile(path) or os.path.islink(path):
            continue
        text = _read_text(path)
        named = _this_file(text) if text else None
        if named is None:
            continue
        assign(named, text, match.group(2))  # a run log already found keeps its owners; a purged one gets them here
        copies.setdefault(named, []).append(path)
    # The copy of the newest run log, if it is a regular file (not a link of older code) naming one of these.
    most_recent = str(repo_paths.most_recent_run_log_path(run_package_dir))
    most_recent_names = None
    if os.path.isfile(most_recent) and not os.path.islink(most_recent):
        text = _read_text(most_recent)
        most_recent_names = _this_file(text) if text else None

    analysis_dir = Path(run_package_dir) / RUN_ANALYSIS_DIRNAME
    for run_log, owned_by in sorted(owners.items()):
        for entry, job, job_id in owned_by:
            if os.path.lexists(run_log):
                entry.found.append(FoundItem(real(run_log), "run_log", job, job_id))
            for path in copies.get(run_log, []):
                entry.found.append(FoundItem(real(path), "run_log_copy", job, job_id))
            if most_recent_names == run_log:
                entry.found.append(FoundItem(real(most_recent), "most_recent_run_log", job, job_id))
            # The PDFs of the analysis: exactly <job id>_<name of an HDF5 file of this job, without .h5>.pdf (see
            # analyze_perambulators.py), not every <job id>_*.pdf: the same job id may belong to a job of another
            # cluster that uses the same repository.
            for record in entry.of_kind(KIND_OUTPUT):
                if record["job"] == job and record.get("h5"):
                    pdf = analysis_dir / f"{job_id}_{Path(record['path']).stem}.pdf"
                    if pdf.is_file():
                        entry.found.append(FoundItem(real(pdf), "analysis_pdf", job, job_id))
            for record in entry.of_kind(KIND_RUN_DIR):
                if record["job"] == job:
                    gpu_log = Path(record["path"]) / f"gpu_usage_{job_id}.csv"
                    if gpu_log.is_file():
                        entry.found.append(FoundItem(real(gpu_log), "gpu_log", job, job_id))


# =================================================================================================================
# Deciding what may be deleted
# =================================================================================================================

# What a target is: the kinds of record (or of FoundItem) that are deleted, and whether they are folders.
TARGET_KINDS = (KIND_ROOT, KIND_JOB_FOLDER, KIND_JOB_FILE, KIND_H5_WORK_DIR)
FOLDER_KINDS = (KIND_ROOT, KIND_JOB_FOLDER, KIND_H5_WORK_DIR)

# The entry points of a job: deleted first, so that the job can no longer be submitted while its data is deleted.
ENTRY_POINT_KEYS = ("submit_script_file",)


@dataclass
class Target:
    """One path the cleanup may delete: a root or an item of one or more selected generations.

    path         its real path, as recorded (or found)
    kind         KIND_ROOT, KIND_JOB_FOLDER, KIND_JOB_FILE, KIND_H5_WORK_DIR, or the kind of a FoundItem
    is_folder    whether it is a folder (deleted with shutil.rmtree()) or a file
    owners       the generations that recorded (or found) it
    anchor       the existing parent of a root at generation time (see walk_up()), else None
    made_by      MADE_BY_GENERATE or MADE_BY_RUNTIME for a root, else None
    key          the yaml key of a job file (e.g. "submit_script_file"), else None
    """

    path: str
    kind: str
    is_folder: bool
    owners: set = field(default_factory=set)
    anchor: Optional[str] = None
    made_by: Optional[str] = None
    key: Optional[str] = None


def pending_targets(entry: Entry) -> list:
    """Return the targets of one entry that are not deleted (or gone) yet: its roots, then its items.

    A path several of its records name (e.g. two job files at one path) is one target.
    """
    targets = {}
    for record in entry.of_kind(*TARGET_KINDS):
        path = record["path"]
        if path in entry.done or path in targets:
            continue
        targets[path] = Target(path=path, kind=record["kind"], is_folder=record["kind"] in FOLDER_KINDS,
                               owners={entry.generation}, anchor=record.get("anchor"),
                               made_by=record.get("made_by"), key=record.get("key"))  # fmt: skip
    for item in entry.found:
        if item.path not in entry.done and item.path not in targets:
            targets[item.path] = Target(path=item.path, kind=item.kind, is_folder=False, owners={entry.generation})
    # Roots first: they are what decides the most (and what holds the most data).
    return sorted(targets.values(), key=lambda target: (target.kind != KIND_ROOT, target.path))


def is_live(entry: Entry) -> bool:
    """Return True while an entry still has something to delete (a pending target)."""
    return bool(pending_targets(entry))


def ran(entry: Entry) -> bool:
    """Return True if a job of the entry is known to have run: a run log of it was found, or one of its SLURM
    outputs (.out, written by SLURM when a job starts) exists, or an earlier cleanup deleted such a file
    (`entry.ran_before`). The evidence that its runtime roots are its own."""
    if entry.ran_before or any(item.kind == "run_log" for item in entry.found):
        return True
    return any(os.path.lexists(record["path"]) for record in entry.of_kind(KIND_JOB_FILE)
               if record.get("key") == "slurm_out_file")  # fmt: skip


@dataclass
class Decision:
    """What plan_deletion() decided for one target.

    action   "delete" (it goes), "covered" (it goes with the target named by `inside`, a root of the selection),
             "kept" (it stays, for `reason`), "disowned" (a folder the jobs of its generation would have created
             when they ran, but none of them is known to have run: someone else made it, so it is left alone and
             only recorded as done), or - for a target that does not exist - "gone" (it was deleted, e.g. purged by
             the scratch file system: only recorded as such) or "unreachable" (its file system is not there, e.g. on
             a laptop: nothing is done, see missing_state())
    users    for a kept target: the live generations, not selected, that have something inside it
    """

    target: Target
    action: str
    reason: str = ""
    inside: Optional[str] = None
    users: list = field(default_factory=list)


@dataclass
class DeletionPlan:
    """The outcome of plan_deletion(): every target of the selection, decided.

    selected   the ids of the selected generations, in ledger order
    decisions  one Decision per target (roots first)
    job_ids    the SLURM job ids found for the selection (for the queue check)
    outputs    the outputs (data, HDF5 files) of the selection, to report those left in place
    """

    selected: list
    decisions: list
    job_ids: set
    outputs: list

    def of_action(self, action: str) -> list:
        """Return the decisions whose action is `action` (e.g. "delete", "kept"; see Decision), in plan order."""
        return [decision for decision in self.decisions if decision.action == action]

    def kept_users(self) -> list:
        """Return the ids of the generations whose selection would free the kept targets, in order."""
        return list(dict.fromkeys(user for decision in self.of_action("kept") for user in decision.users))


def plan_deletion(entries: dict, selected) -> DeletionPlan:
    """Decide, for every pending target of the `selected` generations, whether it is deleted or kept.

    The rule (the "two tiers" of the module docstring): a target is deleted only if every LIVE generation (is_live())
    with a path equal to it or inside it (Entry.recorded_paths(): its records and the files found for it) is
    selected. A generation's own items - job folders, job files with its {timestamp}, run logs - have no other user,
    so they always go with it; a root that later generations reuse stays until they are selected too, and its users
    are named. A root the jobs create when they run (MADE_BY_RUNTIME) is only deleted if a job of one of its selected
    owners is known to have run (ran()); otherwise the folder, if it exists, was made by someone else: it is
    "disowned", i.e. left alone and only recorded as done, so that the generation can be forgotten all the same.

    A target that does not exist is decided first, whoever uses it: "gone" or "unreachable" (missing_state()).
    Nothing is deleted for it, and a gone one is only recorded as done for the selected generations, so that e.g. the
    run directory of a generation whose jobs were never submitted does not keep it in the list for ever.
    Targets inside a deleted root are "covered": they go with it, and are not deleted on their own.
    Expects discover_submissions() to have filled in `entry.found`.
    """
    selected = [generation for generation in entries if generation in set(selected)]
    selected_set = set(selected)
    live = {generation: entry for generation, entry in entries.items() if is_live(entry)}
    paths_of = {generation: entry.recorded_paths() for generation, entry in live.items()}

    targets = {}  # path -> Target, merged over the selected generations that share it
    for generation in selected:
        for target in pending_targets(entries[generation]):
            if target.path in targets:
                targets[target.path].owners |= target.owners
            else:
                targets[target.path] = target

    decisions = []
    for target in targets.values():
        if not os.path.lexists(target.path):
            decisions.append(Decision(target, missing_state(target)))
            continue
        users = sorted(
            (generation for generation, paths in paths_of.items()
             if any(is_within(path, target.path) for path in paths)),
            key=list(entries).index,
        )  # fmt: skip
        blocking = [generation for generation in users if generation not in selected_set]
        if blocking:
            decisions.append(Decision(target, "kept", reason="still used by other generations", users=blocking))
        elif target.made_by == MADE_BY_RUNTIME and not any(ran(entries[g]) for g in target.owners):
            decisions.append(Decision(target, "disowned", reason="no job of its generation is known to have run, so "
                                                                 "it was not created by it"))  # fmt: skip
        else:
            decisions.append(Decision(target, "delete"))
    # A target inside another one that is deleted goes with it.
    deleted_folders = [d.target.path for d in decisions if d.action == "delete" and d.target.is_folder]
    for decision in decisions:
        if decision.action != "delete":
            continue
        outer = next((folder for folder in deleted_folders
                      if folder != decision.target.path and is_within(decision.target.path, folder)), None)  # fmt: skip
        if outer is not None:
            decision.action, decision.inside = "covered", outer

    job_ids = {item.job_id for generation in selected for item in entries[generation].found}
    outputs = [record["path"] for generation in selected for record in entries[generation].of_kind(KIND_OUTPUT)]
    return DeletionPlan(selected=selected, decisions=decisions, job_ids=job_ids, outputs=sorted(set(outputs)))


# =================================================================================================================
# Looking at the targets: size, owner, safety
# =================================================================================================================


@dataclass
class Measure:
    """What measure() found in a target.

    exists     whether the target exists (os.lstat())
    size       bytes of its files (each file counted once, also with several hard links)
    files      number of entries that are not folders (files and symbolic links)
    foreign    up to FOREIGN_SHOWN entries owned by another user (os.lstat().st_uid), and foreign_count all of them
    newest     the newest modification time (st_mtime, seconds since 1970) of any entry, or None
    top        the names of the entries directly inside a folder target (sorted), for the overview
    error      a message if the target could not be looked at completely
    """

    exists: bool
    size: int = 0
    files: int = 0
    foreign: list = field(default_factory=list)
    foreign_count: int = 0
    newest: Optional[float] = None
    top: list = field(default_factory=list)
    error: str = ""


FOREIGN_SHOWN = 5


def measure(path: str, uid: Optional[int] = None) -> Measure:
    """Return the size, the number of files and the foreign entries of a target, without following any link.

    os.walk(followlinks=False) visits every folder below `path`; every entry is looked at with os.lstat(), which
    describes a symbolic link itself rather than what it points to (so a link to elsewhere counts as one small
    file, and nothing outside the target is counted or deleted). A file with several hard links is counted once
    (by its device and inode numbers). `uid` is the user the entries should belong to (default: os.getuid()).
    """
    uid = os.getuid() if uid is None else uid
    try:
        top_stat = os.lstat(path)
    except FileNotFoundError:
        return Measure(exists=False)
    except OSError as err:
        return Measure(exists=True, error=f"cannot look at it: {err.strerror or err}")
    result = Measure(exists=True)
    seen_inodes = set()

    def look(entry_path: str, info: os.stat_result) -> None:
        """Add one entry, `entry_path` with its os.lstat() result `info`, to `result`.

        An entry of another user is counted as foreign (the first FOREIGN_SHOWN are listed); the newest modification
        time is kept. Every entry but a folder counts as a file; the size of a regular file or a link is added once
        per inode, so that a file with several hard links adds its size only once.
        """
        if info.st_uid != uid:
            result.foreign_count += 1
            if len(result.foreign) < FOREIGN_SHOWN:
                result.foreign.append(entry_path)
        if result.newest is None or info.st_mtime > result.newest:
            result.newest = info.st_mtime
        if stat.S_ISDIR(info.st_mode):
            return
        result.files += 1
        if info.st_nlink > 1:
            if (info.st_dev, info.st_ino) in seen_inodes:
                return
            seen_inodes.add((info.st_dev, info.st_ino))
        if stat.S_ISREG(info.st_mode) or stat.S_ISLNK(info.st_mode):
            result.size += info.st_size

    look(path, top_stat)
    if not stat.S_ISDIR(top_stat.st_mode):
        return result
    try:
        result.top = sorted(os.listdir(path))
    except OSError as err:
        result.error = f"cannot list it: {err.strerror or err}"

    def on_error(err: OSError) -> None:
        """The error handler of os.walk(): keep the first folder that cannot be listed in result.error; walk on."""
        result.error = result.error or f"cannot list {err.filename}: {err.strerror or err}"

    for folder, folder_names, file_names in os.walk(path, followlinks=False, onerror=on_error):
        for name in folder_names + file_names:
            entry_path = os.path.join(folder, name)
            try:
                look(entry_path, os.lstat(entry_path))
            except OSError as err:
                result.error = result.error or f"cannot look at {entry_path}: {err.strerror or err}"
    return result


def check_target(target: Target, run_package_dir: Path, production_homes=(), home: Optional[str] = None,
                 measured: Optional[Measure] = None) -> Optional[str]:  # fmt: skip
    """Return why `target` may not be deleted, or None if it may. Called for every target, right before deleting it.

    Refused:
      - a path that is not absolute, or fewer than 3 levels below / (e.g. /p/scratch);
      - a path whose real path is not the recorded one any more: a folder on the way was replaced by a symbolic link
        (or a link by another one), so deleting it would delete something else than was recorded;
      - a path at, inside or above a production home folder (production_relation(), with the production homes
        recorded with the generations as `production_homes`);
      - the folders of the repository (protected_folders()) or a folder containing one, anything inside devel_data/,
        and the user's home folder (`home`, default $HOME) or a folder above it;
      - a folder target that is not a folder (e.g. a symbolic link now), a file target that is a folder;
      - a target with entries owned by another user (`measured`, from measure()): the scratch file systems are
        group-writable, so a colleague's files may be inside a folder a development run created.
    """
    path = target.path
    if not os.path.isabs(path) or depth(path) < 3:
        return "too close to / (fewer than 3 folder levels)"
    if real(path) != os.path.normpath(path):
        return f"its path now leads to {real(path)} (a symbolic link on the way changed)"
    relation = production_relation(path, production_homes)
    if relation is not None:
        return f"{relation} a production home folder"
    devel_dir = real(devel_data_dir(run_package_dir))
    if is_within(path, devel_dir):
        return "inside devel_data/, the record of the cleanup itself"
    for folder in protected_folders(run_package_dir):
        if is_within(folder, path):
            return f"it is or contains {folder}, a folder of the repository"
    home = real(home or os.path.expanduser("~"))
    if is_within(home, path):
        return "it is your home folder or contains it"
    try:
        info = os.lstat(path)
    except OSError:
        return None  # gone: nothing will be deleted (see execute())
    if target.is_folder and not stat.S_ISDIR(info.st_mode):
        return "it should be a folder, but is not (a symbolic link or a file now)"
    if not target.is_folder and stat.S_ISDIR(info.st_mode):
        return "it should be a file, but is a folder"
    if measured is not None and measured.foreign_count:
        more = f" and {measured.foreign_count - len(measured.foreign)} more" if measured.foreign_count > len(
            measured.foreign) else ""  # fmt: skip
        return f"it holds files of another user: {', '.join(measured.foreign)}{more}"
    return None


def missing_state(target: Target) -> str:
    """Return "gone" or "unreachable" for a target that does not exist.

    "gone": it was deleted, e.g. purged by the scratch file system, or by hand. Then the file system it was on is
    there: its anchor (the existing parent of a root at generation time) still exists, or the nearest existing folder
    of its path is at least 2 levels deep (e.g. /p/scratch). "unreachable": the file system is not there at all, e.g.
    on a laptop that does not mount /p/scratch: the nearest existing folder is / (or one level below), and nothing may
    be concluded - the target is neither deleted nor recorded as gone.
    """
    if target.anchor and os.path.isdir(target.anchor):
        return "gone"
    folder = os.path.dirname(target.path)
    while folder != os.path.dirname(folder) and lstat_state(folder) != EXISTS:
        folder = os.path.dirname(folder)
    return "gone" if depth(folder) >= 2 else "unreachable"


# =================================================================================================================
# The SLURM queue
# =================================================================================================================


class QueueCheckError(RuntimeError):
    """The queue could not be checked: squeue is missing or failed. The message is one line, for the user."""


@dataclass
class QueuedJob:
    """A job of the user in the SLURM queue (pending or running): its id, working directory and command."""

    job_id: str
    work_dir: str
    command: str


def queued_jobs(squeue: str = "squeue", user: Optional[str] = None) -> list:
    """Return the user's jobs in the queue, as QueuedJob, from `squeue -h -u <user> -o '%i|%Z|%o'`.

    -h leaves out the header line, -u selects the user's jobs, and the format prints for each job its id (%i), its
    working directory (%Z; the run directory for jobs of quda-laph-run) and its command (%o; the SLURM script sbatch was
    given), separated by "|". Raises QueueCheckError if squeue cannot be run or fails (e.g. on a laptop).
    """
    user = user or _login()
    try:
        result = subprocess.run([squeue, "-h", "-u", user, "-o", "%i|%Z|%o"], capture_output=True, text=True,
                                timeout=120)  # fmt: skip
    except (OSError, subprocess.SubprocessError) as err:
        raise QueueCheckError(f"cannot run {squeue}: {err}") from err
    if result.returncode != 0:
        raise QueueCheckError(f"{squeue} failed (exit {result.returncode}): {result.stderr.strip()}")
    jobs = []
    for line in result.stdout.splitlines():
        parts = line.strip().split("|", 2)
        if len(parts) == 3 and parts[0]:
            jobs.append(QueuedJob(*parts))
    return jobs


def queue_conflicts(jobs: list, job_ids, folders) -> list:
    """Return a message per queued job that the deletion of `folders` would break.

    A job conflicts if its id is one of `job_ids` (the jobs found for the selection; for an array job, %i prints
    <id>_<index>, so the part before "_" counts too), or if its working directory or its script is one of `folders`
    (the paths about to be deleted, files included) or lies inside one: this also catches jobs the ledger knows
    nothing of, e.g. submitted with sbatch directly. The job would otherwise run (or go on running) in a deleted folder, or create it again.
    The script is the command squeue shows; its first word is checked too, in case arguments follow it.
    """
    conflicts = []
    for job in jobs:
        reasons = []
        if job.job_id in job_ids or job.job_id.split("_")[0] in job_ids:
            reasons.append("it is a job of the selection")
        command_words = job.command.split()
        checked = [("its working directory", job.work_dir), ("its script", job.command)]
        if command_words and command_words[0] != job.command:
            checked.append(("its script", command_words[0]))
        for label, value in checked:
            if not value or not os.path.isabs(value):
                continue
            hit = next((folder for folder in folders if is_within(real(value), folder)), None)
            if hit:
                reasons.append(f"{label} {value} is in {hit}")
                break
        if reasons:
            conflicts.append(f"job {job.job_id}: " + "; ".join(reasons))
    return conflicts


# =================================================================================================================
# Deleting, and the deletion log
# =================================================================================================================


def format_size(size: int) -> str:
    """Return a size in bytes as text with a decimal unit (1 GB = 1e9 bytes, as generate_jobs.py prints sizes)."""
    for unit, factor in (("TB", 1e12), ("GB", 1e9), ("MB", 1e6), ("kB", 1e3)):
        if size >= factor:
            return f"{size / factor:.2f} {unit}"
    return f"{size} B"


def remove(path: str, is_folder: bool) -> list:
    """Delete one target; return the messages of what could not be deleted ([] on success).

    A folder goes with shutil.rmtree(), which deletes everything below it and never follows a symbolic link (a link
    inside the folder is deleted, not what it points to). It stops at nothing: every entry that cannot be deleted is
    reported through the error handler and the rest is deleted all the same. Python 3.12 renamed the handler's
    argument from onerror to onexc (with an exception instead of sys.exc_info()); the right one is chosen. A file or a
    link is deleted with os.unlink().
    """
    errors = []
    if not is_folder:
        try:
            os.unlink(path)
        except FileNotFoundError:
            pass
        except OSError as err:
            errors.append(f"{path}: {err.strerror or err}")
        return errors

    def handle(_function, failed_path, exc) -> None:
        """The error handler of shutil.rmtree(): note that `failed_path` could not be deleted, and let rmtree go on.

        `_function` is the os function that failed (unused). An entry that is already gone is not a failure.
        """
        # onexc passes the exception, onerror the tuple of sys.exc_info(): (type, value, traceback).
        err = exc if isinstance(exc, BaseException) else exc[1]
        if not isinstance(err, FileNotFoundError):  # something already gone is not a failure
            errors.append(f"{failed_path}: {getattr(err, 'strerror', None) or err}")

    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=handle)
    else:
        shutil.rmtree(path, onerror=handle)
    return errors


class DeletionLog:
    """The deletion log of one run of clean_devel_data.py: devel_data/deletion_logs/deletion_<YYYYmmdd_HHMMSS>.log.

    It is written line by line while the deletion runs (each line flushed at once), so that even a run that stops
    half-way (an error, Ctrl-C) leaves the record of what it deleted. Created by open(), only once something is about
    to be deleted. Plain text, for people: a header, one line per target, the outputs left in place, the totals.
    """

    def __init__(self, run_package_dir: Path, now: Optional[datetime] = None):
        """Create the log file in devel_data/deletion_logs/ of `run_package_dir`, and keep it open for writing.

        Its name holds `now` (default: the current time); if a log of that name exists, "_2", "_3", ... is added.
        """
        now = now or datetime.now()
        folder = deletion_logs_dir(run_package_dir)
        folder.mkdir(parents=True, exist_ok=True)
        name = f"deletion_{now.strftime(path_policy.TIMESTAMP_FORMAT)}"
        path = folder / f"{name}.log"
        number = 1
        while path.exists():  # two cleanups within one second: keep both logs
            number += 1
            path = folder / f"{name}_{number}.log"
        self.path = path
        # "x": create the file, never overwrite one (the loop above found a free name).
        self.handle = open(path, "x")
        self.deleted_size = 0
        self.deleted_files = 0
        self.counts = {}

    def write(self, line: str = "") -> None:
        """Append `line` (default: an empty line) to the log, flushed to disk at once."""
        self.handle.write(line + "\n")
        self.handle.flush()

    def target(self, status: str, target: Target, measured: Optional[Measure] = None, note: str = "") -> None:
        """Write the line of one target: its status, kind, size, files and path (and a note, e.g. a reason)."""
        self.counts[status] = self.counts.get(status, 0) + 1
        size = files = ""
        if measured is not None and measured.exists:
            size, files = format_size(measured.size), f"{measured.files} file(s)"
            if status == "deleted":
                self.deleted_size += measured.size
                self.deleted_files += measured.files
        kind = "folder" if target.is_folder else "file"
        line = f"  {status:<11} {target.kind:<19} {kind:<6} {size:>10} {files:>14}  {target.path}"
        self.write(line + (f"  ({note})" if note else ""))

    def close(self) -> None:
        """Close the log file."""
        self.handle.close()


def deletion_records(plan: DeletionPlan, decision: Decision, status: str, log_name: str, entries: dict,
                     now: Optional[datetime] = None) -> list:  # fmt: skip
    """Return the ledger records that mark a handled target as done, for every selected generation it concerns.

    `status` is KIND_DELETED or KIND_GONE. The records name the target for each of its owners, and every recorded path
    of the selected generations inside it (a root takes their job files, outputs, ... with it), so that later runs see
    them as done without looking at them again. A disowned folder (see Decision) is someone else's: only its own path
    is recorded, nothing inside it. The record of the target itself also holds its kind ("target_kind") and yaml key,
    which tell read_entries() whether a job of the generation ran.
    """
    records = []
    folder = decision.target.path
    for generation in plan.selected:
        entry = entries[generation]
        paths = {record["path"] for record in entry.of_kind(*PATH_KINDS)} | {item.path for item in entry.found}
        for path in sorted(paths):
            if path in entry.done:
                continue
            inside = decision.target.is_folder and decision.action != "disowned" and is_within(path, folder)
            if path == folder or inside:
                fields = {"path": path, "log": log_name}
                if path == folder:
                    fields["target_kind"] = decision.target.kind
                    if decision.target.key:
                        fields["key"] = decision.target.key
                else:
                    fields["with"] = folder
                records.append(make_record(generation, entry.timestamp, status, now, **fields))
                entry.done.add(path)
    return records


def left_in_place(outputs: list, removed_folders: list, limit: int = 20) -> tuple:
    """Return (paths, count): the outputs (data files, stubs, HDF5 files) of the selection that still exist on disk
    outside the folders of `removed_folders` (those deleted or gone, and the roots still to be deleted later), at most
    `limit` of them, and how many there are in all.

    An output in a folder that no development run created (the folder existed before) is not deleted: it may hold
    other data too. It is reported instead, so that it is not silently forgotten. A stub (e.g. .../eigenvector, or the
    pattern of a perambulator stub, see output_pattern()) names no file itself: its files start with its name
    (eigenvector.h5, perambs_tsrc0.h5, ...; the binary files of earlier generations: eigenvector_level.0, perambs.0,
    ...), so the folder of an output is listed and every name starting with the output's name counts.
    """
    found = []
    for output in outputs:
        if any(is_within(output, folder) for folder in removed_folders):
            continue
        folder, name = os.path.split(output)
        try:
            names = os.listdir(folder)
        except OSError:
            continue
        found += sorted(os.path.join(folder, entry) for entry in names if entry.startswith(name))
    found = sorted(set(found))
    return found[:limit], len(found)


@dataclass
class ExecutionResult:
    """What execute() did: the deletion log, and how many targets ended in each state."""

    log_path: Path
    deleted: int = 0
    gone: int = 0
    unreachable: int = 0
    refused: int = 0
    failed: int = 0
    kept: int = 0  # kept by the plan, or because they appeared after it was made
    stopped: str = ""  # why the deletion stopped half-way (a job appeared in the queue), else ""


def owners_label(target: Target, entries: dict) -> str:
    """Return the {timestamp}s of the generations that own a target, for a line of the deletion log."""
    return ", ".join(sorted({entries[generation].timestamp for generation in target.owners if generation in entries}))


def execute(plan: DeletionPlan, entries: dict, run_package_dir: Path, *, measures: dict, recheck_queue=None,
            home: Optional[str] = None, command: str = "", now: Optional[datetime] = None) -> ExecutionResult:  # fmt: skip
    """Delete the targets of `plan`, write the deletion log, and append a record to the ledger for each one handled.

    Call it while holding ledger_lock(). Args:
        plan: plan_deletion()'s result, confirmed by the user.
        entries: read_entries()'s result the plan was made from (their `done` sets are updated).
        run_package_dir: the quda-laph-run/ folder.
        measures: {path: Measure} of the targets (measure()), as shown to the user: the owner check of check_target()
            and the sizes of the log use them.
        recheck_queue: a function that returns the queue conflicts (queue_conflicts()) for a list of paths, called
            after the entry points are deleted; None to skip (--no-queue-check).
        home, command, now: the user's home folder (default $HOME), the command line for the log, the start time.

    The order matters. First the entry points of the jobs - their folders in jobs/ and their submit scripts - so
    that none of them can be submitted any more; then the queue is checked again (a job submitted in the meantime
    stops everything before any data is touched); then the other files, and the roots last. Every target is checked
    again right before it goes (check_target()): a refused one is logged and left alone, the others go on. A target
    that could only be deleted in part ("FAILED") is not recorded as deleted: it stays in the list, to be retried.
    """
    log = DeletionLog(run_package_dir, now)
    result = ExecutionResult(log_path=log.path)
    production_homes = sorted({entry.production_home for entry in entries.values() if entry.production_home})
    started = now or datetime.now()
    log.write("=" * 70)
    log.write("Deletion log of clean_devel_data.py (see wiki/Devel-data.md)")
    log.write(f"Started     : {started.strftime('%Y-%m-%d %H:%M:%S')}")
    log.write(f"User        : {_login()}  (host {socket.gethostname()})")
    log.write(f"Command     : {command}")
    log.write(f"Ledger      : {ledger_path(run_package_dir)}")
    log.write(f"Selected    : {len(plan.selected)} generation(s)")
    for generation in plan.selected:
        entry = entries[generation]
        log.write(f"  {generation}  {entry.yaml}  (home folder {entry.homefolder})")
    log.write("-" * 70)

    def record(decision: Decision, status: str) -> None:
        """Mark the target of `decision` as done in the ledger, with `status` (KIND_DELETED or KIND_GONE).

        One record for every selected generation the target concerns (deletion_records()), naming this run's log.
        """
        append_records(run_package_dir, deletion_records(plan, decision, status, log.path.name, entries))

    def settle(decision: Decision) -> None:
        """A target that is not deleted: gone or unreachable (not on disk), or disowned (someone else's folder)."""
        target = decision.target
        label = owners_label(target, entries)
        if decision.action == "disowned":
            log.target("disowned", target, note=f"{label}; {decision.reason}")
            record(decision, KIND_GONE)
        elif os.path.lexists(target.path):
            # It was not on disk when the plan was made, but is now (a job wrote it meanwhile): left alone, since the
            # plan never asked whether another generation uses it. The next run of the cleanup decides about it.
            result.kept += 1
            log.target("kept", target, note=f"{label}; appeared after the plan was made")
        else:
            handle(decision)

    def handle(decision: Decision) -> None:
        """Delete the target of `decision`, unless check_target() refuses it; log the outcome, record what is done.

        A target no longer on disk is logged as gone (and recorded) or unreachable (not recorded). A refused target
        and one that could be deleted only in part are logged and not recorded, so they stay in the list. A deleted
        target is logged with its size and recorded.
        """
        target = decision.target
        label = owners_label(target, entries)
        if not os.path.lexists(target.path):
            state = missing_state(target)
            log.target(state, target, note=label)
            if state == "gone":
                result.gone += 1
                record(decision, KIND_GONE)
            else:
                result.unreachable += 1
            return
        measured = measures.get(target.path) or measure(target.path)
        refusal = check_target(target, run_package_dir, production_homes, home, measured)
        if refusal:
            result.refused += 1
            log.target("REFUSED", target, measured, note=f"{label}; {refusal}")
            return
        errors = remove(target.path, target.is_folder)
        if errors:
            result.failed += 1
            more = f" and {len(errors) - 1} more" if len(errors) > 1 else ""
            log.target("FAILED", target, measured, note=f"{label}; {errors[0]}{more}")
            return
        result.deleted += 1
        log.target("deleted", target, measured, note=label)
        record(decision, KIND_DELETED)

    # Gone and unreachable targets are only logged (and the gone ones recorded), disowned ones only recorded; "covered"
    # ones go with their root.
    for decision in plan.decisions:
        if decision.action in ("gone", "unreachable", "disowned"):
            settle(decision)
    to_delete = plan.of_action("delete")
    entry_points = [d for d in to_delete if d.target.kind == KIND_JOB_FOLDER or d.target.key in ENTRY_POINT_KEYS]
    rest = [d for d in to_delete if d not in entry_points]
    # The files before the roots, so that a refused root never keeps a file of the selection from going.
    rest.sort(key=lambda decision: decision.target.kind == KIND_ROOT)
    for decision in entry_points:
        handle(decision)
    if recheck_queue is not None:
        conflicts = recheck_queue([d.target.path for d in rest])
        if conflicts:
            result.stopped = "jobs in the queue use what is about to be deleted"
            log.write("STOPPED before deleting the data: " + result.stopped)
            for conflict in conflicts:
                log.write(f"  {conflict}")
            rest = []
    for decision in rest:
        handle(decision)

    kept = plan.of_action("kept")
    result.kept += len(kept)
    if kept:
        log.write("--- Kept ---")
        for decision in kept:
            users = ", ".join(entries[user].timestamp for user in decision.users)
            log.target("kept", decision.target, note=decision.reason + (f": {users}" if users else ""))
    # The data of the selection outside the folders that are gone now - deleted, or not on disk - and outside every
    # root still to be deleted (a shared root kept for now goes later, with its users): left in place for good.
    removed = [d.target.path for d in plan.decisions
               if d.target.is_folder and d.action in ("delete", "gone") and d.target.path in _done_paths(entries)]  # fmt: skip
    pending_roots = [t.path for e in entries.values() for t in pending_targets(e) if t.kind == KIND_ROOT]
    shown, count = left_in_place(plan.outputs, removed + pending_roots)
    if count:
        log.write(f"--- Left in place: {count} data file(s) in folders no development run created ---")
        for path in shown:
            log.write(f"  {path}")
        if count > len(shown):
            log.write(f"  ... and {count - len(shown)} more")
    log.write("-" * 70)
    log.write(f"Total       : {format_size(log.deleted_size)} in {log.deleted_files} file(s) deleted "
              f"({result.deleted} path(s)); {result.gone} gone; {result.unreachable} unreachable; {result.kept} kept; "
              f"{result.refused} refused; {result.failed} failed")  # fmt: skip
    log.write(f"Finished    : {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    log.write("=" * 70)
    log.close()
    return result


def _done_paths(entries: dict) -> set:
    """Return every path marked as done (deleted or gone) in any entry."""
    return set().union(*(entry.done for entry in entries.values())) if entries else set()

"""The record of production runs, quda-laph-run/production_runs.csv: every file a run produced, and its outcome.

production_data.csv (scripts/production_data.py) records the HDF5 files of the production jobs whose check passed.
This module records the RUNS themselves: one row per change of state of a production job (paths.production true),
with every file the job produced, sorted by type into columns (input_xml, submit_script, slurm_job, slurm_out,
quda_laph_log, run_log, run_log_copy, h5_manifest, h5_files), and its status:

    submitted  written by the job's submit script, right after sbatch accepted the job
    success    written at the end of the job (scripts/run_log.sh, finalize_run_log) when it exited with 0: quda_laph
               ran through and the check found every HDF5 file in order (exists, right layout, complete)
    failure    written at the end of a job that exited with anything else (a quda_laph error, a failed HDF5 check,
               the walltime: SLURM's SIGTERM gives 143), or by update() for a job that ended without writing a row
               itself (SIGKILL, a node failure), from SLURM's accounting (sacct)
    deleted    written by clean(), once the files of a failure have been deleted
    merged     a success whose HDF5 results and job files are all copied to project storage (scripts/merge.py)
    cleaned    a merged run whose scratch copies were deleted (cleanup_production.py)

The log is append-only: the last row of a SLURM job id is the job's current state. A row only needs the values
that changed: mark() carries the others over from the job's previous row, so the end of a job writes only its
status, exit code and reason. In pandas: pandas.read_csv(path, comment="#").drop_duplicates("slurm_job_id",
keep="last").

clean() deletes the files of the failures, and never an HDF5 file: quda_laph completes a partial (generalized)
perambulator file on a rerun with the same input (it reads the file, builds its table of missing records from the
NaNs, and computes every source with a missing record again; wiki/HDF5-files.md#restarts-and-killed-jobs), so a
partial file is the checkpoint of the rerun, and a complete file a failed job wrote (e.g. its eigenvectors) is good
data. Only the stray temporary files .<name>.tmp-<job id> of the failed job next to its HDF5 files are removed.
A file that another run still references (a rerun of the same generation writes the same .out and quda_laph log,
whose names carry the {timestamp} of the generation, not the job id) is never deleted.

Only the standard library is imported: the job scripts call this through the system python3, on the login node at
submission and on the compute node at the end of the job, without loading any module.
"""

import csv
import io
import json
import os
import shutil
import subprocess
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

# Optional[X]: an X or None (X | None needs Python 3.10; the job tools support 3.9).
from typing import Callable, Optional

# The lock and the positioned read of production_data.csv, shared: both logs are appended to the same way.
from .production_data import LogBusyError, lock_log, read_all

# The file, in the quda-laph-run/ folder of the repository (git-ignored, like production_data.csv).
LOG_NAME = "production_runs.csv"
# The version of the columns below, written into the comment block ("# format: 1"). A log of another version is never
# appended to (mark() refuses it), so that a later change of the columns cannot mix two layouts in one file.
FORMAT_VERSION = 1

STATUS_SUBMITTED, STATUS_SUCCESS, STATUS_FAILURE, STATUS_DELETED = "submitted", "success", "failure", "deleted"
# A successful run whose results and job files are all on project storage (merge_production.py), and then one whose
# scratch copies were deleted (cleanup_production.py).
STATUS_MERGED, STATUS_CLEANED = "merged", "cleaned"
STATUSES = (STATUS_SUBMITTED, STATUS_SUCCESS, STATUS_FAILURE, STATUS_DELETED, STATUS_MERGED, STATUS_CLEANED)

# The files of a run, one column each, sorted by type. The first seven are deleted by clean() for a failure;
# run_log_copy (the copy of the run log in quda-laph-run/run_logs/, outside the production tree) is kept, with the
# end of the quda_laph log appended, so that the reason of the failure stays readable; h5_files (the HDF5 files of
# the job's manifest, joined by ";") are never deleted.
DELETED_FILE_TYPES = (
    "input_xml",  # paths.input_xml_file: quda_laph's input
    "submit_script",  # paths.submit_script_file
    "slurm_job",  # paths.slurm_job_file: the SLURM batch script
    "slurm_out",  # paths.slurm_out_file: SLURM's output (#SBATCH --output)
    "quda_laph_log",  # paths.quda_laph_log_file: quda_laph's stdout and stderr
    "run_log",  # the run log, <paths.run_log_stub>_time_<ts>_jobid_<id>.log
    "h5_manifest",  # the manifest of the HDF5 check, <run dir>/h5_check/<job folder>/manifest.json
)
FILE_TYPES = DELETED_FILE_TYPES + ("run_log_copy", "h5_files")
# What identifies the job, besides its SLURM job id.
JOB_COLUMNS = ("job_name", "job_type", "ensemble", "cfg", "timestamp", "job_folder")
COLUMNS = ("recorded_at", "status", "slurm_job_id") + JOB_COLUMNS + ("exit_code", "reason") + FILE_TYPES
# The separator of the paths in h5_files (no production path holds a ";": path_policy keeps them plain).
H5_SEPARATOR = ";"

# How many lines of the quda_laph log clean() appends to the run log's copy before deleting the log.
TAIL_LINES = 50

# The states sacct reports for a job that has not ended yet (`sacct -o State`; e.g. "CANCELLED by 1234" is read as
# its first word). Any other state is final.
ACTIVE_SLURM_STATES = {
    "PENDING", "RUNNING", "REQUEUED", "REQUEUE_FED", "REQUEUE_HOLD", "RESIZING", "SUSPENDED", "CONFIGURING",
    "COMPLETING", "SIGNALING", "STAGE_OUT",
}  # fmt: skip

# The comment block at the top of a new log; pandas skips it with read_csv(..., comment="#").
HEADER_COMMENT = f"""\
# production_runs.csv - every production run (paths.production: true) of quda-laph-run, with the files it produced.
# Appended by the jobs' scripts and by production_runs.py (update, clean). Append-only: do not edit it by hand.
# See wiki/The-run_details-yaml.md#the-record-of-production-runs.
#
# One row per change of state of a SLURM job; the last row of a slurm_job_id is its current state.
# status: submitted, success (quda_laph and the HDF5 check ran through), failure (anything else: quda_laph error,
# failed check, walltime, node failure, cancelled), deleted (the files of a failure were deleted; never the HDF5 files).
# merged (results and job files copied to project), cleaned (their scratch copies deleted afterwards).
# In Python: pandas.read_csv(path, comment="#").drop_duplicates("slurm_job_id", keep="last")
#
# Columns: {", ".join(COLUMNS)}. h5_files: the HDF5 files of the job's manifest, separated by "{H5_SEPARATOR}".
# format: {FORMAT_VERSION}
"""


class ProductionRunsError(Exception):
    """The log cannot be used (another format, a missing job), or sacct failed."""


def log_path(run_package_dir) -> Path:
    """Return the path of the log, <quda-laph-run>/production_runs.csv (`run_package_dir` is quda-laph-run/)."""
    return Path(run_package_dir) / LOG_NAME


# =================================================================================================================
# Reading the log
# =================================================================================================================


def parse_log(text: str) -> list:
    """Return the rows of the log `text` as dicts (column -> value), in order; raise ProductionRunsError for a log of
    another format.

    The comment lines (starting with "#") are skipped, after reading the "# format: N" line among them. A row with
    the wrong number of fields (e.g. a line cut short by a full disk) is skipped.
    """
    lines = text.splitlines(True)
    for line in lines:
        if line.startswith("# format:"):
            found = line.split(":", 1)[1].strip()
            if found != str(FORMAT_VERSION):
                raise ProductionRunsError(
                    f"the log is of format {found}, not {FORMAT_VERSION}: move it aside (e.g. to "
                    f"production_runs_format{found}.csv), and the next production job starts a new one"
                )
    data = [line for line in lines if not line.startswith("#")]
    if not data:
        return []
    rows = []
    reader = csv.reader(io.StringIO("".join(data)))
    header = next(reader, None)
    if header is not None and tuple(header) != COLUMNS:
        raise ProductionRunsError(f"the log's header row is not the one of format {FORMAT_VERSION}: {header}")
    for values in reader:
        if len(values) == len(COLUMNS):
            rows.append(dict(zip(COLUMNS, values)))
    return rows


def read_log(log) -> list:
    """Return the rows of the log file `log` (parse_log()); [] if it does not exist."""
    try:
        text = Path(log).read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError:
        return []
    return parse_log(text)


def latest(rows: list) -> dict:
    """Return the last row of every SLURM job id of `rows`: the current state of each job, in order of first row."""
    last = {}
    for row in rows:
        last[row["slurm_job_id"]] = row
    return last


# =================================================================================================================
# Appending a row
# =================================================================================================================


def manifest_h5_files(manifest) -> list:
    """Return the paths of the HDF5 files of the manifest `manifest` (its units' "output"); [] if it is unreadable.

    The manifest (scripts/h5_manifest.py) is written by the job script when the job starts: at submission it does not
    exist yet, and the h5_files of the job's first row stay empty until a later row reads it.
    """
    try:
        data = json.loads(Path(manifest).read_text(encoding="utf-8"))
        return [str(unit["output"]) for unit in data.get("units", [])]
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return []


def mark(log, status: str, job_id: str, values: Optional[dict] = None, now: Optional[datetime] = None,
         lock_timeout: float = 60.0, poll: float = 0.5) -> dict:  # fmt: skip
    """Append a row with `status` for the SLURM job `job_id` to the log, and return it.

    Args:
        log: the log; created, with its comment block and header row, if it does not exist.
        status: one of STATUSES.
        job_id: the SLURM job id.
        values: other columns (JOB_COLUMNS, exit_code, reason, FILE_TYPES); the columns left out or empty are
            carried over from the job's previous row (the job columns and the files; exit_code and reason only
            belong to the row that sets them). h5_files is read from the manifest (h5_manifest) when that exists.
        now: the time written as recorded_at (default: the current time).
        lock_timeout, poll: how long to wait for the lock of the log, and how often to try
            (production_data.lock_log()).

    The log is read and appended to under an exclusive lock, so that the jobs of a batch ending at the same time
    never interleave their rows. Raises ProductionRunsError for an unknown status or a log of another format, and
    OSError (production_data.LogBusyError for a lock that is not released in time) if it cannot be written.
    """
    if status not in STATUSES:
        raise ProductionRunsError(f"unknown status {status!r}; one of {', '.join(STATUSES)}")
    values = {key: str(value) for key, value in (values or {}).items() if value not in (None, "")}
    unknown = set(values) - set(COLUMNS)
    if unknown:
        raise ProductionRunsError(f"unknown column(s) {', '.join(sorted(unknown))}")
    now = now or datetime.now()
    # O_RDWR: read the log back and append through the one descriptor that holds the lock (a POSIX lock is released
    # when ANY descriptor of the file is closed). O_APPEND: every write goes to the end. O_CREAT: a new log.
    fd = os.open(str(log), os.O_RDWR | os.O_APPEND | os.O_CREAT, 0o644)
    try:
        lock_log(fd, lock_timeout, poll)
        raw = read_all(fd)
        previous = latest(parse_log(raw.decode("utf-8", errors="replace"))).get(str(job_id), {})
        row = {column: "" for column in COLUMNS}
        for column in JOB_COLUMNS + FILE_TYPES:  # carried over from the previous row of the job
            row[column] = previous.get(column, "")
        row.update(values)
        row.update(recorded_at=now.strftime("%Y-%m-%dT%H:%M:%S"), status=status, slurm_job_id=str(job_id))
        h5_files = manifest_h5_files(row["h5_manifest"]) if row["h5_manifest"] else []
        if h5_files:
            row["h5_files"] = H5_SEPARATOR.join(h5_files)
        out = io.StringIO()
        if not raw:
            out.write(HEADER_COMMENT)
        elif not raw.endswith(b"\n"):
            out.write("\n")  # the last line was cut short: it stays a line of its own, skipped by parse_log()
        # lineterminator "\n": csv's default "\r\n" would leave a "\r" at the end of every path.
        writer = csv.writer(out, lineterminator="\n")
        if not raw:
            writer.writerow(COLUMNS)
        writer.writerow([row[column] for column in COLUMNS])
        data = out.getvalue().encode("utf-8")
        while data:  # os.write() may write less than asked (rare, e.g. on a signal): write the rest
            data = data[os.write(fd, data) :]
    finally:
        os.close(fd)  # releases the lock
    return row


# =================================================================================================================
# update(): the jobs that ended without a row of their own, from sacct
# =================================================================================================================


def parse_sacct(text: str) -> dict:
    """Return {job id: (state, exit code)} from the output of `sacct -X -n -P -o JobID,State,ExitCode`.

    -X: one line per job (no job steps), -n: no header, -P: fields separated by "|". The state is the first word
    ("CANCELLED by 1234" -> "CANCELLED"), the exit code SLURM's "<code>:<signal>", e.g. "0:0" or "0:15".
    """
    result = {}
    for line in text.splitlines():
        parts = line.strip().split("|")
        if len(parts) >= 3 and parts[0]:
            state = parts[1].split()[0] if parts[1].split() else ""
            result[parts[0]] = (state, parts[2])
    return result


def query_sacct(job_ids: list, run: Callable = subprocess.run) -> dict:
    """Ask SLURM's accounting for the state of `job_ids`; return parse_sacct()'s dict ({} for no ids).

    Raises ProductionRunsError if sacct is not installed or fails. `run` is subprocess.run, replaceable in the tests.
    """
    if not job_ids:
        return {}
    if shutil.which("sacct") is None:
        raise ProductionRunsError("sacct is not on the PATH (it runs on the login nodes of the cluster)")
    command = ["sacct", "-X", "-n", "-P", "-j", ",".join(job_ids), "-o", "JobID,State,ExitCode"]
    result = run(command, capture_output=True, text=True)
    if result.returncode != 0:
        raise ProductionRunsError(f"sacct failed (exit code {result.returncode}): {result.stderr.strip()}")
    return parse_sacct(result.stdout)


def update(log, sacct: Callable = query_sacct, now: Optional[datetime] = None) -> list:
    """Give every job still "submitted" whose SLURM job has ended a final row; return the rows written.

    A job writes its own success or failure row when it ends (scripts/run_log.sh), but not when it is killed with
    SIGKILL (after the walltime's grace time) or its node fails: then sacct tells. COMPLETED with exit code 0:0 is a
    success; any other final state a failure, with the state and exit code as reason. A job that is still active,
    or that sacct does not know (e.g. accounting not yet written), is left as it is. `sacct` is query_sacct(),
    replaceable in the tests.
    """
    pending = [job_id for job_id, row in latest(read_log(log)).items() if row["status"] == STATUS_SUBMITTED]
    states = sacct(pending)
    written = []
    for job_id in pending:
        if job_id not in states:
            continue
        state, exit_code = states[job_id]
        if not state or state in ACTIVE_SLURM_STATES:
            continue
        # Read again under the lock of mark(): the job may have written its own row since read_log() above.
        if latest(read_log(log)).get(job_id, {}).get("status") != STATUS_SUBMITTED:
            continue
        status = STATUS_SUCCESS if (state == "COMPLETED" and exit_code == "0:0") else STATUS_FAILURE
        reason = f"sacct: {state}, exit code {exit_code} (the job recorded no result itself)"
        code = exit_code.split(":")[0]
        written.append(mark(log, status, job_id, {"exit_code": code, "reason": reason}, now=now))
    return written


# =================================================================================================================
# clean(): delete the files of the failures
# =================================================================================================================


@dataclass
class Cleaned:
    """What clean() did (or, with dry_run, would do)."""

    jobs: list = field(default_factory=list)  # the job ids whose files were deleted
    deleted: list = field(default_factory=list)  # the paths deleted
    kept: list = field(default_factory=list)  # (path, why) of the files kept although they belong to a failure
    skipped: list = field(default_factory=list)  # (job id, why) of the failures left for a later clean


def _is_hdf5(path: str) -> bool:
    """True for a path of an HDF5 file (.h5 or .hdf5): such files are never deleted by clean()."""
    return path.lower().endswith((".h5", ".hdf5"))


def _tail(path: str, count: int) -> str:
    """Return the last `count` lines of the text file `path` (read whole: a quda_laph log is a few MB at most)."""
    with open(path, encoding="utf-8", errors="replace") as handle:
        lines = handle.readlines()
    return "".join(lines[-count:])


def _keep_quda_laph_tail(row: dict) -> None:
    """Append the end of the failed job's quda_laph log to the copy of its run log, which clean() keeps.

    The copy (quda-laph-run/run_logs/time_<ts>_jobid_<id>.log) is outside the production tree. Without this, the
    reason of the failure would be lost with the quda_laph log. Nothing is done if either file is missing.
    """
    source, copy = row["quda_laph_log"], row["run_log_copy"]
    if not (source and copy and os.path.isfile(source) and os.path.isfile(copy)):
        return
    text = _tail(source, TAIL_LINES)
    with open(copy, "a", encoding="utf-8") as handle:
        handle.write(
            f"\n--- The last {TAIL_LINES} lines of the quda_laph log {source} (kept by production_runs.py clean, "
            f"which deleted the log) ---\n{text}"
        )
        if not text.endswith("\n"):
            handle.write("\n")


def clean(log, run_package_dir, dry_run: bool = False, protected=(), sacct: Optional[Callable] = query_sacct,
          now: Optional[datetime] = None, say: Callable = print) -> Cleaned:  # fmt: skip
    """Delete the files of every failed production run, and mark each one "deleted"; return what was done.

    Args:
        log: the log, production_runs.csv.
        run_package_dir: the quda-laph-run/ folder, whose jobs/<job folder>/ holds the links to the job's files.
        dry_run: only say what would be deleted; write nothing.
        protected: paths of files that must not be deleted (run_jobs.py passes the files of the jobs it is about to
            submit: a failure of the same generation shares its input XML, scripts, .out and quda_laph log). A
            failure that references one of them is skipped, and stays a failure for a later clean.
        sacct: query_sacct(), to run update() first; None to skip it (e.g. no sacct on this machine).
        now: the time of the rows written.
        say: where the lines about each deletion go (print).

    For each job whose last row is "failure": the end of its quda_laph log goes into the copy of its run log
    (_keep_quda_laph_tail()); its files of DELETED_FILE_TYPES are deleted, except those that a job still submitted or
    successful also references (a rerun of the same generation writes the same .out and quda_laph log) and HDF5
    files, which are never deleted; the stray temporary files .<name>.tmp-<job id> next to its HDF5 files are
    deleted; the empty folder of its manifest and the links of jobs/<job folder>/ are removed. Then a "deleted" row
    is appended.
    """
    if sacct is not None and not dry_run:
        update(log, sacct=sacct, now=now)
    result = Cleaned()
    state = latest(read_log(log))
    # Every file a live job references: never deleted.
    live = {}
    for job_id, row in state.items():
        if row["status"] in (STATUS_SUBMITTED, STATUS_SUCCESS, STATUS_MERGED):
            for column in DELETED_FILE_TYPES:
                if row[column]:
                    live[os.path.normpath(row[column])] = job_id
    protected = {os.path.normpath(str(path)) for path in protected}
    for job_id, row in state.items():
        if row["status"] != STATUS_FAILURE:
            continue
        files = [os.path.normpath(row[column]) for column in DELETED_FILE_TYPES if row[column]]
        if protected.intersection(files):
            result.skipped.append((job_id, "its files belong to a job being submitted now"))
            continue
        say(f"Failed production run {row['job_name']} (job id {job_id}): {row['reason'] or 'no reason recorded'}")
        if not dry_run:
            _keep_quda_laph_tail(row)
        targets = []
        for path in files:
            if _is_hdf5(path):
                result.kept.append((path, "an HDF5 file is never deleted"))
            elif path in live:
                result.kept.append((path, f"job {live[path]} references it too"))
            elif os.path.isfile(path) or os.path.islink(path):
                targets.append(path)
        # The temporary files quda_laph leaves next to an HDF5 file when it is killed while writing it.
        for h5 in filter(None, row["h5_files"].split(H5_SEPARATOR)):
            folder, name = os.path.split(h5)
            temporary = os.path.join(folder, f".{name}.tmp-{job_id}")
            if os.path.isfile(temporary):
                targets.append(temporary)
        # The links in quda-laph-run/jobs/<job folder>/ (generate_jobs.py), which point at the files deleted here.
        links_dir = Path(run_package_dir) / "jobs" / row["job_folder"] if row["job_folder"] else None
        links = []
        if links_dir is not None and links_dir.is_dir() and not row["job_folder"].startswith("."):
            links = [str(entry) for entry in links_dir.iterdir() if entry.is_symlink()]
        for path in targets + links:
            say(f"  {'would delete' if dry_run else 'delete'} {path}")
            if not dry_run:
                try:
                    os.unlink(path)
                except FileNotFoundError:
                    pass
            result.deleted.append(path)
        if not dry_run:
            # Folders left empty: the manifest's own (h5_check/<job folder>/) and the links' folder.
            for folder in (os.path.dirname(row["h5_manifest"]) if row["h5_manifest"] else "", links_dir):
                if folder:
                    try:
                        os.rmdir(folder)
                    except OSError:  # not empty, or already gone: left as it is
                        pass
            reason = f"files deleted by production_runs.py clean ({len(targets) + len(links)})"
            mark(log, STATUS_DELETED, job_id, {"reason": reason}, now=now)
        result.jobs.append(job_id)
    return result


__all__ = [
    "COLUMNS", "FILE_TYPES", "FORMAT_VERSION", "LOG_NAME", "LogBusyError", "ProductionRunsError", "STATUSES",
    "clean", "latest", "log_path", "mark", "parse_log", "parse_sacct", "query_sacct", "read_log", "update",
]  # fmt: skip

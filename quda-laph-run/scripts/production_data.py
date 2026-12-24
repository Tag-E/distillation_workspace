"""The record of the HDF5 files that production runs produce: quda-laph-run/production_data.csv.

Production runs (paths.production true) write the data kept for analysis: quda_laph writes it in HDF5 itself
(wiki/HDF5-files.md). This module keeps a catalog of those files: one row of a CSV file per HDF5 file written, with
its shape, size and the time it was written, appended automatically at the end of every production job whose HDF5
check found every file in order (scripts/h5_check.py), and on request by `check_h5_files.py record`
(h5_check.record_manifest()).

The rows are about WRITES of a file, and the last row of a path describes the file on disk:

  - A file is identified by its path; one write of it by its attributes written_at (when quda_laph last wrote it)
    and slurm_job_id (the job that wrote it).
  - Before appending, record() compares each file with the LAST row of its path in the log. The same write: no row
    (a file found on disk unchanged, e.g. the eigenvectors a perams and a gen_perams job of one config share, is not
    recorded twice). No row yet: "new" if this job wrote the file, else "existing" (a file that was there already but
    not in the log, e.g. written by a job whose check failed, or before this record existed). A different write:
    "replaced" (quda_laph completed or rewrote the file, e.g. a rerun after a killed job).
  - merge_production.py appends "merged" once a file is merged into its file on project storage, and
    cleanup_production.py "deleted" once the scratch copy is deleted (append_status()); both keep written_at and
    slurm_job_id, so the write itself is still recognized.
  - So the log is a history, and `pd.read_csv(log, comment="#").drop_duplicates("path", keep="last")` is the list of
    the production files as they are now.

Every value of a row is read from the HDF5 file itself (read-only, with h5py), so a row describes what is on disk,
whichever job wrote it. HDF5 files that the earlier conversion of quda_laph's binary output wrote (workspace commit
6816368 and before) have converted_at and converter_version instead of written_at and layout_version; describe()
reads those in their place, so such files are recorded too. The log is locked while it is read and appended to
(fcntl.lockf() on the log itself; the jobs of a batch may finish at the same time on different nodes), so that two
jobs never record one write twice.

Format 1 of the log, written by the conversion, had the columns converted_at and signature (the fingerprint of the
binary files); format 2 has written_at and no signature. A log of format 1 is never appended to: move it aside (e.g.
to production_data_format1.csv), and the next production job starts a new one.

Only the standard library is imported: h5py is handed in by the caller (the check has it; nothing else in this
module needs numpy), and generate_jobs.py, which has no h5py, only uses log_path().
"""

import csv
import errno
import fcntl
import io
import os
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

# Optional[X]: an X or None, for the type annotations (X | None needs Python 3.10; the job tools support 3.9).
from typing import Optional

# The file, in the quda-laph-run/ folder of the repository (git-ignored, like run_logs/).
LOG_NAME = "production_data.csv"
# The version of the layout below. It is written into the comment block ("# format: 2"); a log of another version is
# never appended to (read_log() reports it), so that a later change of the columns cannot mix two layouts in one file.
#   1  the record of the HDF5 conversion (workspace commit 6816368 and before): columns converted_at and signature
#   2  the HDF5 files that quda_laph writes itself: written_at in place of converted_at, no signature
FORMAT_VERSION = 2
# The columns, in order: the file name, its shape, size and time first (what one looks for), the long path last.
COLUMNS = (
    "file_name",  # the HDF5 file's name (the production names repeat ensemble, cfg, flavor, tsrc, tsnk)
    "shape",  # the shape of its main data set, e.g. 64x32x32x4x4
    "size_bytes",  # its size on disk, in bytes
    "written_at",  # when quda_laph last wrote it (its attribute written_at)
    "status",  # new / replaced / existing, then merged / deleted (see the module docstring)
    "kind",  # smeared_gauge_field, eigenvectors, eigenvalues, perambulators or gen_perambulators
    "dataset",  # the name of the main data set (gauge, eigvecs, eigenvalues, peram, genperamb)
    "dtype",  # its numbers: complex128, complex64 (single-precision lattice fields) or float64 (eigenvalues)
    "complete",  # true if no record was missing (production data always is)
    "n_missing_records",  # how many records were missing (NaN in the file)
    "ensemble",  # ensemble.name
    "cfg",  # the config number
    "tsrc",  # the source time (perambulators, generalized perambulators), else empty
    "tsnk",  # the sink time (generalized perambulators), else empty
    "slurm_job_id",  # the SLURM job that wrote it (empty for a quda_laph run outside SLURM)
    "job_name",  # the job's name, e.g. perams_cfg2000
    "layout_version",  # its attribute layout_version: the layout version of its kind (wiki/HDF5-files.md#versions)
    "recorded_at",  # when this row was written
    "path",  # the full path of the file
)
STATUS_NEW, STATUS_REPLACED, STATUS_EXISTING = "new", "replaced", "existing"
# Appended by the merge onto project storage (scripts/merge.py) and by the cleanup of scratch
# (cleanup_production.py): the same write of the file (same written_at and slurm_job_id), now merged into its file on
# project, and then deleted from scratch. A later write of the file (a rerun) is recorded as "replaced" as before.
STATUS_MERGED, STATUS_DELETED = "merged", "deleted"

# The comment block at the top of a new log. pandas reads the log with read_csv(..., comment="#"), which skips these
# lines (and would also cut a line at a "#" inside a field: the production paths have none).
HEADER_COMMENT = f"""\
# production_data.csv - every HDF5 file written by a production run (paths.production: true) of quda-laph-run.
# Appended by check_h5_files.py at the end of every production job whose HDF5 files are all in order, and by
# `check_h5_files.py record --manifest <manifest>`. Append-only: do not edit it by hand. See wiki/HDF5-files.md.
#
# One row per WRITE of an HDF5 file. The last row of a path describes the file on disk now; earlier rows of the same
# path were replaced. status: new (first row of the path, written by this job), replaced (the file was written
# again), existing (the file was there already, and not yet recorded). A file that a later job finds unchanged (e.g.
# the eigenvectors a perams and a gen_perams job of one config share) adds no row. merged: the file was merged into
# its file on project (merge_production.py); deleted: its scratch copy was then deleted (cleanup_production.py).
# In Python: pandas.read_csv(path, comment="#").drop_duplicates("path", keep="last")
#
# Columns: file_name, shape (of the main data set, axes joined by "x"), size_bytes, written_at (when quda_laph last
# wrote it), status, kind, dataset, dtype, complete, n_missing_records, ensemble, cfg, tsrc, tsnk, slurm_job_id,
# job_name, layout_version, recorded_at (when this row was written), path.
# format: {FORMAT_VERSION}
"""


def log_path(run_package_dir) -> Path:
    """Return the path of the log, <quda-laph-run>/production_data.csv.

    `run_package_dir` is the quda-laph-run/ folder (generate_jobs.HERE), passed in rather than derived from this file
    so that the tests can point it into a temporary folder. generate_jobs.py writes the result into the manifest of
    every production job (its "production_log"), which is where the job's HDF5 check finds it.
    """
    return Path(run_package_dir) / LOG_NAME


# =================================================================================================================
# One row, from the file itself
# =================================================================================================================


def _text(value) -> str:
    """Return an HDF5 attribute as text: h5py may return str, bytes (fixed-length strings) or numpy scalars."""
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return str(value)


def _integer(value) -> str:
    """Return an integer attribute as text ("" if it is missing). int() also takes numpy integers."""
    return "" if value is None else str(int(value))


def write_of(attrs) -> dict:
    """Return the fields of a row that identify a write of an HDF5 file, read from its root attributes `attrs`.

    `attrs` is the mapping of the file's root attributes (h5py's `handle.attrs`, or any dict). The fields are
    written_at (quda_laph's written_at, or converted_at for a file of the earlier conversion), slurm_job_id, complete
    ("true", "false", or "" if the file has no such attribute) and n_missing_records, as text, as in a row. quda_laph
    sets all of them again at every write of a file: it writes the whole file under a temporary name and renames it
    into place (laph_h5_layout.cc, LaphH5Layout::writeCompleteness() and writeCommonAttributes()), so they describe
    exactly the numbers of that file.
    """
    complete = attrs.get("complete")
    return {
        "written_at": _text(attrs.get("written_at")) or _text(attrs.get("converted_at")),
        "slurm_job_id": _text(attrs.get("slurm_job_id")),
        "complete": "" if complete is None else ("true" if bool(complete) else "false"),
        "n_missing_records": _integer(attrs.get("n_missing_records")),
    }


def write_mismatch(attrs, written_at: str, slurm_job_id: str) -> str:
    """Return "" if the root attributes `attrs` of a file describe the write (written_at, slurm_job_id) and the file is
    complete; else why not, for a message.

    Used before a file is merged (scripts/merge.py) and before its scratch copy is deleted (production_cleanup.py):
    both must act on the very write that production_data.csv records. Its size does not tell: quda_laph allocates its
    data sets in full, so a file written again with records still missing (NaN) has the size of a complete one.
    """
    found = write_of(attrs)
    if (found["written_at"], found["slurm_job_id"]) != (written_at, slurm_job_id):
        on_disk = f"written_at {found['written_at'] or '?'}, job {found['slurm_job_id'] or '?'}"
        recorded = f"written_at {written_at or '?'}, job {slurm_job_id or '?'}"
        return f"written again since it was recorded (on disk: {on_disk}; recorded: {recorded})"
    if found["complete"] != "true":
        missing = found["n_missing_records"] or "?"
        return f"incomplete on disk ({missing} record(s) missing, attribute complete {found['complete'] or 'absent'})"
    return ""


def describe(path: str, kind: str, dataset: str, h5py) -> dict:
    """Return the fields of the row of one HDF5 file (all but status and recorded_at), read from the file.

    `kind` is the unit's kind (it is not stored in the file) and `dataset` the name of its main data set
    (h5_check.DATASET_NAME). The attributes are read with defaults, so that a missing optional one (src_time of an
    eigenvector file, say) is an empty field. The time of the write is the attribute written_at of quda_laph's files,
    or converted_at for a file of the earlier conversion (with converter_version as its layout_version); a file with
    neither cannot be identified: ValueError. Any error of reading (no such data set, a damaged file) propagates;
    record() counts the file as unreadable and goes on with the others.
    """
    with h5py.File(path, "r") as handle:
        data = handle[dataset]
        shape = "x".join(str(int(n)) for n in data.shape)
        dtype = data.dtype.name  # numpy's name: complex128, complex64, float64
        attrs = handle.attrs
        # quda_laph's own files have written_at and layout_version; files of the earlier conversion have
        # converted_at and converter_version in their place (with the same meaning). write_of() reads the fields
        # that identify the write.
        write = write_of(attrs)
        if not write["written_at"]:
            raise ValueError("no written_at attribute: not a file of quda_laph's HDF5 output")
        layout_version = attrs.get("layout_version", attrs.get("converter_version"))
        fields = {
            "file_name": os.path.basename(path),
            "shape": shape,
            "written_at": write["written_at"],
            "kind": kind,
            "dataset": dataset,
            "dtype": dtype,
            "complete": write["complete"],
            "n_missing_records": write["n_missing_records"],
            "ensemble": _text(attrs.get("ensemble")),
            "cfg": _integer(attrs.get("cfg")),
            "tsrc": _integer(attrs.get("src_time")),
            "tsnk": _integer(attrs.get("snk_time")),
            "slurm_job_id": write["slurm_job_id"],
            "job_name": _text(attrs.get("job_name")),
            "layout_version": _integer(layout_version),
            "path": path,
        }
    fields["size_bytes"] = str(os.stat(path).st_size)  # after closing: the size of the file as it is on disk
    return fields


# =================================================================================================================
# Reading the log
# =================================================================================================================


@dataclass
class LogContent:
    """What read_log() found in the log.

    last       path -> (written_at, slurm_job_id) of its LAST valid row: the write the log knows for it now
    problem    why nothing may be appended ("" if all is well): a log of another format, or a header row that is not
               the one of COLUMNS
    malformed  how many rows were skipped (a line cut short by a full disk, a line edited by hand, ...)
    """

    last: dict = field(default_factory=dict)
    problem: str = ""
    malformed: int = 0


def read_log(text: str) -> LogContent:
    """Read the text of a log: the last write recorded for each path, and whether rows may be appended.

    Lines starting with "#" are comments; one of them says the format ("# format: <n>"), which must be
    FORMAT_VERSION. The first other line is the header row, which must be COLUMNS. Every row after it must have one
    field per column, else it is skipped (counted in `malformed`). An empty text is a new log: nothing recorded, no
    problem. A text with comments but no header row (the first write of the log was cut short) may not be appended
    to: rows without their header row would be misread.
    """
    content = LogContent()
    header_seen = False
    data_lines = []
    for line in text.splitlines():
        if line.startswith("#"):
            if line.startswith("# format:"):
                version = line[len("# format:") :].strip()
                if version != str(FORMAT_VERSION):
                    content.problem = (
                        f"it is of format {version}, this code writes format {FORMAT_VERSION}: move it aside (e.g. "
                        f"to production_data_format{version}.csv), and the next record starts a new log - see "
                        "wiki/HDF5-files.md#the-record-of-production-files"
                    )
            continue
        if not line.strip():
            continue
        data_lines.append(line)
    # csv.reader handles quoted fields (a comma or quote in a field), which csv.writer writes when one occurs.
    for row in csv.reader(data_lines):
        if not header_seen:
            header_seen = True
            if tuple(row) != COLUMNS:
                content.problem = content.problem or "its header row is not the one of this code (another format?)"
            continue
        if len(row) != len(COLUMNS):
            content.malformed += 1
            continue
        values = dict(zip(COLUMNS, row))
        content.last[values["path"]] = (values["written_at"], values["slurm_job_id"])
    if text.strip() and not header_seen:
        content.problem = content.problem or "it has no header row (its first write was cut short?)"
    return content


# =================================================================================================================
# Recording
# =================================================================================================================


class LogBusyError(OSError):
    """The log stayed locked by another program for longer than the timeout of record()."""


@dataclass
class Recorded:
    """What record() did, for the summary of the check.

    log          the log written to
    rows         the rows appended (dicts of COLUMNS), in order
    already      the files whose write was recorded already (no row)
    unreadable   (path, reason) of the files that could not be described (no row; the others are recorded)
    malformed    rows of the log that were skipped when it was read
    """

    log: str
    rows: list = field(default_factory=list)
    already: int = 0
    unreadable: list = field(default_factory=list)
    malformed: int = 0

    def count(self, status: str) -> int:
        """Return how many of the appended rows have the status `status` ("new", "replaced" or "existing")."""
        return sum(1 for row in self.rows if row["status"] == status)

    def summary(self) -> str:
        """One line for the summary of the check, e.g. "recorded in <log>: 2 new, 0 replaced, 1 existing
        (1 already recorded)"."""
        text = (f"recorded in {self.log}: {self.count(STATUS_NEW)} new, {self.count(STATUS_REPLACED)} replaced, "
                f"{self.count(STATUS_EXISTING)} existing ({self.already} already recorded)")  # fmt: skip
        if self.unreadable:
            text += f"; {len(self.unreadable)} file(s) could not be read: " + "; ".join(
                f"{path} ({reason})" for path, reason in self.unreadable
            )
        if self.malformed:
            text += f"; {self.malformed} malformed row(s) of the log skipped"
        return text


def lock_log(fd: int, timeout: float, poll: float) -> None:
    """Take an exclusive fcntl lock on the open log `fd`, trying for at most `timeout` seconds; LogBusyError after.

    Also used by scripts/production_runs.py, for its own log.

    fcntl.lockf() takes a POSIX record lock, which the GPFS file systems of JSC honour across nodes. LOCK_NB makes
    each try return at once (EACCES or EAGAIN while another program holds the lock), so a lock that is never released
    (e.g. a `record` by hand suspended with Ctrl-Z) cannot use up a job's walltime. The lock is released when `fd` is
    closed - or when ANY other descriptor of the same file is closed by this process, a property of POSIX locks: so
    the file is only ever read and written through `fd` while the lock is held.
    """
    deadline = time.monotonic() + timeout
    while True:
        try:
            fcntl.lockf(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return
        except OSError as err:
            if err.errno not in (errno.EACCES, errno.EAGAIN):
                raise
        if time.monotonic() >= deadline:
            raise LogBusyError(f"it stayed locked by another program for more than {timeout:.0f}s")
        time.sleep(poll)


def read_all(fd: int) -> bytes:
    """Return the whole content of the open file `fd`, read with positioned reads (the file position is unused)."""
    chunks, offset = [], 0
    while True:
        chunk = os.pread(fd, 1 << 20, offset)
        if not chunk:
            return b"".join(chunks)
        chunks.append(chunk)
        offset += len(chunk)


def record(log, items, h5py, written=(), now: Optional[datetime] = None, lock_timeout: float = 60.0,
           poll: float = 0.5) -> Recorded:  # fmt: skip
    """Append to the log a row for every HDF5 file of `items` whose current write it does not have yet.

    Args:
        log: the log (production_data.csv); created, with its comment block and header row, if it does not exist.
        items: (path, kind, dataset) of each HDF5 file to look at, in the order of the rows; every file must exist.
        h5py: the h5py module (handed in: only the check has it).
        written: the paths this job wrote: a file without a row yet is "new" if it is one of them, else "existing".
        now: the time written as recorded_at (default: the current time).
        lock_timeout, poll: how long to wait for the lock of the log, and how often to try (see lock_log()).

    Under the lock: read the log, describe every file (describe()), compare it with the last row of its path (see the
    module docstring for the statuses), and append the new rows in one write. A file that cannot be described is
    counted in `unreadable` and gets no row; the others are recorded all the same. Raises OSError (LogBusyError for
    a lock that is not released in time) if the log cannot be read or written, and ValueError if it may not be
    appended to (another format): nothing is written then.
    """
    log = str(log)
    now = now or datetime.now()
    written = set(written)
    result = Recorded(log=log)
    # O_RDWR: read the log back (the last rows) and append, through the one descriptor that holds the lock. O_APPEND:
    # every write goes to the end of the file. O_CREAT: a new log. 0o644: rw-r--r--.
    fd = os.open(log, os.O_RDWR | os.O_APPEND | os.O_CREAT, 0o644)
    try:
        lock_log(fd, lock_timeout, poll)
        raw = read_all(fd)
        content = read_log(raw.decode("utf-8", errors="replace"))
        if content.problem:
            raise ValueError(f"{log} may not be appended to: {content.problem}")
        result.malformed = content.malformed
        stamp = now.strftime("%Y-%m-%dT%H:%M:%S")
        for path, kind, dataset in items:
            try:
                fields = describe(path, kind, dataset, h5py)
            except Exception as err:  # noqa: BLE001 - one odd file must not keep the others out of the log
                result.unreadable.append((path, f"{type(err).__name__}: {err}"))
                continue
            write = (fields["written_at"], fields["slurm_job_id"])
            last = content.last.get(path)
            if last == write:
                result.already += 1
                continue
            if last is None:
                status = STATUS_NEW if path in written else STATUS_EXISTING
            else:
                status = STATUS_REPLACED
            content.last[path] = write  # the same path twice in `items` is recorded once
            result.rows.append(dict(fields, status=status, recorded_at=stamp))
        if not result.rows:
            return result
        out = io.StringIO()
        if not raw:
            out.write(HEADER_COMMENT)
        elif not raw.endswith(b"\n"):
            # The last line was cut short (a full disk?): it stays a line of its own, skipped as malformed.
            out.write("\n")
        # lineterminator "\n": csv's default is "\r\n", which would leave a "\r" at the end of every path.
        writer = csv.writer(out, lineterminator="\n")
        if not raw:
            writer.writerow(COLUMNS)
        for row in result.rows:
            writer.writerow([row[column] for column in COLUMNS])
        data = out.getvalue().encode("utf-8")
        while data:  # os.write() may write less than asked (rare, e.g. on a signal): write the rest
            data = data[os.write(fd, data) :]
    finally:
        os.close(fd)  # releases the lock
    return result


# =================================================================================================================
# The last row of each file, and status rows of the merge and the cleanup
# =================================================================================================================


def last_rows(text: str) -> dict:
    """Return {path: its last row (a dict of COLUMNS)} of the log `text`; rows of the wrong length are skipped.

    Unlike read_log(), which keeps only what record() needs, this keeps every field: the merge
    (scripts/merge.py) reads the kind, times, completeness and status of each file from it.
    """
    rows = {}
    lines = [line for line in text.splitlines() if line.strip() and not line.startswith("#")]
    for index, row in enumerate(csv.reader(lines)):
        if index == 0 or len(row) != len(COLUMNS):  # the header row, or a malformed row
            continue
        values = dict(zip(COLUMNS, row))
        rows[values["path"]] = values
    return rows


def append_status(log, paths, status: str, now: Optional[datetime] = None, lock_timeout: float = 60.0,
                  poll: float = 0.5) -> int:  # fmt: skip
    """Append, for every path of `paths`, a copy of its last row with the status `status`; return how many.

    Used with STATUS_MERGED (scripts/merge.py) and STATUS_DELETED (cleanup_production.py). The copy keeps every
    field, written_at and slurm_job_id included, so record() still sees the same write and adds no row for it; a
    path without a row is skipped. Under the lock of the log, like record(); ValueError for a log of another format.
    """
    now = now or datetime.now()
    fd = os.open(str(log), os.O_RDWR | os.O_APPEND | os.O_CREAT, 0o644)
    try:
        lock_log(fd, lock_timeout, poll)
        raw = read_all(fd)
        text = raw.decode("utf-8", errors="replace")
        problem = read_log(text).problem
        if problem:
            raise ValueError(f"{log} may not be appended to: {problem}")
        last = last_rows(text)
        out = io.StringIO()
        if raw and not raw.endswith(b"\n"):
            out.write("\n")
        writer = csv.writer(out, lineterminator="\n")
        count = 0
        for path in paths:
            row = last.get(path)
            if row is None:
                continue
            row = dict(row, status=status, recorded_at=now.strftime("%Y-%m-%dT%H:%M:%S"))
            writer.writerow([row[column] for column in COLUMNS])
            count += 1
        data = out.getvalue().encode("utf-8")
        while count and data:
            data = data[os.write(fd, data) :]
    finally:
        os.close(fd)
    return count

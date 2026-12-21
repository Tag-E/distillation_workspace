"""The record of the data on project storage: quda-laph-run/merged_data.csv.

merge_production.py (scripts/merge.py) appends one row for every data set it copies into a merged HDF5 file on
project storage, and for every job file (input XML, scripts, logs) it copies there. A row says where the data came
from (the scratch file, the time quda_laph wrote it, the SLURM job), where it went (the project file and the data
set inside it), and the SHA-256 of what was copied. The rows are what cleanup_production.py relies on: it deletes a
scratch file only if a row records the very write that is on disk now (same path and written_at).

Append-only, locked like production_data.csv (production_data.lock_log()). Only the standard library is imported.
"""

import csv
import io
import os
from datetime import datetime
from pathlib import Path

# Optional[X]: an X or None (X | None needs Python 3.10; the job tools support 3.9).
from typing import Optional

from .production_data import lock_log, read_all

LOG_NAME = "merged_data.csv"
# The version of the columns, in the comment block ("# format: 1"); a log of another version is never appended to.
FORMAT_VERSION = 1
COLUMNS = (
    "merged_at",  # when the row was written
    "kind",  # eigenvectors, eigenvalues, perambulators, gen_perambulators, or the type of a job file (input_xml, ...)
    "ensemble",
    "cfg",
    "flavour",  # (generalized) perambulators: the quark flavour, else empty
    "tsrc",  # (generalized) perambulators: the source time, else empty
    "tsnk",  # generalized perambulators: the sink time, else empty
    "project_file",  # the merged HDF5 file, or the copied job file, on project storage
    "dataset",  # the data set inside project_file (empty for a job file)
    "content_hash",  # sha256:<hex> of the data copied (the data set's bytes, or the job file's)
    "source_path",  # the file on scratch
    "source_written_at",  # its attribute written_at (empty for a job file)
    "source_slurm_job_id",  # the SLURM job that wrote it
    "size_bytes",  # the size of the data copied
)

HEADER_COMMENT = f"""\
# merged_data.csv - every data set and job file merge_production.py copied onto project storage (quda-laph-run).
# Append-only: do not edit it by hand. See wiki/Merging-production-data.md.
# One row per copy. cleanup_production.py deletes a scratch file only if a row records its current write
# (source_path and source_written_at).
# In Python: pandas.read_csv(path, comment="#")
# format: {FORMAT_VERSION}
"""


class MergedDataError(Exception):
    """The record cannot be used (another format, a header of other columns)."""


def log_path(run_package_dir) -> Path:
    """Return the path of the record, <quda-laph-run>/merged_data.csv."""
    return Path(run_package_dir) / LOG_NAME


def parse(text: str) -> list:
    """Return the rows of the record `text` as dicts; MergedDataError for a record of another format."""
    lines = text.splitlines(True)
    for line in lines:
        if line.startswith("# format:") and line.split(":", 1)[1].strip() != str(FORMAT_VERSION):
            raise MergedDataError(f"the record is of format {line.split(':', 1)[1].strip()}, not {FORMAT_VERSION}")
    data = [line for line in lines if not line.startswith("#") and line.strip()]
    if not data:
        return []
    reader = csv.reader(io.StringIO("".join(data)))
    header = next(reader)
    if tuple(header) != COLUMNS:
        raise MergedDataError(f"the record's header row is not the one of format {FORMAT_VERSION}")
    return [dict(zip(COLUMNS, values)) for values in reader if len(values) == len(COLUMNS)]


def read(log) -> list:
    """Return the rows of the record file `log` ([] if it does not exist)."""
    try:
        return parse(Path(log).read_text(encoding="utf-8", errors="replace"))
    except FileNotFoundError:
        return []


def merged_writes(rows: list) -> set:
    """Return the set of (source_path, source_written_at, source_slurm_job_id, kind) of the HDF5 data sets merged
    (job files left out).

    A write of a file is its written_at and the job that wrote it, as in production_data.csv. The kind is part of the
    key: the eigenvalues of a config without an eigenvalue file are merged from the eigenvector file, which is not
    merged by that.
    """
    return {(row["source_path"], row["source_written_at"], row["source_slurm_job_id"], row["kind"])
            for row in rows if row["dataset"]}  # fmt: skip


def append(log, rows: list, now: Optional[datetime] = None, lock_timeout: float = 60.0, poll: float = 0.5) -> None:
    """Append `rows` (dicts with the COLUMNS but merged_at, which is set here) to the record, under its lock."""
    if not rows:
        return
    stamp = (now or datetime.now()).strftime("%Y-%m-%dT%H:%M:%S")
    fd = os.open(str(log), os.O_RDWR | os.O_APPEND | os.O_CREAT, 0o644)
    try:
        lock_log(fd, lock_timeout, poll)
        raw = read_all(fd)
        parse(raw.decode("utf-8", errors="replace"))  # refuses a record of another format
        out = io.StringIO()
        if not raw:
            out.write(HEADER_COMMENT)
        elif not raw.endswith(b"\n"):
            out.write("\n")
        writer = csv.writer(out, lineterminator="\n")
        if not raw:
            writer.writerow(COLUMNS)
        for row in rows:
            row = dict(row, merged_at=stamp)
            writer.writerow([str(row.get(column, "")) for column in COLUMNS])
        data = out.getvalue().encode("utf-8")
        while data:
            data = data[os.write(fd, data) :]
    finally:
        os.close(fd)

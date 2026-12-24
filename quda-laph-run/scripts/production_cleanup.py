"""Delete the scratch copies of production data that is merged onto project storage (cleanup_production.py).

merge_production.py (scripts/merge.py) copies the HDF5 results and the job files of successful production runs to
project storage and marks them "merged" in production_data.csv and production_runs.csv; it deletes nothing. This
module deletes the scratch copies afterwards, on request, under these rules:

  - an HDF5 file is deleted only if its last row in production_data.csv is "merged", merged_data.csv records the
    merge of that very write (path, written_at, kind), and the file on disk is still that write: its size is the
    recorded one (a cheap first test), and its root attributes written_at and slurm_job_id are those recorded, with
    complete true (production_data.write_mismatch()). A file written again since, e.g. by a rerun not yet recorded,
    is kept; the size alone does not tell, since quda_laph allocates its data sets in full;
  - nothing of a config that still has a run in state "submitted" is deleted: job 2 (gen_perams) reads the
    eigenvectors of job 1, and a running job may still write;
  - the eigenvector files are kept unless delete_eigenvectors (cleanup_production.py --delete-eigenvectors): job 2
    (gen_perams, run_smearing false) reads them from scratch, and it may not have been submitted yet, or may have to
    run again after a failure; eigenvectors computed again need not be the same numbers (quda_laph fixes their
    phases, but they agree only up to rounding and the tolerance of the eigensolver, and nearly degenerate levels may
    come out in another basis of the same space), and would then conflict with the merged ones;
  - before deleting, the copy on project is verified: the merged data set exists, is complete (merge_complete), its
    attribute content_hash is the hash recorded at the merge, and its numbers, read back and hashed again
    (hash_dataset, see cleanup()), still give that hash (an HDF5 file); or the copied file has the recorded hash (a job
    file). A dry run does not read the numbers back;
  - the job files of a "merged" run are deleted only if merged_data.csv records their copy on project, and not when
    a run still submitted, successful or failed names the same file (a rerun of the same generation writes the same
    SLURM output and quda_laph log). A run is marked "cleaned" only once none of its files had to be kept.
Each deleted HDF5 file gets a "deleted" row in production_data.csv, each run a "cleaned" row in production_runs.csv.
The jobs still "submitted" are first brought up to date from sacct (production_runs.update()), so that a job killed
without a row of its own does not keep its config busy. Only the standard library is imported: h5py, and the hash
function of the merge (scripts/merge.py:dataset_hash(), which needs numpy), are handed in by cleanup_production.py.
"""

import hashlib
import os
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

# Optional[X]: an X or None (X | None needs Python 3.10; the job tools support 3.9).
from typing import Callable, Optional

from . import merge_layout, merged_data, production_data, production_runs


@dataclass
class Cleanup:
    """What cleanup() did (or, with dry_run, would do): the paths deleted, (path, why) kept, the runs cleaned."""

    deleted: list = field(default_factory=list)
    kept: list = field(default_factory=list)
    runs: list = field(default_factory=list)


def _read_text(path) -> str:
    """The text of a file, "" if it does not exist."""
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError:
        return ""


def _project_copy_ok(merge_rows: list, h5py, hash_dataset: Optional[Callable]) -> str:
    """Return "" if every data set merged from one scratch write is complete on project with its recorded hash, else
    why not (the cleanup then keeps the scratch file).

    The attributes merge_complete and content_hash are checked first. Then, unless `hash_dataset` is None (a dry run),
    the numbers on project are read back and hashed again with `hash_dataset(data set)` (merge.dataset_hash()): the
    attribute content_hash was computed from the scratch numbers while copying, so comparing it with the record alone
    would not notice numbers damaged on project (e.g. by a merge killed while it extended the file). After the
    cleanup the copy on project is the only one, so this is the last moment a bad copy can still be repaired.
    """
    for row in merge_rows:
        try:
            with h5py.File(row["project_file"], "r") as merged:
                if row["dataset"] not in merged:
                    return f"{row['project_file']} has no data set {row['dataset']}"
                dataset = merged[row["dataset"]]
                attrs = dataset.attrs
                if (
                    not bool(attrs.get("merge_complete", False))
                    or str(attrs.get("content_hash", "")) != row["content_hash"]
                ):
                    return f"{row['project_file']}:{row['dataset']} is not the recorded complete copy"
                if hash_dataset is not None and hash_dataset(dataset) != row["content_hash"]:
                    return (f"{row['project_file']}:{row['dataset']} holds other numbers than were merged (their hash, "
                            "read back, differs from the recorded one): the copy on project is damaged - see "
                            "wiki/Merging-production-data.md#cleaning-up-scratch")  # fmt: skip
        except OSError as err:
            return f"{row['project_file']} cannot be read ({err})"
    return ""


def _same_write(path: str, row: dict, h5py) -> str:
    """Return "" if the scratch file `path` is still the complete write that its "merged" row `row` records, else why
    not (the cleanup then keeps it): its root attributes are read (production_data.write_mismatch())."""
    try:
        with h5py.File(path, "r") as handle:
            return production_data.write_mismatch(handle.attrs, row["written_at"], row["slurm_job_id"])
    except OSError as err:
        return f"cannot be read ({err})"


def _file_hash(path: str) -> str:
    """sha256:<hex> of a file (the job files are small)."""
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return "sha256:" + digest.hexdigest()


def cleanup(run_package_dir, h5py, hash_dataset: Callable, dry_run: bool = False, delete_eigenvectors: bool = False,
            sacct: Optional[Callable] = production_runs.query_sacct, say: Callable = print,
            now: Optional[datetime] = None) -> Cleanup:  # fmt: skip
    """Delete the scratch copies of the merged production data (see the module docstring); return what was done.

    `h5py` is the h5py module (to read the scratch files' attributes and the project copies); `hash_dataset(data set)`
    returns the content hash of an HDF5 data set (merge.dataset_hash() with numpy bound), to verify the numbers on
    project (not called in a dry run); `sacct` production_runs.query_sacct, or None to skip the update of the jobs
    still submitted (no SLURM on this machine). `now` is for the tests: without it each record write takes the
    current time (reading the project copies back can make a cleanup long).
    """
    data_log = production_data.log_path(run_package_dir)
    runs_log = production_runs.log_path(run_package_dir)
    if sacct is not None and not dry_run:
        production_runs.update(runs_log, sacct=sacct, now=now)
    rows = production_data.last_rows(_read_text(data_log))
    runs = production_runs.latest(production_runs.read_log(runs_log))
    merged = merged_data.read(merged_data.log_path(run_package_dir))
    done = merged_data.merged_writes(merged)
    # The merge rows of every scratch write ((path, written_at, job id) -> rows), and of every job file (its last copy).
    merges_of = {}
    for row in merged:
        if row["dataset"]:
            merges_of.setdefault((row["source_path"], row["source_written_at"], row["source_slurm_job_id"]), []).append(
                row
            )
    copied_job_files = {row["source_path"]: row for row in merged if not row["dataset"]}
    busy = {(run["ensemble"], run["cfg"]) for run in runs.values() if run["status"] == production_runs.STATUS_SUBMITTED}
    result = Cleanup()

    # The HDF5 files.
    deleted_h5 = []
    for path, row in rows.items():
        if row["status"] != production_data.STATUS_MERGED or row["kind"] not in merge_layout.MERGED_KINDS:
            continue
        why = ""
        if (path, row["written_at"], row["slurm_job_id"], row["kind"]) not in done:
            why = "merged_data.csv does not record the merge of this write"
        elif (row["ensemble"], row["cfg"]) in busy:
            why = "its config has a run still submitted"
        elif row["kind"] == "eigenvectors" and not delete_eigenvectors:
            why = "eigenvectors are kept unless --delete-eigenvectors (job 2 reads them from scratch)"
        elif not os.path.isfile(path):
            why = "no longer on scratch"
        elif row["size_bytes"] and str(os.path.getsize(path)) != row["size_bytes"]:
            why = "its size changed since it was recorded (written again?)"
        else:
            # The same size does not prove the same write (quda_laph allocates its data sets in full): the file's own
            # attributes must still be those of the merged write. Then the copy on project is verified, its numbers
            # read back and hashed again (not in a dry run).
            why = _same_write(path, row, h5py) or _project_copy_ok(
                merges_of.get((path, row["written_at"], row["slurm_job_id"]), []), h5py,
                None if dry_run else hash_dataset,
            )  # fmt: skip
        if why:
            result.kept.append((path, why))
            continue
        say(f"  {'would delete' if dry_run else 'delete'} {path}")
        if not dry_run:
            os.unlink(path)
        deleted_h5.append(path)
    result.deleted.extend(deleted_h5)
    if deleted_h5 and not dry_run:
        production_data.append_status(data_log, deleted_h5, production_data.STATUS_DELETED, now=now)

    # The job files of the merged runs.
    live = set()
    for run in runs.values():
        if run["status"] in (production_runs.STATUS_SUBMITTED, production_runs.STATUS_SUCCESS,
                             production_runs.STATUS_FAILURE):  # fmt: skip
            live.update(run[column] for column in production_runs.DELETED_FILE_TYPES if run[column])
    for job_id, run in runs.items():
        if run["status"] != production_runs.STATUS_MERGED:
            continue
        if (run["ensemble"], run["cfg"]) in busy:
            result.kept.append((run["job_name"], "its config has a run still submitted"))
            continue
        count, kept = 0, 0
        for column in production_runs.DELETED_FILE_TYPES:
            path = run[column]
            if not path or not os.path.isfile(path):
                continue
            copy = copied_job_files.get(path)
            if copy is None:
                result.kept.append((path, "merged_data.csv records no copy of it on project"))
                kept += 1
                continue
            if not os.path.isfile(copy["project_file"]) or _file_hash(copy["project_file"]) != copy["content_hash"]:
                result.kept.append((path, f"its copy {copy['project_file']} is missing or changed"))
                kept += 1
                continue
            if path in live:
                result.kept.append((path, "another run still names it"))
                kept += 1
                continue
            say(f"  {'would delete' if dry_run else 'delete'} {path}")
            if not dry_run:
                os.unlink(path)
            result.deleted.append(path)
            count += 1
        if kept:
            continue  # stays "merged": the next cleanup tries again
        if not dry_run:
            production_runs.mark(runs_log, production_runs.STATUS_CLEANED, job_id,
                                 {"reason": f"scratch copies deleted by cleanup_production.py ({count} job files)"},
                                 now=now)  # fmt: skip
        result.runs.append(job_id)
    return result

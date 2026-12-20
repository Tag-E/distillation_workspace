"""Find a job from its SLURM job id: its run log, and the manifest of its HDF5 files.

Every job keeps a run log (wiki/Run-logs.md): a text file under the run's run-log stub, plus a copy of it in
quda-laph-run/run_logs/, named time_<YYYYmmdd_HHMMSS>_jobid_<jobid>.log. The run log names the job's files on labelled
lines; this module reads two of them:

    This file   : <the run log itself>         (written into its header; every copy has it too)
    Manifest   : <the manifest of the HDF5 files>   (written by the HDF5 check at the end of the job, h5_check.py)

The manifest (h5_manifest.py) lists the job's HDF5 files. The tools that read a job's files by its job id
(analyze_perambulators.py --jobid, compare_jobs.py --jobids) find them this way.

compare_jobs.py also lists the jobs of run_logs/ (list_jobs()) and picks the pair it compares by default
(default_pair()). For that it reads three more labels (RUN_LOG_TITLE_RE, INPUT_XML_LINE_RE, RESULT_STATUS_PREFIX):

    Run log: <job name>  (job id <id>)           (the first line of the header)
    Input XML (input_xml_file)         : <path>  (the files of the job, in the header)
    Status    : success (exit code 0)            (the Result block, once the job has ended)

These labels are written by jinja_templates/submit_job.sh.jinja and run_log_header.log.jinja (the title),
scripts/render.py (the files of the job) and scripts/run_log.sh (the Result block): a change of them there needs the
same change here (wiki/Run-logs.md).

Only Python's standard library is used, so that the module also imports where neither pyyaml nor numpy is installed.
"""

import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path

# Optional[X]: an X or None, for the type annotations (X | None needs Python 3.10; the job tools support 3.9).
from typing import Optional

# The line of a run log that names the manifest of the job's HDF5 files, written by scripts/h5_check.py into the
# summary block of the job's HDF5 check, e.g. "Manifest   : /p/scratch/.../h5_check/perams_cfg2000_.../manifest.json"
# (and by the earlier HDF5 conversion, with .../h5_conversion/...).
# ^ and $ match at line starts and ends because of re.MULTILINE; \s* allows any padding before the colon.
MANIFEST_LINE_RE = re.compile(r"^Manifest\s*:\s*(.+?)\s*$", re.MULTILINE)

# The line of a run log that names the run log's own path, e.g. "This file   : /p/home/.../cfg2000_time_..._jobid_1.log",
# written into its header by the submit script or by scripts/run_log.sh (wiki/Run-logs.md). The copies of a run log in
# quda-laph-run/run_logs/ hold it too, which leads from a copy back to the run log itself.
THIS_FILE_PREFIX = "This file   : "

# A job id as it may appear in a file name: digits, and for array jobs "_" (e.g. 1234_5); also letters, "." and "-"
# for whatever --jobid is given by hand. Nothing a shell or a glob pattern would interpret.
JOBID_RE = re.compile(r"[A-Za-z0-9_.-]+")


# The first line of a run log's header, e.g. "Run log: gen_perams_cfg1000  (job id 16018561)": the job's name.
RUN_LOG_TITLE_RE = re.compile(r"^Run log: (\S+)\s+\(job id ([^)]*)\)", re.MULTILINE)

# The line of the header that names the job's input XML, e.g. "Input XML (input_xml_file)         : /p/.../x.xml".
INPUT_XML_LINE_RE = re.compile(r"^Input XML \(input_xml_file\)\s*:\s*(.+?)\s*$", re.MULTILINE)

# The status line of the Result block that scripts/run_log.sh appends when the job ends, e.g.
# "Status    : success (exit code 0)". Four spaces before the colon: the summary of the HDF5 check has a "Status     :"
# line with five, which is not the job's status.
RESULT_STATUS_PREFIX = "Status    : "

# The name of a copy in run_logs/, time_<YYYYmmdd_HHMMSS>_jobid_<jobid>.log (scripts/run_log.py, run_log_filename()):
# the time the job was submitted, and its job id. $ anchors the match at the end of the name.
COPY_NAME_RE = re.compile(r"time_(\d{8}_\d{6})_jobid_([A-Za-z0-9_.-]+)\.log$")


class JobLookupError(Exception):
    """A job's run log or manifest cannot be found. One-line message; the calling tool adds what to do instead."""


def find_run_log(jobid: str, run_logs_dir: Path) -> Path:
    """Return the run log of a job, found through <run_logs_dir>/*_jobid_<jobid>.log (the newest if there are several).

    run_logs_dir is quda-laph-run/run_logs/, where the submit script writes a copy of every run log
    (wiki/Run-logs.md). If several match (SLURM's job-id counter wrapped around, with old logs still there), the newest
    one is the job's, as scripts/run_log.sh decides too. A symbolic link whose target is gone (run_logs/ held links to
    the run logs before it held copies; e.g. purged from scratch) is skipped.

    The match is a copy, so the run log it names (original_run_log()) is returned if it still exists: the job brings
    its copies up to date only when it starts and when it ends, and a job that was killed outright may have appended
    the summary of its HDF5 check (and with it the "Manifest   :" line) to the run log but not to the copy.
    """
    # glob() lists the names matching the pattern; is_file() follows a symbolic link and is False when the link
    # points nowhere, so dangling links are dropped here.
    matches = [path for path in run_logs_dir.glob(f"*_jobid_{jobid}.log") if path.is_file()]
    if not matches:
        raise JobLookupError(f"no run log of job {jobid} in {run_logs_dir} (expected a file *_jobid_{jobid}.log)")
    # stat().st_mtime: the time of the last change of the file (of the link's target), in seconds since 1970.
    return original_run_log(max(matches, key=lambda path: path.stat().st_mtime))


def original_run_log(run_log: Path) -> Path:
    """Return the run log that `run_log` is a copy of, if it still exists, else `run_log` itself.

    A run log names its own path on its first "This file   : " line (THIS_FILE_PREFIX), and so does every copy of it.
    A run log written before that line existed (jobs generated by older code, whose run log is a plain file in
    run_logs/) has no such line: it is the run log itself. If the file named there is gone (e.g. purged from
    scratch), the copy is all that is left, and is used.
    """
    # errors="replace": a byte that is not valid text becomes a placeholder character instead of an error.
    for line in run_log.read_text(errors="replace").splitlines():
        if line.startswith(THIS_FILE_PREFIX):
            original = Path(line[len(THIS_FILE_PREFIX) :])
            return original if original.is_file() else run_log
    return run_log


def manifest_of_run_log(run_log: Path) -> Path:
    """Return the manifest named in a run log: the path of its last "Manifest   :" line.

    The line is written by the HDF5 check at the end of the job (scripts/h5_check.py), so a job that has not reached
    its check yet (still queued or running), or that has none (the checks and merge jobs of workspace commit 5f70b9d
    and earlier), has none.
    """
    found = MANIFEST_LINE_RE.findall(run_log.read_text(errors="replace"))
    if not found:
        raise JobLookupError(
            f"the run log {run_log} names no manifest (no 'Manifest   :' line of an HDF5 check): the job has not "
            "reached its HDF5 check yet, or the check did not run (see the Result block of the run log, e.g. quda_laph "
            "failed)"
        )
    return Path(found[-1])


# ---------------------------------------------------------------------------
# The jobs of run_logs/ (compare_jobs.py)
# ---------------------------------------------------------------------------


@dataclass
class JobRecord:
    """What the run log of one job says about it.

    jobid       the SLURM job id
    submitted   when it was submitted, "YYYYmmdd_HHMMSS" from the name of its copy in run_logs/ ("" if the name
                does not say); the jobs are sorted by it
    run_log     the run log itself (original_run_log() of the copy)
    name        the job's name, e.g. "gen_perams_cfg1000" (None if the header has no "Run log:" line)
    manifest    the manifest of its HDF5 files (None: the job has no HDF5 check yet, or is a checks or merge job of
                earlier code)
    input_xml   its input XML (None if the header does not name it)
    status      the status of its Result block, e.g. "success (exit code 0)" (None while the job has not ended)
    """

    jobid: str
    submitted: str
    run_log: Path
    name: Optional[str]
    manifest: Optional[Path]
    input_xml: Optional[Path]
    status: Optional[str]

    @property
    def finished(self) -> bool:
        """Whether the job has written HDF5 files that can be compared: its run log names a manifest that exists."""
        return self.manifest is not None and self.manifest.is_file()


def read_job_record(copy: Path) -> JobRecord:
    """Return the JobRecord of the run log `copy` (a copy in run_logs/, or a run log itself)."""
    match = COPY_NAME_RE.search(copy.name)
    run_log = original_run_log(copy)
    text = run_log.read_text(errors="replace")
    title = RUN_LOG_TITLE_RE.search(text)
    manifests = MANIFEST_LINE_RE.findall(text)
    xml = INPUT_XML_LINE_RE.search(text)
    # The last status line: a job that was requeued has one Result block per attempt.
    statuses = [line[len(RESULT_STATUS_PREFIX) :].strip() for line in text.splitlines()
                if line.startswith(RESULT_STATUS_PREFIX)]  # fmt: skip
    if match:
        jobid = match.group(2)
    elif title:
        jobid = title.group(2)
    else:
        jobid = copy.stem
    return JobRecord(
        jobid=jobid,
        submitted=match.group(1) if match else "",
        run_log=run_log,
        name=title.group(1) if title else None,
        manifest=Path(manifests[-1]) if manifests else None,
        input_xml=Path(xml.group(1)) if xml else None,
        status=statuses[-1] if statuses else None,
    )


def job_record(jobid: str, run_logs_dir: Path) -> JobRecord:
    """Return the JobRecord of job `jobid`, found in run_logs_dir like find_run_log() finds its run log."""
    matches = [path for path in run_logs_dir.glob(f"*_jobid_{jobid}.log") if path.is_file()]
    if not matches:
        raise JobLookupError(f"no run log of job {jobid} in {run_logs_dir} (expected a file *_jobid_{jobid}.log)")
    return read_job_record(max(matches, key=lambda path: path.stat().st_mtime))


def list_jobs(run_logs_dir: Path) -> list:
    """Return the JobRecords of every run log in run_logs_dir, the most recently submitted first.

    Sorted by the submission time in the name of the copy, then by the time the copy last changed (for names without
    it). Unreadable run logs are skipped with a warning on stderr.
    """
    records = []
    for copy in run_logs_dir.glob("*_jobid_*.log"):
        if not copy.is_file():  # a dangling symbolic link: the run log it pointed to is gone
            continue
        try:
            records.append((copy.stat().st_mtime, read_job_record(copy)))
        except OSError as err:
            print(f"Warning: cannot read the run log {copy}: {err}", file=sys.stderr)
    records.sort(key=lambda item: (item[1].submitted, item[0]), reverse=True)
    return [record for _, record in records]


def manifest_identity(manifest: Path) -> Optional[tuple]:
    """Return (ensemble, cfg, job type, lattice extents) from a manifest, or None if it cannot be read.

    Two jobs with the same identity computed the same data, if their inputs are the same (compare_jobs.py checks the
    inputs separately). Every manifest version (h5_manifest.READABLE_MANIFEST_VERSIONS) has these keys.
    """
    try:
        data = json.loads(manifest.read_text())
        return (str(data["ensemble"]), int(data["cfg"]), str(data["job_type"]), tuple(data["lattice_extents"]))
    except (OSError, ValueError, KeyError, TypeError):
        return None


def default_pair(records: list, run_logs_dir: Path) -> tuple:
    """Return (reference, newer): the two jobs that compare_jobs.py compares when none is named.

    `newer` is the most recently submitted finished job (one whose run log names an existing manifest: a job of any
    type that has reached its HDF5 check). `reference` is the most recent finished job submitted before it
    with the same ensemble, config, job type and lattice (manifest_identity()). With one job per run, these are the
    two most recent jobs; with several, a job is never paired with another config or job type of the same run.
    `records` is list_jobs(run_logs_dir); run_logs_dir is only named in the messages.
    """
    finished = [record for record in records if record.finished]
    if not finished:
        raise JobLookupError(
            f"no finished job in {run_logs_dir} (no run log names an existing manifest: no job has reached its HDF5 "
            "check yet)"
        )
    newer = finished[0]
    identity = manifest_identity(newer.manifest)
    if identity is None:
        raise JobLookupError(f"cannot read the manifest {newer.manifest} of job {newer.jobid}")
    for record in finished[1:]:
        if manifest_identity(record.manifest) == identity:
            return record, newer
    ensemble, cfg, job_type, _ = identity
    raise JobLookupError(
        f"job {newer.jobid} ({job_type}, ensemble {ensemble}, cfg {cfg}) is the only finished job of its kind in "
        f"{run_logs_dir}: there is no earlier run of it to compare with"
    )

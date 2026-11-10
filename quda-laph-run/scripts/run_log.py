"""Write the submission-time run-log header for a newly submitted SLURM job.

Called from run_jobs.py right after submit_job.sh's sbatch call returns a job id. Writes
run_logs/time_<timestamp>_jobid_<jobid>.log with everything known at submission time (job id,
timestamp, config/job metadata, .xml/.sh/.out/.log paths); the text itself comes from
jinja_templates/run_log_header.log.jinja (via scripts/render.py). See scripts/run_log.sh for the
compute-node side, which appends a runtime block and a result footer (status, duration, sacct
output) to the same file once the job actually runs - or, for a job submitted directly via
`bash submit_job.sh` rather than through this module, builds the header itself instead.
"""
import getpass
import socket
from datetime import datetime
from pathlib import Path

from . import render


def run_log_filename(jobid: str, submitted_at: datetime) -> str:
    """Return the run log's file name, e.g. "time_20260102_030405_jobid_1234567.log".

    The timestamp first makes the files sort in submission order. scripts/run_log.sh finds the
    file again on the compute node by globbing for "*_jobid_<jobid>.log", so the name must
    keep ending that way.
    """
    return f"time_{submitted_at.strftime('%Y%m%d_%H%M%S')}_jobid_{jobid}.log"


def write_run_log_header(
    run_logs_dir: Path,
    jobid: str,
    name: str,
    job: dict,
    cluster: dict,
    cfg: int,
    yaml_path: Path,
    run_dir: Path,
    xml_path: Path,
    sh_path: Path,
    out_path: Path,
    log_path: Path,
    sbatch_cmd: list,
) -> Path:
    """Write the header of job `jobid`'s run log into `run_logs_dir` and return its path.

    The arguments are described in render.render_run_log_header(). The submission time, the
    login node's host name and the user are looked up here, at the moment of submission.
    """
    run_logs_dir.mkdir(parents=True, exist_ok=True)
    submitted_at = datetime.now()
    header_path = run_logs_dir / run_log_filename(jobid, submitted_at)
    header_path.write_text(
        render.render_run_log_header(
            jobid=jobid,
            name=name,
            job=job,
            cluster=cluster,
            cfg=cfg,
            yaml_path=yaml_path,
            run_dir=run_dir,
            xml_path=xml_path,
            sh_path=sh_path,
            out_path=out_path,
            log_path=log_path,
            sbatch_cmd=sbatch_cmd,
            submitted_at=submitted_at,
            hostname=socket.gethostname(),
            user=getpass.getuser(),
        )
    )
    return header_path

"""Write the submission-time run-log header for a newly submitted SLURM job.

Called from run_jobs.py right after submit_job.sh's sbatch call returns a job id. Writes
run_logs/time_<timestamp>_jobid_<jobid>.log with everything known at submission time (job id,
timestamp, config/job metadata, .xml/.sh/.out/.log paths). See scripts/run_log.sh for the
compute-node side, which appends a runtime block and a result footer (status, duration, sacct
output) to the same file once the job actually runs - or, for a job submitted directly via
`bash submit_job.sh` rather than through this module, builds the header itself instead.
"""
import getpass
import socket
from datetime import datetime
from pathlib import Path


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
    run_logs_dir.mkdir(parents=True, exist_ok=True)
    now = datetime.now()
    timestamp = now.strftime("%Y%m%d_%H%M%S")
    header_path = run_logs_dir / f"time_{timestamp}_jobid_{jobid}.log"

    lines = [
        "======================================================================",
        f"Run log: {name}  (job id {jobid})",
        f"Submitted   : {now.strftime('%Y-%m-%d %H:%M:%S')}",
        f"Submitted from (login node) : {socket.gethostname()}",
        f"User        : {getpass.getuser()}",
        f"Yaml config : {yaml_path.resolve()}",
        f"Cfg         : {cfg}",
        f"Job type    : {job['type']}",
        f"Cluster     : account={cluster['account']} partition={cluster['partition']}",
        f"Run dir     : {run_dir.resolve()}",
        f"XML path    : {xml_path}",
        f"Script path : {sh_path}",
        f"Out path (SBATCH --output)       : {out_path}",
        f"Log path (program stdout+stderr) : {log_path}",
        f"GPU monitor : {job['slurm'].get('gpu_monitor', False)}",
        f"Submitted via : {' '.join(str(x) for x in sbatch_cmd)}",
        "======================================================================",
        "",
    ]
    header_path.write_text("\n".join(lines))
    return header_path

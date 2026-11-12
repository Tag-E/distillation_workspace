#!/usr/bin/env python3
# /// script
# requires-python = ">=3.9"
# dependencies = [
#     "pyyaml",
#     "jinja2",
# ]
# ///
"""Submit every job generated for a given run_details/*.yaml file.

Usage (with fyn - a community fork of uv that reads the PEP 723 "script" block above and installs
pyyaml and jinja2 into a cached, isolated environment for you, so no venv/pip step is needed;
install fyn itself once with `python3 -m pip install --user fyn`):
    fyn run run_jobs.py [--yaml run_details/my_run.yaml] [--dry-run]
                         [--cfg N | --cfg-range MIN MAX STEP]

Usage (plain python3, if pyyaml and jinja2 are already importable - jinja2 renders the run-log
header, from jinja_templates/run_log_header.log.jinja):
    ./run_jobs.py [--yaml run_details/my_run.yaml] [--dry-run] [--cfg N | --cfg-range MIN MAX STEP]

For every (config number, job template) pair resolved from the yaml (same resolution as
generate_jobs.py - pass the same --cfg/--cfg-range if you used an override there), runs
jobs/<name>/submit_job.sh, which itself copies the input xml + slurm script into the shared
scratch run directory and submits them from there. Run ./generate_jobs.py first to create
these submit_job.sh files.
"""
import argparse
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from scripts import path_policy, run_log, schema

# The two lines of submit_job.sh's output that this script reads: the SLURM job id, and the run directory the
# job was submitted into. ^ and $ match at line starts/ends because of re.MULTILINE.
JOBID_RE = re.compile(r"^JOBID=(\d+)$", re.MULTILINE)
RUN_DIR_RE = re.compile(r"^RUN_DIR=(.+)$", re.MULTILINE)

HERE = Path(__file__).resolve().parent


def run_dir_of_submission(submit_output: str, config: dict, cfg: int):
    """Return the run directory a job was submitted into, or None if it cannot be known.

    The run directory is <paths.output_dir>/cfg<NNNN> with the placeholders of output_dir filled in when the job
    was GENERATED - including {date} and {timestamp}, whose values only the generated submit_job.sh still holds.
    So it is read from the "RUN_DIR=..." line the script prints, never worked out from the yaml again.

    A submit_job.sh generated before that line existed doesn't print it. The run directory is then rebuilt from
    the yaml, which gives the same result unless output_dir depends on the clock: then None is returned.
    """
    match = RUN_DIR_RE.search(submit_output)
    if match:
        return Path(match.group(1))
    output_dir = path_policy.output_dir_without_clock(config, cfg)
    if output_dir is None:
        return None
    return output_dir / schema.run_dir_name(cfg)


def parse_args():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--yaml", type=Path, help="path to a run_details/*.yaml file")
    p.add_argument("--dry-run", action="store_true", help="list what would be submitted, but don't submit anything")
    p.add_argument("--cfg", type=int, default=None, help="override paths.cfg/cfg_range with a single config number")
    p.add_argument(
        "--cfg-range",
        type=int,
        nargs=3,
        default=None,
        metavar=("MIN", "MAX", "STEP"),
        help="override paths.cfg/cfg_range with range(MIN, MAX, STEP) - MAX is exclusive",
    )
    return p.parse_args()


def main():
    args = parse_args()

    yaml_path = schema.resolve_yaml_path(args.yaml, HERE / "run_details")
    config = schema.load_yaml(yaml_path)
    schema.validate_config(config, yaml_path)
    print(f"Loaded {yaml_path}")

    cli_cfg_range = tuple(args.cfg_range) if args.cfg_range else None
    cfg_list = schema.resolve_cfg_list(config, yaml_path, args.cfg, cli_cfg_range)

    job_templates = config["jobs"]
    jobs_root = HERE / "jobs"

    resolved = []
    for cfg in cfg_list:
        for job in job_templates:
            name = schema.resolve_job_dir_name(job, cfg)
            resolved.append((cfg, job, name, jobs_root / name / "submit_job.sh"))

    missing = [name for _, _, name, submit_script in resolved if not submit_script.is_file()]
    if missing:
        print(
            "The following jobs have not been generated yet (missing jobs/<name>/submit_job.sh):",
            file=sys.stderr,
        )
        for name in missing:
            print(f"  - {name}", file=sys.stderr)
        print(
            "\nRun ./generate_jobs.py first (with the same --yaml/--cfg/--cfg-range), "
            "then re-run this script.",
            file=sys.stderr,
        )
        sys.exit(1)

    if args.dry_run:
        print(f"Dry run OK - would submit {len(resolved)} job(s):")
        for _, _, name, submit_script in resolved:
            print(f"  {submit_script}")
        return

    run_logs_dir = HERE / "run_logs"

    for cfg, job, name, submit_script in resolved:
        print(f"--- Submitting {name} ---")
        result = subprocess.run([str(submit_script)], capture_output=True, text=True)
        sys.stdout.write(result.stdout)
        sys.stderr.write(result.stderr)
        if result.returncode != 0:
            print(
                f"submit_job.sh failed for {name} (exit {result.returncode}) - aborting batch.",
                file=sys.stderr,
            )
            sys.exit(result.returncode)
        run_dir = run_dir_of_submission(result.stdout, config, cfg)
        if run_dir is not None:
            print(f"    Output going to: {run_dir.resolve()}/")

        match = JOBID_RE.search(result.stdout)
        if not match:
            print(
                f"    Warning: could not parse a job id from sbatch's output for {name}; "
                "skipping its run_logs entry (the job itself was still submitted).",
                file=sys.stderr,
            )
            continue
        jobid = match.group(1)

        if run_dir is None:
            print(
                f"    Warning: cannot tell the run directory of {name}: its submit_job.sh predates the RUN_DIR "
                "line and paths.output_dir uses {date}/{timestamp}. Skipping its run_logs entry (the job itself "
                "was still submitted) - regenerate the jobs with generate_jobs.py to avoid this.",
                file=sys.stderr,
            )
            continue

        run_dir_abs = run_dir.resolve()
        header_path = run_log.write_run_log_header(
            run_logs_dir=run_logs_dir,
            jobid=jobid,
            name=name,
            job=job,
            cluster=config["cluster"],
            cfg=cfg,
            yaml_path=yaml_path,
            run_dir=run_dir,
            xml_path=run_dir_abs / schema.xml_filename(job, cfg),
            sh_path=run_dir_abs / schema.sh_filename(name),
            out_path=run_dir_abs / schema.out_filename(name),
            log_path=run_dir_abs / schema.log_filename(name),
            sbatch_cmd=[str(submit_script)],
        )
        print(f"    Run log: {header_path}")


if __name__ == "__main__":
    main()

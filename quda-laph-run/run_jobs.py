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
jobs/<name>/submit_job.sh: a link to the job's submit script (at paths.submit_script_file), which
makes the shared run directory on scratch, submits the job's SLURM job script and writes the header
of the job's run log. Run `fyn run generate_jobs.py` first (same options) to create these submit
scripts.

Submit scripts generated before the run log was written at submission (they copied the job's files
into the run directory, and print no RUN_LOG_STUB= line) still work: for those, this script writes
the run-log header itself, into run_logs/, as it always did (scripts/run_log.py).
"""
import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from scripts import path_policy, repo_paths, run_log, schema

# The lines of submit_job.sh's output that this script reads: the SLURM job id, the run directory the job was
# submitted into, the run-log stub (printed only by submit scripts that write the run log themselves) and the run
# log they wrote. ^ and $ match at line starts/ends because of re.MULTILINE.
JOBID_RE = re.compile(r"^JOBID=(\d+)$", re.MULTILINE)
RUN_DIR_RE = re.compile(r"^RUN_DIR=(.+)$", re.MULTILINE)
RUN_LOG_STUB_RE = re.compile(r"^RUN_LOG_STUB=(.+)$", re.MULTILINE)
RUN_LOG_RE = re.compile(r"^RUN_LOG=(.+)$", re.MULTILINE)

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

    # jobs/<name>/submit_job.sh is a link to the job's submit script. is_file() follows the link, so it is False
    # both when nothing is there and when the link's target is gone (e.g. deleted from scratch, or purged there):
    # is_symlink() tells the two apart.
    missing = [(name, submit_script) for _, _, name, submit_script in resolved if not submit_script.is_file()]
    dangling = [(name, submit_script) for name, submit_script in missing if submit_script.is_symlink()]
    if dangling:
        print("The submit scripts of the following jobs no longer exist (their links point nowhere):", file=sys.stderr)
        for name, submit_script in dangling:
            print(f"  - {name}: {submit_script} -> {os.readlink(submit_script)}", file=sys.stderr)
    not_generated = [name for name, submit_script in missing if not submit_script.is_symlink()]
    if not_generated:
        print(
            "The following jobs have not been generated yet (missing jobs/<name>/submit_job.sh):",
            file=sys.stderr,
        )
        for name in not_generated:
            print(f"  - {name}", file=sys.stderr)
    if missing:
        # Point to the documented runner (fyn, see the module docstring) rather than
        # ./generate_jobs.py, which only works where pyyaml and jinja2 are already installed.
        print(
            "\nRun `fyn run generate_jobs.py` first (with the same --yaml/--cfg/--cfg-range), "
            "then re-run this script.",
            file=sys.stderr,
        )
        sys.exit(1)

    if args.dry_run:
        print(f"Dry run OK - would submit {len(resolved)} job(s):")
        for _, _, name, submit_script in resolved:
            print(f"  {submit_script}")
        return

    # Only used for submit scripts of the old layout (see the end of the loop below).
    run_logs_dir = repo_paths.local_run_logs_dir(HERE)

    for cfg, job, name, submit_script in resolved:
        print(f"--- Submitting {name} ---")
        # Run through bash rather than executing the file: this works whatever the file's permissions, and also
        # on a file system mounted without the right to execute programs (noexec), as scratch may be.
        result = subprocess.run(["bash", str(submit_script)], capture_output=True, text=True)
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

        if RUN_LOG_STUB_RE.search(result.stdout):
            # A submit script of the current layout: it wrote the run log itself, with every path of the job.
            run_log_match = RUN_LOG_RE.search(result.stdout)
            if run_log_match:
                print(f"    Run log: {run_log_match.group(1)}")
            else:
                print(
                    f"    Warning: the submit script of {name} could not write its run log (see above); the job "
                    "itself was submitted, and scripts/run_log.sh writes a shorter header when it starts.",
                    file=sys.stderr,
                )
            continue

        # From here on: a submit script generated before the run log was written at submission. It printed no
        # RUN_LOG_STUB= line, its job files are in the run directory, and the run-log header is written here, into
        # run_logs/, exactly as before.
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

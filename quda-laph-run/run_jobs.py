#!/usr/bin/env python3
# /// script
# requires-python = ">=3.9"
# dependencies = [
#     "pyyaml",
# ]
# ///
"""Submit every job generated for a given run_details/*.yaml file.

Usage (with uv - handles the pyyaml dependency automatically, no venv/pip step needed):
    module load uv
    uv run run_jobs.py [--yaml run_details/my_run.yaml] [--dry-run]
                        [--cfg N | --cfg-range MIN MAX STEP]

Usage (plain python3, if pyyaml is already importable):
    ./run_jobs.py [--yaml run_details/my_run.yaml] [--dry-run] [--cfg N | --cfg-range MIN MAX STEP]

For every (config number, job template) pair resolved from the yaml (same resolution as
generate_jobs.py - pass the same --cfg/--cfg-range if you used an override there), runs
jobs/<name>/submit_job.sh, which itself copies the input xml + slurm script into the shared
scratch run directory and submits them from there. Run ./generate_jobs.py first to create
these submit_job.sh files.
"""
import argparse
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from scripts import schema

HERE = Path(__file__).resolve().parent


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
    output_dir = Path(config["paths"]["output_dir"])

    resolved = []
    for cfg in cfg_list:
        run_dir = output_dir / f"cfg{schema.padded_cfg(cfg)}"
        for job in job_templates:
            name = schema.resolve_job_dir_name(job, cfg)
            resolved.append((name, jobs_root / name / "submit_job.sh", run_dir))

    missing = [name for name, submit_script, _ in resolved if not submit_script.is_file()]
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
        for name, submit_script, run_dir in resolved:
            print(f"  {submit_script}")
        return

    for name, submit_script, run_dir in resolved:
        print(f"--- Submitting {name} ---")
        subprocess.run([str(submit_script)], check=True)
        print(f"    Output going to: {run_dir.resolve()}/")


if __name__ == "__main__":
    main()

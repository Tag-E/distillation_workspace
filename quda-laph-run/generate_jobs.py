#!/usr/bin/env python3
# /// script
# requires-python = ">=3.9"
# dependencies = [
#     "pyyaml",
# ]
# ///
"""Generate quda_laph SLURM job scripts + XML input from a run_details/*.yaml file.

Usage (with uv - handles the pyyaml dependency automatically, no venv/pip step needed):
    module load uv
    uv run generate_jobs.py [--yaml run_details/my_run.yaml] [--yes] [--dry-run]

Usage (plain python3, if pyyaml is already importable):
    ./generate_jobs.py [--yaml run_details/my_run.yaml] [--yes] [--dry-run]

Reads a yaml file describing an ensemble, cluster/account info, and a batch of jobs
(perams and/or checks) and writes, for each job, a jobs/<name>/ folder containing the
quda_laph input XML and the SLURM submission script - automatically pointed at this
repo's own quda-laph-build install and adapted to whichever quda_laph branch is built.
"""
import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from scripts import repo_paths, schema, slurm_template, xml_builders

HERE = Path(__file__).resolve().parent


def parse_args():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--yaml", type=Path, help="path to a run_details/*.yaml file")
    p.add_argument("--yes", "-y", action="store_true", help="overwrite existing job directories without prompting")
    p.add_argument("--dry-run", action="store_true", help="validate and report, but don't write any files")
    return p.parse_args()


def resolve_yaml_path(explicit: Path, run_details_dir: Path) -> Path:
    if explicit:
        return explicit
    candidates = sorted(p for p in run_details_dir.glob("*.yaml") if p.name != "example.yaml")
    if not candidates:
        print(
            f"No yaml file found in {run_details_dir}.\n"
            "Copy run_details/example.yaml, fill in your account/ensemble/paths, and re-run.",
            file=sys.stderr,
        )
        sys.exit(1)
    if len(candidates) > 1:
        names = ", ".join(p.name for p in candidates)
        print(
            f"Multiple yaml files found in {run_details_dir}: {names}\nPass --yaml to pick one.",
            file=sys.stderr,
        )
        sys.exit(1)
    return candidates[0]


def confirm_overwrite(job_dir: Path) -> None:
    print(f"Found an existing job directory:\n  - {job_dir}")
    reply = input("Overwrite it and continue? [y/N] ")
    if reply.strip().lower() != "y":
        print("Aborting. Remove it manually, re-run with --yes, or rename the job.", file=sys.stderr)
        sys.exit(1)


def main():
    args = parse_args()

    repo_root = repo_paths.find_repo_root()
    quda_exec = repo_paths.require_quda_laph_built(repo_root)
    variant = repo_paths.detect_schema_variant(quda_exec)
    note = "" if variant == "develop" else " (checks jobs not available on this build)"
    print(f"Detected quda_laph build: {variant}{note}")
    print(f"Using quda_laph executable: {quda_exec}")

    yaml_path = resolve_yaml_path(args.yaml, HERE / "run_details")
    config = schema.load_yaml(yaml_path)
    schema.validate_config(config, yaml_path)
    print(f"Loaded {yaml_path}")

    jobs = config["jobs"]
    resolved = [(schema.resolve_job_dir_name(job), job) for job in jobs]
    jobs_root = HERE / "jobs"

    # Pre-flight: capability checks + overwrite confirmations, before writing anything.
    for name, job in resolved:
        repo_paths.require_task_supported(variant, job["type"])
        job_dir = jobs_root / name
        if job_dir.exists() and not args.yes:
            confirm_overwrite(job_dir)

    if args.dry_run:
        print(f"Dry run OK - would generate {len(resolved)} job(s): {[n for n, _ in resolved]}")
        return

    sbatch_cmds = []
    for name, job in resolved:
        job_dir = jobs_root / name
        job_dir.mkdir(parents=True, exist_ok=True)

        xml_filename = f"input_{job['type']}_cfg{job['config_number']}.xml"
        xml_path = job_dir / xml_filename
        root_verbosity = config.get("verbosity", "none")
        if job["type"] == "checks":
            root = xml_builders.build_checks_xml(job, config["ensemble"], config["paths"], root_verbosity)
        else:
            root = xml_builders.build_perams_xml(
                job, config["ensemble"], config["paths"], variant, root_verbosity
            )
        xml_builders.write_xml(root, xml_path)

        sh_path = job_dir / f"{name}.sh"
        sh_text = slurm_template.render_slurm_script(
            job, config["cluster"], repo_root, quda_exec, job_dir, xml_filename, sh_path
        )
        sh_path.write_text(sh_text)
        os.chmod(sh_path, 0o755)

        sbatch_cmds.append(f"sbatch {sh_path.resolve()}")
        print(f"Generated {job_dir}/")
        print(f"  {xml_path.name}")
        print(f"  {sh_path.name}")

    print("\nSubmit with:")
    for cmd in sbatch_cmds:
        print(f"  {cmd}")


if __name__ == "__main__":
    main()

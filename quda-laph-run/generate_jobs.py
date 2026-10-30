#!/usr/bin/env python3
# /// script
# requires-python = ">=3.9"
# dependencies = [
#     "pyyaml",
# ]
# ///
"""Generate quda_laph SLURM job scripts + XML input from a run_details/*.yaml file.

Usage (with fyn - a community fork of uv that reads the PEP 723 "script" block above and installs
pyyaml into a cached, isolated environment for you, so no venv/pip step is needed; install fyn
itself once with `python3 -m pip install --user fyn`):
    fyn run generate_jobs.py [--yaml run_details/my_run.yaml] [--overwrite] [--dry-run]
                              [--cfg N | --cfg-range MIN MAX STEP]
                              [--variant develop|ccmake_compat]

Usage (plain python3, if pyyaml is already importable):
    ./generate_jobs.py [--yaml run_details/my_run.yaml] [--overwrite] [--dry-run]
                        [--cfg N | --cfg-range MIN MAX STEP]
                        [--variant develop|ccmake_compat]

Reads a yaml file describing an ensemble, cluster/account info, a config-number selection
(paths.cfg or paths.cfg_range, or overridden with --cfg/--cfg-range), and a batch of job
templates (any mix of perams, gen_perams, checks and merge). For every (config number, job
template) pair it writes a jobs/<name>/ folder containing exactly 3 files: the quda_laph input
XML, the SLURM submission script, and a submit_job.sh that copies both into the shared scratch
run directory (paths.output_dir) and submits from there - automatically pointed at this repo's
own quda-laph-build install and adapted to whichever quda_laph branch is built (detected by
probing the installed binary; pass
--variant to assert it yourself if a private fork's binary doesn't match either known signature -
see "Running quda_laph jobs" in the README). Use run_jobs.py to submit an entire batch at once.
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
    p.add_argument("--overwrite", action="store_true", help="overwrite existing job directories without prompting")
    p.add_argument("--dry-run", action="store_true", help="validate and report, but don't write any files")
    p.add_argument("--cfg", type=int, default=None, help="override paths.cfg/cfg_range with a single config number")
    p.add_argument(
        "--cfg-range",
        type=int,
        nargs=3,
        default=None,
        metavar=("MIN", "MAX", "STEP"),
        help="override paths.cfg/cfg_range with range(MIN, MAX, STEP) - MAX is exclusive",
    )
    p.add_argument(
        "--variant",
        choices=["develop", "ccmake_compat"],
        default=None,
        help=(
            "assert the quda_laph schema variant instead of auto-detecting it from the "
            "installed binary - use this if a private fork's binary doesn't match either "
            "known signature exactly (e.g. local patches that touch one of the probed tags "
            "without changing which tasks are registered). Bypasses the safety check the "
            "auto-detection provides, so you're responsible for confirming this matches your "
            "build's actual task registration and XML tag placement."
        ),
    )
    return p.parse_args()


def confirm_overwrite(job_dir: Path) -> None:
    print(f"Found an existing job directory:\n  - {job_dir}")
    reply = input("Overwrite it and continue? [y/N] ")
    if reply.strip().lower() != "y":
        print("Aborting. Remove it manually, re-run with --overwrite, or rename the job.", file=sys.stderr)
        sys.exit(1)


def main():
    args = parse_args()

    repo_root = repo_paths.find_repo_root()
    quda_exec = repo_paths.require_quda_laph_built(repo_root)
    if args.variant:
        variant = args.variant
        print(f"Using quda_laph schema variant override: {variant} (--variant, auto-detection skipped)")
    else:
        variant = repo_paths.detect_schema_variant(quda_exec)
        note = "" if variant == "develop" else " (checks/merge jobs not available on this build)"
        print(f"Detected quda_laph build: {variant}{note}")
    print(f"Using quda_laph executable: {quda_exec}")

    yaml_path = schema.resolve_yaml_path(args.yaml, HERE / "run_details")
    config = schema.load_yaml(yaml_path)
    schema.validate_config(config, yaml_path)
    print(f"Loaded {yaml_path}")

    cli_cfg_range = tuple(args.cfg_range) if args.cfg_range else None
    cfg_list = schema.resolve_cfg_list(config, yaml_path, args.cfg, cli_cfg_range)

    job_templates = config["jobs"]
    output_dir = Path(config["paths"]["output_dir"])
    jobs_root = HERE / "jobs"

    resolved = [
        (cfg, job, schema.resolve_job_dir_name(job, cfg))
        for cfg in cfg_list
        for job in job_templates
    ]

    # Pre-flight: capability checks + overwrite confirmations, before writing anything.
    # This only ever touches jobs/<name>/ - the shared scratch output_dir is untouched by
    # this script; only submit_job.sh writes there, at submit time.
    # Whether the build supports a job depends only on the job's type, not on the config
    # number, so each distinct type is checked once, in template order (dict.fromkeys
    # de-duplicates while keeping the order, so the first failure reported is the same as
    # when every job was checked). This also avoids re-reading the binary for every config
    # when probing for gen_perams' task.
    for job_type in dict.fromkeys(job["type"] for job in job_templates):
        repo_paths.require_task_supported(variant, job_type, quda_exec)
    for cfg, job, name in resolved:
        job_dir = jobs_root / name
        if job_dir.exists() and not args.overwrite:
            if args.dry_run:
                print(f"Dry run: existing job directory would need --overwrite or confirmation: {job_dir}")
            else:
                confirm_overwrite(job_dir)

    if args.dry_run:
        print(f"Dry run OK - would generate {len(resolved)} job(s): {[n for _, _, n in resolved]}")
        return

    # Root-level <Verbosity> of every generated XML (the QUDA-wide default; individual tasks can
    # still override it with their own <Verbosity>). It comes from the yaml's top-level
    # `verbosity` key, defaults to "none" when that key is absent, and is the same for every job
    # and config, so it is read once here rather than on every pass of the loop below.
    root_verbosity = config.get("verbosity", "none")

    for cfg, job, name in resolved:
        job_dir = jobs_root / name
        job_dir.mkdir(parents=True, exist_ok=True)

        xml_filename = f"in_params_{job['type']}_cfg{schema.padded_cfg(cfg)}.xml"
        xml_path = job_dir / xml_filename
        if job["type"] == "checks":
            root = xml_builders.build_checks_xml(job, config["ensemble"], config["paths"], cfg, root_verbosity)
        elif job["type"] == "merge":
            root = xml_builders.build_merge_xml(job, config["ensemble"], config["paths"], cfg, root_verbosity)
        elif job["type"] == "gen_perams":
            root = xml_builders.build_gen_perams_xml(
                job, config["ensemble"], config["paths"], variant, cfg, root_verbosity
            )
        else:
            root = xml_builders.build_perams_xml(
                job, config["ensemble"], config["paths"], variant, cfg, root_verbosity
            )
        xml_builders.write_xml(root, xml_path)

        run_dir = output_dir / f"cfg{schema.padded_cfg(cfg)}"  # shared across job types for this cfg

        sh_path = job_dir / f"in_job_{name}.sh"
        sh_path.write_text(
            slurm_template.render_slurm_script(
                job, config["cluster"], repo_root, quda_exec, run_dir, xml_filename, name,
                cfg, yaml_path, variant,
            )
        )
        os.chmod(sh_path, 0o755)

        submit_path = job_dir / "submit_job.sh"
        submit_path.write_text(slurm_template.render_submit_script(job_dir, run_dir, xml_filename, name))
        os.chmod(submit_path, 0o755)

        print(f"Generated {job_dir}/")
        print(f"  {xml_path.name}")
        print(f"  {sh_path.name}")
        print(f"  {submit_path.name}")

    print("\nSubmit each job:")
    for _, _, name in resolved:
        print(f"  bash jobs/{name}/submit_job.sh")
    print(f"\nOr submit all of them at once with:\n  fyn run run_jobs.py --yaml {yaml_path}")


if __name__ == "__main__":
    main()

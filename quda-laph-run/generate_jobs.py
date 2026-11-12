#!/usr/bin/env python3
# /// script
# requires-python = ">=3.9"
# dependencies = [
#     "pyyaml",
#     "jinja2",
# ]
# ///
"""Generate quda_laph SLURM job scripts + XML input from a run_details/*.yaml file.

Usage (with fyn - a community fork of uv that reads the PEP 723 "script" block above and installs
pyyaml and jinja2 into a cached, isolated environment for you, so no venv/pip step is needed;
install fyn itself once with `python3 -m pip install --user fyn`):
    fyn run generate_jobs.py [--yaml run_details/my_run.yaml] [--overwrite] [--dry-run]
                              [--cfg N | --cfg-range MIN MAX STEP]
                              [--variant develop|ccmake_compat]

Usage (plain python3, if pyyaml and jinja2 are already importable):
    ./generate_jobs.py [--yaml run_details/my_run.yaml] [--overwrite] [--dry-run]
                        [--cfg N | --cfg-range MIN MAX STEP]
                        [--variant develop|ccmake_compat]

Reads a yaml file describing an ensemble, cluster/account info, a config-number selection
(paths.cfg or paths.cfg_range, or overridden with --cfg/--cfg-range), and a batch of job
templates (any mix of perams, gen_perams, checks and merge). For every (config number, job
template) pair it writes a jobs/<name>/ folder containing exactly 3 files, each rendered from
a Jinja template in jinja_templates/ (see scripts/render.py): the quda_laph input XML, the
SLURM submission script, and a submit_job.sh that copies both into the shared scratch
run directory (paths.output_dir) and submits from there - automatically pointed at this repo's
own quda-laph-build install and adapted to whichever quda_laph branch is built (detected by
probing the installed binary; pass
--variant to assert it yourself if a private fork's binary doesn't match either known signature -
see docs/Build-variant-detection.md). Use run_jobs.py to submit an entire batch at once.

The placeholders of the yaml's paths ({cfg}, {date}, {timestamp}, {homefolder}, ...) are filled
in here, with the moment this script started for {date}/{timestamp}. Before any job file is
written, the script checks that every absolute gauge configuration exists, and creates
paths.output_dir and the folder of every absolute path a job writes to (quda_laph does not
create folders itself) - see scripts/path_policy.py and docs/The-run_details-yaml.md.

The perambulator tasks compute the full set unless the yaml's top-level testing_mode is true, which allows subsets
(and is refused in production mode); the script prints the mode and warns when it is on - see
docs/The-run_details-yaml.md#testing-mode.
"""
import argparse
import getpass
import os
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from scripts import path_policy, render, repo_paths, schema

HERE = Path(__file__).resolve().parent


def parse_args():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--yaml", type=Path, help="path to a run_details/*.yaml file")
    p.add_argument("--overwrite", action="store_true", help="overwrite existing job directories without prompting")
    p.add_argument(
        "--dry-run",
        action="store_true",
        help="validate, render and report (incl. the folders that would be created), but don't write anything",
    )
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


def fail(yaml_path: Path, message: str) -> None:
    """Print "<yaml_path>: <message>" to stderr and exit with status 1, like the yaml checks of scripts/schema.py."""
    print(f"{yaml_path}: {message}", file=sys.stderr)
    sys.exit(1)


def confirm_overwrite(job_dir: Path) -> None:
    print(f"Found an existing job directory:\n  - {job_dir}")
    reply = input("Overwrite it and continue? [y/N] ")
    if reply.strip().lower() != "y":
        print("Aborting. Remove it manually, re-run with --overwrite, or rename the job.", file=sys.stderr)
        sys.exit(1)


def warn_if_other_user(config: dict) -> None:
    """Warn on stderr if cluster.userid, used in a path, is not the user running this script.

    A copied yaml with someone else's user id would otherwise create folders (and later write data) in that
    user's part of the project's scratch space - which the project group can often write to. Only a warning: a
    shared or service account may be intended. Nothing is said when no path uses {userid}.
    """
    if "userid" not in path_policy.placeholders_used(config):
        return
    try:
        # getpass.getuser() reads $LOGNAME/$USER (or the password database): the login name on the cluster.
        login = getpass.getuser()
    except Exception:  # noqa: BLE001 - no login name to compare with (unusual environment): nothing to say
        return
    userid = config["cluster"]["userid"]
    if userid != login:
        print(
            f"Warning: cluster.userid is {userid!r}, but you are logged in as {login!r} - the paths built from "
            "{userid} point into another user's folder.",
            file=sys.stderr,
        )


def warn_testing_mode() -> None:
    """Print a warning to stderr that the yaml's testing_mode is on, so that it cannot go unnoticed.

    With testing_mode true, every perambulator task gets <TestingMode>true</TestingMode>, which lets quda_laph compute
    the subsets the yaml selects (source LapH eigenvectors; for gen_perams also insertion times and inserted Dirac
    matrices). Their output files may then hold less than the full set - fine for a test run, wrong for production
    data. quda_laph prints a similar banner into the job's log.
    """
    print(
        "Warning: testing_mode is true - the perams and gen_perams tasks may compute subsets (of the source LapH "
        "eigenvectors, insertion times and Dirac matrices), so their output files may not hold the full set. Do not "
        "use them as production data.",
        file=sys.stderr,
    )


def render_job_files(resolved, cfg, name, variant, repo_root, quda_exec, run_dir, yaml_path, job_dir):
    """Render the 3 files of one job and return them as (path, text, executable) triples, without writing them.

    `resolved` is path_policy.resolve_job()'s result for this job and config number `cfg`: every file is rendered
    from its filled-in config and job (so no template ever sees an unfilled placeholder), and submit_job.sh
    creates its relative folders inside the run directory `run_dir`.
    """
    config, job = resolved.config, resolved.job
    xml_filename = schema.xml_filename(job, cfg)
    return [
        # The quda_laph input XML (jinja_templates/input_file.xml.jinja). The template picks the tasks from the
        # job's type and adapts tag placement to the build's variant; render_input_xml() also prints any warning
        # about options this build ignores.
        (job_dir / xml_filename, render.render_input_xml(config, job, cfg, variant), False),
        # The SLURM batch script (jinja_templates/slurm_job.sh.jinja). Executable, like any shell script, though
        # sbatch would not need that.
        (
            job_dir / schema.sh_filename(name),
            render.render_slurm_script(
                job, config["cluster"], name, cfg, variant, repo_root, quda_exec, run_dir, yaml_path
            ),
            True,
        ),
        # The helper that copies both files into run_dir and submits from there
        # (jinja_templates/submit_job.sh.jinja). It must be executable: run_jobs.py runs it directly, not through
        # `bash`.
        (
            job_dir / "submit_job.sh",
            render.render_submit_script(job_dir, run_dir, xml_filename, name, resolved.written_relative_dirs),
            True,
        ),
    ]


def main():
    # The moment of generation, which fills every {date} and {timestamp} of the yaml's paths. Taken once, first
    # thing, so that every job of the batch gets the same value.
    generated_at = datetime.now()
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

    clock = path_policy.clock_values(generated_at)
    production = "on" if config["paths"]["production"] else "off"
    print(f"Generation time: {{date}} = {clock['date']}, {{timestamp}} = {clock['timestamp']}")
    print(f"Production mode: {production}")
    # The top-level testing_mode (default off, never on together with production: validate_config() refuses that).
    testing = schema.testing_mode(config)
    print(f"Testing mode: {'on' if testing else 'off'}")
    if testing:
        warn_testing_mode()
    warn_if_other_user(config)

    job_templates = config["jobs"]
    jobs_root = HERE / "jobs"

    # One entry per (config number, job template): the job's name, and its paths with every placeholder filled
    # in (path_policy.ResolvedJob). Everything below works from these.
    resolved = []
    for cfg in cfg_list:
        for index, job in enumerate(job_templates):
            name = schema.resolve_job_dir_name(job, cfg)
            resolved_job = path_policy.resolve_job(config, job, cfg, generated_at, where=f"jobs[{index}]")
            resolved.append((cfg, job, name, resolved_job))
    resolved_jobs = [resolved_job for _, _, _, resolved_job in resolved]

    # Pre-flight: capability checks, inputs, overwrite confirmations - before writing anything.
    # Whether the build supports a job depends only on the job's type, not on the config
    # number, so each distinct type is checked once, in template order (dict.fromkeys
    # de-duplicates while keeping the order, so the first failure reported is the same as
    # when every job was checked). This also avoids re-reading the binary for every config
    # when probing for gen_perams' task.
    for job_type in dict.fromkeys(job["type"] for job in job_templates):
        repo_paths.require_task_supported(variant, job_type, quda_exec)

    # Every job reads its gauge configuration: a missing one would only fail after the queue wait. (A relative
    # gauge_config_file is relative to the run directory, which does not exist yet, so only absolute ones are
    # checked.)
    missing = path_policy.missing_gauge_configs(resolved_jobs)
    if missing:
        listing = "".join(f"\n  - {path}" for path in missing)
        fail(
            yaml_path,
            f"paths.gauge_config_file: {len(missing)} gauge configuration(s) do not exist:{listing}\n"
            "Fix paths.gauge_config_file or the config numbers (paths.cfg/cfg_range, --cfg/--cfg-range).",
        )

    for cfg, job, name, _ in resolved:
        job_dir = jobs_root / name
        if job_dir.exists() and not args.overwrite:
            if args.dry_run:
                print(f"Dry run: existing job directory would need --overwrite or confirmation: {job_dir}")
            else:
                confirm_overwrite(job_dir)

    # Render every file into memory first: a template error (e.g. a value the XML cannot hold) then stops the
    # script before it has created any folder or written any job - and --dry-run checks the rendering too.
    rendered = []  # (job_dir, [(path, text, executable), ...]) per job
    for cfg, job, name, resolved_job in resolved:
        job_dir = jobs_root / name
        # Shared by all job types of this cfg: e.g. a checks job reads the perambulator files a perams job of the
        # same cfg wrote there. Built from the filled-in output_dir, so it holds this run's {date}/{timestamp}.
        run_dir = resolved_job.output_dir / schema.run_dir_name(cfg)
        files = render_job_files(resolved_job, cfg, name, variant, repo_root, quda_exec, run_dir, yaml_path, job_dir)
        rendered.append((job_dir, files))

    # The folders the jobs write into: paths.output_dir and those of the absolute paths the jobs write to.
    # (Relative paths are relative to the run directory; submit_job.sh creates the run directory and the folders
    # inside it at submit time.) The folders that jobs only read from are not created; a missing one is reported.
    try:
        to_create = path_policy.directories_to_create(resolved_jobs)
    except path_policy.PathPolicyError as err:
        fail(yaml_path, str(err))
    for label, folder in path_policy.missing_read_dirs(resolved_jobs, set(to_create)):
        print(
            f"Warning: {label} reads from {folder}, which does not exist (no job of this yaml writes there) - "
            "check the path, and run the job that writes it first.",
            file=sys.stderr,
        )

    if args.dry_run:
        for folder in to_create:
            print(f"Dry run: would create folder {folder}")
        print(f"Dry run OK - would generate {len(resolved)} job(s): {[name for _, _, name, _ in resolved]}")
        return

    try:
        path_policy.create_directories(to_create)
    except path_policy.PathPolicyError as err:
        fail(yaml_path, str(err))
    for folder in to_create:
        print(f"Created folder {folder}")

    for job_dir, files in rendered:
        job_dir.mkdir(parents=True, exist_ok=True)
        for path, text, executable in files:
            path.write_text(text)
            if executable:
                os.chmod(path, 0o755)  # rwxr-xr-x
        print(f"Generated {job_dir}/")
        for path, _, _ in files:
            print(f"  {path.name}")

    print("\nSubmit each job:")
    for _, _, name, _ in resolved:
        print(f"  bash jobs/{name}/submit_job.sh")
    print(f"\nOr submit all of them at once with:\n  fyn run run_jobs.py --yaml {yaml_path}")


if __name__ == "__main__":
    main()

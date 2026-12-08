#!/usr/bin/env python3
# /// script
# requires-python = ">=3.9"
# dependencies = [
#     "numpy",
#     "h5py",
# ]
# ///
"""Convert the binary output of one quda_laph job (eigenvectors, eigenvalues, (generalized) perambulators) to HDF5.

You do not normally call this yourself: every perams and gen_perams job runs it right after quda_laph (with the
yaml's h5_conversion on, the default), on all nodes of its allocation, and writes the timings into its run log. See
wiki/H5-conversion.md. Call it by hand to convert the output of a job again, e.g. after the job ran out of walltime
during the conversion:

    module load Python SciPy-bundle h5py                     # or any Python with numpy and h5py
    python3 convert_to_h5.py run --manifest <run dir>/h5_conversion/<job folder>/manifest.json

(inside an salloc allocation, the work then runs as srun steps on its nodes; on a login node, as --workers local
processes). Up-to-date HDF5 files are skipped; --force converts them again.

A production job (paths.production true) also records the HDF5 files it wrote in quda-laph-run/production_data.csv,
when its whole conversion succeeded (wiki/H5-conversion.md#the-record-of-production-files). `record` does that on
request, without converting anything:

    python3 convert_to_h5.py record --manifest <run dir>/h5_conversion/<job folder>/manifest.json
    python3 convert_to_h5.py record --manifest <manifest> --production-log <quda-laph-run>/production_data.csv

Subcommands:
    run       the whole conversion: plan, fill (on all nodes / local processes), finalize - what the jobs call
    plan      phase 1: find the inputs, create the HDF5 files, write <work dir>/tasks.json
    fill      phase 2: one worker's share of the tasks (--rank/--workers, or SLURM_PROCID/SLURM_NTASKS); --retry runs
              every task not yet done
    finalize  phase 3: check, complete and rename the HDF5 files, record a production job's files; print the
              summary and append it to --run-log
    record    record the HDF5 files of a manifest that exist in the production log, converting nothing: the log of
              the manifest, or --production-log (for a job generated before the record existed)

The phases are normally started by `run`; they are subcommands so that `run` can start them as srun job steps.
The work directory is the manifest's folder unless --work-dir says otherwise.

Exit status: 0 = every HDF5 file written (or up to date, or an optional one without input), 1 = some HDF5 files
failed, 2 = the conversion could not run at all.
"""

import argparse
import sys
from pathlib import Path

# quda-laph-run/, so that `from scripts import ...` works however this file is started.
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from scripts import h5_convert  # noqa: E402  (import after the sys.path change above)


def parse_args(argv=None):
    """Return the command line as an argparse.Namespace: args.command (run, plan, fill, finalize or record) and its
    options.

    `argv` is the list of arguments to parse; None (the default) means the script's own, sys.argv[1:]. Every
    subcommand has its own options (see the module docstring): `run`, the one for people and jobs, has defaults for
    all but --manifest; the three phases, which `run` starts itself, need their --work-dir (plan also --manifest
    and --workers), and fill takes its --rank and --workers from srun's SLURM_PROCID and SLURM_NTASKS when they are
    not given. A missing subcommand or required option makes argparse print the usage and exit with status 2.
    """
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)

    run = commands.add_parser("run", help="plan, fill and finalize (what the jobs call)")
    run.add_argument("--manifest", required=True, help="the job's manifest.json")
    run.add_argument("--work-dir", help="the work directory (default: the manifest's folder)")
    run.add_argument("--run-log", help="the job's run log: the summary is appended to it")
    run.add_argument(
        "--launcher",
        choices=["auto", "srun", "local"],
        default="auto",
        help="srun job steps (inside SLURM), local processes, or auto (srun when inside a SLURM job)",
    )
    run.add_argument("--tasks-per-node", type=int, default=16, help="fill workers per node with srun (default 16)")
    run.add_argument("--workers", type=int, help="fill workers with the local launcher (default: CPUs, at most 8)")
    run.add_argument("--force", action="store_true", help="convert again even the HDF5 files that are up to date")
    run.add_argument(
        "--max-task-bytes",
        type=int,
        default=h5_convert.DEFAULT_MAX_TASK_BYTES,
        help="the largest slice of a data set one task holds in memory (default 1 GiB)",
    )

    plan = commands.add_parser("plan", help="phase 1")
    plan.add_argument("--manifest", required=True)
    plan.add_argument("--work-dir", required=True)
    plan.add_argument("--workers", type=int, required=True, help="the number of fill workers that will run")
    plan.add_argument("--force", action="store_true")
    plan.add_argument("--max-task-bytes", type=int, default=h5_convert.DEFAULT_MAX_TASK_BYTES)

    fill = commands.add_parser("fill", help="phase 2")
    fill.add_argument("--work-dir", required=True)
    fill.add_argument("--rank", type=int, help="this worker's number (default: SLURM_PROCID)")
    fill.add_argument("--workers", type=int, help="the number of workers (default: SLURM_NTASKS)")
    fill.add_argument("--retry", action="store_true", help="run every task that no report marks done")

    finalize = commands.add_parser("finalize", help="phase 3")
    finalize.add_argument("--work-dir", required=True)
    finalize.add_argument("--run-log", help="the job's run log: the summary is appended to it")

    record = commands.add_parser("record", help="record a manifest's HDF5 files in the production log")
    record.add_argument("--manifest", required=True, help="the job's manifest.json")
    record.add_argument(
        "--production-log",
        help="the log to record in (default: the manifest's production_log, which a production job's manifest names)",
    )
    return parser.parse_args(argv)


def main(argv=None) -> int:
    """Run the subcommand of the command line `argv` (default sys.argv[1:]) and return the exit status.

    Each subcommand is one function of scripts/h5_convert.py: run -> orchestrate(), plan -> plan(), fill -> fill(),
    finalize -> finalize(), record -> record_manifest(); their return value is the exit status (module docstring: 0,
    1 or 2). An error of the
    conversion as a whole (ConversionError, or an OSError such as an unreadable manifest) gives one line on stderr
    and status 2 (EXIT_ERROR) instead of a traceback.
    """
    args = parse_args(argv)
    try:
        if args.command == "run":
            return h5_convert.orchestrate(
                args.manifest,
                str(Path(__file__).resolve()),
                work_dir=args.work_dir,
                launcher=args.launcher,
                tasks_per_node=args.tasks_per_node,
                workers=args.workers,
                force=args.force,
                max_task_bytes=args.max_task_bytes,
                run_log=args.run_log,
            )
        if args.command == "plan":
            return h5_convert.plan(args.manifest, args.work_dir, args.workers, args.force, args.max_task_bytes)
        if args.command == "fill":
            return h5_convert.fill(args.work_dir, args.rank, args.workers, args.retry)
        if args.command == "record":
            return h5_convert.record_manifest(args.manifest, args.production_log)
        return h5_convert.finalize(args.work_dir, args.run_log)
    except (h5_convert.ConversionError, OSError) as err:
        # A problem of the conversion as a whole (an unreadable manifest, a work directory that cannot be
        # written, ...): one line instead of a traceback. Problems of single HDF5 files never get here.
        print(f"convert_to_h5.py {args.command}: {err}", file=sys.stderr)
        return h5_convert.EXIT_ERROR


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
# /// script
# requires-python = ">=3.9"
# dependencies = []
# ///
"""The record of production runs (quda-laph-run/production_runs.csv): list it, bring it up to date, delete failures.

Every production job (paths.production: true) records itself in production_runs.csv: when it is submitted, and when
it ends, as a success (quda_laph and the HDF5 check ran through) or a failure (anything else: a quda_laph error, a
failed check, the walltime, a node failure). Each row lists every file the run produced, sorted by type: input XML,
submit script, SLURM script, SLURM output, quda_laph log, run log (and its copy in run_logs/), HDF5 manifest and
HDF5 files. scripts/production_runs.py says exactly what is recorded, and
wiki/The-run_details-yaml.md#the-record-of-production-runs how to use it.

The failures are deleted by `clean`, which run_jobs.py also runs before it submits production jobs. It deletes their
job files in the production tree, but never an HDF5 file: a rerun of the job with the same input completes a partial
file (wiki/HDF5-files.md#restarts-and-killed-jobs). The end of the quda_laph log is kept in the copy of the run log in
quda-laph-run/run_logs/.

Usage (only the standard library: any python3 works, also `fyn run production_runs.py ...`):

    python3 production_runs.py list [--status failure]   # the current state of every production job
    python3 production_runs.py update                    # jobs that ended without a row of their own (sacct)
    python3 production_runs.py clean --dry-run           # what clean would delete
    python3 production_runs.py clean                     # update, then delete the files of the failures

The job scripts call `mark` (not meant to be used by hand):

    python3 production_runs.py mark submitted --job-id 42 --job-name perams_cfg2000 --file input_xml=/p/... ...
"""

import argparse
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from scripts import production_runs  # noqa: E402  (import after the sys.path change above)


def parse_args(argv=None) -> argparse.Namespace:
    """Parse the command line (see the module docstring)."""
    parser = argparse.ArgumentParser(
        description=__doc__.split("\n\n")[0],
        epilog="See wiki/The-run_details-yaml.md#the-record-of-production-runs.",
    )
    parser.add_argument(
        "--log",
        type=Path,
        default=production_runs.log_path(HERE),
        help="the record (default: %(default)s)",
    )
    commands = parser.add_subparsers(dest="command", required=True)

    show = commands.add_parser("list", help="print the current state of every production job")
    show.add_argument("--status", choices=production_runs.STATUSES, help="only the jobs in this state")

    commands.add_parser("update", help="give the jobs that ended without a row of their own a final row, from sacct")

    clean = commands.add_parser("clean", help="update, then delete the files of every failed run (never HDF5 files)")
    clean.add_argument("--dry-run", action="store_true", help="only print what would be deleted")
    clean.add_argument("--no-sacct", action="store_true", help="skip the update from sacct (e.g. no SLURM here)")

    mark = commands.add_parser("mark", help="append a row for one job (called by the job scripts)")
    mark.add_argument("status", choices=production_runs.STATUSES)
    mark.add_argument("--job-id", required=True, help="the SLURM job id")
    for column in production_runs.JOB_COLUMNS + ("exit_code", "reason"):
        mark.add_argument(f"--{column.replace('_', '-')}", dest=column, default="")
    mark.add_argument(
        "--file",
        action="append",
        default=[],
        metavar="TYPE=PATH",
        help=f"a file of the job, TYPE one of {', '.join(production_runs.FILE_TYPES[:-1])} (repeatable)",
    )
    return parser.parse_args(argv)


def run_mark(args) -> int:
    """Append one row (production_runs.mark()); return the exit status."""
    values = {column: getattr(args, column) for column in production_runs.JOB_COLUMNS + ("exit_code", "reason")}
    for item in args.file:
        kind, sep, path = item.partition("=")
        if not sep or kind not in production_runs.FILE_TYPES[:-1]:
            print(f"Error: --file {item!r}: expected TYPE=PATH, TYPE one of "
                  f"{', '.join(production_runs.FILE_TYPES[:-1])}", file=sys.stderr)  # fmt: skip
            return 2
        values[kind] = path
    production_runs.mark(args.log, args.status, args.job_id, values)
    return 0


def run_list(args) -> int:
    """Print the current state of every job (the last row of each)."""
    jobs = production_runs.latest(production_runs.read_log(args.log))
    shown = [row for row in jobs.values() if args.status in (None, row["status"])]
    if not shown:
        print(f"No production jobs{' in state ' + args.status if args.status else ''} in {args.log}")
        return 0
    for row in shown:
        print(f"{row['slurm_job_id']:>10}  {row['status']:<9}  {row['recorded_at']}  {row['job_name']:<24} "
              f"{row['reason']}")  # fmt: skip
    return 0


def run_update(args) -> int:
    """Run production_runs.update() and print the rows it wrote."""
    for row in production_runs.update(args.log):
        print(f"{row['slurm_job_id']}: {row['status']} ({row['reason']})")
    return 0


def run_clean(args) -> int:
    """Run production_runs.clean() and print a summary."""
    sacct = None if args.no_sacct or args.dry_run else production_runs.query_sacct
    result = production_runs.clean(args.log, HERE, dry_run=args.dry_run, sacct=sacct)
    for path, why in result.kept:
        print(f"  kept {path} ({why})")
    for job_id, why in result.skipped:
        print(f"  skipped job {job_id}: {why}")
    verb = "would be deleted" if args.dry_run else "deleted"
    print(f"{len(result.jobs)} failed run(s): {len(result.deleted)} file(s) {verb}")
    return 0


def main(argv=None) -> int:
    """Entry point: dispatch to the subcommand; errors of the record end the program with status 1."""
    args = parse_args(argv)
    handlers = {"mark": run_mark, "list": run_list, "update": run_update, "clean": run_clean}
    try:
        return handlers[args.command](args)
    except (production_runs.ProductionRunsError, OSError) as err:
        print(f"Error: {err} - see wiki/The-run_details-yaml.md#the-record-of-production-runs", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())

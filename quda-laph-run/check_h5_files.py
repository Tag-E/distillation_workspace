#!/usr/bin/env python3
# /// script
# requires-python = ">=3.9"
# dependencies = [
#     "numpy",
#     "h5py",
# ]
# ///
"""Check the HDF5 files that one quda_laph job wrote (and record those of a production job).

quda_laph (commit 3710ed8 or later of the fork) writes all its output in HDF5 itself: the smeared gauge field, the
LapH eigenvectors and eigenvalues, the perambulators and the generalized perambulators (wiki/HDF5-files.md). You do
not normally call this yourself: every job runs it right after quda_laph, and writes its summary
into the job's run log. It checks every file the job was generated to write (its manifest, scripts/h5_manifest.py):
that it exists, has the layout of its kind and the job's ensemble, config and times, and is complete (scripts/
h5_check.py says exactly what is checked). Call it by hand to check the files of a job again, e.g. after a rerun
completed them:

    module load Python SciPy-bundle h5py                     # or any Python with numpy and h5py
    python3 check_h5_files.py run --manifest <run dir>/h5_check/<job folder>/manifest.json

A production job (paths.production true) also records its HDF5 files in quda-laph-run/production_data.csv, when all
of them are in order (wiki/HDF5-files.md#the-record-of-production-files). `record` does that on request, for the
files that are in order:

    python3 check_h5_files.py record --manifest <run dir>/h5_check/<job folder>/manifest.json
    python3 check_h5_files.py record --manifest <manifest> --production-log <quda-laph-run>/production_data.csv

For a perams or gen_perams job, the summary also says how many solves the quda_laph log shows, and warns about those
that ended above the requested tolerance: quda_laph saves them all the same, and the file is complete
(wiki/HDF5-files.md#solves-above-the-tolerance). `solves` reads quda_laph logs for this on request: the logs named, the
logs of the manifests named, or with --production-runs those of every perams and gen_perams production run that
succeeded or is merged (quda-laph-run/production_runs.csv, or the file given), e.g. before a merge. It needs only the
standard library, so any python3 runs it:

    python3 check_h5_files.py solves --production-runs
    python3 check_h5_files.py solves --log <quda_laph log> --log <another> --manifest <manifest>

Subcommands:
    run       check the files, print the summary, append it to --run-log, record a production job's files (what the
              jobs call)
    record    record the files that are in order in the production log: the log of the manifest, or --production-log
    solves    read quda_laph logs for solves that ended above the requested tolerance

Exit status of run and record: 0 = every file in order (an optional one may be absent, and in testing mode one may be
incomplete), 1 = some file is missing, incomplete or not the expected one, 2 = the check could not run at all. The
solves above the tolerance do not change it. Exit status of solves: 0 = no solve above the requested tolerance, 1 =
some solve above it, 2 = a log or manifest could not be read, or there was no log to read.
"""

import argparse
import sys
from pathlib import Path

# quda-laph-run/, so that `from scripts import ...` works however this file is started.
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from scripts import h5_check, production_runs  # noqa: E402  (import after the sys.path change above)


def parse_args(argv=None):
    """Return the command line as an argparse.Namespace: args.command ("run", "record" or "solves") and its options.

    argparse prints the usage (the module docstring, via --help) and exits with status 2 on a bad command line.
    """
    # The whole module docstring is the usage that --help prints; RawDescriptionHelpFormatter keeps its line breaks.
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)

    run = commands.add_parser("run", help="check the files of a manifest (what the jobs call)")
    run.add_argument("--manifest", required=True, help="the job's manifest (<run dir>/h5_check/<job folder>/...)")
    run.add_argument("--run-log", default=None, help="the job's run log, to append the summary to")

    record = commands.add_parser(
        "record", help="record the files of a manifest that are in order in the production log"
    )
    record.add_argument("--manifest", required=True, help="the job's manifest")
    record.add_argument(
        "--production-log", default=None, help="the log to write (default: the manifest's own production_log)"
    )

    solves = commands.add_parser("solves", help="read quda_laph logs for solves above the requested tolerance")
    # action="append": the option may be given several times; each value is added to a list (empty if never given).
    solves.add_argument("--log", action="append", default=[], help="a quda_laph log (may be repeated)")
    solves.add_argument(
        "--manifest", action="append", default=[], help="a job's manifest, for its quda_laph log (may be repeated)"
    )
    # nargs="?" with const: "--production-runs" alone means the record of this repository, "--production-runs FILE"
    # another one; left out, the value is None and no production run is read.
    solves.add_argument(
        "--production-runs",
        nargs="?",
        const=str(production_runs.log_path(HERE)),
        default=None,
        metavar="CSV",
        help="the logs of the production runs that succeeded or are merged (default file: quda-laph-run/"
        "production_runs.csv)",
    )
    return parser.parse_args(argv)


def main(argv=None) -> int:
    """Run the subcommand of the command line; return its exit status (see the module docstring)."""
    args = parse_args(argv)
    if args.command == "run":
        # An empty --run-log (the job script passes "${RUN_LOG_FILE:-}", empty when there is no run log) means none.
        return h5_check.run(args.manifest, run_log=args.run_log or None)
    if args.command == "solves":
        if not (args.log or args.manifest or args.production_runs):
            print("Error: give the logs to read: --log, --manifest or --production-runs (see --help)", file=sys.stderr)
            return h5_check.EXIT_ERROR
        return h5_check.solve_report(args.manifest, args.log, args.production_runs)
    return h5_check.record_manifest(args.manifest, production_log=args.production_log)


if __name__ == "__main__":
    sys.exit(main())

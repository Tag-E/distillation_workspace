#!/usr/bin/env python3
# /// script
# requires-python = ">=3.9"
# dependencies = [
#     "numpy",
#     "h5py",
#     "matplotlib",
# ]
# ///
"""Compare two runs of the same quda_laph job, and write a report of where they differ (wiki/Comparing-jobs.md).

Two runs of the same job (same ensemble, configuration, job type and input) should give the same numbers, up to
floating-point rounding and the tolerance of the iterative solvers. Run the same job twice - before and after an
update of quda_laph, QUDA or the build, on two machines, in two contraction modes - and compare them:

    fyn run generate_jobs.py --yaml run_details/my_run.yaml   # twice, e.g. before and after rebuilding quda_laph
    fyn run run_jobs.py --yaml run_details/my_run.yaml
    fyn run compare_jobs.py                                   # once both jobs have ended

Which jobs (exactly one of these, or none):
    (none)                     the most recently submitted finished job, and the most recent finished job submitted
                               before it with the same ensemble, config, job type and lattice (a finished job is one
                               whose run log names the manifest of its HDF5 files: it has reached its HDF5 check)
    --jobids OLD NEW           the jobs with these SLURM job ids: OLD is the reference (job A), NEW is checked against
                               it (job B)
    --manifests OLD NEW        the jobs with these manifests (<run dir>/h5_check/<job folder>/manifest.json), for jobs
                               whose run logs are not in run_logs/
    --list                     list the jobs of run_logs/, newest first, and stop

Other options:
    --output-dir DIR           where the comparison's folder is made (default quda-laph-run/run_analysis/)
    --run-logs-dir DIR         the run_logs/ folder to look in (default quda-laph-run/run_logs/, e.g. that of
                               another checkout)
    --skip SECTION             leave a section out (repeatable): inputs, logs, gauge, eigen, perambulators,
                               gen_perambulators

The output: <output dir>/comparison_<job id A>_<job id B>/ with report.md (the report, with its figures eigen.png,
perambulators.png and gen_perambulators.png), summary.txt (also printed) and results.json (every number).

It reads the jobs' HDF5 files (one time slice or block at a time), their quda_laph logs and their input XMLs, and
writes nothing else. On a large lattice it reads all of both jobs' files: run it where the files are, e.g. on a login
node of the cluster.

Exit status: 0 = every check IDENTICAL, NOISE, EXPECTED or SKIPPED; 1 = some check SUSPECT or FAIL; 2 = the
comparison could not run (no such job, no manifest, jobs of different configs, numpy or h5py missing).
"""

import argparse
import os
import sys
from datetime import datetime
from pathlib import Path

# The comparison only reads HDF5 files, and HDF5's file locking fails on some parallel file systems (and is of no use
# to a reader): switch it off before h5py is imported, unless the environment already says otherwise.
os.environ.setdefault("HDF5_USE_FILE_LOCKING", "FALSE")

# quda-laph-run/, so that `from scripts import ...` works however this file is started.
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from scripts import job_lookup, repo_paths  # noqa: E402  (import after the sys.path change above)

# Where the comparison folders go by default: quda-laph-run/run_analysis/ (git-ignored), with the PDFs of
# analyze_perambulators.py.
DEFAULT_OUTPUT_DIR = HERE / "run_analysis"

# The sections, as --skip names them (scripts/comparison/driver.py, SECTION_KEYS; listed here too, so that --help
# and --list work without numpy and h5py).
SECTION_KEYS = ("inputs", "logs", "gauge", "eigen", "perambulators", "gen_perambulators")

# The exit statuses (see the module docstring).
EXIT_OK = 0
EXIT_DIFFERENCES = 1
EXIT_ERROR = 2

# Appended to the messages of a failed lookup: what to do instead.
LOOKUP_HINT = "name the two jobs with --jobids or --manifests (wiki/Comparing-jobs.md#choosing-the-two-jobs)"


def parse_args(argv=None):
    """Return the command line as an argparse.Namespace (see the module docstring for the options).

    argparse prints the usage (the module docstring, via --help) and exits with status 2 on a bad command line; so
    does a --jobids value that is not a job id (it becomes part of a file pattern).
    """
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    which = parser.add_mutually_exclusive_group()
    which.add_argument("--jobids", nargs=2, metavar=("OLD", "NEW"), help="the SLURM job ids of the two jobs")
    which.add_argument("--manifests", nargs=2, metavar=("OLD", "NEW"), help="the manifests of the two jobs")
    which.add_argument("--list", action="store_true", help="list the jobs of run_logs/ and stop")
    parser.add_argument("--output-dir", default=str(DEFAULT_OUTPUT_DIR), help="where the comparison folder is made")
    parser.add_argument("--run-logs-dir", default=None, help="the run_logs/ folder (default quda-laph-run/run_logs/)")
    parser.add_argument("--skip", action="append", default=[], choices=SECTION_KEYS, help="leave a section out")
    args = parser.parse_args(argv)
    for jobid in args.jobids or ():
        if not job_lookup.JOBID_RE.fullmatch(jobid):
            parser.error(f"--jobids {jobid!r} is not a job id (letters, digits, '_', '.', '-')")
    return args


def list_text(records: list, run_logs_dir: Path) -> str:
    """Return the table of the jobs of run_logs/ that --list prints."""
    if not records:
        return f"No run logs in {run_logs_dir}.\n"
    lines = [
        f"Jobs in {run_logs_dir}, the most recently submitted first ('yes': it can be compared):",
        "",
        f"  {'submitted':19s}  {'job id':12s}  {'name':28s}  {'files':5s}  status",
    ]
    for record in records:
        try:
            when = datetime.strptime(record.submitted, "%Y%m%d_%H%M%S").strftime("%Y-%m-%d %H:%M:%S")
        except ValueError:
            when = "-"
        lines.append(
            f"  {when:19s}  {record.jobid:12s}  {record.name or '-':28s}  "
            f"{'yes' if record.finished else 'no':5s}  {record.status or '-'}"
        )
    return "\n".join(lines) + "\n"


def resolve_records(args, run_logs_dir: Path) -> tuple:
    """Return the run-log records (reference, newer) of the two jobs: from --jobids, or the default pair."""
    if not args.jobids:
        return job_lookup.default_pair(job_lookup.list_jobs(run_logs_dir), run_logs_dir)
    records = [job_lookup.job_record(jobid, run_logs_dir) for jobid in args.jobids]
    for record in records:
        if not record.finished:
            raise job_lookup.JobLookupError(
                f"the run log {record.run_log} of job {record.jobid} names no existing manifest: the job has not "
                "reached its HDF5 check yet, the check did not run (see the Result block of the run log, e.g. "
                "quda_laph failed), or the manifest was deleted since"
            )
    return records[0], records[1]


def main(argv=None) -> int:
    """Compare the two jobs of the command line; return the exit status (see the module docstring)."""
    args = parse_args(argv)
    run_logs_dir = Path(args.run_logs_dir) if args.run_logs_dir else repo_paths.local_run_logs_dir(HERE)
    if args.list:
        print(list_text(job_lookup.list_jobs(run_logs_dir), run_logs_dir), end="")
        return EXIT_OK
    try:
        # The comparison needs numpy and h5py (fyn run installs them from the block at the top of this file).
        from scripts.comparison import driver, jobs
    except ImportError as err:
        print(
            f"compare_jobs.py: {err}: run it with `fyn run compare_jobs.py`, or with a python3 that has numpy, h5py "
            "and matplotlib",
            file=sys.stderr,
        )
        return EXIT_ERROR
    try:
        if args.manifests:
            job_a = jobs.load_job("A", Path(args.manifests[0]))
            job_b = jobs.load_job("B", Path(args.manifests[1]))
        else:
            record_a, record_b = resolve_records(args, run_logs_dir)
            job_a = jobs.load_job("A", record_a.manifest, record_a)
            job_b = jobs.load_job("B", record_b.manifest, record_b)
        print(f"Job A      : {job_a.title()}, manifest {job_a.manifest_path} (the reference)")
        print(f"Job B      : {job_b.title()}, manifest {job_b.manifest_path}")
        verdict, _, text = driver.compare(job_a, job_b, Path(args.output_dir), args.skip)
    except job_lookup.JobLookupError as err:
        print(f"compare_jobs.py: {err}: {LOOKUP_HINT}", file=sys.stderr)
        return EXIT_ERROR
    except (jobs.ComparisonError, OSError) as err:
        print(f"compare_jobs.py: {err}", file=sys.stderr)
        return EXIT_ERROR
    print(text, end="")
    return EXIT_OK if verdict in ("IDENTICAL", "NOISE") else EXIT_DIFFERENCES


if __name__ == "__main__":
    sys.exit(main())

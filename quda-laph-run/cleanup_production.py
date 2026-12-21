#!/usr/bin/env python3
# /// script
# requires-python = ">=3.9"
# dependencies = [
#     "numpy",
#     "h5py",
# ]
# ///
"""Delete the scratch copies of the production data that merge_production.py put on project storage.

merge_production.py copies the results and job files of the successful production runs to project storage, and
marks them "merged"; it deletes nothing. This deletes their scratch copies, and only those whose merge is recorded in
merged_data.csv for the very write that is on disk, after verifying the copy on project (scripts/
production_cleanup.py says every rule). Nothing of a config with a run still submitted is deleted, and the eigenvector
files only with --delete-eigenvectors: job 2 reads them from scratch.

Usage (h5py is needed, to verify the copies on project):

    fyn run cleanup_production.py --dry-run                 # what would be deleted
    fyn run cleanup_production.py                           # delete (eigenvector files kept)
    fyn run cleanup_production.py --delete-eigenvectors     # also the eigenvector files: once no job needs them

See wiki/Merging-production-data.md#cleaning-up-scratch.
"""

import argparse
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from scripts import production_cleanup, production_runs  # noqa: E402  (import after the sys.path change above)


def main(argv=None) -> int:
    """Entry point: parse the options, delete (or list), print a summary."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0],
                                     epilog="See wiki/Merging-production-data.md#cleaning-up-scratch.")  # fmt: skip
    parser.add_argument("--dry-run", action="store_true", help="only list what would be deleted")
    parser.add_argument("--delete-eigenvectors", action="store_true",
                        help="also delete the merged eigenvector files (kept by default: job 2 reads them from "
                        "scratch; use it once every job of their configs has run)")  # fmt: skip
    parser.add_argument(
        "--no-sacct",
        action="store_true",
        help="do not ask sacct about the jobs still recorded as submitted (no SLURM here)",
    )
    parser.add_argument("--verbose", action="store_true", help="also list what is kept, and why")
    args = parser.parse_args(argv)
    import h5py  # after --help: only the verification of the copies on project needs it

    sacct = None if args.no_sacct or shutil.which("sacct") is None else production_runs.query_sacct
    if sacct is None and not args.no_sacct:
        print("Warning: sacct is not on the PATH: jobs still recorded as submitted keep their configs busy",
              file=sys.stderr)  # fmt: skip
    try:
        result = production_cleanup.cleanup(HERE, h5py, dry_run=args.dry_run,
                                            delete_eigenvectors=args.delete_eigenvectors, sacct=sacct)  # fmt: skip
    except (OSError, ValueError, production_runs.ProductionRunsError) as err:
        print(f"Error: {err} - see wiki/Merging-production-data.md#cleaning-up-scratch", file=sys.stderr)
        return 1
    if args.verbose:
        for path, why in result.kept:
            print(f"  kept {path} ({why})")
    verb = "would be deleted" if args.dry_run else "deleted"
    print(f"{len(result.deleted)} file(s) {verb}, {len(result.kept)} kept; {len(result.runs)} merged run(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())

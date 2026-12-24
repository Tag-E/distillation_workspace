#!/usr/bin/env python3
# /// script
# requires-python = ">=3.9"
# dependencies = [
#     "numpy",
#     "h5py",
# ]
# ///
"""Merge the results of the production runs into one HDF5 file per kind and config, on project storage.

quda_laph writes one HDF5 file per source time (perambulators) and per (source, sink) pair (generalized
perambulators) on scratch. This merges every checked, complete file of a successful production run (the records
production_data.csv and production_runs.csv) into one file per kind and gauge configuration on project storage, with
the metadata and provenance of wiki/Merging-production-data.md:

    {project}/h5_data/<ens>/eigenvectors/cfg<cfg>/eigenvector_ens<ens>_cfg<cfg>.h5        /eigenvectors
    {project}/h5_data/<ens>/eigenvalues/cfg<cfg>/eigenvalue_ens<ens>_cfg<cfg>.h5          /eigenvalues
    {project}/h5_data/<ens>/perambulators/cfg<cfg>/perambulator_ens<ens>_cfg<cfg>.h5      /perambulators/tsrc<t>/perambulator_<flavour>
    {project}/h5_data/<ens>/gen_perambulators/cfg<cfg>/gen_perambulator_ens<ens>_cfg<cfg>.h5
                                                     /generalizedPerambulators/tsrc<ti>/tsnk<tf>/perambulator_<flavour>

{project} is the production home folder with /p/scratch/ replaced by /p/project1/ (or --project-home). The job files
of each run whose results are all merged are copied to {project}/<file type>/<ens>/cfg<cfg>/. The records are
updated: merged_data.csv (every copy), and "merged" rows in production_data.csv and production_runs.csv. Nothing is
deleted: cleanup_production.py deletes the scratch copies afterwards, on request. Safe to run again at any time.

A file is merged only while it is still the complete write that production_data.csv records (its attributes
written_at, slurm_job_id and complete); one written again since, e.g. by a job still running, is refused. The exit
status is 1 if a data set was refused, or if a successful run has HDF5 files on scratch that production_data.csv does
not record (they are listed with the command that records them); the rest is merged all the same.

Usage (on a login node; numpy and h5py are needed):

    fyn run merge_production.py --dry-run                 # what would be merged, and what refused
    fyn run merge_production.py                           # merge everything not merged yet
    fyn run merge_production.py --no-eigenvectors         # leave the (large) eigenvector files out
    fyn run merge_production.py --ensemble A653 --cfg 2000
"""

import argparse
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from scripts import merge_layout  # noqa: E402  (import after the sys.path change above)


def parse_args(argv=None) -> argparse.Namespace:
    """Parse the command line (see the module docstring)."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0],
                                     epilog="See wiki/Merging-production-data.md.")  # fmt: skip
    parser.add_argument("--dry-run", action="store_true",
                        help="only list what would be merged, and what refused (it reads the attributes of each "
                        "file)")  # fmt: skip
    parser.add_argument(
        "--no-eigenvectors",
        action="store_true",
        help="do not copy the eigenvector files to project (they are large: T*Nev*L^3*3 complex numbers per config); "
        "the eigenvalues are merged all the same",
    )
    parser.add_argument("--overwrite", action="store_true",
                        help="replace a data set on project that holds other numbers (default: refuse)")  # fmt: skip
    parser.add_argument("--project-home", type=Path, default=None,
                        help="the project home folder (default: the production home folder with /p/scratch/ "
                        "replaced by /p/project1/)")  # fmt: skip
    parser.add_argument("--ensemble", default=None, help="only this ensemble")
    parser.add_argument("--cfg", type=int, default=None, help="only this config number")
    return parser.parse_args(argv)


def main(argv=None) -> int:
    """Entry point: list the plan, then merge (or stop after the list with --dry-run)."""
    args = parse_args(argv)
    from scripts import merge  # needs numpy (and h5py below): imported after --help

    def project_for(scratch_path: str) -> Path:
        """The project home folder of a scratch file: --project-home, or its home folder on /p/project1/."""
        if args.project_home is not None:
            return args.project_home
        return merge_layout.project_home(merge_layout.homefolder_of(scratch_path))

    include = not args.no_eigenvectors
    try:
        plan = merge.collect(HERE, include, args.ensemble, args.cfg)
        for path, why in plan.skipped:
            print(f"  not merged: {path} ({why})")
        import h5py
        import numpy as np

        if args.dry_run:
            # Each file's root attributes are read, as the merge does before it copies (merge.check_source()): a
            # file written again since it was recorded, or incomplete on disk, would be refused.
            refused = 0
            for source in plan.sources:
                why = merge.check_source(source, h5py)
                if why:
                    refused += 1
                    print(f"  would refuse {source.path} ({source.kind}): {why}")
                    continue
                target = merge_layout.merged_file(project_for(source.path), source.kind, source.ensemble, source.cfg)
                print(f"  would merge {source.path} ({source.kind}) -> {target}")
            print(f"Dry run: {len(plan.sources) - refused} data set(s) to merge, {refused} to refuse, "
                  f"{len(plan.skipped)} file(s) left out")  # fmt: skip
            return 0

        result = merge.merge(HERE, project_for, h5py, np, include_eigenvectors=include, overwrite=args.overwrite,
                             ensemble=args.ensemble, cfg=args.cfg)  # fmt: skip
    except (
        merge.MergeError,
        merge_layout.MergeLayoutError,
        merge.merged_data.MergedDataError,
        merge.production_runs.ProductionRunsError,
        OSError,
        ValueError,
    ) as err:
        print(f"Error: {err} - see wiki/Merging-production-data.md", file=sys.stderr)
        return 1
    datasets = sum(1 for row in result.rows if row["dataset"])
    print(f"Merged {datasets} data set(s) ({len(result.identical)} already on project) into "
          f"{len(result.files)} file(s); {len(result.runs)} run(s) marked merged")  # fmt: skip
    status = 0
    if result.errors:
        print(f"Error: {len(result.errors)} data set(s) refused (see REFUSED above); the rest is merged - see "
              "wiki/Merging-production-data.md#conflicts", file=sys.stderr)  # fmt: skip
        status = 1
    if result.unrecorded:
        print(f"Error: {len(result.unrecorded)} successful run(s) not marked merged: HDF5 files of theirs are on "
              "scratch but not in production_data.csv (see NOT MARKED MERGED above); record them, then merge again - "
              "see wiki/Merging-production-data.md#the-workflow", file=sys.stderr)  # fmt: skip
        status = 1
    return status


if __name__ == "__main__":
    sys.exit(main())

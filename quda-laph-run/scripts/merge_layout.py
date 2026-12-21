"""Where the merged production data goes on project storage: the files, their data sets, and the job files.

quda_laph writes one HDF5 file per source time (perambulators) and per (source, sink) pair (generalized
perambulators), on scratch, in the production layout (path_policy.PRODUCTION_LAYOUT). merge_production.py merges
them into ONE file per kind and gauge configuration, on project storage, laid out like this ({P} the project home
folder, project_home()):

    {P}/h5_data/<ens>/eigenvectors/cfg<cfg>/eigenvector_ens<ens>_cfg<cfg>.h5          /eigenvectors
    {P}/h5_data/<ens>/eigenvalues/cfg<cfg>/eigenvalue_ens<ens>_cfg<cfg>.h5            /eigenvalues
    {P}/h5_data/<ens>/perambulators/cfg<cfg>/perambulator_ens<ens>_cfg<cfg>.h5        /perambulators/tsrc<t>/perambulator_<flavour>
    {P}/h5_data/<ens>/gen_perambulators/cfg<cfg>/gen_perambulator_ens<ens>_cfg<cfg>.h5
        /generalizedPerambulators/tsrc<ti>/tsnk<tf>/perambulator_<flavour>

The flavour is part of the data set path, not of the file name, so that one file holds every flavour of a config.
The job files of the runs (input XML, scripts, logs) are copied as plain files to {P}/<file type>/<ens>/cfg<cfg>/.
See wiki/Merging-production-data.md. Only the standard library is imported.
"""

import os
from pathlib import Path

# Optional[X]: an X or None (X | None needs Python 3.10; the job tools support 3.9).
from typing import Optional

# The production home folder is on scratch, /p/scratch/<account>/<user>/production[_*] (path_policy); its data is
# merged into the same folder on project storage: on the JSC systems the project folders of newer projects are
# /p/project1/<project>. merge_production.py --project-home overrides the result.
SCRATCH_PREFIX = "/p/scratch/"
PROJECT_PREFIX = "/p/project1/"

# The kinds that are merged, in the order of the merge: the eigenvectors first, so that the files of the other kinds
# can record the hash of the eigenvectors they were computed from (metaData/eigenvectorFileHash).
MERGED_KINDS = ("eigenvectors", "eigenvalues", "perambulators", "gen_perambulators")
# The start of each merged file's name (the scratch files' names without the flavour and the times).
FILE_STEM = {
    "eigenvectors": "eigenvector",
    "eigenvalues": "eigenvalue",
    "perambulators": "perambulator",
    "gen_perambulators": "gen_perambulator",
}
# The folder of the production layout below which quda_laph's HDF5 files lie: {homefolder}/h5_data/...
H5_DATA_FOLDER = "h5_data"


class MergeLayoutError(Exception):
    """A path that does not belong to the production layout."""


def project_home(homefolder: str) -> Path:
    """Return the project home folder of the production home folder `homefolder` (/p/scratch/ -> /p/project1/).

    E.g. /p/scratch/myproj/doe1/production_A653 -> /p/project1/myproj/doe1/production_A653. Raises MergeLayoutError
    for a home folder that is not on /p/scratch/ (then give merge_production.py --project-home).
    """
    home = os.path.normpath(str(homefolder))
    if not (home + "/").startswith(SCRATCH_PREFIX):
        raise MergeLayoutError(
            f"the production home folder {home} is not under {SCRATCH_PREFIX}: give the project home folder with "
            "--project-home - see wiki/Merging-production-data.md"
        )
    return Path(PROJECT_PREFIX + home[len(SCRATCH_PREFIX) :])


def homefolder_of(h5_path: str) -> str:
    """Return the production home folder of an HDF5 file of the layout: the part of its path before /h5_data/."""
    path = os.path.normpath(str(h5_path))
    marker = f"/{H5_DATA_FOLDER}/"
    if marker not in path:
        raise MergeLayoutError(f"{path} is not in the {H5_DATA_FOLDER}/ folder of a production home folder")
    return path.split(marker, 1)[0]


def merged_file(project: Path, kind: str, ensemble: str, cfg) -> Path:
    """Return the merged file of `kind` for one config, e.g. {P}/h5_data/A653/perambulators/cfg2000/perambulator_ensA653_cfg2000.h5."""  # noqa: E501
    if kind not in FILE_STEM:
        raise MergeLayoutError(f"{kind!r} is not merged; the merged kinds are {', '.join(MERGED_KINDS)}")
    name = f"{FILE_STEM[kind]}_ens{ensemble}_cfg{cfg}.h5"
    return Path(project) / H5_DATA_FOLDER / str(ensemble) / kind / f"cfg{cfg}" / name


def dataset_path(kind: str, flavour: Optional[str] = None, tsrc=None, tsnk=None) -> str:
    """Return the path of the data set of one scratch file inside its merged file (see the module docstring)."""
    if kind == "eigenvectors":
        return "/eigenvectors"
    if kind == "eigenvalues":
        return "/eigenvalues"
    if not flavour:
        raise MergeLayoutError(f"a {kind} data set needs the quark flavour")
    if kind == "perambulators":
        return f"/perambulators/tsrc{int(tsrc)}/perambulator_{flavour}"
    if kind == "gen_perambulators":
        return f"/generalizedPerambulators/tsrc{int(tsrc)}/tsnk{int(tsnk)}/perambulator_{flavour}"
    raise MergeLayoutError(f"{kind!r} is not merged; the merged kinds are {', '.join(MERGED_KINDS)}")


def job_file_target(project: Path, file_type: str, ensemble: str, cfg, name: str) -> Path:
    """Return where a job file of a run is copied: {P}/<file type>/<ensemble>/cfg<cfg>/<its name>."""
    return Path(project) / file_type / str(ensemble) / f"cfg{cfg}" / name

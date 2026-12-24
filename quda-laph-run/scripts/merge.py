"""Merge the HDF5 results of production runs into one file per kind and config on project storage.

What is merged (collect()): every HDF5 file of production_data.csv whose last row says it is checked and complete,
of a kind of merge_layout.MERGED_KINDS, written by a run that production_runs.csv records as a success, and not
merged yet (merged_data.csv). Each becomes ONE data set of the merged file of its kind and config
(merge_layout.merged_file(), merge_layout.dataset_path()), copied without changing a number:

    eigenvectors       /eigenvectors                                           (T, Nev, Lz, Ly, Lx, 3)
    eigenvalues        /eigenvalues                                            (T, Nev)
    perambulators      /perambulators/tsrc<t>/perambulator_<flavour>           (T, Nev, Nev, 4, 4)
    gen_perambulators  /generalizedPerambulators/tsrc<ti>/tsnk<tf>/perambulator_<flavour>  (16, Nq, Nt, Nev, Nev, 4, 4)

Before a file is copied, its own root attributes must still describe the write that production_data.csv records
(written_at, slurm_job_id) and say that it is complete (production_data.write_mismatch()); a file written again since
it was recorded, e.g. by a job of its config that is still running, is refused. The record alone is not enough:
quda_laph allocates its data sets in full, so a file it writes again with records still missing (NaN) has the size of
the complete one. A run is marked merged only once every HDF5 file of it is recorded and merged: a successful run
whose files are on scratch without a row in production_data.csv (its check could not record them) is listed instead
(MergeResult.unrecorded), with the command that records them.

The axes are those of quda_laph's files (wiki/HDF5-files.md#the-files); each data set keeps the attributes of its
scratch file (axes, conventions, times, ...) and, for a generalized perambulator, gets its insertion times, momenta
and Dirac matrices as the attributes insertionTimes, momenta, gammaNames and gammaMatrices. A config without an
eigenvalue file gets its eigenvalues from the data set /eigenvalues of its eigenvector file.

Every merged file also has the groups /metaData and /provenance of the plan of wiki/Merging-production-data.md
(read from the input XML of the run, the HDF5 attributes and the quda_laph log; what is not available yet is left
out). The job files of each run whose results are all merged (input XML, scripts, SLURM output, quda_laph log, run
log, HDF5 manifest) are copied as plain files to {project}/<file type>/<ensemble>/cfg<cfg>/. Then the records are
updated: merged_data.csv gets a row per copy, production_data.csv a "merged" row per merged scratch file and
production_runs.csv a "merged" row per run. Nothing is deleted here: cleanup_production.py does that, on request.

Safe to run again, and after an interruption:
  - a data set is created with the attribute merge_complete false, set to true after its last number; one that is
    still false (an interrupted merge) is copied again;
  - a data set that is there already with the same SHA-256 (attribute content_hash) is left as it is; one with
    another hash is refused unless overwrite is asked for, and then replaced, with the two hashes in the history;
  - each merged file is written under an exclusive lock (fcntl, on <file>.lock next to it), so that two merges
    never write the same file at once.
The SHA-256 of a data set is that of its numbers as stored: the bytes of the array in C order, in the file's
(little-endian) byte order. Data sets are copied in slabs along their first axis, so that a 10 GB eigenvector data
set never has to fit in memory.
"""

import fcntl
import hashlib
import json
import os
import platform
import re
import shutil
import socket
import subprocess
import sys
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

# Optional[X]: an X or None (X | None needs Python 3.10; the job tools support 3.9).
from typing import Callable, Optional

from . import merge_layout, merged_data, production_data, production_runs
from .comparison.logs import PLAQUETTE_RE
from .h5_check import DATASET_NAME

# The rows of production_data.csv that describe a file as quda_laph left it and the check recorded it (not merged
# yet, not deleted).
SOURCE_STATUSES = (production_data.STATUS_NEW, production_data.STATUS_REPLACED, production_data.STATUS_EXISTING)
# The runs whose results are merged.
GOOD_RUN_STATUSES = (production_runs.STATUS_SUCCESS, production_runs.STATUS_MERGED)
# How many bytes one slab of a copy holds at most (one or more rows along the first axis).
SLAB_BYTES = 256 * 1024 * 1024
# The job files copied to project, from the columns of production_runs.csv (the run-log copy in quda-laph-run/ is
# the same text as the run log; the HDF5 files are merged instead).
JOB_FILE_TYPES = tuple(kind for kind in production_runs.DELETED_FILE_TYPES)
# The attributes of a generalized perambulator data set taken from the data sets of its scratch file.
GEN_AUX_DATASETS = {"ins_times": "insertionTimes", "momenta": "momenta", "gamma_names": "gammaNames",
                    "gamma_matrices": "gammaMatrices"}  # fmt: skip
# The convention of the phase of the LapH eigenvectors (quda_laph, wiki/HDF5-files.md#eigenvectors).
EIGENVECTOR_PHASE_CONVENTION = "colour component 0 at site (0, 0, 0) real and positive, on every time slice"


class MergeError(Exception):
    """The merge cannot go on: a conflict with the data on project, or records that do not fit together."""


# =================================================================================================================
# What to merge
# =================================================================================================================


@dataclass
class Source:
    """One scratch HDF5 data set to merge.

    path, kind, dataset_name   the scratch file, the kind of the data set to merge, its name in the file
    ensemble, cfg, tsrc, tsnk  from the row of production_data.csv (tsrc/tsnk "" when not a perambulator)
    written_at, slurm_job_id   the write of the file, as recorded
    run                        the last row of production_runs.csv of the run that wrote it
    part_of_file               True when only a part of the file is merged (the eigenvalues of an eigenvector file)
    """

    path: str
    kind: str
    dataset_name: str
    ensemble: str
    cfg: str
    tsrc: str
    tsnk: str
    written_at: str
    slurm_job_id: str
    run: dict
    size_bytes: str = ""
    # True for the eigenvalues taken from an eigenvector file: merging them does not merge that file.
    part_of_file: bool = False


@dataclass
class Plan:
    """What collect() found: the sources to merge, in order, and (path, why) of the files left out."""

    sources: list = field(default_factory=list)
    skipped: list = field(default_factory=list)


def _read_text(path) -> str:
    """The text of a file, "" if it does not exist."""
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError:
        return ""


def collect(run_package_dir, include_eigenvectors: bool = True, ensemble: Optional[str] = None,
            cfg: Optional[str] = None) -> Plan:  # fmt: skip
    """Return the Plan of the merge: the scratch data sets not merged yet, from the records in `run_package_dir`.

    `include_eigenvectors` False (merge_production.py --no-eigenvectors) leaves the eigenvector data sets out (the
    eigenvalues are still merged); `ensemble` and `cfg` restrict the merge to one ensemble or config.
    """
    plan = Plan()
    rows = production_data.last_rows(_read_text(production_data.log_path(run_package_dir)))
    runs = production_runs.latest(production_runs.read_log(production_runs.log_path(run_package_dir)))
    done = merged_data.merged_writes(merged_data.read(merged_data.log_path(run_package_dir)))
    with_eigenvalue_file = {(r["ensemble"], r["cfg"]) for r in rows.values() if r["kind"] == "eigenvalues"}
    # The successful runs that list each file (their h5_files): quda_laph rewrites a file only if it changed, so a
    # file that a failed run completed keeps that run's job id after a successful rerun, whose check found it in order.
    checked_by = {}
    for run in runs.values():
        if run["status"] in GOOD_RUN_STATUSES:
            for listed in filter(None, run.get("h5_files", "").split(production_runs.H5_SEPARATOR)):
                checked_by[listed] = run  # the last one listed wins: the most recent successful run
    for path, row in rows.items():
        kind = row["kind"]
        if kind not in merge_layout.MERGED_KINDS or row["status"] not in SOURCE_STATUSES:
            continue
        if (ensemble and row["ensemble"] != ensemble) or (cfg is not None and row["cfg"] != str(cfg)):
            continue
        # The run whose input and log describe the file: the one that wrote it if it succeeded, else a successful run
        # that checked it (a rerun after a failure).
        run = runs.get(row["slurm_job_id"])
        if run is None or run["status"] not in GOOD_RUN_STATUSES:
            run = checked_by.get(path, run)
        why = ""
        if row["complete"] != "true":
            why = "incomplete (records missing): rerun the job to complete it"
        elif run is None or run["status"] not in GOOD_RUN_STATUSES:
            state = run["status"] if run else "not in production_runs.csv"
            why = (f"neither the run that wrote it (job {row['slurm_job_id']}, {state}) nor a later run that checked "
                   "it is a recorded success")  # fmt: skip
        elif not os.path.isfile(path):
            why = "no longer on scratch"
        candidates = [(kind, DATASET_NAME[kind])]
        if kind == "eigenvectors":
            if (row["ensemble"], row["cfg"]) not in with_eigenvalue_file:
                candidates.append(("eigenvalues", "eigenvalues"))  # the eigenvalues of the eigenvector file
            if not include_eigenvectors:
                candidates = candidates[1:]
                plan.skipped.append((path, "eigenvectors left out (--no-eigenvectors)"))
        for merged_kind, name in candidates:
            if (path, row["written_at"], row["slurm_job_id"], merged_kind) in done:
                continue
            if why:
                plan.skipped.append((path, why))
                break
            plan.sources.append(Source(path=path, kind=merged_kind, dataset_name=name, ensemble=row["ensemble"],
                                       cfg=row["cfg"], tsrc=row["tsrc"], tsnk=row["tsnk"],
                                       written_at=row["written_at"], slurm_job_id=row["slurm_job_id"], run=run,
                                       size_bytes=row["size_bytes"], part_of_file=merged_kind != kind))  # fmt: skip

    def order(source: Source):
        """Ensemble, config, then the kinds in merge order (eigenvectors first), then the times."""
        number = lambda text: int(text) if text.lstrip("-").isdigit() else -1  # noqa: E731
        return (source.ensemble, number(source.cfg), merge_layout.MERGED_KINDS.index(source.kind),
                number(source.tsrc), number(source.tsnk))  # fmt: skip

    plan.sources.sort(key=order)
    return plan


# =================================================================================================================
# Metadata from the input XML
# =================================================================================================================


def _number(text: Optional[str]):
    """The text of an XML element as an int or a float when it is one, else the text (None stays None)."""
    if text is None:
        return None
    text = text.strip()
    for convert in (int, float):
        try:
            return convert(text)
        except ValueError:
            pass
    return text


def _find(root, path: str):
    """The number or text of the first element matching the ElementPath `path` (e.g. ".//Kappa"), or None."""
    element = root.find(path) if root is not None else None
    return _number(element.text) if element is not None and element.text is not None else None


def _drop_none(mapping: dict) -> dict:
    """`mapping` without the keys whose value is None (or an empty dict): what is not known is left out."""
    return {key: value for key, value in mapping.items() if value is not None and value != {}}


def input_metadata(root, kind: str) -> dict:
    """Return the /metaData fields of a data set of `kind` that the input XML `root` (ElementTree) gives.

    Leaves (numbers, text, lists) become attributes; dicts become sub-groups. A field the XML does not have is left
    out. The eigensolver is read from the LaphEigenSolverInfo of the job that computed the eigenvectors; the quark
    action and the inverter from the QuarkActionInfo and InverterInfo of the (generalized) perambulator task.
    """
    extents = _find(root, ".//LatticeLayoutInfo/XYZTExtents")
    meta = {
        "ensembleName": _find(root, ".//GaugeConfigurationInfo/EnsembleName"),
        "configNumber": _find(root, ".//GaugeConfigurationInfo/ConfigNumber"),
        "latticeSize": [int(n) for n in str(extents).split()] if extents is not None else None,
        "nV": _find(root, ".//QuarkLaphSmearingInfo/NumberLaphEigvecs"),
        "gaugeSmearing": _drop_none({
            "type": "stout",
            "rho": _find(root, ".//GluonStoutSmearingInfo/LinkStapleWeight"),
            "steps": _find(root, ".//GluonStoutSmearingInfo/LinkIterations"),
        }),  # fmt: skip
        "fermionTimeBC": (_find(root, ".//GaugeConfigurationInfo/FermionTimeBC")
                          or _find(root, ".//QuarkActionInfo/TimeBC")),
    }  # fmt: skip
    if kind == "eigenvectors":
        solver = root.find(".//LaphEigenSolverInfo") if root is not None else None
        if solver is not None:
            order = _find(solver, "ChebyshevOrder")
            meta["eigensolver"] = _drop_none({
                "type": "TRLM",  # QUDA's thick-restarted Lanczos, which quda_laph uses for the LapH eigenvectors
                "nV": meta["nV"],
                "nKr": _find(solver, "KrylovDimension"),
                "tolerance": _find(solver, "ResidualTolerance"),
                "maxRestarts": _find(solver, "MaxIterations"),
                "polynomialAcceleration": "chebyshev" if order else "none",
                "polynomialDegree": order,
                "spectrumWindowMin": _find(solver, "CutoffEigenvalue"),
                "spectrumWindowMax": _find(solver, "MaxEigenvalue"),
                "excludedDirection": "t",  # the 3D Laplacian: no derivative in the time direction
                "phaseConvention": EIGENVECTOR_PHASE_CONVENTION,
            })  # fmt: skip
    if kind in ("perambulators", "gen_perambulators"):
        kappa = _find(root, ".//QuarkActionInfo/Kappa")
        meta["kappa"] = kappa
        meta["fermionAction"] = _find(root, ".//QuarkActionInfo/Name")
        inverter = root.find(".//InverterInfo") if root is not None else None
        tolerance = None
        if inverter is not None:
            # A direct child of InverterInfo only: the multigrid levels nested inside have tolerances of their own
            # (e.g. of the coarse solve), which are not the tolerance of the inversion.
            tolerance = next((_number(e.text) for e in inverter if e.tag.endswith("Tolerance") and e.text), None)
        meta["diracParameters"] = _drop_none({
            "name": _find(root, ".//InverterInfo/Name"),
            # The bare quark mass of the Wilson(-clover) action in lattice units, from kappa = 1 / (2 m0 + 8).
            "mass": (1.0 / (2.0 * kappa) - 4.0) if isinstance(kappa, (int, float)) and kappa else None,
            "cSW": _find(root, ".//QuarkActionInfo/clovCoeff"),
            "tolerance": tolerance,
            "maxIterations": _find(inverter, "MaxIterations") if inverter is not None else None,
            # The whole inverter block, verbatim: the multigrid levels when the inverter is GCR_MULTIGRID.
            "inverterXml": ET.tostring(inverter, encoding="unicode").strip() if inverter is not None else None,
        })  # fmt: skip
    return _drop_none(meta)


def flavour_of(root, path: str) -> str:
    """The quark flavour of a (generalized) perambulator: <Flavor> of the input XML, else from the file name."""
    flavour = _find(root, ".//QuarkActionInfo/Flavor")
    if flavour:
        return str(flavour)
    match = re.search(r"perambulator_([^_/]+)_tsrc", os.path.basename(path))
    if match:
        return match.group(1)
    raise MergeError(f"cannot tell the quark flavour of {path}: no <Flavor> in its input XML, none in its name")


_PLAQUETTES = {}  # log path -> plaquette: every data set of a run reads the same log


def gauge_plaquette(log_path: str) -> Optional[float]:
    """The mean plaquette of the gauge configuration in the quda_laph log (the first "Computed mean plaquette")."""
    if log_path not in _PLAQUETTES:
        _PLAQUETTES[log_path] = _read_plaquette(log_path)
    return _PLAQUETTES[log_path]


def _read_plaquette(log_path: str) -> Optional[float]:
    """Scan the log for gauge_plaquette(); None if it has no such line or cannot be read."""
    try:
        with open(log_path, errors="replace") as handle:
            for line in handle:
                match = PLAQUETTE_RE.search(line)
                if match and match.group(1) == "Computed":
                    return float(match.group(2))
    except OSError:
        pass
    return None


def sha256_text(text: str) -> str:
    """sha256:<hex> of a text (UTF-8)."""
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_file(path: str) -> str:
    """sha256:<hex> of a file's bytes, read in blocks."""
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return "sha256:" + digest.hexdigest()


def workspace_revision(repo_root: Path) -> str:
    """The git revision of this workspace (git rev-parse HEAD), or "" outside a git checkout."""
    try:
        result = subprocess.run(["git", "-C", str(repo_root), "rev-parse", "HEAD"], capture_output=True, text=True)
    except OSError:
        return ""
    return result.stdout.strip() if result.returncode == 0 else ""


# =================================================================================================================
# Writing HDF5
# =================================================================================================================


class FileLock:
    """An exclusive fcntl lock on <file>.lock, held while a merged file is written (a context manager)."""

    def __init__(self, path: Path):
        self.lock_path = Path(str(path) + ".lock")
        self.fd = None

    def __enter__(self):
        self.lock_path.parent.mkdir(parents=True, exist_ok=True)
        self.fd = os.open(str(self.lock_path), os.O_RDWR | os.O_CREAT, 0o644)
        fcntl.lockf(self.fd, fcntl.LOCK_EX)  # waits for another merge of the same file
        return self

    def __exit__(self, *exc):
        os.close(self.fd)  # releases the lock
        return False


def _set_attrs(group, values: dict) -> None:
    """Write a nested dict as attributes of `group` (leaves) and sub-groups (dicts); lists become arrays."""
    for key, value in values.items():
        if isinstance(value, dict):
            _set_attrs(group.require_group(key), value)
        elif value is not None:
            group.attrs[key] = value


def _write_text_dataset(group, name: str, text: str, h5py) -> None:
    """(Re)write a scalar string data set: for texts too long for an attribute (JSON, XML)."""
    if name in group:
        del group[name]
    group.create_dataset(name, data=text, dtype=h5py.string_dtype())


def _read_text_dataset(group, name: str, default: str = "") -> str:
    """The text of a scalar string data set, or `default`."""
    if name not in group:
        return default
    value = group[name][()]
    return value.decode("utf-8") if isinstance(value, bytes) else str(value)


def _hash_and_copy(source, target, np) -> str:
    """Copy the data set `source` into `target` (same shape and dtype) slab by slab (target None: only hash); return
    sha256:<hex> of the numbers in C order."""
    digest = hashlib.sha256()
    if source.shape == ():
        data = np.ascontiguousarray(source[()])
        digest.update(data.tobytes())
        if target is not None:
            target[()] = data
        return "sha256:" + digest.hexdigest()
    for index in _slabs(source.shape, source.dtype.itemsize, np):
        data = np.ascontiguousarray(source[index])
        digest.update(data.tobytes())
        if target is not None:
            target[index] = data
    return "sha256:" + digest.hexdigest()


def dataset_hash(dataset, np) -> str:
    """Return sha256:<hex> of the numbers of the HDF5 data set `dataset`, read slab by slab (the content_hash).

    The same hash as the copy computes, so a data set read back from project can be compared with its recorded hash:
    the merge does it for a data set already there, the cleanup (cleanup_production.py, which hands this function to
    scripts/production_cleanup.py) before it deletes the scratch copy.
    """
    return _hash_and_copy(dataset, None, np)


def _slabs(shape: tuple, itemsize: int, np):
    """Yield index tuples that cover an array of `shape` in C order, each of at most SLAB_BYTES (or one element).

    The axis k that is cut is the first one whose trailing block, shape[k+1:], fits in SLAB_BYTES; the axes before
    it are walked one index at a time, and axis k in steps of as many blocks as fit. In C order the slabs follow each
    other in memory order, so hashing them one after the other hashes the whole array. E.g. a generalized
    perambulator (16, Nq, Nt, Nev, Nev, 4, 4), whose rows along the first axis can be several GB, is cut further in.
    """
    k = 0
    while k < len(shape) - 1 and itemsize * int(np.prod(shape[k + 1 :], dtype=np.int64)) > SLAB_BYTES:
        k += 1
    block = itemsize * int(np.prod(shape[k + 1 :], dtype=np.int64))
    step = max(1, SLAB_BYTES // max(1, block))
    for outer in np.ndindex(*shape[:k]):
        for start in range(0, shape[k], step):
            yield tuple(outer) + (slice(start, start + step),)


@dataclass
class Copied:
    """What copy_dataset() did: status copied / identical / replaced, the hash, and the hash it replaced."""

    status: str
    content_hash: str
    old_hash: str = ""


def copy_dataset(source, merged, path: str, overwrite: bool, np) -> Copied:
    """Copy the scratch data set `source` to `path` in the open merged file `merged` (see the module docstring)."""
    old_hash = ""
    if path in merged:
        existing = merged[path]
        if bool(existing.attrs.get("merge_complete", False)):
            new_hash = dataset_hash(source, np)
            old_hash = str(existing.attrs.get("content_hash", ""))
            if new_hash == old_hash:
                return Copied("identical", new_hash)
            if not overwrite:
                raise MergeError(
                    f"{merged.filename}:{path} holds other numbers ({old_hash}) than {source.file.filename} "
                    f"({new_hash}); merge_production.py --overwrite replaces them - see "
                    "wiki/Merging-production-data.md#conflicts"
                )
        del merged[path]  # an interrupted copy (merge_complete false), or replaced on request
    target = merged.create_dataset(path, shape=source.shape, dtype=source.dtype)
    target.attrs["merge_complete"] = False
    content_hash = _hash_and_copy(source, target, np)
    target.attrs["content_hash"] = content_hash
    return Copied("replaced" if old_hash else "copied", content_hash, old_hash)


# =================================================================================================================
# The merge
# =================================================================================================================


@dataclass
class MergeResult:
    """What merge() did.

    rows         the rows appended to merged_data.csv (data sets and job files)
    identical    data sets already on project with the same numbers
    runs         the job ids of the runs marked "merged"
    files        the merged HDF5 files written to
    errors       (path, message) of the data sets refused (a conflict): the others are merged all the same
    unrecorded   (job id, run, paths) of the successful runs NOT marked merged because HDF5 files of theirs are on
                 scratch without a row in production_data.csv (_unrecorded_files()): record them, then merge again
    """

    rows: list = field(default_factory=list)
    identical: list = field(default_factory=list)
    runs: list = field(default_factory=list)
    files: list = field(default_factory=list)
    errors: list = field(default_factory=list)  # (scratch path, message) of the data sets that could not be merged
    unrecorded: list = field(default_factory=list)  # (job id, run row, [paths]) of the runs with unrecorded files


# The fields of /metaData that belong to a quark flavour (its action and inverter): one file holds every flavour of a
# config, so they are written per flavour, /metaData/flavours/<flavour>/..., and also at the top of /metaData while
# the file holds a single flavour (the layout of the plan); see _write_action_metadata().
ACTION_FIELDS = ("kappa", "fermionAction", "diracParameters")


def _identity(meta: dict, kind: str, eigenvector_hash: str, flavour: str = "") -> dict:
    """The /provenance identity of a merged file: what the data IS (not how or when it was computed).

    The quark action is per flavour, identity["flavours"][<flavour>], so that a second flavour of the same config is
    no conflict; the gauge field, nV, the kind and the eigenvectors are the same for the whole file.
    """
    identity = {
        "gauge": _drop_none(
            {
                "configNumber": meta.get("configNumber"),
                "ensembleName": meta.get("ensembleName"),
                "latticeSize": meta.get("latticeSize"),
                "fermionTimeBC": meta.get("fermionTimeBC"),
                "gaugeSmearing": meta.get("gaugeSmearing"),
            }
        ),  # fmt: skip
        "nV": meta.get("nV"),
        "kind": kind,
    }
    if kind in ("perambulators", "gen_perambulators"):
        dirac = meta.get("diracParameters", {})
        action = _drop_none({"kappa": meta.get("kappa"), "mass": dirac.get("mass"), "cSW": dirac.get("cSW"),
                             "fermionAction": meta.get("fermionAction")})  # fmt: skip
        identity["flavours"] = {flavour: action}
        identity["perambulatorType"] = "generalized" if kind == "gen_perambulators" else "ordinary"
        if kind == "gen_perambulators":
            identity["momentumConvention"] = meta.get("momentumConvention")
    if kind != "eigenvectors" and eigenvector_hash:
        identity["eigenvectors"] = {"contentRoot": eigenvector_hash}
    return _drop_none(identity)


def _check_identity(merged, identity: dict, path: Path) -> None:
    """Refuse to mix data of another ensemble, config, action or smearing into an existing merged file.

    Only the fields known on both sides are compared (a field filled in by a later version is no conflict).
    """
    old = _read_text_dataset(merged.require_group("provenance"), "identityJson")
    if not old:
        return
    previous = json.loads(old)

    def compare(a: dict, b: dict, prefix: str) -> None:
        """Raise MergeError at the first field that both dicts have with different values."""
        for key in set(a) & set(b):
            if isinstance(a[key], dict) and isinstance(b[key], dict):
                compare(a[key], b[key], f"{prefix}{key}.")
            elif a[key] != b[key]:
                raise MergeError(
                    f"{path} holds data of {prefix}{key} = {a[key]!r}, the data to merge has {b[key]!r}: one merged "
                    "file holds one configuration, action and smearing - see wiki/Merging-production-data.md#conflicts"
                )

    compare(previous, identity, "")


def _combined_identity(merged, identity: dict) -> dict:
    """The identity to store: the new one, with the flavours of the file's stored identity that it does not have."""
    old = _read_text_dataset(merged.require_group("provenance"), "identityJson")
    if not old:
        return identity
    flavours = dict(json.loads(old).get("flavours", {}))
    flavours.update(identity.get("flavours", {}))
    return dict(identity, flavours=flavours) if flavours else identity


def _write_action_metadata(meta_group, flavour: str, action: dict) -> None:
    """Write the action fields of `flavour` to /metaData/flavours/<flavour>/, and at the top of /metaData while the
    file holds one flavour only (the layout of the plan); with a second flavour the top-level copies are removed, as
    they would be ambiguous."""
    group = meta_group.require_group("flavours").require_group(flavour)
    _set_attrs(group, action)
    single = len(meta_group["flavours"]) == 1
    for key in ACTION_FIELDS:
        if key in meta_group:  # diracParameters, a group
            del meta_group[key]
        if key in meta_group.attrs:
            del meta_group.attrs[key]
    if single:
        _set_attrs(meta_group, action)


def _content_root(merged) -> str:
    """sha256 over the sorted "<data set path> <content_hash>" lines of every complete data set of the file."""
    lines = []

    def visit(name, obj):
        """Collect the hash of every merged data set (they carry content_hash)."""
        if hasattr(obj, "shape") and "content_hash" in obj.attrs and bool(obj.attrs.get("merge_complete", False)):
            lines.append(f"/{name} {obj.attrs['content_hash']}")

    merged.visititems(visit)
    return sha256_text("\n".join(sorted(lines)))


def _completed_times(merged, kind: str) -> dict:
    """{flavour: sorted source times} (perambulators) or {flavour: [[tsrc, tsnk], ...]} of the complete data sets."""
    found = {}
    top = "perambulators" if kind == "perambulators" else "generalizedPerambulators"
    if top not in merged:
        return found

    def visit(name, obj):
        """Read the times and the flavour back from the data set path."""
        match = re.fullmatch(r"tsrc(\d+)(?:/tsnk(\d+))?/perambulator_(.+)", name)
        if match and hasattr(obj, "shape") and bool(obj.attrs.get("merge_complete", False)):
            tsrc, tsnk, flavour = match.groups()
            found.setdefault(flavour, []).append(int(tsrc) if tsnk is None else [int(tsrc), int(tsnk)])

    merged[top].visititems(visit)
    return {flavour: sorted(times) for flavour, times in found.items()}


def _stale_message(source: Source, why: str) -> str:
    """The message of the refusal of a scratch file that is not the complete write production_data.csv records.

    `why` is production_data.write_mismatch()'s reason. The usual causes: a job of the config is still writing the
    file (merge again once it has ended), or a later job wrote it and its check could not record it (record it), or
    the file is incomplete (rerun the job: quda_laph completes it).
    """
    return (f"{why}: not the complete write that production_data.csv records. If a job of config {source.cfg} is "
            "still running, merge again once it has ended; else rerun the job if the file is incomplete, or record "
            "the file with `fyn run check_h5_files.py record --manifest <manifest of the job that wrote it>` - see "
            "wiki/Merging-production-data.md#conflicts")  # fmt: skip


def check_source(source: Source, h5py) -> str:
    """Return "" if the scratch file of `source` is still the complete write that production_data.csv records, else
    why not: the check merge_source() makes before it copies, for merge_production.py --dry-run.

    Only the root attributes are read (the file is opened read-only); a file that cannot be opened (e.g. one that a
    running job holds open for writing, with HDF5's file locking) cannot be merged either.
    """
    try:
        with h5py.File(source.path, "r") as scratch:
            stale = production_data.write_mismatch(scratch.attrs, source.written_at, source.slurm_job_id)
    except OSError as err:
        return f"cannot be read ({err})"
    return _stale_message(source, stale) if stale else ""


def merge_source(source: Source, project: Path, h5py, np, *, overwrite: bool, environment: dict,
                 now: datetime) -> tuple:  # fmt: skip
    """Merge one Source into its merged file under project home `project`; return (Copied, merged file, data set,
    the row for merged_data.csv)."""
    xml_path = source.run.get("input_xml", "")
    xml_text = _read_text(xml_path) if xml_path else ""
    root = ET.fromstring(xml_text) if xml_text.strip() else None
    flavour = flavour_of(root, source.path) if source.kind in ("perambulators", "gen_perambulators") else ""
    target = merge_layout.merged_file(project, source.kind, source.ensemble, source.cfg)
    path = merge_layout.dataset_path(source.kind, flavour, source.tsrc or None, source.tsnk or None)
    meta = input_metadata(root, source.kind)
    target.parent.mkdir(parents=True, exist_ok=True)
    with FileLock(target), h5py.File(source.path, "r") as scratch, h5py.File(target, "a") as merged:
        if source.dataset_name not in scratch:
            raise MergeError(f"{source.path} has no data set /{source.dataset_name}")
        # The file must still be the write that production_data.csv records, complete (see the module docstring).
        # The attributes are read from the file opened above, so they describe the very numbers copied below: quda_laph
        # replaces a file by renaming a new one into place, and an open file keeps reading the old one.
        stale = production_data.write_mismatch(scratch.attrs, source.written_at, source.slurm_job_id)
        if stale:
            raise MergeError(_stale_message(source, stale))
        data = scratch[source.dataset_name]
        if source.kind == "gen_perambulators" and "momentum_phase_convention" in scratch.attrs:
            meta["momentumConvention"] = str(scratch.attrs["momentum_phase_convention"])
        eigenvector_hash = ""
        if source.kind != "eigenvectors":
            eigenvector_file = merge_layout.merged_file(project, "eigenvectors", source.ensemble, source.cfg)
            if eigenvector_file.exists():
                with h5py.File(eigenvector_file, "r") as eig:
                    if "eigenvectors" in eig:
                        eigenvector_hash = str(eig["eigenvectors"].attrs.get("content_hash", ""))
        identity = _identity(meta, source.kind, eigenvector_hash, flavour)
        _check_identity(merged, identity, target)
        identity = _combined_identity(merged, identity)
        copied = copy_dataset(data, merged, path, overwrite, np)
        dataset = merged[path]
        if copied.status != "identical":
            # The attributes of the scratch file (axes, conventions, times, completeness, the job), then the data
            # sets of a generalized perambulator's axes, then where the numbers came from.
            for key, value in scratch.attrs.items():
                dataset.attrs[key] = value
            if source.kind == "gen_perambulators":
                for name, attribute in GEN_AUX_DATASETS.items():
                    if name in scratch:
                        dataset.attrs[attribute] = scratch[name][()]
            input_hash = sha256_text(xml_text) if xml_text else ""
            dataset.attrs.update({"flavour": flavour, "inputHash": input_hash, "sourcePath": source.path,
                                  "sourceWrittenAt": source.written_at, "slurmJobId": source.slurm_job_id})  # fmt: skip
            if source.kind in ("perambulators", "gen_perambulators"):
                fingerprint = json.dumps({"axes": str(scratch.attrs.get("axes", "")), "shape": list(data.shape),
                                          "dtype": data.dtype.name}, sort_keys=True)  # fmt: skip
                dataset.attrs["layoutFingerprint"] = sha256_text(fingerprint)
                meta["layoutFingerprint"] = dataset.attrs["layoutFingerprint"]
            dataset.attrs["merge_complete"] = True
            # /metaData: the fields of the plan that are known, the input XML verbatim (one data set per distinct
            # input, named after its hash), and the source times completed so far.
            meta_group = merged.require_group("metaData")
            if eigenvector_hash and source.kind != "eigenvectors":
                meta["eigenvectorFileHash"] = eigenvector_hash
            meta.update(_drop_none({"gitRevision": environment.get("gitRevision") or None,
                                    "inputHash": input_hash or None}))  # fmt: skip
            action = {key: meta.pop(key) for key in ACTION_FIELDS if key in meta}
            _set_attrs(meta_group, meta)
            if flavour:
                _write_action_metadata(meta_group, flavour, action)
            if xml_text:
                _write_text_dataset(meta_group.require_group("user"), f"inputXml_{input_hash[7:19]}", xml_text, h5py)
            if source.kind in ("perambulators", "gen_perambulators"):
                completed = meta_group.require_group("completedSourceTimes")
                for name, times in _completed_times(merged, source.kind).items():
                    completed.attrs[name] = np.asarray(times, dtype=np.int64)
            # /provenance: identity, content, environment, the upstream files, and the history of changes.
            prov = merged.require_group("provenance")
            identity_json = json.dumps(identity, sort_keys=True)
            _write_text_dataset(prov, "identityJson", identity_json, h5py)
            prov.attrs["kind"] = source.kind
            prov.attrs["identityHash"] = sha256_text(identity_json)
            prov.attrs["contentRoot"] = _content_root(merged)
            plaquette = gauge_plaquette(source.run.get("quda_laph_log", ""))
            if plaquette is not None:
                prov.attrs["gaugePlaquette"] = plaquette
            _write_text_dataset(prov, "environmentJson", json.dumps(environment, sort_keys=True), h5py)
            upstream = json.loads(_read_text_dataset(prov, "upstreamJson", "[]"))
            upstream.append({"path": source.path, "kind": source.kind, "dataset": path,
                             "contentHash": copied.content_hash, "writtenAt": source.written_at,
                             "slurmJobId": source.slurm_job_id, "inputHash": input_hash,
                             "readTime": now.strftime("%Y-%m-%dT%H:%M:%S")})  # fmt: skip
            _write_text_dataset(prov, "upstreamJson", json.dumps(upstream, sort_keys=True), h5py)
            history = json.loads(_read_text_dataset(prov, "history", "[]"))
            history.append({"scope": path, "oldHash": copied.old_hash, "newHash": copied.content_hash,
                             "timestamp": now.strftime("%Y-%m-%dT%H:%M:%S")})  # fmt: skip
            _write_text_dataset(prov, "history", json.dumps(history, sort_keys=True), h5py)
        size = int(data.dtype.itemsize * int(np.prod(data.shape, dtype=np.int64)))
    row = {"kind": source.kind, "ensemble": source.ensemble, "cfg": source.cfg, "flavour": flavour,
           "tsrc": source.tsrc, "tsnk": source.tsnk, "project_file": str(target), "dataset": path,
           "content_hash": copied.content_hash, "source_path": source.path, "source_written_at": source.written_at,
           "source_slurm_job_id": source.slurm_job_id, "size_bytes": size}  # fmt: skip
    return copied, target, path, row


def environment_info(repo_root: Path, h5py, np) -> dict:
    """The /provenance environmentJson: where and with what the merge ran."""
    return {
        "host": socket.gethostname(),
        "timestamp": datetime.now().strftime("%Y-%m-%dT%H:%M:%S"),
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "gitRevision": workspace_revision(repo_root),
        "codeVersion": "distillation_workspace merge_production.py",
        "libraries": {"numpy": np.__version__, "h5py": h5py.__version__},
    }


def _run_outputs_merged(run: dict, data_rows: dict, done: set, include_eigenvectors: bool = True) -> bool:
    """True if every merged-kind HDF5 file of the run that production_data.csv knows is merged in its current write.

    Without include_eigenvectors (--no-eigenvectors) the eigenvector files do not count, so that the job files of an
    eigvecs run still reach project.
    """
    for path in filter(None, run.get("h5_files", "").split(production_runs.H5_SEPARATOR)):
        row = data_rows.get(path)
        if row is None or row["kind"] not in merge_layout.MERGED_KINDS:
            # Not recorded: an optional file the job did not write (merge() first sets aside the runs whose files
            # are on scratch without a record, _unrecorded_files()), or a kind that is not merged (the smeared
            # gauge field).
            continue
        if row["kind"] == "eigenvectors" and not include_eigenvectors:
            continue
        if (path, row["written_at"], row["slurm_job_id"], row["kind"]) not in done:
            return False
    return True


def _manifest_kinds(manifest: str) -> dict:
    """Return {path: kind} of the units of the job's manifest (scripts/h5_manifest.py), {} if it cannot be read."""
    try:
        data = json.loads(Path(manifest).read_text(encoding="utf-8"))
        return {str(unit["output"]): str(unit["kind"]) for unit in data.get("units", [])}
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return {}


def _unrecorded_files(run: dict, data_rows: dict, include_eigenvectors: bool = True) -> list:
    """Return the HDF5 files of the successful run `run` that are on scratch but have no row in production_data.csv.

    `data_rows` is production_data.last_rows() of the record. A file the job did not write (an optional one) is not
    on scratch and does not count; neither does one of a kind that is not merged (the smeared gauge field), nor the
    eigenvectors without include_eigenvectors. The kind comes from the run's manifest; a file whose kind cannot be
    told (the manifest is gone) counts, so that such a run is not marked merged by mistake. Such files exist when the
    check at the end of the job could not write the record (e.g. production_data.csv locked, or of another format):
    the job still succeeds, and `check_h5_files.py record --manifest <manifest>` records them later.
    """
    kinds = _manifest_kinds(run.get("h5_manifest", "")) if run.get("h5_manifest") else {}
    unrecorded = []
    for path in filter(None, run.get("h5_files", "").split(production_runs.H5_SEPARATOR)):
        if path in data_rows or not os.path.isfile(path):
            continue
        kind = kinds.get(path)
        if kind is not None and kind not in merge_layout.MERGED_KINDS:
            continue  # the smeared gauge field: not merged
        if kind == "eigenvectors" and not include_eigenvectors:
            continue
        unrecorded.append(path)
    return unrecorded


def _copy_atomically(source: str, target: Path) -> None:
    """Copy the file `source` to `target` under a temporary name next to it, then rename it to `target`.

    shutil.copy2 copies the content and the times of the file. os.replace() renames within one folder, which is
    atomic: `target` either does not exist or is the whole copy. A copy cut short (Ctrl-C, a full project quota) would
    otherwise leave a partial file under the target's name, which the next merge would keep (it would copy the job
    file beside it as <name>_jobid<id>). The temporary file is removed if the copy fails.
    """
    partial = target.with_name(f".{target.name}.tmp-{os.getpid()}")
    try:
        shutil.copy2(source, partial)
        os.replace(partial, target)
    finally:
        if partial.exists():
            partial.unlink()


def copy_job_files(run: dict, project: Path) -> list:
    """Copy the job files of a merged run to {project}/<type>/<ensemble>/cfg<cfg>/; return merged_data rows.

    A target that exists with the same content is left as it is. One with another content (two runs of the same
    generation write the same SLURM output and quda_laph log) is kept, and the file goes to <name>_jobid<id><ext>.
    The manifest, always named manifest.json, is copied as <job folder>_manifest.json.
    """
    rows = []
    for file_type in JOB_FILE_TYPES:
        source = run.get(file_type, "")
        if not source or not os.path.isfile(source):
            continue
        name = os.path.basename(source)
        if file_type == "h5_manifest":
            name = f"{run.get('job_folder') or run['slurm_job_id']}_{name}"
        target = merge_layout.job_file_target(project, file_type, run["ensemble"], run["cfg"], name)
        content_hash = sha256_file(source)
        if target.exists() and sha256_file(str(target)) != content_hash:
            target = target.with_name(f"{target.stem}_jobid{run['slurm_job_id']}{target.suffix}")
            if target.exists() and sha256_file(str(target)) != content_hash:
                raise MergeError(f"{target} exists with other content than {source}; move it aside first")
        if not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            _copy_atomically(source, target)
        rows.append({"kind": file_type, "ensemble": run["ensemble"], "cfg": run["cfg"], "project_file": str(target),
                     "dataset": "", "content_hash": content_hash, "source_path": source, "source_written_at": "",
                     "source_slurm_job_id": run["slurm_job_id"], "size_bytes": os.path.getsize(source)})  # fmt: skip
    return rows


def merge(run_package_dir, project_for: Callable, h5py, np, *, include_eigenvectors: bool = True,
          overwrite: bool = False, ensemble: Optional[str] = None, cfg: Optional[str] = None,
          say: Callable = print, now: Optional[datetime] = None) -> MergeResult:  # fmt: skip
    """Merge every source of collect() and the job files of the runs that are complete; update the three records.

    `project_for(scratch_path)` returns the project home folder of a scratch file (merge_production.py:
    merge_layout.project_home() of its production home folder, or --project-home). The records are written once per
    config (and when the merge stops, also on an error): each write reads the whole record, so one per data set would
    make a large merge slow. A data set copied but not recorded (the merge was killed) is found identical by the next
    merge, and recorded then.

    `now` is for the tests: the time of every record and of the merged files. Without it (None, as in
    merge_production.py), each row of the three records gets the time it is written (a merge can last hours), and the
    times stored in the merged files (readTime of /provenance/upstreamJson, the history) the start of the merge.
    """
    record_time = now  # None: each record write takes the current time (merged_data.append() and the others)
    now = now or datetime.now()
    run_package_dir = Path(run_package_dir)
    plan = collect(run_package_dir, include_eigenvectors, ensemble, cfg)
    result = MergeResult()
    environment = environment_info(run_package_dir.parent, h5py, np)
    data_log = production_data.log_path(run_package_dir)
    runs_log = production_runs.log_path(run_package_dir)
    merged_log = merged_data.log_path(run_package_dir)
    pending_rows, pending_paths = [], []  # the records of the data sets copied since the last flush()

    def flush() -> None:
        """Write the pending records: merged_data.csv first (the proof of the merge), then production_data.csv."""
        if pending_rows:
            merged_data.append(merged_log, pending_rows, now=record_time)
        if pending_paths:
            production_data.append_status(data_log, pending_paths, production_data.STATUS_MERGED, now=record_time)
        pending_rows.clear()
        pending_paths.clear()

    try:
        _merge_sources(plan.sources, project_for, h5py, np, overwrite, environment, now, say, result, pending_rows,
                       pending_paths, flush)  # fmt: skip
    finally:
        flush()
    # The runs whose results are now all on project: copy their job files, and mark them merged.
    data_rows = production_data.last_rows(_read_text(data_log))
    done = merged_data.merged_writes(merged_data.read(merged_log))
    for job_id, run in production_runs.latest(production_runs.read_log(runs_log)).items():
        if run["status"] != production_runs.STATUS_SUCCESS:
            continue
        if (ensemble and run["ensemble"] != ensemble) or (cfg is not None and run["cfg"] != str(cfg)):
            continue
        # HDF5 files of the run on scratch without a record were never merged: the run is not, until they are recorded.
        unrecorded = _unrecorded_files(run, data_rows, include_eigenvectors)
        if unrecorded:
            manifest = run.get("h5_manifest") or "<the manifest of the job>"
            say(f"  NOT MARKED MERGED: run {run['job_name']} (job id {job_id}): {len(unrecorded)} HDF5 file(s) on "
                f"scratch are not in production_data.csv (e.g. {unrecorded[0]}); record them with `fyn run "
                f"check_h5_files.py record --manifest {manifest}`, then merge again")  # fmt: skip
            result.unrecorded.append((job_id, run, unrecorded))
            continue
        if not _run_outputs_merged(run, data_rows, done, include_eigenvectors):
            continue
        h5_files = [p for p in run.get("h5_files", "").split(production_runs.H5_SEPARATOR) if p]
        if not h5_files:
            continue  # no HDF5 file recorded: its project home folder cannot be told
        rows = copy_job_files(run, Path(project_for(h5_files[0])))
        merged_data.append(merged_log, rows, now=record_time)
        result.rows.extend(rows)
        production_runs.mark(runs_log, production_runs.STATUS_MERGED, job_id,
                             {"reason": f"results and job files on project ({len(rows)} job files)"},
                             now=record_time)  # fmt: skip
        say(f"  merged    run {run['job_name']} (job id {job_id}): {len(rows)} job file(s) copied")
        result.runs.append(job_id)
    return result


def _merge_sources(sources, project_for, h5py, np, overwrite, environment, now, say, result, pending_rows,
                   pending_paths, flush) -> None:  # fmt: skip
    """The loop of merge() over the data sets: copy each, and queue its records; flush() them at each new config."""
    current = None
    for source in sources:
        if (source.ensemble, source.cfg) != current:
            flush()
            current = (source.ensemble, source.cfg)
        project = Path(project_for(source.path))
        try:
            copied, target, path, row = merge_source(source, project, h5py, np, overwrite=overwrite,
                                                     environment=environment, now=now)  # fmt: skip
        except MergeError as err:
            if source.part_of_file:
                say(f"  not merged: the eigenvalues of {source.path} ({err})")  # an optional part: go on
            else:
                # A conflict with the data on project: reported, and the merge goes on with the other data sets.
                say(f"  REFUSED   {source.path}: {err}")
                result.errors.append((source.path, str(err)))
            continue
        say(f"  {copied.status:<9} {source.path} -> {target}:{path}")
        if target not in result.files:
            result.files.append(target)
        if copied.status == "identical":
            result.identical.append(source.path)
        pending_rows.append(row)
        result.rows.append(row)
        if not source.part_of_file:
            # The file itself is merged (not when only the eigenvalues of an eigenvector file were taken from it).
            pending_paths.append(source.path)

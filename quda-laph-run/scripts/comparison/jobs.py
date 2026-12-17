"""The two jobs of a comparison: their manifests, HDF5 files, quda_laph logs and input XMLs.

A job is described by the manifest of its HDF5 files (scripts/h5_manifest.py, any version of
h5_manifest.READABLE_MANIFEST_VERSIONS): every "unit" is one HDF5 file, with its "kind" and its "output" path, and
for (generalized) perambulators its source time "tsrc" (and sink time "tsnk"). The manifest also names the ensemble,
the config, the job type, the lattice and the quda_laph log. The input XML is named by the job's run log
(job_lookup.JobRecord), when the job was found through one.

Files of the two jobs are paired by their kind and times (pair_files()): the perambulator of source time 12 of job A
with the one of source time 12 of job B, wherever each job wrote it.
"""

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

# Optional[X]: an X or None, for the type annotations (X | None needs Python 3.10; the job tools support 3.9).
from typing import Optional

import h5py

from .. import h5_manifest
from ..job_lookup import JobRecord


class ComparisonError(Exception):
    """The two jobs cannot be compared at all (exit status 2). One-line message."""


@dataclass
class Unit:
    """One HDF5 file of a job: a unit of its manifest.

    kind      h5_manifest.KIND_*, e.g. "perambulators"
    key       the times that identify the file within its kind: (tsrc,) for perambulators, (tsrc, tsnk) for
              generalized perambulators, () for the others
    path      the file, as the manifest names it
    required  False for a file the job may legitimately not have written (h5_manifest.py, "required")
    """

    kind: str
    key: tuple
    path: Path
    required: bool

    @property
    def exists(self) -> bool:
        """Whether the file is on disk."""
        return self.path.is_file()

    def label(self) -> str:
        """A short description, e.g. "perambulators tsrc 12" or "gen_perambulators tsrc 0 tsnk 12"."""
        names = ("tsrc", "tsnk")
        return " ".join([self.kind] + [f"{name} {value}" for name, value in zip(names, self.key)])


@dataclass
class Job:
    """One of the two jobs (see the module docstring).

    label          "A" (the reference) or "B" (the job checked against it)
    jobid          its SLURM job id (or, for a job given by its manifest, the attribute slurm_job_id of its files)
    manifest_path  its manifest; manifest the parsed manifest
    record         what its run log says (None for a job given by its manifest)
    input_xml      its input XML, if its run log names one that exists
    quda_laph_log  its quda_laph log, if the manifest names one that exists
    units          its HDF5 files
    """

    label: str
    jobid: str
    manifest_path: Path
    manifest: dict
    record: Optional[JobRecord]
    input_xml: Optional[Path]
    quda_laph_log: Optional[Path]
    units: list = field(default_factory=list)

    @property
    def ensemble(self) -> str:
        return str(self.manifest.get("ensemble", "?"))

    @property
    def cfg(self) -> str:
        return str(self.manifest.get("cfg", "?"))

    @property
    def job_type(self) -> str:
        return str(self.manifest.get("job_type", "?"))

    @property
    def job_name(self) -> str:
        return str(self.manifest.get("job_name", "?"))

    @property
    def extents(self) -> list:
        """The lattice extents [X, Y, Z, T]."""
        return list(self.manifest.get("lattice_extents", []))

    def title(self) -> str:
        """E.g. "job 16018561 (gen_perams_cfg1000)"."""
        return f"job {self.jobid} ({self.job_name})"

    def files(self, kind: str) -> dict:
        """Return {key: path} of the job's files of one kind that are on disk."""
        return {unit.key: unit.path for unit in self.units if unit.kind == kind and unit.exists}

    def file(self, kind: str, key: tuple = ()) -> Optional[Path]:
        """Return the job's file of one kind and key, if it is on disk, else None."""
        return self.files(kind).get(key)

    def missing_required(self) -> list:
        """Return the required units whose file is not on disk (the job's HDF5 check reported them too)."""
        return [unit for unit in self.units if unit.required and not unit.exists]


def unit_key(unit: dict) -> tuple:
    """The key of a manifest unit (see Unit): its times, () for the kinds that have none."""
    if unit["kind"] == h5_manifest.KIND_PERAMBULATORS:
        return (int(unit["tsrc"]),)
    if unit["kind"] == h5_manifest.KIND_GEN_PERAMBULATORS:
        return (int(unit["tsrc"]), int(unit["tsnk"]))
    return ()


def attribute_text(value) -> str:
    """An HDF5 attribute as str: h5py returns strings as str, but older files may hold bytes or numpy scalars."""
    if isinstance(value, bytes):
        return value.decode(errors="replace")
    return str(value)


def job_id_from_files(units: list) -> Optional[str]:
    """Return the attribute slurm_job_id of the first file of `units` that has one (every file of a job has it)."""
    for unit in units:
        if unit.exists:
            try:
                with h5py.File(unit.path, "r") as handle:
                    value = attribute_text(handle.attrs.get("slurm_job_id", "")).strip()
            except OSError:
                continue
            if value:
                return value
    return None


def load_job(label: str, manifest_path: Path, record: Optional[JobRecord] = None) -> Job:
    """Read a job's manifest and return the Job; raise ComparisonError if the manifest cannot be used."""
    try:
        manifest = json.loads(Path(manifest_path).read_text())
    except (OSError, ValueError) as err:  # ValueError: also json.JSONDecodeError, a file that is not JSON
        raise ComparisonError(f"cannot read the manifest {manifest_path}: {err}") from None
    if not isinstance(manifest, dict) or not isinstance(manifest.get("units"), list):
        raise ComparisonError(f"{manifest_path} is not a manifest of a job's HDF5 files (no list of 'units')")
    version = manifest.get("manifest_version")
    if version not in h5_manifest.READABLE_MANIFEST_VERSIONS:
        raise ComparisonError(
            f"{manifest_path} is a manifest of version {version}; this comparison reads the versions "
            f"{', '.join(map(str, h5_manifest.READABLE_MANIFEST_VERSIONS))}"
        )
    units = []
    for unit in manifest["units"]:
        if unit.get("kind") not in h5_manifest.KINDS or "output" not in unit:
            continue  # a kind this comparison does not know: nothing to compare
        units.append(Unit(unit["kind"], unit_key(unit), Path(unit["output"]), bool(unit.get("required", True))))
    jobid = record.jobid if record else (job_id_from_files(units) or str(manifest.get("job_name", label)))
    input_xml = record.input_xml if record and record.input_xml and record.input_xml.is_file() else None
    log = manifest.get("quda_laph_log")
    quda_laph_log = Path(log) if log and Path(log).is_file() else None
    return Job(label, jobid, Path(manifest_path), manifest, record, input_xml, quda_laph_log, units)


def check_comparable(a: Job, b: Job) -> list:
    """Raise ComparisonError if the two jobs cannot be compared; return notes on what differs but is allowed.

    They must be on the same ensemble, config and lattice: otherwise no file of one corresponds to a file of the other.
    Different job types (a perams and a gen_perams job of the same config) share their perambulator, eigenvector and
    gauge files, which are compared; that is noted.
    """
    for what, value_a, value_b in (
        ("ensemble", a.ensemble, b.ensemble),
        ("config", a.cfg, b.cfg),
        ("lattice", a.extents, b.extents),
    ):
        if value_a != value_b:
            raise ComparisonError(
                f"the two jobs are not runs of the same job: {what} {value_a} ({a.title()}) vs {value_b} "
                f"({b.title()}) - see wiki/Comparing-jobs.md#choosing-the-two-jobs"
            )
    notes = []
    if a.job_type != b.job_type:
        notes.append(f"the job types differ ({a.job_type} vs {b.job_type}): only the files both wrote are compared")
    return notes


def pair_files(a: Job, b: Job, kind: str) -> tuple:
    """Return (pairs, only_a, only_b) for one kind of file.

    pairs    [(key, path in A, path in B)] for every key whose file is on disk in both jobs, sorted by key
    only_a   the keys whose file only job A has on disk; only_b likewise
    """
    files_a, files_b = a.files(kind), b.files(kind)
    pairs = [(key, files_a[key], files_b[key]) for key in sorted(set(files_a) & set(files_b))]
    return pairs, sorted(set(files_a) - set(files_b)), sorted(set(files_b) - set(files_a))


def same_file(path_a: Path, path_b: Path) -> bool:
    """Whether two paths are the same file on disk (e.g. a job that reused the eigenvectors of the other).

    os.path.samefile compares the device and inode numbers, so it also sees through symbolic links.
    """
    try:
        return os.path.samefile(path_a, path_b)
    except OSError:
        return False


def folder_name(a: Job, b: Job) -> str:
    """The name of the output folder: comparison_<job id of A>_<job id of B>, with only safe characters."""

    def safe(text: str) -> str:
        """Replace everything but letters, digits, '_', '.' and '-' (a '/' or a space must not reach a file name)."""
        return re.sub(r"[^A-Za-z0-9_.-]", "_", text)

    return f"comparison_{safe(a.jobid)}_{safe(b.jobid)}"


def read_eigenvalues(job: Job) -> tuple:
    """Return (eigenvalues [t, n], which file they come from), or (None, reason) if the job has none.

    The eigenvalue file is preferred: it holds the numbers quda_laph computed. The eigenvector file holds them too
    (dataset /eigenvalues); in a file of the earlier conversion, those were copied from the log, rounded to the 15
    decimals that quda_laph prints (eigen.py compares the two).
    """
    for kind, what in (
        (h5_manifest.KIND_EIGENVALUES, "eigenvalue file"),
        (h5_manifest.KIND_EIGENVECTORS, "eigenvector file"),
    ):
        path = job.file(kind)
        if path is None:
            continue
        with h5py.File(path, "r") as handle:
            if "eigenvalues" in handle:
                return handle["eigenvalues"][()], what
    return None, f"{job.title()} has no eigenvalue or eigenvector file"

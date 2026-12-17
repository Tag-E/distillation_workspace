"""Section "gauge": the stout-smeared gauge field of the two jobs.

The file holds /gauge[mu, t, z, y, x, row, col] (complex), mu = 0, 1, 2, 3 = x, y, z, t (quda_laph 3710ed8 and later;
wiki/HDF5-files.md). quda_laph smears only the spatial links (the LapH Laplacian is three-dimensional); the temporal
links are those of the configuration, without the antiperiodic sign of the quarks.

Compared, job B against job A, link by link: the spatial and the temporal links, as the largest |U_B - U_A| (links
are unitary, so this is also the relative difference). Stout smearing is a deterministic computation on the GPU:
two runs agree to the rounding of double precision, ~1e-15.

Checked in each job on its own:
- every link is in SU(3): max |U^dag U - 1| and max |det U - 1|;
- the mean plaquettes, P_mu,nu(x) = Re Tr[U_mu(x) U_nu(x+mu) U_mu(x+nu)^dag U_nu(x)^dag] / 3, averaged over the three
  spatial planes and over the three planes with time. quda_laph (3710ed8 and later) prints them right after the
  smearing, to 12 decimals (logs.smeared_plaquettes()); the file must give the same numbers. This checks the layout
  of the file: which axis is which direction, and which colour index is the row of a link (with every link stored
  transposed, the trace of a plaquette multiplies the same four links in another order, which gives another
  number). The Laplacian check of the section "eigen" tests the same independently.

The field is read one time slice at a time (and the next one, for the plaquettes with time), so that the memory
stays at a few slices also on large lattices.
"""

from pathlib import Path

import h5py
import numpy as np

from .. import h5_manifest
from . import jobs, logs
from .stats import DiffAccumulator, Section, passed, verdict

# The name of the dataset (scripts/h5_check.py, DATASET_NAME).
DATASET = "gauge"

# The axis of a time slice [z, y, x, row, col] along which the spatial direction mu = 0, 1, 2 (x, y, z) points.
SPATIAL_AXIS = {0: 2, 1: 1, 2: 0}

# The thresholds. Links of two runs agree to the rounding of double precision; a single-precision field would differ
# at ~1e-7 (SUSPECT), and a wrong link at O(1). The plaquettes are printed with 12 decimals: half a unit of the last
# one, plus the rounding of the sums.
LINK_NOISE, LINK_FAIL = 1e-12, 1e-6
SU3_TOLERANCE = 1e-12
PLAQUETTE_TOLERANCE = 2e-12

EXPLANATION = (
    "The smeared gauge field is compared link by link (only the spatial links are smeared; the temporal ones are "
    "those of the configuration). Stout smearing is deterministic, so two runs agree to the rounding of double "
    "precision. In each job, every link must be in SU(3), and the plaquettes computed from the file must equal "
    "those quda_laph printed right after the smearing: that tests the layout of the file."
)


def dagger(u: np.ndarray) -> np.ndarray:
    """The Hermitian conjugate of every 3x3 matrix of an array [..., 3, 3]: swap the last two axes and conjugate."""
    return np.conj(np.swapaxes(u, -1, -2))


def shift(u: np.ndarray, mu: int) -> np.ndarray:
    """Return the field at x + mu (periodic) for a time slice [..., z, y, x, row, col] and a spatial direction mu.

    np.roll(a, -1, axis) moves every entry one step back along the axis, so that position x holds the old x + 1.
    """
    return np.roll(u, -1, axis=SPATIAL_AXIS[mu] - 5)  # counted from the end: the slice may have leading axes


def plaquette_sums(links: np.ndarray, links_next: np.ndarray) -> tuple:
    """Return (sum of the spatial plaquettes, sum of the temporal plaquettes) of one time slice t.

    links, links_next: the four directions of the slices t and t + 1, arrays [mu, z, y, x, row, col]. The @ operator
    (np.matmul) multiplies the 3x3 matrices of every site at once, np.trace(..., axis1=-2, axis2=-1) takes their
    traces. Each sum runs over the three planes and over the sites of the slice.
    """
    spatial = 0.0
    for mu, nu in ((0, 1), (0, 2), (1, 2)):
        loop = links[mu] @ shift(links[nu], mu) @ dagger(shift(links[mu], nu)) @ dagger(links[nu])
        spatial += float(np.trace(loop, axis1=-2, axis2=-1).real.sum()) / 3.0
    temporal = 0.0
    for mu in (0, 1, 2):
        # U_mu(x, t) U_t(x + mu, t) U_mu(x, t + 1)^dag U_t(x, t)^dag
        loop = links[mu] @ shift(links[3], mu) @ dagger(links_next[mu]) @ dagger(links[3])
        temporal += float(np.trace(loop, axis1=-2, axis2=-1).real.sum()) / 3.0
    return spatial, temporal


def su3_deviation(links: np.ndarray) -> tuple:
    """Return (max |U^dag U - 1|, max |det U - 1|) over all links of an array [..., 3, 3]."""
    unitarity = float(np.abs(dagger(links) @ links - np.eye(3)).max())
    determinant = float(np.abs(np.linalg.det(links) - 1.0).max())
    return unitarity, determinant


class SliceReader:
    """Read the time slices of one job's field in order: slice(t) for t = 0, 1, ..., T-1, and next_slice(t).

    Each slice is read once; slice 0 is kept, since the last slice's neighbour in time is slice 0 again.
    """

    def __init__(self, path: Path):
        """Open the file (closed by close())."""
        self.handle = h5py.File(path, "r")
        self.dataset = self.handle[DATASET]
        self.nt = self.dataset.shape[1]
        self.first = self.dataset[:, 0]  # dataset[:, t] reads the four directions of slice t: [mu, z, y, x, 3, 3]
        self.current, self.current_t = self.first, 0
        self.following = None

    def slice(self, t: int) -> np.ndarray:
        """The slice t (t must follow the previous call: 0, 1, 2, ...)."""
        if t != self.current_t:
            self.current, self.current_t = self.following, t
        return self.current

    def next_slice(self, t: int) -> np.ndarray:
        """The slice t + 1 (periodic), read now and kept as the next slice(t + 1)."""
        self.following = self.first if t + 1 == self.nt else self.dataset[:, t + 1]
        return self.following

    def close(self) -> None:
        self.handle.close()


def run(a: jobs.Job, b: jobs.Job, output_dir: Path) -> Section:
    """Run the section and return its result (output_dir is not used: this section draws no figure)."""
    section = Section("gauge", "Smeared gauge field", EXPLANATION)
    kind = h5_manifest.KIND_SMEARED_GAUGE_FIELD
    paths = {job.label: job.file(kind) for job in (a, b)}
    readers = {label: SliceReader(path) for label, path in paths.items() if path is not None}
    if not readers:
        section.add("smeared gauge field", "SKIPPED", detail="neither job has its smeared gauge field in HDF5")
        return section
    compare = len(readers) == 2 and not jobs.same_file(paths["A"], paths["B"])
    if len(readers) == 2 and readers["A"].dataset.shape != readers["B"].dataset.shape:
        section.add("smeared gauge field: job B vs job A", "FAIL", detail="the two fields have different shapes")
        compare = False
    spatial, temporal = DiffAccumulator(histogram=False), DiffAccumulator(histogram=False)
    su3 = {label: [0.0, 0.0] for label in readers}
    plaq = {label: [0.0, 0.0] for label in readers}
    nt = next(iter(readers.values())).nt
    try:
        for t in range(nt):
            for label, reader in readers.items():
                links, links_next = reader.slice(t), reader.next_slice(t)
                unit, det = su3_deviation(links)
                su3[label] = [max(su3[label][0], unit), max(su3[label][1], det)]
                s, tm = plaquette_sums(links, links_next)
                plaq[label][0] += s
                plaq[label][1] += tm
            if compare:
                la, lb = readers["A"].slice(t), readers["B"].slice(t)
                spatial.add(lb[:3], la[:3])
                temporal.add(lb[3], la[3])
    finally:
        for reader in readers.values():
            reader.close()

    if compare:
        for name, acc in (("spatial links", spatial), ("temporal links", temporal)):
            result = acc.result()
            section.data[name] = result
            section.add(
                f"{name}: job B vs job A",
                verdict(result["max_abs_diff"], LINK_NOISE, LINK_FAIL, identical=result["identical"]),
                result["max_abs_diff"],
                f"largest |U_B - U_A| = {result['max_abs_diff']:.1e}",
            )
    elif len(readers) == 2:
        section.add("smeared gauge field: job B vs job A", "SKIPPED", detail="the same file in both jobs")
    else:
        only = next(iter(readers))
        section.add(
            "smeared gauge field: job B vs job A",
            "SKIPPED",
            detail=f"only job {only} has it in HDF5 (quda_laph writes it in HDF5 since its commit 3710ed8)",
        )

    nsites = int(np.prod(a.extents)) if a.extents else 0
    for job in (a, b):
        if job.label not in readers:
            continue
        unit, det = su3[job.label]
        section.add(
            f"links in SU(3) (job {job.label})",
            passed(max(unit, det) < SU3_TOLERANCE),
            max(unit, det),
            f"max |U^dag U - 1| = {unit:.1e}, max |det U - 1| = {det:.1e}",
        )
        # The means: every sum ran over 3 planes and all sites of the lattice.
        mean = [value / (3 * nsites) for value in plaq[job.label]] if nsites else [float("nan")] * 2
        logged = logs.smeared_plaquettes(logs.parse_log(job.quda_laph_log))
        section.data[f"plaquettes_{job.label}"] = {"file": mean, "log": logged}
        if not logged:
            section.add(
                f"plaquettes = log (job {job.label})",
                "SKIPPED",
                detail=f"file: spatial {mean[0]:.12f}, temporal {mean[1]:.12f}; the log prints no smeared "
                "plaquette (quda_laph before 3710ed8, or no log)",
            )
            continue
        deviation = max(abs(mean[0] - logged["spatial"]), abs(mean[1] - logged["temporal"]))
        section.add(
            f"plaquettes = log (job {job.label})",
            passed(deviation < PLAQUETTE_TOLERANCE),
            deviation,
            f"file: spatial {mean[0]:.12f}, temporal {mean[1]:.12f}; log: {logged['spatial']:.12f}, "
            f"{logged['temporal']:.12f}",
        )
    return section

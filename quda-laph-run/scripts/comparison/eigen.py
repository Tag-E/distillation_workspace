"""Section "eigen": the LapH eigenvalues and eigenvectors of the two jobs, and the Laplacian eigen-equation.

On every time slice t, quda_laph computes the N_ev lowest eigenvectors v_n(t) of minus the gauge-covariant 3D
Laplacian built from the stout-smeared spatial links U_k (k = x, y, z):

    -Delta v(x) = - sum_k [ U_k(x) v(x + k) + U_k(x - k)^dag v(x - k) - 2 v(x) ] = lambda_n v(x).

The files: /eigvecs[t, n, z, y, x, colour] and /eigenvalues[t, n] in the eigenvector file, /eigenvalues[t, n] alone
in the eigenvalue file (wiki/HDF5-files.md). An eigenvector is fixed up to a phase; quda_laph's convention: colour 0
of site (0, 0, 0) is real and positive.

Compared, job B against job A:
- the eigenvalues (the eigenvalue files if both have one, else the copies in the eigenvector files);
- every eigenvector: ||v_B - v_A|| (meaningful because both follow the same phase convention), 1 - |<v_A|v_B>|, and the
  smallest singular value of the overlap matrix O_nm = <v_A,n|v_B,m> of each time slice. If two eigenvalues were
  (nearly) degenerate, the solver could return another basis of the same space: then single overlaps drop, but the
  singular values stay 1.

Checked in each job on its own:
- the eigenvalue file against the eigenvector file's copy: identical when quda_laph wrote both; within the rounding of
  the log (EXPECTED) in files of the earlier conversion, which copied the eigenvalues quda_laph printed;
- orthonormality, max |V^dag V - 1|, and the phase convention;
- the eigen-equation itself: ||-Delta v - lambda v|| / ||lambda v|| for every (t, n), with the Laplacian built here
  from the job's own smeared gauge field. It tests at once the eigenvectors, the eigenvalues, the gauge field and the
  layout of both files (axis order; which colour index is the row of a link). As a negative control, the residual is
  computed again with every link transposed (U -> U^T): it must be large, which shows that the check can tell the two
  conventions apart.

Memory: per time slice, the overlaps read slabs of z (all eigenvectors at once), the eigen-equation chunks of
eigenvectors (all sites, for the neighbours); both are sized by MEMORY_BUDGET.
"""

from pathlib import Path

import h5py
import numpy as np

from .. import h5_manifest
from . import jobs
from .stats import DiffAccumulator, Section, passed, verdict

# The most bytes read at once from one file (a slab of z, or a chunk of eigenvectors).
MEMORY_BUDGET = 256 * 2**20

# The axis of an eigenvector array [n, z, y, x, colour] along which the spatial direction k = 0, 1, 2 (x, y, z)
# points, and the same for the links of one time slice, [k][z, y, x, row, col].
V_AXIS = {0: 3, 1: 2, 2: 1}
U_AXIS = {0: 2, 1: 1, 2: 0}

# The printed eigenvalues have 15 decimals: the copy in a converted eigenvector file differs from the computed numbers
# by at most half a unit of the last one (5e-16), plus the rounding of the double; 1e-15 leaves a margin.
PRINT_ROUNDING = 1e-15

# The thresholds. Two runs of the eigensolver (ResidualTolerance ~1e-12) agree to ~1e-14 in the eigenvalues and to
# ~1e-10 in the eigenvectors. The residual of the Laplacian itself is a little larger than the solver's (it works with a
# Chebyshev-filtered operator); 1e-8 is generous, while a wrong convention gives O(1).
EIGENVALUE_NOISE, EIGENVALUE_FAIL = 1e-12, 1e-8
OVERLAP_NOISE, OVERLAP_FAIL = 1e-10, 1e-4
VECTOR_NOISE, VECTOR_FAIL = 1e-6, 1e-2
ORTHONORMAL_TOLERANCE = 1e-12
PHASE_TOLERANCE = 1e-12
LAPLACIAN_TOLERANCE = 1e-8
CONTROL_MINIMUM = 1e-3

EXPLANATION = (
    "The eigenvalues and eigenvectors of the LapH Laplacian are compared vector by vector (they follow the same "
    "phase convention), together with the overlaps of the eigenvector spaces of every time slice. In each job, the "
    "eigenvectors must be orthonormal, follow the phase convention, and solve the eigen-equation of the Laplacian "
    "built from the job's own smeared links; the same check with transposed links must fail, which shows that it "
    "can tell the conventions apart."
)


def apply_minus_laplacian(links: np.ndarray, v: np.ndarray) -> np.ndarray:
    """Return -Delta v for colour vectors v [n, z, y, x, colour] of one time slice (see the module docstring).

    links: the spatial links of the slice, [k, z, y, x, row, col]. np.roll(v, -1, axis) shifts so that site x holds
    v(x + 1) (periodic), np.roll(v, +1, axis) gives v(x - 1). ``u[None] @ w[..., None]`` multiplies every site's 3x3
    link with every vector's colour vector (the [None] adds the axis n to the links, [..., None] makes each colour
    vector a 3x1 column).
    """
    out = 6.0 * v  # the -(-2 v) term of the three directions
    for k in range(3):
        u = links[k]
        forward = np.roll(v, -1, axis=V_AXIS[k])  # v(x + k)
        backward = np.roll(v, 1, axis=V_AXIS[k])  # v(x - k)
        # U_k(x - k)^dag: the link of the neighbour behind, conjugate-transposed.
        u_back_dag = np.conj(np.swapaxes(np.roll(u, 1, axis=U_AXIS[k]), -1, -2))
        out -= (u[None] @ forward[..., None])[..., 0]
        out -= (u_back_dag[None] @ backward[..., None])[..., 0]
    return out


def laplacian_residuals(links: np.ndarray, v: np.ndarray, lam: np.ndarray) -> np.ndarray:
    """Return ||-Delta v_n - lambda_n v_n|| / ||lambda_n v_n|| for every vector n of one time slice."""
    r = apply_minus_laplacian(links, v) - lam[:, None, None, None, None] * v
    n = v.shape[0]
    return np.linalg.norm(r.reshape(n, -1), axis=1) / (np.abs(lam) * np.linalg.norm(v.reshape(n, -1), axis=1))


def compare_eigenvalues(a: jobs.Job, b: jobs.Job, section: Section) -> dict:
    """Compare the eigenvalues; return {label: eigenvalues [t, n]} of the jobs that have them."""
    values = {}
    for job in (a, b):
        array, source = jobs.read_eigenvalues(job)
        if array is not None:
            values[job.label] = array
        # Within the job: the eigenvalue file against the eigenvector file's copy.
        files = [job.file(h5_manifest.KIND_EIGENVALUES), job.file(h5_manifest.KIND_EIGENVECTORS)]
        if all(files):
            with h5py.File(files[0], "r") as fe, h5py.File(files[1], "r") as fv:
                if "eigenvalues" in fe and "eigenvalues" in fv:
                    ev, vv = fe["eigenvalues"][()], fv["eigenvalues"][()]
                    deviation = float(np.abs(ev - vv).max()) if ev.shape == vv.shape else float("inf")
                    if deviation == 0:
                        result, detail = "IDENTICAL", "the same numbers in both files"
                    elif deviation <= PRINT_ROUNDING:
                        result = "EXPECTED"
                        detail = (
                            f"they differ by up to {deviation:.1e}: the earlier conversion copied the eigenvalues "
                            "printed in the log (15 decimals) into the eigenvector file"
                        )
                    else:
                        result, detail = "FAIL", f"they differ by up to {deviation:.1e}"
                    section.add(f"eigenvalue file = eigenvector file (job {job.label})", result, deviation, detail)
    if len(values) == 2 and values["A"].shape == values["B"].shape:
        ea, eb = values["A"], values["B"]
        rel = np.abs(eb - ea) / np.abs(ea)
        section.data["eigenvalues"] = {"max_rel_diff": float(rel.max()), "n_identical": int(np.count_nonzero(eb == ea))}
        section.add(
            "eigenvalues: job B vs job A",
            verdict(float(rel.max()), EIGENVALUE_NOISE, EIGENVALUE_FAIL, identical=bool(np.array_equal(ea, eb))),
            float(rel.max()),
            f"largest relative difference {rel.max():.1e}; {int(np.count_nonzero(eb == ea))} of {ea.size} identical",
        )
    elif len(values) == 2:
        section.add("eigenvalues: job B vs job A", "FAIL", detail=f"shapes {values['A'].shape} vs {values['B'].shape}")
    else:
        section.add("eigenvalues: job B vs job A", "SKIPPED", detail="only one job has eigenvalues")
    return values


def compare_eigenvectors(path_a: Path, path_b: Path, section: Section) -> dict:
    """Compare the eigenvectors of the two jobs, slab by slab; return the per-slice arrays for the figure."""
    acc = DiffAccumulator()
    with h5py.File(path_a, "r") as fa, h5py.File(path_b, "r") as fb:
        da, db = fa["eigvecs"], fb["eigvecs"]
        if da.shape != db.shape:
            section.add("eigenvectors: job B vs job A", "FAIL", detail=f"shapes {da.shape} vs {db.shape}")
            return {}
        nt, nev, nz = da.shape[0], da.shape[1], da.shape[2]
        plane_bytes = nev * int(np.prod(da.shape[3:])) * 16  # one z plane of all eigenvectors, complex128
        slab = max(1, MEMORY_BUDGET // plane_bytes)
        diff2 = np.zeros((nt, nev))  # ||v_B - v_A||^2 of every eigenvector
        smin = np.zeros(nt)
        one_minus = np.zeros((nt, nev))
        for t in range(nt):
            overlap = np.zeros((nev, nev), dtype=complex)
            for z0 in range(0, nz, slab):
                # da[t, :, z0:z1] reads a slab of every eigenvector of slice t; reshape(nev, -1) makes each a flat
                # vector, so that the overlaps <v_A,n|v_B,m> are matrix products.
                a, b = da[t, :, z0 : z0 + slab], db[t, :, z0 : z0 + slab]
                acc.add(b, a)
                a2, b2 = a.reshape(nev, -1), b.reshape(nev, -1)
                diff2[t] += (np.abs(b2 - a2) ** 2).sum(axis=1)
                overlap += np.conj(a2) @ b2.T
            one_minus[t] = 1.0 - np.abs(np.diag(overlap))
            # np.linalg.svd(..., compute_uv=False) returns only the singular values.
            smin[t] = np.linalg.svd(overlap, compute_uv=False).min()
    norm_diff = np.sqrt(diff2)
    result = acc.result()
    section.data["eigenvectors"] = {
        "elementwise": result,
        "max_norm_of_difference": float(norm_diff.max()),
        "max_one_minus_overlap": float(one_minus.max()),
        "min_singular_value": float(smin.min()),
    }
    identical = result["identical"]
    section.add(
        "eigenvectors: job B vs job A (||v_B - v_A||)",
        verdict(float(norm_diff.max()), VECTOR_NOISE, VECTOR_FAIL, identical=identical),
        float(norm_diff.max()),
        f"largest norm of the difference {norm_diff.max():.1e}",
    )
    section.add(
        "eigenvectors: job B vs job A (1 - |overlap|)",
        verdict(float(one_minus.max()), OVERLAP_NOISE, OVERLAP_FAIL, identical=identical),
        float(one_minus.max()),
        f"largest 1 - |<v_A|v_B>| {one_minus.max():.1e}",
    )
    section.add(
        "eigenvector spaces: job B vs job A (1 - smallest singular value)",
        verdict(float(1.0 - smin.min()), OVERLAP_NOISE, OVERLAP_FAIL, identical=identical),
        float(1.0 - smin.min()),
        f"smallest singular value of the overlaps {smin.min():.15f}",
    )
    return {"one_minus_overlap": one_minus, "norm_of_difference": norm_diff}


def check_job(job: jobs.Job, lam: np.ndarray, section: Section) -> np.ndarray:
    """The checks of one job on its own (see the module docstring); return its Laplacian residuals [t, n]."""
    path = job.file(h5_manifest.KIND_EIGENVECTORS)
    gauge = job.file(h5_manifest.KIND_SMEARED_GAUGE_FIELD)
    with h5py.File(path, "r") as handle:
        data = handle["eigvecs"]
        nt, nev = data.shape[0], data.shape[1]
        vector_bytes = int(np.prod(data.shape[2:])) * 16  # one eigenvector of one slice, complex128
        chunk = max(1, MEMORY_BUDGET // vector_bytes)
        ortho, phase_imag, phase_min = 0.0, 0.0, np.inf
        residuals = np.full((nt, nev), np.nan)
        control = np.inf
        gfile = h5py.File(gauge, "r") if gauge is not None else None
        try:
            for t in range(nt):
                # Orthonormality from the Gram matrix V^dag V, accumulated over chunks of z like the overlaps.
                gram = np.zeros((nev, nev), dtype=complex)
                plane_bytes = nev * int(np.prod(data.shape[3:])) * 16
                slab = max(1, MEMORY_BUDGET // plane_bytes)
                for z0 in range(0, data.shape[2], slab):
                    v2 = data[t, :, z0 : z0 + slab].reshape(nev, -1)
                    gram += np.conj(v2) @ v2.T
                ortho = max(ortho, float(np.abs(gram - np.eye(nev)).max()))
                c0 = data[t, :, 0, 0, 0, 0]  # colour 0 of site (0, 0, 0) of every eigenvector
                phase_imag = max(phase_imag, float(np.max(np.abs(c0.imag) / np.abs(c0))))
                phase_min = min(phase_min, float(c0.real.min()))
                if gfile is None:
                    continue
                links = gfile["gauge"][0:3, t]  # the spatial links of slice t: [k, z, y, x, row, col]
                for n0 in range(0, nev, chunk):
                    v = data[t, n0 : n0 + chunk]
                    residuals[t, n0 : n0 + chunk] = laplacian_residuals(links, v, lam[t, n0 : n0 + chunk])
                    if n0 == 0:  # the negative control, on the first chunk: links transposed
                        wrong = laplacian_residuals(np.swapaxes(links, -1, -2), v, lam[t, n0 : n0 + chunk])
                        control = min(control, float(wrong.min()))
        finally:
            if gfile is not None:
                gfile.close()
    label = job.label
    section.add(
        f"orthonormality (job {label})",
        passed(ortho < ORTHONORMAL_TOLERANCE),
        ortho,
        f"max |V^dag V - 1| = {ortho:.1e}",
    )
    section.add(
        f"phase convention (job {label})",
        passed(phase_imag < PHASE_TOLERANCE and phase_min > 0),
        phase_imag,
        f"colour 0 of site (0, 0, 0): max |Im|/|.| = {phase_imag:.1e}, smallest real part {phase_min:.1e}",
    )
    if gfile is None:
        section.add(
            f"Laplacian eigen-equation (job {label})",
            "SKIPPED",
            detail="the job has no smeared gauge field in HDF5 to build the Laplacian from",
        )
        return residuals
    worst = float(np.nanmax(residuals))
    section.add(
        f"Laplacian eigen-equation (job {label})",
        passed(worst < LAPLACIAN_TOLERANCE),
        worst,
        f"largest ||-Laplacian v - lambda v|| / ||lambda v|| = {worst:.1e} (median {np.nanmedian(residuals):.1e})",
    )
    section.add(
        f"negative control: transposed links must fail (job {label})",
        passed(control > CONTROL_MINIMUM),
        control,
        f"smallest residual with U -> U^T: {control:.1e}",
    )
    return residuals


def run(a: jobs.Job, b: jobs.Job, output_dir: Path) -> Section:
    """Run the section, draw eigen.png into output_dir, and return the result."""
    section = Section("eigen", "LapH eigenvalues and eigenvectors", EXPLANATION)
    values = compare_eigenvalues(a, b, section)
    kind = h5_manifest.KIND_EIGENVECTORS
    paths = {job.label: job.file(kind) for job in (a, b)}
    per_slice = {}
    if paths["A"] and paths["B"] and not jobs.same_file(paths["A"], paths["B"]):
        per_slice = compare_eigenvectors(paths["A"], paths["B"], section)
    elif paths["A"] and paths["B"]:
        section.add("eigenvectors: job B vs job A", "SKIPPED", detail="the same file in both jobs")
    else:
        section.add("eigenvectors: job B vs job A", "SKIPPED", detail="only one job has an eigenvector file")
    residuals = {}
    for job in (a, b):
        if paths[job.label] is not None and job.label in values:
            residuals[job.label] = check_job(job, values[job.label], section)
        elif paths[job.label] is not None:
            section.add(
                f"eigenvectors on their own (job {job.label})",
                "SKIPPED",
                detail="the job's files hold no eigenvalues to check the eigenvectors with",
            )
    if per_slice and len(values) == 2 and values["A"].shape == values["B"].shape:
        if draw(output_dir / "eigen.png", values, per_slice, residuals):
            section.figures.append("eigen.png")
    return section


def draw(path: Path, values: dict, per_slice: dict, residuals: dict) -> bool:
    """Draw the figure (eigenvalue differences, overlaps, differences, residuals); return False without matplotlib."""
    try:
        import matplotlib

        matplotlib.use("Agg")  # draw into files only (no window); must be chosen before pyplot is imported
        import matplotlib.pyplot as plt
    except ImportError:
        return False
    fig, axes = plt.subplots(2, 2, figsize=(12, 8))
    nt, nev = values["B"].shape
    tiny = 1e-18  # added before log10, so that exact zeros are drawn (at the bottom of the scale)
    ax = axes[0, 0]
    rel = (values["B"] - values["A"]) / values["A"]
    for n in range(nev):
        ax.plot(np.arange(nt), rel[:, n], ".", ms=3)
    ax.axhline(0, color="k", lw=0.5)
    ax.set_title("eigenvalues: (B - A) / A, every level n")
    ax.set_xlabel("time slice t")
    for ax, key, label, title in (
        (axes[0, 1], "one_minus_overlap", "log10(1 - |<v_A|v_B>|)", "eigenvectors: 1 - |overlap|"),
        (axes[1, 0], "norm_of_difference", "log10 ||v_B - v_A||", "eigenvectors: norm of the difference"),
    ):
        # 1 - |overlap| can come out slightly negative (|overlap| = 1 + rounding): np.clip sets those to 0.
        image = ax.imshow(np.log10(np.clip(per_slice[key], 0, None).T + tiny), aspect="auto", origin="lower")
        fig.colorbar(image, ax=ax, label=label)
        ax.set_title(title)
        ax.set_xlabel("time slice t")
        ax.set_ylabel("level n")
    ax = axes[1, 1]
    for label, marker in (("A", "o"), ("B", "x")):
        if label in residuals and np.isfinite(residuals[label]).any():
            ax.semilogy(np.arange(nt), np.nanmax(residuals[label], axis=1), marker, ms=4, label=f"job {label}")
    ax.set_title("||-Laplacian v - lambda v|| / ||lambda v||, max over n")
    ax.set_xlabel("time slice t")
    if residuals:
        ax.legend()
    fig.suptitle("LapH eigenvalues and eigenvectors: job B against job A")
    fig.tight_layout()
    fig.savefig(path, dpi=110)
    plt.close(fig)
    return True

"""Section "gen_perambulators": the generalized perambulators, block by block, and a pion three-point ratio.

A generalized-perambulator file of (t_src, t_snk) holds the quark line with a current inserted at the time t,

    J_G(t_snk, t, t_src; q) = sum_x exp(-i q.x) V(t_snk)^dag M^-1(t_snk; x, t) G M^-1(x, t; t_src) V(t_src),

as /genperamb[g, i_q, i_t, n_snk, k_src, s_snk, s_src] for the Dirac matrices /gamma_names, the momenta /momenta
and the insertion times /ins_times (wiki/Generalized-perambulators.md, wiki/HDF5-files.md). It comes from the same
solves as the perambulators, and carries the same solver noise.

Compared, job B against job A: every file as a whole (relative Frobenius difference, element-wise histogram), and
every block (Dirac matrix, momentum, insertion time) of N_ev x N_ev x 4 x 4 numbers on its own, so that a problem of
a single Dirac matrix, momentum or time (a wrong index) cannot hide in the total. The file is read one (Dirac matrix,
momentum) at a time.

The sanity check, in each job on its own: the pion three-point function of the u-quark vector charge, G = gamma_4 at
q = 0. With zero-momentum pion operators gamma_5 at source and sink, the antiquark line tau(t_src, t_snk) =
gamma_5 tau(t_snk, t_src)^dag gamma_5 (gamma_5-hermiticity) and traces over eigenvector and spin,

    C3(t) = Tr[gamma_5 tau(t_src, t_snk) gamma_5 J_gamma4(t_snk, t, t_src; 0)] = sum conj(tau) J,
    C2    = Tr[tau(t_snk, t_src)^dag tau(t_snk, t_src)] = sum |tau|^2,

and R(t) = C3(t) / C2 forms a plateau at the pion's charge times 1/Z_V for t between the source and the sink (the local
vector current is not conserved on the lattice; Z_V is roughly 0.7 to 0.8). On one configuration this is indicative
only, without error bars; it is not a pass/fail check, but it must agree between the jobs, and a broken convention of
the files (gamma_4 removal, spin order, Dirac-matrix or momentum index) would destroy the plateau.
"""

from pathlib import Path

import h5py
import numpy as np

from .. import h5_manifest
from . import jobs
from .stats import DiffAccumulator, Section, passed, verdict

# The name of the dataset (scripts/h5_check.py, DATASET_NAME), and the one of the perambulators (for R(t)).
DATASET = "genperamb"
PERAMBULATOR_DATASET = "peram"

# The thresholds: the same solver noise as the perambulators (perambulators.py).
DIFF_NOISE, DIFF_FAIL = 1e-6, 1e-4

EXPLANATION = (
    "The generalized perambulators are compared file by file and block by block (one block per Dirac matrix, "
    "momentum and insertion time), so that a problem confined to one index cannot hide in the total. As a sanity "
    "check, each job's pion three-point ratio R(t) = C3(t) / C2 for the vector charge (gamma_4 at zero momentum) is "
    "computed: it forms a plateau of about 1/Z_V between source and sink, and must agree between the jobs."
)


def names_of(handle: h5py.File) -> list:
    """The Dirac matrices of a file (/gamma_names), as str."""
    return [n.decode() if isinstance(n, bytes) else str(n) for n in handle["gamma_names"][()]]


def three_point_ratio(job: jobs.Job, path: Path, tsrc: int, tsnk: int) -> tuple:
    """Return (insertion times, R(t) complex), or (None, reason) if the job cannot give it (see the docstring)."""
    peram = job.file(h5_manifest.KIND_PERAMBULATORS, (tsrc,))
    if peram is None:
        return None, f"job {job.label} has no perambulator file of source time {tsrc}"
    with h5py.File(path, "r") as handle:
        names = names_of(handle)
        if "gamma4" not in names:
            return None, "gamma4 is not among the inserted Dirac matrices"
        momenta = handle["momenta"][()]
        # The index of the momentum (0, 0, 0): np.all(... == 0, axis=1) is True for the rows that are all zero.
        zero = np.flatnonzero(np.all(momenta == 0, axis=1))
        if zero.size == 0:
            return None, "q = 0 is not among the momenta"
        current = handle[DATASET][names.index("gamma4"), int(zero[0])]  # [i_t, n, k, a, b]
        times = handle["ins_times"][()]
    with h5py.File(peram, "r") as handle:
        tau = handle[PERAMBULATOR_DATASET][tsnk]  # tau(t_snk, t_src): [n, k, a, b]
    c3 = np.einsum("nkab,tnkab->t", np.conj(tau), current)
    c2 = float((tau.real**2 + tau.imag**2).sum())
    return times, c3 / c2


def compare_pair(path_a: Path, path_b: Path) -> dict:
    """Compare one pair of files block by block; return the statistics."""
    acc = DiffAccumulator()
    with h5py.File(path_a, "r") as fa, h5py.File(path_b, "r") as fb:
        da, db = fa[DATASET], fb[DATASET]
        if da.shape != db.shape:
            return {"shape_mismatch": f"{da.shape} vs {db.shape}"}
        ng, nq, nti = da.shape[:3]
        # Sums of |b - a|^2 and of |a|^2 of every block (g, q, t).
        d2, r2 = np.zeros((ng, nq, nti)), np.zeros((ng, nq, nti))
        for g in range(ng):
            for q in range(nq):
                a, b = da[g, q], db[g, q]  # one Dirac matrix and momentum: [i_t, n, k, a, b]
                acc.add(b, a)
                d2[g, q] = (np.abs(b - a) ** 2).sum(axis=(1, 2, 3, 4))
                r2[g, q] = (np.abs(a) ** 2).sum(axis=(1, 2, 3, 4))
        names, momenta, times = names_of(fb), fb["momenta"][()].tolist(), fb["ins_times"][()].tolist()
    # errstate: a block that is zero in job A (0/0) gives NaN, which nanmax skips.
    with np.errstate(divide="ignore", invalid="ignore"):
        block = np.sqrt(d2 / r2)
    worst = np.unravel_index(np.nanargmax(block), block.shape) if np.isfinite(block).any() else (0, 0, 0)
    return {
        "stats": acc,
        "block_max": float(np.nanmax(block)) if np.isfinite(block).any() else 0.0,
        "worst_block": f"{names[worst[0]]}, q = {momenta[worst[1]]}, t = {times[worst[2]]}",
        "per_gamma": {names[g]: float(np.sqrt(d2[g].sum() / r2[g].sum())) if r2[g].sum() else 0.0 for g in range(ng)},
    }


def run(a: jobs.Job, b: jobs.Job, output_dir: Path) -> Section:
    """Run the section, draw gen_perambulators.png into output_dir, and return the result."""
    section = Section("gen_perambulators", "Generalized perambulators", EXPLANATION)
    pairs, _, _ = jobs.pair_files(a, b, h5_manifest.KIND_GEN_PERAMBULATORS)
    if not pairs:
        section.add(
            "generalized perambulators: job B vs job A",
            "SKIPPED",
            detail="no generalized-perambulator file in both jobs",
        )
        return section
    histograms, per_gamma, ratios = {}, {}, {}
    for (tsrc, tsnk), path_a, path_b in pairs:
        label = f"tsrc {tsrc} tsnk {tsnk}"
        if jobs.same_file(path_a, path_b):
            section.add(f"{label}: job B vs job A", "SKIPPED", detail="the same file in both jobs")
            continue
        result = compare_pair(path_a, path_b)
        if "shape_mismatch" in result:
            section.add(f"{label}: the same shape", "FAIL", detail=result["shape_mismatch"])
            continue
        res = result["stats"].result()
        section.data[label] = {k: v for k, v in res.items() if k != "histogram"}
        section.data[label].update({k: result[k] for k in ("block_max", "worst_block", "per_gamma")})
        histograms[label], per_gamma[label] = res["histogram"], result["per_gamma"]
        section.add(
            f"{label}: job B vs job A",
            verdict(res["rel_frobenius"], DIFF_NOISE, DIFF_FAIL, identical=res["identical"]),
            res["rel_frobenius"],
            f"relative difference {res['rel_frobenius']:.1e}, largest |d J| / max|J| "
            f"{res['max_diff_over_max_ref']:.1e}",
        )
        section.add(
            f"{label}: worst (Dirac matrix, momentum, time) block",
            verdict(result["block_max"], DIFF_NOISE, DIFF_FAIL, identical=res["identical"]),
            result["block_max"],
            f"{result['block_max']:.1e} at {result['worst_block']}",
        )
        nan = res["n_nan_a"] + res["n_nan_b"]
        section.add(
            f"{label}: no missing records",
            passed(nan == 0),
            nan,
            f"NaN entries: {res['n_nan_a']} in job A, {res['n_nan_b']} in job B",
        )
        # The three-point ratio of each job, and their difference.
        got = {job.label: three_point_ratio(job, path, tsrc, tsnk) for job, path in ((a, path_a), (b, path_b))}
        if any(value[0] is None for value in got.values()):
            reason = next(value[1] for value in got.values() if value[0] is None)
            section.add(f"{label}: three-point ratio R(t)", "SKIPPED", detail=reason)
            continue
        times, r_a = got["A"]
        _, r_b = got["B"]
        ratios[label] = (times, r_a, r_b)
        diff = float(np.abs(r_b - r_a).max())
        middle = slice(len(times) // 3, len(times) - len(times) // 3)  # away from the contact terms at the ends
        plateau = r_b.real[middle]
        section.data[label]["R_plateau_b"] = {"mean": float(plateau.mean()), "spread": float(np.ptp(plateau))}
        section.add(
            f"{label}: three-point ratio R(t), job B vs job A",
            verdict(diff, DIFF_NOISE, DIFF_FAIL),
            diff,
            f"plateau Re R = {plateau.mean():.4f} (spread {np.ptp(plateau):.1e}) in job B; largest "
            f"|R_B - R_A| = {diff:.1e}",
        )
    if histograms and draw(output_dir / "gen_perambulators.png", ratios, histograms, per_gamma):
        section.figures.append("gen_perambulators.png")
    return section


def draw(path: Path, ratios: dict, histograms: dict, per_gamma: dict) -> bool:
    """Draw the figure (R(t), histograms, differences per Dirac matrix); return False without matplotlib."""
    try:
        import matplotlib

        matplotlib.use("Agg")  # draw into files only (no window); must be chosen before pyplot is imported
        import matplotlib.pyplot as plt
    except ImportError:
        return False
    fig, axes = plt.subplots(1, 3, figsize=(18, 6))
    colours = plt.rcParams["axes.prop_cycle"].by_key()["color"]
    for i, (label, (times, r_a, r_b)) in enumerate(ratios.items()):
        colour = colours[i % len(colours)]
        axes[0].plot(times, r_a.real, "o", mfc="none", color=colour, label=f"A, {label}")
        axes[0].plot(times, r_b.real, "x", color=colour, label=f"B, {label}")
    axes[0].set_title("pion three-point ratio Re R(t), gamma_4 at q = 0")
    axes[0].set_xlabel("insertion time t")
    for i, (label, hist) in enumerate(histograms.items()):
        edges = np.array(hist["log10_edges"])
        axes[1].step(edges[:-1], hist["counts"], where="post", color=colours[i % len(colours)], label=label)
        if any(hist["counts"]):
            axes[1].set_yscale("log")
    axes[1].set_title("element-wise log10(|d J| / |J|)")
    axes[1].set_xlabel("log10 relative difference")
    names = []
    for i, (label, values) in enumerate(per_gamma.items()):
        names = list(values)
        data = np.array(list(values.values()))
        axes[2].semilogy(
            range(len(names)), np.where(data > 0, data, np.nan), "o-", color=colours[i % len(colours)], label=label
        )
    axes[2].set_xticks(range(len(names)))
    axes[2].set_xticklabels(names, rotation=70, fontsize=7)
    axes[2].set_title("||J_B - J_A|| / ||J_A|| per Dirac matrix")
    for ax in axes:
        if ax.get_legend_handles_labels()[0]:
            ax.legend(fontsize=7)
    fig.suptitle("Generalized perambulators: job B against job A")
    fig.tight_layout()
    fig.savefig(path, dpi=110)
    plt.close(fig)
    return True

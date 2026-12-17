"""Section "perambulators": differences, gamma_5-hermiticity and the pion correlator.

A perambulator file of source time t0 holds tau(t, t0) = V(t)^dag M^-1(t, t0) V(t0) for every sink time t, as
/peram[t, n, k, a, b] (wiki/HDF5-files.md). M^-1 V(t0) comes from an iterative solver stopped at a relative residual
(1e-11 or so), so tau carries an error of about that size times the condition of the problem; two runs, whose GPU sums
round differently, differ at that level or below.

Compared, job B against job A: every file as a whole and every sink-time slice (relative Frobenius difference), and
the distribution of the element-wise relative differences.

Checked in each job on its own: gamma_5-hermiticity (perambulator_math, wiki/Perambulator-analysis.md#the-checks),

    tau(t1, t2) = gamma_5 tau(t2, t1)^dag gamma_5,

at equal times (t1 = t2, within each file) and across files (the file of source time t2 holds the sink time t1, and
vice versa). It holds exactly for the exact inverse, so its violation in one job measures that job's solver error:
the yardstick for the differences between the jobs. A convention error (quda_laph's trailing gamma_4 not removed,
swapped spin or eigenvector indices) breaks it at O(1), which the negative control shows: gamma_4 multiplied back
onto tau must fail the check.

The pion correlator of each source time, C(t0 + dt) = sum |tau(t0 + dt, t0)|^2, and its effective mass
ln[C(dt) / C(dt + 1)] are compared as well: they are what an analysis of the data would look at first.
"""

import itertools
from pathlib import Path

import h5py
import numpy as np

from .. import h5_manifest
from ..perambulator_math import effective_mass, gamma5_conjugate, relative_deviation
from . import jobs
from .stats import DiffAccumulator, Section, passed, verdict

# The name of the dataset (scripts/h5_check.py, DATASET_NAME).
DATASET = "peram"

# gamma_4 in quda_laph's Dirac-Pauli basis, diag(1, 1, -1, -1): only for the negative control.
GAMMA4 = np.diag([1.0, 1.0, -1.0, -1.0])

# The thresholds. Solves stopped at a relative residual of ~1e-11 give perambulators that differ, and violate
# gamma_5-hermiticity, at ~1e-12 .. 1e-10 (1e-6 for a loose single-precision solve); a convention error at O(1).
DIFF_NOISE, DIFF_FAIL = 1e-6, 1e-4
GAMMA5_TOLERANCE = 1e-6
CONTROL_MINIMUM = 1e-2

EXPLANATION = (
    "The perambulators are compared file by file and sink time by sink time. Their noise comes from the iterative "
    "solver, which stops at a tolerance: its size is measured in each job by gamma_5-hermiticity, "
    "tau(t1, t2) = gamma_5 tau(t2, t1)^dag gamma_5, exact for the exact inverse. Two runs of the same job should "
    "differ by about as much as that violation, or less. The same check with gamma_4 multiplied back onto tau must "
    "fail, which shows that it detects convention errors. The pion correlator C(t) = sum |tau|^2 and its effective "
    "mass are compared too."
)


def with_gamma4(tau_t: np.ndarray) -> np.ndarray:
    """Return tau gamma_4 for one slice [n, k, a, b]: gamma_4 multiplies the source spin b from the right."""
    return np.einsum("nkac,cb->nkab", tau_t, GAMMA4)


def gamma5_checks(files: dict, transform=None) -> dict:
    """Return {"t1<-t2": violation of gamma_5-hermiticity} for every pair of source times of one job (t1 = t2 too).

    files: {(tsrc,): path} of the job's perambulator files. `transform`, if given, is applied to every slice first
    (the negative control). A violation is None when a slice holds NaN (a record not on file).
    """
    handles = {key[0]: h5py.File(path, "r") for key, path in files.items()}
    try:
        out = {}
        for t1, t2 in itertools.product(sorted(handles), repeat=2):
            if t1 > t2:
                continue  # each unordered pair once: the check is symmetric under exchanging t1 and t2
            actual = handles[t2][DATASET][t1]  # tau(t1, t2): the file of source t2, its sink time t1
            mirror = handles[t1][DATASET][t2]  # tau(t2, t1): the file of source t1, its sink time t2
            if transform is not None:
                actual, mirror = transform(actual), transform(mirror)
            out[f"{t1}<-{t2}"] = relative_deviation(actual, gamma5_conjugate(mirror))
        return out
    finally:
        for handle in handles.values():
            handle.close()


def compare_pair(path_a: Path, path_b: Path) -> dict:
    """Compare one pair of files slice by slice; return the statistics and both pion correlators."""
    acc = DiffAccumulator()
    with h5py.File(path_a, "r") as fa, h5py.File(path_b, "r") as fb:
        da, db = fa[DATASET], fb[DATASET]
        if da.shape != db.shape:
            return {"shape_mismatch": f"{da.shape} vs {db.shape}"}
        nt = da.shape[0]
        per_slice, corr_a, corr_b = np.zeros(nt), np.zeros(nt), np.zeros(nt)
        for t in range(nt):
            a, b = da[t], db[t]  # tau(t, t0): [n, k, a, b]
            acc.add(b, a)
            norm_a = np.linalg.norm(a)
            per_slice[t] = np.linalg.norm(b - a) / norm_a if norm_a else 0.0
            # C(t) = sum |tau|^2; nansum skips missing records (they are counted by the accumulator).
            corr_a[t] = float(np.nansum(a.real**2 + a.imag**2))
            corr_b[t] = float(np.nansum(b.real**2 + b.imag**2))
    return {"stats": acc, "per_slice": per_slice, "corr_a": corr_a, "corr_b": corr_b}


def run(a: jobs.Job, b: jobs.Job, output_dir: Path) -> Section:
    """Run the section, draw perambulators.png into output_dir, and return the result."""
    section = Section("perambulators", "Perambulators", EXPLANATION)
    kind = h5_manifest.KIND_PERAMBULATORS
    pairs, _, _ = jobs.pair_files(a, b, kind)
    total = DiffAccumulator()
    curves = {}  # tsrc -> (per-slice differences, C of A, C of B), the correlators shifted to dt = t - t0
    shape_problems = []
    for key, path_a, path_b in pairs:
        if jobs.same_file(path_a, path_b):
            section.add(f"perambulators tsrc {key[0]}: job B vs job A", "SKIPPED", detail="the same file in both jobs")
            continue
        result = compare_pair(path_a, path_b)
        if "shape_mismatch" in result:
            shape_problems.append(f"tsrc {key[0]}: {result['shape_mismatch']}")
            continue
        acc = result["stats"]
        total.merge(acc)  # the file's statistics added to those of all files
        section.data[f"tsrc{key[0]}"] = {k: v for k, v in acc.result().items() if k != "histogram"}
        shift = -key[0]  # np.roll(c, -t0): index dt holds C(t0 + dt)
        curves[key[0]] = (
            np.roll(result["per_slice"], shift),
            np.roll(result["corr_a"], shift),
            np.roll(result["corr_b"], shift),
        )
    if shape_problems:
        section.add("perambulators: the same shapes", "FAIL", detail="; ".join(shape_problems))
    if curves:
        res = total.result()
        section.data["all_files"] = res
        section.add(
            "perambulators: job B vs job A",
            verdict(res["rel_frobenius"], DIFF_NOISE, DIFF_FAIL, identical=res["identical"]),
            res["rel_frobenius"],
            f"{len(curves)} files: relative difference {res['rel_frobenius']:.1e}, largest |d tau| / max|tau| "
            f"{res['max_diff_over_max_ref']:.1e}, worst sink time {max(c[0].max() for c in curves.values()):.1e}",
        )
        nan = res["n_nan_a"] + res["n_nan_b"]
        section.add(
            "perambulators: no missing records",
            passed(nan == 0),
            nan,
            f"NaN entries: {res['n_nan_a']} in job A, {res['n_nan_b']} in job B",
        )
        # errstate: a correlator that is exactly 0 somewhere (0/0) gives NaN there, which nanmax skips.
        with np.errstate(divide="ignore", invalid="ignore"):
            rel_c = max(float(np.nanmax(np.abs(c[2] - c[1]) / c[1])) for c in curves.values())
        meff_diff = 0.0
        for _, c_a, c_b in curves.values():
            m_a, m_b = effective_mass(c_a, 0, True)[1], effective_mass(c_b, 0, True)[1]
            meff_diff = max(meff_diff, float(np.nanmax(np.abs(m_b - m_a))))
        section.add(
            "pion correlator: job B vs job A",
            verdict(rel_c, DIFF_NOISE, DIFF_FAIL),
            rel_c,
            f"largest |C_B - C_A| / C_A = {rel_c:.1e}, largest |m_eff,B - m_eff,A| = {meff_diff:.1e}",
        )
    elif not pairs:
        section.add("perambulators: job B vs job A", "SKIPPED", detail="no perambulator file in both jobs")

    # gamma_5-hermiticity in each job, with its negative control, and the old-vs-new difference of the same slices.
    g5, control = {}, {}
    for job in (a, b):
        files = job.files(kind)
        if not files:
            continue
        g5[job.label], control[job.label] = gamma5_checks(files), gamma5_checks(files, with_gamma4)
        values = [v for v in g5[job.label].values() if v is not None]
        worst = max(values) if values else None
        detail = f"{len(values)} checks, largest violation {worst:.1e}" if worst is not None else "no slice to check"
        section.add(
            f"gamma5-hermiticity (job {job.label})",
            passed(worst is not None and worst < GAMMA5_TOLERANCE),
            worst,
            detail,
        )
        controls = [v for v in control[job.label].values() if v is not None]
        section.add(
            f"negative control: gamma_4 re-applied must fail (job {job.label})",
            passed(bool(controls) and min(controls) > CONTROL_MINIMUM),
            min(controls) if controls else None,
            f"smallest violation with gamma_4 re-applied: {min(controls):.1e}" if controls else "",
        )
    yardstick = []
    if len(g5) == 2:
        common_times = sorted(set(k[0] for k in a.files(kind)) & set(k[0] for k in b.files(kind)))
        for t1, t2 in itertools.product(common_times, repeat=2):
            if t1 > t2:
                continue
            with h5py.File(a.file(kind, (t2,)), "r") as fa, h5py.File(b.file(kind, (t2,)), "r") as fb:
                between = relative_deviation(fb[DATASET][t1], fa[DATASET][t1])
            yardstick.append((f"{t1}<-{t2}", g5["A"].get(f"{t1}<-{t2}"), g5["B"].get(f"{t1}<-{t2}"), between))
        section.data["gamma5_yardstick"] = yardstick
        section.details += [
            "The noise yardstick: the gamma_5-hermiticity violation of each job, and the difference "
            "between the jobs of the same slices (t1 <- t2: sink time t1, source time t2):",
            "",
            "| slice | violation, job A | violation, job B | job B vs job A |",
            "| --- | --- | --- | --- |",
        ]
        section.details += [f"| {k} | {_e(va)} | {_e(vb)} | {_e(d)} |" for k, va, vb, d in yardstick] + [""]
    if curves and draw(output_dir / "perambulators.png", curves, total.result(), yardstick):
        section.figures.append("perambulators.png")
    return section


def _e(value) -> str:
    """A number in the report's tables: 2 decimals in exponent notation, "-" for None."""
    return "-" if value is None else f"{value:.2e}"


def draw(path: Path, curves: dict, total: dict, yardstick: list) -> bool:
    """Draw the figure (correlators, effective masses, differences, yardstick); return False without matplotlib."""
    try:
        import matplotlib

        matplotlib.use("Agg")  # draw into files only (no window); must be chosen before pyplot is imported
        import matplotlib.pyplot as plt
    except ImportError:
        return False
    fig, axes = plt.subplots(2, 3, figsize=(17, 9))
    colours = plt.rcParams["axes.prop_cycle"].by_key()["color"]
    for i, (t0, (per_slice, c_a, c_b)) in enumerate(sorted(curves.items())):
        colour = colours[i % len(colours)]
        axes[0, 0].semilogy(c_a, "o", ms=4, mfc="none", color=colour, label=f"A, t0={t0}")
        axes[0, 0].semilogy(c_b, "x", ms=3, color=colour, label=f"B, t0={t0}")
        axes[0, 1].plot(effective_mass(c_a, 0, True)[1], "o", ms=4, mfc="none", color=colour, label=f"A, t0={t0}")
        axes[0, 1].plot(effective_mass(c_b, 0, True)[1], "x", ms=3, color=colour, label=f"B, t0={t0}")
        # np.where(... > 0, ..., nan): a difference of exactly 0 cannot be drawn on a log scale; leave it out.
        rel = np.abs(c_b - c_a) / c_a
        axes[0, 2].semilogy(np.where(rel > 0, rel, np.nan), ".-", color=colour, label=f"t0={t0}")
        axes[1, 0].semilogy(np.where(per_slice > 0, per_slice, np.nan), ".-", color=colour, label=f"t0={t0}")
    titles = (
        (axes[0, 0], "pion correlator C(dt) = sum |tau(t0+dt, t0)|^2"),
        (axes[0, 1], "effective mass ln[C(dt)/C(dt+1)]"),
        (axes[0, 2], "|C_B - C_A| / C_A"),
        (axes[1, 0], "||tau_B - tau_A|| / ||tau_A|| per sink time"),
    )
    for ax, title in titles:
        ax.set_title(title)
        ax.set_xlabel("dt = t - t0 (mod T)")
        ax.legend(fontsize=7, ncol=2)
    ax = axes[1, 1]
    hist = total["histogram"]
    edges = np.array(hist["log10_edges"])
    ax.bar(edges[:-1], hist["counts"], width=np.diff(edges), align="edge")
    if any(hist["counts"]):
        ax.set_yscale("log")
    ax.set_title(f"element-wise log10(|d tau| / |tau|); {total['n_zero_diff']} entries without difference")
    ax.set_xlabel("log10 relative difference")
    ax = axes[1, 2]
    if yardstick:
        x = np.arange(len(yardstick))
        for offset, column, marker, label in (
            (-0.15, 1, "o", "gamma5 violation, job A"),
            (0.15, 2, "x", "gamma5 violation, job B"),
            (0.0, 3, "s", "job B vs job A, same slice"),
        ):
            values = [row[column] if row[column] else np.nan for row in yardstick]
            ax.semilogy(x + offset, values, marker, mfc="none" if marker == "s" else None, label=label)
        ax.set_xticks(x)
        ax.set_xticklabels([row[0] for row in yardstick], rotation=60, fontsize=7)
        ax.legend(fontsize=7)
    ax.set_title("noise yardstick: gamma5-hermiticity vs B - A")
    fig.suptitle("Perambulators: job B against job A")
    fig.tight_layout()
    fig.savefig(path, dpi=110)
    plt.close(fig)
    return True

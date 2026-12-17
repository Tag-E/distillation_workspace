"""Section "logs": what the two quda_laph logs say about the computation.

The quda_laph log of a job (manifest key quda_laph_log) is the only record of how the computation went. Its lines
are quda_laph's and QUDA's own output; the patterns below (EIGENVALUE_RE, GCR_RE, ...) mirror them, and every check
is skipped when its lines are not in the logs (e.g. the eigenvalues are printed only with <PrintEigenvalues/>, the
solver lines only with enough QUDA verbosity, the smeared plaquette only by quda_laph 3710ed8 and later). Compared:

- the LapH eigenvalues printed by SMEAR_QUARK_FIELD ("eigenvalue[ n](t= t) = x", 15 decimals): job B against job A,
  and each log against its job's own HDF5 file, which must hold the very numbers that were computed (they may differ
  only by the rounding of the printed decimals, at most 5e-16);
- the GCR solves ("GCR: Convergence at N iterations, ... true = r"): the same number of solves and the same iteration
  counts, then the final residuals. Two runs of the same solve on a GPU differ in the order of their floating-point
  sums, so the residuals agree only to a few digits; another operator or other solver settings would change the
  iteration counts;
- the eigensolver ("TRLM ... in R restart steps and N OP*x operations"), for information;
- the mean plaquette of the gauge configuration QUDA prints when it loads it: the same configuration gives the same
  number, to all 12 printed decimals;
- the time of every task, and how often QUDA saved its tune cache, for information: QUDA "tunes" every GPU kernel the
  first time it meets it (tries launch parameters and keeps the fastest), so a job that saves the cache many times
  was tuning, i.e. slower for reasons unrelated to the code.

The smeared plaquette (smeared_plaquettes()) is checked by the section "gauge", against the HDF5 file.
"""

import re
from pathlib import Path

# Optional[X]: an X or None, for the type annotations (X | None needs Python 3.10; the job tools support 3.9).
from typing import Optional

import numpy as np

from . import jobs
from .stats import Section, passed, verdict

# The patterns of the log lines (re.compile: a regular expression; the groups in (...) capture the numbers).
EIGENVALUE_RE = re.compile(r"eigenvalue\[\s*(\d+)\]\(t=\s*(\d+)\)\s*=\s*([-+0-9.eE]+)")
GCR_RE = re.compile(r"GCR: Convergence at (\d+) iterations, n = (\d+), .*true = ([-+0-9.eE]+)")
TRLM_RE = re.compile(r"TRLM \(rank = (\d+)\) computed the requested (\d+) vectors in (\d+) restart steps and (\d+) OP")
PLAQUETTE_RE = re.compile(r"^\s*(Computed|spatial|temporal) mean plaquette =\s*([-+0-9.eE]+)")
TASK_TIME_RE = re.compile(r"Task (\d+) done using time = ([0-9.eE+-]+) secs")
TOTAL_TIME_RE = re.compile(r"QUDA_LAPH: total time = ([0-9.eE+-]+) secs")
TUNECACHE_RE = re.compile(r"Saving (\d+) sets of cached parameters")

# The printed eigenvalues have 15 decimals: a correct file differs from them by at most half a unit of the last one
# (5e-16), plus the rounding of the double itself; 1e-15 leaves a margin.
PRINT_ROUNDING = 1e-15

EXPLANATION = (
    "The quda_laph logs record how the computation went. The eigenvalues printed by the eigensolver must agree "
    "between the jobs and with each job's own HDF5 file; the iterative solves of the Dirac equation must take the "
    "same number of iterations, and end at residuals that agree to a few digits (two runs on a GPU add their "
    "floating-point numbers in another order). Timings are for information: a job that was still tuning QUDA's "
    "kernels (it saves the tune cache often) is slower for reasons unrelated to the code."
)


def parse_log(path: Optional[Path]) -> dict:
    """Read a quda_laph log and return what the patterns above find in it (empty lists if `path` is None)."""
    out = {
        "eigenvalues": {},
        "gcr": [],
        "trlm": {},
        "plaquettes": [],
        "task_times": {},
        "total_time": None,
        "tunecache_saves": [],
    }
    if path is None:
        return out
    with open(path, errors="replace") as handle:
        for line in handle:
            if m := EIGENVALUE_RE.search(line):
                out["eigenvalues"][(int(m.group(2)), int(m.group(1)))] = float(m.group(3))
            elif m := GCR_RE.search(line):
                out["gcr"].append((int(m.group(1)), int(m.group(2)), float(m.group(3))))
            elif m := TRLM_RE.search(line):
                out["trlm"][int(m.group(1))] = [int(m.group(2)), int(m.group(3)), int(m.group(4))]
            elif m := PLAQUETTE_RE.search(line):
                out["plaquettes"].append((m.group(1), float(m.group(2))))
            elif m := TASK_TIME_RE.search(line):
                out["task_times"][int(m.group(1))] = float(m.group(2))
            elif m := TOTAL_TIME_RE.search(line):
                out["total_time"] = float(m.group(1))
            elif m := TUNECACHE_RE.search(line):
                out["tunecache_saves"].append(int(m.group(1)))
    return out


def smeared_plaquettes(parsed: dict) -> dict:
    """Return the plaquettes QUDA printed after the gauge smearing, {"spatial": x, "temporal": y}, or {} if none.

    The log prints triples "Computed / spatial / temporal mean plaquette": of the configuration when it is loaded,
    and (quda_laph 3710ed8 and later) of the smeared field right after the smearing. The smeared triple is the first
    whose spatial plaquette differs from that of the first triple (smearing makes the field smoother).
    """
    plaqs = parsed["plaquettes"]
    triples = [dict(plaqs[i : i + 3]) for i in range(0, len(plaqs) - 2, 3)]
    for triple in triples[1:]:
        if triple.get("spatial") != triples[0].get("spatial"):
            return triple
    return {}


def eigenvalue_array(parsed: dict, shape: tuple) -> np.ndarray:
    """Return the printed eigenvalues as an array [t, n] of the given shape (NaN where the log has none)."""
    arr = np.full(shape, np.nan)
    for (t, n), value in parsed["eigenvalues"].items():
        if t < shape[0] and n < shape[1]:
            arr[t, n] = value
    return arr


def check_eigenvalues(a: jobs.Job, b: jobs.Job, pa: dict, pb: dict, section: Section) -> None:
    """The printed eigenvalues: B against A, and each log against its own HDF5 file."""
    if not pa["eigenvalues"] or not pb["eigenvalues"]:
        section.add(
            "eigenvalues printed in the logs",
            "SKIPPED",
            detail="a log prints no eigenvalues (the task SMEAR_QUARK_FIELD prints them with <PrintEigenvalues/>)",
        )
    for job, parsed in ((a, pa), (b, pb)):
        values, source = jobs.read_eigenvalues(job)
        if values is None or not parsed["eigenvalues"]:
            continue
        printed = eigenvalue_array(parsed, values.shape)
        deviation = float(np.nanmax(np.abs(printed - values)))
        section.add(
            f"eigenvalues: log = HDF5 file (job {job.label})",
            passed(deviation <= PRINT_ROUNDING),
            deviation,
            f"largest |printed - {source}| = {deviation:.1e} (the printing rounds to {PRINT_ROUNDING:g})",
        )
    if pa["eigenvalues"] and pb["eigenvalues"]:
        shape = (1 + max(t for t, _ in pa["eigenvalues"]), 1 + max(n for _, n in pa["eigenvalues"]))
        ea, eb = eigenvalue_array(pa, shape), eigenvalue_array(pb, shape)
        signed = eb - ea
        rel = float(np.nanmax(np.abs(signed) / np.abs(ea)))
        differing = signed[np.isfinite(signed) & (signed != 0)]
        detail = (
            f"{int(np.count_nonzero(eb == ea))} of {int(np.count_nonzero(np.isfinite(ea)))} printed values identical, "
            f"largest relative difference {rel:.1e}"
        )
        if differing.size:
            detail += f"; job B lower in {100 * np.mean(differing < 0):.0f}% of the differing ones"
        section.add("eigenvalues printed in the logs: job B vs job A", verdict(rel, 1e-12, 1e-8), rel, detail)


def check_solver(pa: dict, pb: dict, section: Section) -> None:
    """The GCR solves: their number, their iteration counts, their final residuals."""
    ga, gb = pa["gcr"], pb["gcr"]
    if not ga or not gb:
        section.add("solver (GCR)", "SKIPPED", detail="a log has no 'GCR: Convergence' lines (QUDA's verbosity)")
        return
    section.data["gcr"] = {"n_solves_a": len(ga), "n_solves_b": len(gb)}
    if len(ga) != len(gb):
        section.add("solver: the same solves", "SUSPECT", detail=f"{len(ga)} solves in job A, {len(gb)} in job B")
        return
    differing = sum(1 for x, y in zip(ga, gb) if x[0] != y[0])
    if differing:
        # Another operator, another solver setting or another precision changes the path of the solver.
        section.add(
            "solver: the same iteration counts",
            "SUSPECT",
            differing,
            f"{differing} of {len(ga)} solves took a different number of iterations",
        )
        return
    iterations = [x[0] for x in ga]
    section.add(
        "solver: the same iteration counts",
        passed(True),
        None,
        f"all {len(ga)} solves, {min(iterations)} to {max(iterations)} iterations",
    )
    res_a, res_b = np.array([x[2] for x in ga]), np.array([x[2] for x in gb])
    rel = np.abs(res_b - res_a) / res_a
    section.data["gcr"].update({"residual_rel_diff_median": float(np.median(rel)), "max": float(rel.max())})
    # The final residuals depend on the rounding of every step: a few 1e-3 is noise. Another operator would change
    # the residuals at O(1) (and usually the iteration counts, checked above).
    section.add(
        "solver: final residuals",
        verdict(float(rel.max()), 0.05, 0.5),
        float(rel.max()),
        f"relative difference median {np.median(rel):.1e}, largest {rel.max():.1e} "
        f"(residuals up to {max(res_a.max(), res_b.max()):.1e})",
    )


def check_plaquette(pa: dict, pb: dict, section: Section) -> None:
    """The plaquette of the gauge configuration, printed when QUDA loads it: the same configuration, the same number."""
    if not pa["plaquettes"] or not pb["plaquettes"]:
        section.add("plaquette of the configuration", "SKIPPED", detail="a log prints no plaquette")
        return
    first_a, first_b = pa["plaquettes"][:3], pb["plaquettes"][:3]
    same = first_a == first_b
    section.add(
        "plaquette of the configuration",
        "IDENTICAL" if same else "FAIL",
        detail=f"job A {dict(first_a)}, job B {dict(first_b)}",
    )


def timing_table(pa: dict, pb: dict) -> list:
    """Return Markdown lines of a table of the task times, total times and tune-cache saves."""
    tasks = sorted(set(pa["task_times"]) | set(pb["task_times"]))
    lines = ["| | job A | job B |", "| --- | --- | --- |"]
    for task in tasks:
        lines.append(f"| task {task} (s) | {pa['task_times'].get(task, '-')} | {pb['task_times'].get(task, '-')} |")
    lines.append(f"| total (s) | {pa['total_time'] or '-'} | {pb['total_time'] or '-'} |")
    lines.append(f"| tune-cache saves | {len(pa['tunecache_saves'])} | {len(pb['tunecache_saves'])} |")
    return lines + [""]


def run(a: jobs.Job, b: jobs.Job, output_dir: Path) -> Section:
    """Run the section and return its result (output_dir is not used: this section draws no figure)."""
    section = Section("logs", "The quda_laph logs", EXPLANATION)
    if a.quda_laph_log is None or b.quda_laph_log is None:
        missing = " and ".join(job.title() for job in (a, b) if job.quda_laph_log is None)
        section.add("quda_laph logs", "SKIPPED", detail=f"the quda_laph log of {missing} is unknown or gone")
        return section
    pa, pb = parse_log(a.quda_laph_log), parse_log(b.quda_laph_log)
    check_eigenvalues(a, b, pa, pb, section)
    check_solver(pa, pb, section)
    check_plaquette(pa, pb, section)
    if pa["trlm"] or pb["trlm"]:
        section.details += [
            f"Eigensolver (TRLM, per rank: vectors, restarts, operator applications): job A "
            f"{pa['trlm']}, job B {pb['trlm']}.",
            "",
        ]
    section.details += ["Timings (for information):", ""] + timing_table(pa, pb)
    section.data.update(
        {
            "timings": {"a": [pa["task_times"], pa["total_time"]], "b": [pb["task_times"], pb["total_time"]]},
            "tunecache_saves": {"a": len(pa["tunecache_saves"]), "b": len(pb["tunecache_saves"])},
            "smeared_plaquettes": {"a": smeared_plaquettes(pa), "b": smeared_plaquettes(pb)},
        }
    )
    return section

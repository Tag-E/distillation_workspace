"""Difference statistics, verdicts, and the containers of the results of a comparison.

DiffAccumulator compares two arrays piece by piece (a time slice, a direction, a block at a time), so that files of
any size are compared without holding them in memory; its totals are those of the whole arrays.

Every check of the comparison ends with one verdict (VERDICTS, from good to bad):

    IDENTICAL  bit for bit the same (or a difference of exactly 0)
    NOISE      different, but below the noise threshold of the quantity: floating-point rounding, GPU sums done in
               another order, iterative solvers stopped at their tolerance. For a physics check: it passed
    EXPECTED   a difference that is explained and harmless (the reason is in the check's detail)
    SKIPPED    the check could not be made (e.g. a file that only one job has); the detail says why
    SUSPECT    above the noise threshold, below the failure threshold: not proof of a bug, but must be explained
    FAIL       at or above the failure threshold, a NaN, a changed shape or attribute, or a failed physics check

The thresholds are set by each section, next to its checks, with the reason for each. A Section collects the checks of
one part of the comparison, with the numbers for results.json, the explanation and details for report.md, and the
names of its figures.
"""

import math
from dataclasses import dataclass, field

# Optional[X]: an X or None, for the type annotations (X | None needs Python 3.10; the job tools support 3.9).
from typing import Optional

import numpy as np

# The verdicts, and how bad each is: the overall verdict of a comparison is the worst rank among its checks. EXPECTED
# counts like NOISE (an explained difference is not a problem) and SKIPPED like IDENTICAL (it says nothing).
VERDICTS = ("IDENTICAL", "NOISE", "EXPECTED", "SKIPPED", "SUSPECT", "FAIL")
RANK = {"IDENTICAL": 0, "SKIPPED": 0, "NOISE": 1, "EXPECTED": 1, "SUSPECT": 2, "FAIL": 3}
# The overall verdict of each rank.
OVERALL = {0: "IDENTICAL", 1: "NOISE", 2: "SUSPECT", 3: "FAIL"}

# Bins of the histograms of element-wise relative differences: log10(|b - a| / |a|) from -20 to +2 in steps of 1/4.
# Differences that are exactly zero are counted apart (n_zero_diff), since log10(0) does not exist.
HIST_EDGES = np.arange(-20.0, 2.0 + 1e-9, 0.25)


class DiffAccumulator:
    """Statistics of the difference between two arrays (b minus a), accumulated over many pieces.

    add(b_piece, a_piece) for every piece, then result() for the totals, which are those of the whole arrays as if
    they had been compared in one go:

    rel_frobenius           ||b - a|| / ||a||, Frobenius norms (square root of the sum of |entry|^2) over everything
    max_abs_diff            the largest |b - a| of any entry
    max_abs_ref             the largest |a| of any entry (the scale of the data)
    max_diff_over_max_ref   max_abs_diff / max_abs_ref: the worst entry, relative to the size of the data
    identical               True if every entry is bit for bit the same (NaN equal to NaN)
    n_nan_a, n_nan_b        number of NaN entries (records missing from the file); a complete file has none
    histogram               counts of log10(|b - a| / |a|) per bin of HIST_EDGES, over the entries with a != 0 and a
                            non-zero difference; n_zero_diff counts the entries without any difference
    """

    def __init__(self, histogram: bool = True):
        """Start with empty totals. `histogram`: also collect the histogram of element-wise differences."""
        self.sum_diff2 = 0.0
        self.sum_ref2 = 0.0
        self.max_abs_diff = 0.0
        self.max_abs_ref = 0.0
        self.identical = True
        self.n_entries = 0
        self.n_nan_a = 0
        self.n_nan_b = 0
        self.n_zero_diff = 0
        self.want_histogram = histogram
        self.hist = np.zeros(len(HIST_EDGES) - 1, dtype=np.int64)
        self.n_below = 0  # entries below the first bin (relative difference < 1e-20)
        self.n_above = 0  # entries above the last bin (relative difference > 100)

    def add(self, b: np.ndarray, a: np.ndarray) -> None:
        """Add one piece: two arrays of the same shape (complex or real), b from job B and a from job A."""
        if b.shape != a.shape:
            raise ValueError(f"shape mismatch: {b.shape} (job B) vs {a.shape} (job A)")
        # np.array_equal(..., equal_nan=True): equal entries, NaN counted as equal to NaN (missing in both).
        if self.identical and not np.array_equal(b, a, equal_nan=True):
            self.identical = False
        self.n_entries += b.size
        self.n_nan_a += int(np.count_nonzero(np.isnan(a)))
        self.n_nan_b += int(np.count_nonzero(np.isnan(b)))
        diff = np.abs(b - a)
        ref = np.abs(a)
        # np.nansum / np.nanmax skip NaN entries, so a missing record does not turn every total into NaN; the NaN
        # counts above report them separately.
        self.sum_diff2 += float(np.nansum(diff**2))
        self.sum_ref2 += float(np.nansum(ref**2))
        if diff.size and np.isfinite(diff).any():
            self.max_abs_diff = max(self.max_abs_diff, float(np.nanmax(diff)))
        if ref.size and np.isfinite(ref).any():
            self.max_abs_ref = max(self.max_abs_ref, float(np.nanmax(ref)))
        self.n_zero_diff += int(np.count_nonzero(diff == 0))
        if self.want_histogram:
            usable = (diff > 0) & (ref > 0) & np.isfinite(diff)
            rel = np.log10(diff[usable] / ref[usable])
            # np.histogram counts how many values fall into each bin [edge_i, edge_i+1).
            counts, _ = np.histogram(rel, bins=HIST_EDGES)
            self.hist += counts
            self.n_below += int(np.count_nonzero(rel < HIST_EDGES[0]))
            self.n_above += int(np.count_nonzero(rel >= HIST_EDGES[-1]))

    def merge(self, other: "DiffAccumulator") -> None:
        """Add the totals of another accumulator (e.g. of one file) to these: sums add up, maxima take the larger."""
        self.sum_diff2 += other.sum_diff2
        self.sum_ref2 += other.sum_ref2
        self.max_abs_diff = max(self.max_abs_diff, other.max_abs_diff)
        self.max_abs_ref = max(self.max_abs_ref, other.max_abs_ref)
        self.identical = self.identical and other.identical
        self.n_entries += other.n_entries
        self.n_nan_a += other.n_nan_a
        self.n_nan_b += other.n_nan_b
        self.n_zero_diff += other.n_zero_diff
        self.hist += other.hist
        self.n_below += other.n_below
        self.n_above += other.n_above

    def rel_frobenius(self) -> float:
        """||b - a|| / ||a|| over everything added so far (0 if both are zero, inf if only a is zero)."""
        if self.sum_ref2 == 0:
            return 0.0 if self.sum_diff2 == 0 else math.inf
        return math.sqrt(self.sum_diff2 / self.sum_ref2)

    def result(self) -> dict:
        """Return the totals as a plain dict (JSON-ready); see the class docstring for the keys."""
        out = {
            "n_entries": self.n_entries,
            "identical": self.identical,
            "rel_frobenius": self.rel_frobenius(),
            "max_abs_diff": self.max_abs_diff,
            "max_abs_ref": self.max_abs_ref,
            "max_diff_over_max_ref": (self.max_abs_diff / self.max_abs_ref) if self.max_abs_ref else 0.0,
            "n_nan_a": self.n_nan_a,
            "n_nan_b": self.n_nan_b,
            "n_zero_diff": self.n_zero_diff,
        }
        if self.want_histogram:
            out["histogram"] = {
                "log10_edges": HIST_EDGES.tolist(),
                "counts": self.hist.tolist(),
                "n_below": self.n_below,
                "n_above": self.n_above,
            }
        return out


def rel_diff(b: np.ndarray, a: np.ndarray) -> float:
    """||b - a|| / ||a|| (Frobenius norms) of two arrays that fit into memory; 0 if both are zero."""
    acc = DiffAccumulator(histogram=False)
    acc.add(b, a)
    return acc.rel_frobenius()


def verdict(value: Optional[float], noise: float, fail: float, identical: bool = False) -> str:
    """Return the verdict of a difference `value` with the thresholds `noise` < `fail` (see the module docstring).

    IDENTICAL if `identical` or the difference is exactly 0; FAIL for None, NaN or infinity (a missing record, or a
    zero reference with a non-zero difference); else NOISE below `noise`, SUSPECT below `fail`, FAIL from `fail` on.
    """
    if identical:
        return "IDENTICAL"
    if value is None or not np.isfinite(value):
        return "FAIL"
    if value == 0:
        return "IDENTICAL"
    if value < noise:
        return "NOISE"
    if value < fail:
        return "SUSPECT"
    return "FAIL"


def passed(ok: bool) -> str:
    """The verdict of a pass/fail physics check: NOISE if it passed (the job agrees with physics to within noise)."""
    return "NOISE" if ok else "FAIL"


def overall(verdicts: list) -> str:
    """Return the overall verdict of several verdicts: IDENTICAL, NOISE, SUSPECT or FAIL (IDENTICAL if none)."""
    rank = max((RANK[v] for v in verdicts), default=0)
    return OVERALL[rank]


@dataclass
class Check:
    """One check of a comparison.

    name     what is checked, e.g. "perambulators: job B vs job A"
    verdict  one of VERDICTS
    value    the number the verdict was made from (a relative difference, a residual), or None
    detail   one line for the reader: the numbers, or why the check was skipped or is EXPECTED
    """

    name: str
    verdict: str
    value: Optional[float] = None
    detail: str = ""


@dataclass
class Section:
    """The result of one section of the comparison (one module of this package).

    key          the name of the section on the command line (--skip) and in results.json, e.g. "eigen"
    title        its heading in the report, e.g. "LapH eigenvalues and eigenvectors"
    explanation  what the section compares and why, a paragraph of Markdown for the report
    checks       its Checks, in the order in which they were made
    details      more lines of Markdown for the report (tables of numbers, differing lines)
    figures      the file names of its figures, written into the output folder
    data         the numbers, for results.json
    """

    key: str
    title: str
    explanation: str = ""
    checks: list = field(default_factory=list)
    details: list = field(default_factory=list)
    figures: list = field(default_factory=list)
    data: dict = field(default_factory=dict)

    def add(self, name: str, verdict_: str, value: Optional[float] = None, detail: str = "") -> Check:
        """Add a Check to the section and return it."""
        check = Check(name, verdict_, value, detail)
        self.checks.append(check)
        return check

    def verdict(self) -> str:
        """The overall verdict of the section's checks (see overall())."""
        return overall([check.verdict for check in self.checks])


def fmt(value) -> str:
    """Format a number for the summaries: 3 significant digits in exponent notation; None as "-"."""
    if value is None:
        return "-"
    if isinstance(value, (int, np.integer)) and not isinstance(value, bool):
        return str(int(value))
    try:
        return f"{float(value):.2e}"
    except (TypeError, ValueError):
        return str(value)

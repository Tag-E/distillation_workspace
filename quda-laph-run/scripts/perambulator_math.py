"""The arithmetic of perambulators shared by the analysis tools: gamma_5, gamma_5-hermiticity, effective masses.

A perambulator file of source time t0 holds tau(t, t0) = V(t)^dag M^-1(t, t0) V(t0) as /peram[t, n, k, a, b] (sink
eigenvector n, source eigenvector k, sink spin a, source spin b; Dirac-Pauli basis, quda_laph's trailing gamma_4
removed; wiki/HDF5-files.md). The Wilson-clover Dirac matrix obeys M^dag = gamma_5 M gamma_5, hence

    tau(t0, t) = gamma_5 tau(t, t0)^dag gamma_5        (dag: over the combined (eigenvector, spin) index),

which the perambulator analysis (analyze_perambulators.py) checks; wiki/Perambulator-analysis.md#the-physics explains
the physics. This module needs numpy.
"""

# Optional[X]: an X or None, for the type annotations (X | None needs Python 3.10; the job tools support 3.9).
from typing import Optional

import numpy as np

# gamma_5 in the Dirac-Pauli basis of quda_laph: gamma_5 = gamma_4 gamma_1 gamma_2 gamma_3, computed from the
# matrices quda_laph writes into its generalized-perambulator files (/gamma_matrices: gamma_4 = diag(1, 1, -1, -1)
# and gamma_k off-diagonal). In 2x2 blocks it is [[0, 1], [1, 0]]: it swaps the upper and lower spin pairs
# (0 <-> 2, 1 <-> 3). It is Hermitian and squares to 1. Its overall sign never matters here: it always appears twice.
GAMMA5 = np.array(
    [
        [0, 0, 1, 0],
        [0, 0, 0, 1],
        [1, 0, 0, 0],
        [0, 1, 0, 0],
    ],
    dtype=complex,
)


def gamma5_conjugate(tau_t: np.ndarray) -> np.ndarray:
    """Return gamma_5 tau^dag gamma_5 of one time slice, in the same layout [n, k, a, b] as tau.

    tau^dag is the Hermitian conjugate in the combined (eigenvector, spin) index: (tau^dag)^{nk}_{ab} =
    conj(tau^{kn}_{ba}), so the eigenvector axes (0, 1) and the spin axes (2, 3) are both swapped (transpose) and
    the numbers conjugated. Then gamma_5 multiplies the spin index from the left and from the right. np.einsum()
    writes that sum over the repeated spin indices c, d explicitly: X_{nk,ab} = sum_{c,d} g5_{ac} D_{nk,cd} g5_{db}.
    """
    dagger = np.conj(tau_t.transpose(1, 0, 3, 2))
    return np.einsum("ac,nkcd,db->nkab", GAMMA5, dagger, GAMMA5)


def relative_deviation(actual: np.ndarray, expected: np.ndarray) -> Optional[float]:
    """Return |actual - expected| / |expected| (Frobenius norms: square root of the sum of |entry|^2).

    None if either holds a NaN (a record not on file: nothing to compare) or `expected` is zero.
    """
    if np.isnan(actual).any() or np.isnan(expected).any():
        return None
    scale = np.linalg.norm(expected)  # np.linalg.norm of any array: the Frobenius norm over all its entries
    if scale == 0:
        return None
    return float(np.linalg.norm(actual - expected) / scale)


def effective_mass(correlator: np.ndarray, tsrc: int, periodic: bool) -> tuple:
    """Return (dt, forward, backward): the effective mass ln[C(t)/C(t+1)] as a function of the separation dt.

    forward[i]  = ln[ C(tsrc + dt) / C(tsrc + dt + 1) ]    (sink after the source)
    backward[i] = ln[ C(tsrc - dt) / C(tsrc - dt - 1) ]    (sink before the source)
    for dt = 0, 1, ... With a periodic correlator, times wrap around modulo T and dt runs up to T/2 - 1, where the two
    halves meet; otherwise only times inside 0 .. T-1 are used (NaN elsewhere) and dt runs up to T - 2. A ratio of
    a zero or NaN C gives NaN (matplotlib leaves such points out).
    """
    nt = len(correlator)
    n_dt = nt // 2 if periodic else nt - 1
    dt = np.arange(n_dt)

    def log_ratio(first: np.ndarray, second: np.ndarray) -> np.ndarray:
        """Return ln[C(first) / C(second)] entry by entry, for the arrays of sink times `first` and `second`.

        NaN where a time is outside the lattice (open boundaries; with a periodic correlator the times wrap around
        instead) or where the ratio is not a finite number (C zero, negative or NaN).
        """
        # np.where(cond, a, b) picks a where cond holds, else b.
        inside = (first >= 0) & (first < nt) & (second >= 0) & (second < nt)
        if periodic:
            first, second, inside = first % nt, second % nt, np.ones(n_dt, dtype=bool)  # % nt: wrap around
        c_first = np.where(inside, correlator[np.clip(first, 0, nt - 1)], np.nan)
        c_second = np.where(inside, correlator[np.clip(second, 0, nt - 1)], np.nan)
        # errstate silences numpy's warnings for log(0) and 0/0: those give -inf/NaN, which are dropped below.
        with np.errstate(divide="ignore", invalid="ignore"):
            ratio = np.log(c_first / c_second)
        return np.where(np.isfinite(ratio), ratio, np.nan)

    forward = log_ratio(tsrc + dt, tsrc + dt + 1)
    backward = log_ratio(tsrc - dt, tsrc - dt - 1)
    return dt, forward, backward

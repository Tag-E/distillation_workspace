#!/usr/bin/env python3
# /// script
# requires-python = ">=3.9"
# dependencies = [
#     "numpy",
#     "h5py",
#     "matplotlib",
# ]
# ///
"""Quick look at the perambulators of a run: plot the pion two-point function C(t) of every perambulator file.

A quick check that the data a perams or gen_perams job produced is physically sane. For every HDF5 perambulator
file (wiki/HDF5-files.md) it writes one PDF, quda-laph-run/run_analysis/<jobid>_<HDF5 file name>.pdf, with the
distilled pion correlator C(t) of that source time and its effective mass, and it checks the gamma_5-hermiticity of
the data. The full explanation, with the formulas typeset, is wiki/Perambulator-analysis.md.

Usage (with fyn, which reads the PEP 723 block above and installs numpy, h5py and matplotlib for you; or with any
python3 that has them, e.g. the test venv's .venv/bin/python, or `module load Python SciPy-bundle h5py matplotlib`):

    fyn run analyze_perambulators.py --jobid 15886319          # the perambulators of SLURM job 15886319
    fyn run analyze_perambulators.py --h5-dir /path/to/h5_data  # every perambulator HDF5 file below a folder
    fyn run analyze_perambulators.py --manifest <run dir>/h5_check/<job folder>/manifest.json --jobid 15886319

`run_jobs.py --analyze` makes every perams and gen_perams job run this script by itself at its very end, right after
the check of its HDF5 files (scripts/peram_analysis.sh, sourced by the job script).

Where the files come from (exactly one of these):
    --jobid ID        the job's run log (found through its copy quda-laph-run/run_logs/*_jobid_<ID>.log) names the
                      manifest of the job's HDF5 files (the "Manifest   :" line of its HDF5 check); the manifest
                      lists the job's HDF5 files
    --manifest FILE   that manifest directly (what the job itself uses); --jobid then only names the PDFs
    --h5-dir DIR      every perambulator HDF5 file below DIR (searched recursively; generalized perambulators,
                      eigenvectors and eigenvalues are skipped). The PDFs are named after --jobid if given, else
                      after the job that wrote each file (its attribute slurm_job_id)

Exit status: 0 = every file plotted and every check passed, 1 = some file could not be analysed, is missing, or
failed a check, 2 = the analysis could not run at all (no run log, no manifest, no perambulator file).


The physics
===========

Notation as in Peardon et al., "A novel quark-field creation operator construction for hadronic physics in lattice
QCD", Phys. Rev. D 80, 054506 (2009), arXiv:0905.2160 (the distillation paper; equation numbers below are its own).

1. Distillation. On each time slice t, the N_ev lowest eigenvectors v_k(t) of the gauge-covariant 3D Laplacian are
   the columns of the (3 L^3) x N_ev matrix V(t). The distillation operator Box(t) = V(t) V(t)^dag (Eq. 6) projects a
   quark field onto these smooth modes. The perambulator (Eq. 13) is the quark propagator between them,

       tau(t, t0) = V(t)^dag M^-1(t, t0) V(t0),

   an (N_ev * 4) x (N_ev * 4) matrix in (eigenvector, spin), with M the Wilson-clover Dirac matrix. The HDF5 file of
   source time t0 stores it as /peram[t, n, k, a, b] = tau(t, t0)^{nk}_{ab}: sink time t, sink eigenvector n, source
   eigenvector k, sink spin a, source spin b (Dirac-Pauli basis, quda_laph's trailing gamma_4 already removed).

2. The meson correlator (Eq. 11). A meson operator made of distilled quarks, ubar Box Gamma Box d, gives after the
   Wick contraction of the quark fields

       C(t, t0) = Tr[ Phi_B(t) tau(t, t0) Phi_A(t0) tau(t0, t) ],      Phi(t) = V(t)^dag Gamma V(t)  (Eq. 12),

   a trace over (eigenvector, spin). Phi is the "elemental": the operator, written in the distillation space.

3. The pion at rest. For the pion Gamma = gamma_5, which acts on spin only, and projecting to zero momentum is the
   plain sum over all spatial sites x, which the matrix product V^dag V already does. So

       Phi(t)^{kl}_{ab} = ( sum_x v_k(x, t)^dag v_l(x, t) ) (gamma_5)_{ab} = delta_{kl} (gamma_5)_{ab},

   because the eigenvectors of a Hermitian operator (the Laplacian) are orthonormal on every time slice (checked on
   real data: |V^dag V - 1| ~ 1e-14). The pion elemental is the identity in eigenvector space times gamma_5 in spin
   space, and the eigenvectors are not needed at all. (With momentum or derivatives in the operator Phi is no
   longer trivial, and the eigenvectors would be needed: not done here.)

4. gamma_5-hermiticity. The Wilson-clover Dirac matrix obeys M^dag = gamma_5 M gamma_5, hence
   M^-1(t0, t) = gamma_5 [M^-1(t, t0)]^dag gamma_5. gamma_5 acts on spin only and V on space and colour only, so
   they commute, and for the perambulator

       tau(t0, t) = gamma_5 tau(t, t0)^dag gamma_5        (dag: over the combined (eigenvector, spin) index).

   The propagator back from the sink to the source is never computed: it is the forward one, conjugated.

5. Putting 3 and 4 into 2 (gamma_5^2 = 1, and the trace is cyclic):

       C(t) = Tr[ gamma_5 tau gamma_5 . gamma_5 tau^dag gamma_5 ] = Tr[ tau(t, t0) tau(t, t0)^dag ]
            = sum_{n, k, a, b} | tau(t, t0)^{nk}_{ab} |^2,

   the squared (Frobenius) norm of the time slice /peram[t]: positive by construction. Two signs that the paper's
   Eq. 11 leaves out cancel: the closed quark loop gives -1, and the conjugate of dbar gamma_5 u is
   -ubar gamma_5 d (in Euclidean space gamma_4 gamma_5^dag gamma_4 = -gamma_5).
   The flavor of the perambulator says which quarks these are: "ud" gives the pion; "s" gives the connected part of
   a fictitious s-sbar pseudoscalar (two degenerate strange quarks, no disconnected diagram).

6. What the plot should show. Inserting the energy eigenstates, C(t) = sum_n |<0|O|n>|^2 exp(-E_n (t - t0)): at
   large separation the lightest state, the pion, dominates, and C(t) ~ A exp(-m_pi (t - t0)), a straight line on
   the log scale. With periodic or antiperiodic boundary conditions in time (antiperiodic for the quarks makes the
   meson correlator periodic), the pion also propagates backwards around the lattice:
   C(dt) ~ A [exp(-m_pi dt) + exp(-m_pi (T - dt))], a cosh, with its minimum at dt = T/2, after which C rises again.
   The effective mass

       m_eff(dt) = ln[ C(t0 + dt) / C(t0 + dt + 1) ]        (in lattice units; Eq. 29 with delta t = 1)

   is large at small dt (excited states, which die out faster), then forms a plateau at m_pi, and bends down towards
   0 near dt = T/2, where the backward-running part catches up. The "backward" half, ln[C(t0 - dt) / C(t0 - dt - 1)],
   must show the same for periodic boundary conditions. One configuration has no error bars: the scatter of the
   points is the gauge noise of that configuration. (For the pion the signal-to-noise ratio does not decay
   exponentially, Lepage's argument, so the plateau stays visible over a long range.)


The checks
==========

Both use gamma_5-hermiticity (point 4), which holds for correct data up to the precision of the solver. A wrong
convention (a gamma_4 left in, swapped spin or eigenvector indices, a wrong time slice) breaks it by O(1): with the
gamma_4 still attached the deviation is about 2. The relative deviation |A - B| / |B| (Frobenius norms) is compared
with --tolerance (default 1e-4; real data gives about 1e-12 to 1e-10):

  - equal times: tau(t0, t0) = gamma_5 tau(t0, t0)^dag gamma_5, the time slice /peram[t0] of the file itself;
  - across files: tau(t0, t1) = gamma_5 tau(t1, t0)^dag gamma_5, between the file of source time t1 (its slice t0)
    and the file of source time t0 (its slice t1). These are two independent sets of inversions that must agree.
    Files are paired only if they belong together: same ensemble, config, quark action, smearing (the file headers,
    minus the source time and spin). Within such a group, each file is paired with the next source time.

A record that is not on file is NaN in /peram: its C(t) is then a partial sum, which is reported. Since each missing
record leaves exactly Nev NaN numbers, a file whose NaN count differs from n_missing_records * Nev (its attribute) is
reported as inconsistent: NaN inside the data on file, e.g. from an inversion that broke down (nan_mismatch()).
"""

import argparse
import json
import os
import re
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Optional

# numpy (arrays) and h5py (reading HDF5 files) are needed for everything below. matplotlib is only needed to draw,
# and is imported in plot_correlator(), so that the computations can be used (and tested) without it.
import h5py
import numpy as np

# quda-laph-run/, so that `from scripts import ...` works however this file is started. The two modules used here
# only need Python's standard library (no pyyaml), so they also import on the compute nodes.
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from scripts import h5_manifest, repo_paths  # noqa: E402  (import after the sys.path change above)

# Where the PDFs go by default: quda-laph-run/run_analysis/ (git-ignored, like run_logs/).
DEFAULT_OUTPUT_DIR = HERE / "run_analysis"

# The exit statuses (see the module docstring).
EXIT_OK = 0
EXIT_PROBLEMS = 1
EXIT_ERROR = 2

# The relative deviation above which a gamma_5-hermiticity check fails. Correct data deviates by about the solver
# precision (1e-12 .. 1e-10 seen on real data, up to ~1e-6 for a loose single-precision solve); a wrong convention by
# O(1). So 1e-4 separates the two with a wide margin on both sides.
DEFAULT_TOLERANCE = 1e-4

# The data set of a perambulator file (written by quda_laph, and by the earlier conversion of its binary files: the
# same layout, see wiki/HDF5-files.md).
PERAMBULATOR_DATASET = "peram"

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

# The line of a run log that names the manifest of the job's HDF5 files, written by scripts/h5_check.py into the
# summary block of the job's HDF5 check, e.g. "Manifest   : /p/scratch/.../h5_check/perams_cfg2000_.../manifest.json"
# (and by the earlier HDF5 conversion, with .../h5_conversion/...).
# ^ and $ match at line starts and ends because of re.MULTILINE; \s* allows any padding before the colon.
MANIFEST_LINE_RE = re.compile(r"^Manifest\s*:\s*(.+?)\s*$", re.MULTILINE)

# The line of a run log that names the run log's own path, e.g. "This file   : /p/home/.../cfg2000_time_..._jobid_1.log",
# written into its header by the submit script or by scripts/run_log.sh (wiki/Run-logs.md). The copies of a run log in
# quda-laph-run/run_logs/ hold it too, which leads from a copy back to the run log itself.
THIS_FILE_PREFIX = "This file   : "

# The fermion boundary condition in time, from the XML header that quda_laph writes into every file (attribute
# header_xml), e.g. <FermionTimeBC>antiperiodic</FermionTimeBC>. Periodic and antiperiodic quarks both make the
# meson correlator periodic in time (the two minus signs of a quark-antiquark pair cancel).
FERMION_BC_RE = re.compile(r"<FermionTimeBC>\s*([^<\s]+)\s*</FermionTimeBC>")
PERIODIC_BCS = ("periodic", "antiperiodic")
# The quark flavor of the perambulator, e.g. <Flavor>ud</Flavor> inside <QuarkActionInfo>.
FLAVOR_RE = re.compile(r"<Flavor>\s*([^<\s]+)\s*</Flavor>")
# The part of the header that differs between the files of one family: the <FileKey>, i.e. the source time of the file
# (and, in files of the earlier conversion, the source spin of the binary file the header was taken from). Removed to
# compare headers (see group_key()). re.DOTALL lets "." match newlines too.
FILE_KEY_RE = re.compile(r"<FileKey>.*?</FileKey>", re.DOTALL)

# A job id as it may appear in a file name: digits, and for array jobs "_" (e.g. 1234_5); also letters, "." and "-"
# for whatever --jobid is given by hand. Nothing a shell or a glob pattern would interpret.
JOBID_RE = re.compile(r"[A-Za-z0-9_.-]+")


# ---------------------------------------------------------------------------
# Finding the files
# ---------------------------------------------------------------------------


class AnalysisError(Exception):
    """The analysis cannot run at all (exit status 2). One-line message."""


@dataclass
class Candidate:
    """One HDF5 file that should be analysed.

    path      the HDF5 file
    prefix    the job id the PDF's name starts with, or None to take the file's own attribute slurm_job_id
    required  False for a perambulator that a gen_perams job only writes when it inverts the sink leg (the manifest's
              "required"): a missing file is then a note, not a problem
    """

    path: Path
    prefix: Optional[str]
    required: bool = True


def find_run_log(jobid: str, run_logs_dir: Path) -> Path:
    """Return the run log of a job, found through <run_logs_dir>/*_jobid_<jobid>.log (the newest if there are several).

    run_logs_dir is quda-laph-run/run_logs/, where the submit script writes a copy of every run log
    (wiki/Run-logs.md). If several match (SLURM's job-id counter wrapped around, with old logs still there), the newest
    one is the job's, as scripts/run_log.sh decides too. A symbolic link whose target is gone (run_logs/ held links to
    the run logs before it held copies; e.g. purged from scratch) is skipped.

    The match is a copy, so the run log it names (original_run_log()) is returned if it still exists: the job brings
    its copies up to date only when it starts and when it ends, and a job that was killed outright may have appended
    the summary of its HDF5 check (and with it the "Manifest   :" line) to the run log but not to the copy.
    """
    # glob() lists the names matching the pattern; is_file() follows a symbolic link and is False when the link
    # points nowhere, so dangling links are dropped here.
    matches = [path for path in run_logs_dir.glob(f"*_jobid_{jobid}.log") if path.is_file()]
    if not matches:
        raise AnalysisError(
            f"no run log of job {jobid} in {run_logs_dir} (expected a file *_jobid_{jobid}.log): pass the "
            "job's manifest with --manifest, or its HDF5 folder with --h5-dir"
        )
    # stat().st_mtime: the time of the last change of the file (of the link's target), in seconds since 1970.
    return original_run_log(max(matches, key=lambda path: path.stat().st_mtime))


def original_run_log(run_log: Path) -> Path:
    """Return the run log that `run_log` is a copy of, if it still exists, else `run_log` itself.

    A run log names its own path on its first "This file   : " line (THIS_FILE_PREFIX), and so does every copy of it.
    A run log written before that line existed (jobs generated by older code, whose run log is a plain file in
    run_logs/) has no such line: it is the run log itself. If the file named there is gone (e.g. purged from
    scratch), the copy is all that is left, and is used.
    """
    # errors="replace": a byte that is not valid text becomes a placeholder character instead of an error.
    for line in run_log.read_text(errors="replace").splitlines():
        if line.startswith(THIS_FILE_PREFIX):
            original = Path(line[len(THIS_FILE_PREFIX) :])
            return original if original.is_file() else run_log
    return run_log


def manifest_of_run_log(run_log: Path) -> Path:
    """Return the manifest named in a run log: the path of its last "Manifest   :" line.

    The line is written by the HDF5 check at the end of the job (scripts/h5_check.py), so a job that has not reached
    its check yet (still queued or running), or that has none (checks, merge), has none.
    """
    found = MANIFEST_LINE_RE.findall(run_log.read_text(errors="replace"))
    if not found:
        raise AnalysisError(
            f"the run log {run_log} names no manifest (no 'Manifest   :' line of an HDF5 check): the job has not "
            "reached its end yet, or it is not a perams or gen_perams job. Use --h5-dir with the folder of its HDF5 "
            "files instead"
        )
    return Path(found[-1])


def candidates_from_manifest(manifest_path: Path, prefix: Optional[str]) -> list:
    """Return the perambulator files a job's manifest lists, as Candidates.

    The manifest (scripts/h5_manifest.py, any version of h5_manifest.READABLE_MANIFEST_VERSIONS) is JSON: its "units"
    are the HDF5 files of the job, each with its "kind" and its "output" path. Only the units of kind "perambulators"
    are kept: the eigenvectors and eigenvalues are not needed (the pion elemental is trivial, see the module docstring)
    and the generalized perambulators belong to three-point functions.
    """
    try:
        manifest = json.loads(manifest_path.read_text())
    except (OSError, ValueError) as err:  # ValueError: also json.JSONDecodeError, a file that is not JSON
        raise AnalysisError(f"cannot read the manifest {manifest_path}: {err}") from None
    if not isinstance(manifest, dict) or not isinstance(manifest.get("units"), list):
        raise AnalysisError(f"{manifest_path} is not a manifest of a job's HDF5 files (no list of 'units')")
    return [
        Candidate(Path(unit["output"]), prefix, bool(unit.get("required", True)))
        for unit in manifest["units"]
        if unit.get("kind") == h5_manifest.KIND_PERAMBULATORS
    ]


def candidates_from_folder(folder: Path, prefix: Optional[str]) -> list:
    """Return every HDF5 file below `folder` (recursively, sorted), as Candidates.

    Which of them are perambulators is decided when they are opened (read_metadata()). Hidden files are left out:
    quda_laph writes a file under the temporary name ".<name>.tmp-<job id>" and renames it when it is complete, and a
    killed job may leave such a file behind (the earlier conversion did the same).
    """
    if not folder.is_dir():
        raise AnalysisError(f"{folder} is not a folder")
    # rglob("*.h5"): every file ending in .h5, in this folder and all folders below it.
    files = sorted(path for path in folder.rglob("*.h5") if not path.name.startswith("."))
    return [Candidate(path, prefix) for path in files]


def resolve_candidates(args, run_logs_dir: Path) -> tuple:
    """Return (candidates, description of the input) for the command-line arguments (see parse_args())."""
    if args.manifest:
        return candidates_from_manifest(Path(args.manifest), args.jobid), f"manifest {args.manifest}"
    if args.h5_dir:
        return candidates_from_folder(Path(args.h5_dir), args.jobid), f"folder {args.h5_dir}"
    run_log = find_run_log(args.jobid, run_logs_dir)
    manifest = manifest_of_run_log(run_log)
    print(f"Run log    : {run_log}")
    print(f"Manifest   : {manifest}")
    return candidates_from_manifest(manifest, args.jobid), f"job {args.jobid} (manifest {manifest})"


# ---------------------------------------------------------------------------
# Reading a perambulator file, and the physics
# ---------------------------------------------------------------------------


@dataclass
class PerambulatorFile:
    """One perambulator file: what it is (from its attributes), and what was computed from it.

    The attributes are those quda_laph writes (wiki/HDF5-files.md#attributes). `correlator` is C(t)
    for every sink time t (pion_correlator()); `slices` keeps the few time slices tau(t, t0) the checks need.
    """

    path: Path
    prefix: str
    tsrc: int
    nt: int
    nev: int
    ensemble: str
    cfg: str
    flavor: str
    boundary: str  # the fermion boundary condition in time, e.g. "antiperiodic", or "unknown"
    group: str  # files with the same group belong together (see group_key())
    # The attribute n_missing_records: how many records quda_laph has not computed (yet) (None: the file does not
    # say). Compared with nan_entries by nan_mismatch().
    n_missing_records: Optional[int]
    correlator: Optional[np.ndarray] = None
    # The numbers of /peram that are NaN, counted while reading: Nev of them for each record not on file.
    nan_entries: int = 0
    slices: dict = field(default_factory=dict)  # sink time -> tau(t, t0), shape (Nev, Nev, 4, 4)
    equal_time: Optional[float] = None  # relative deviation of the equal-time check, None if not done
    cross: list = field(default_factory=list)  # (other file's source time, relative deviation or None)
    pdf: Optional[Path] = None

    @property
    def periodic(self) -> bool:
        """Whether the meson correlator is periodic in time (wraps around from T-1 to 0).

        True for periodic and antiperiodic quarks, and also when the header does not say: the time axis of the HDF5
        file covers the whole lattice, and wrapping is only used for the effective mass far from the source.
        """
        return self.boundary in PERIODIC_BCS or self.boundary == "unknown"


def _text(value) -> str:
    """An HDF5 attribute as str: h5py returns strings as str, but older files may hold bytes or numpy scalars."""
    if isinstance(value, bytes):
        return value.decode(errors="replace")
    return str(value)


def group_key(attrs) -> str:
    """Return the key of the family a perambulator file belongs to: its ensemble, config, and header.

    The header (attribute header_xml, quda_laph's XML header of the file) holds the gauge configuration, the gauge-link
    smearing, the LapH smearing and the quark action. Without its <FileKey> (the source time of the file, and in a file
    of the earlier conversion the source spin of its binary file) it is the same for all files computed with the same
    physics, and differs otherwise: only files with equal keys are compared by the cross-file check.
    """
    header = FILE_KEY_RE.sub("", _text(attrs.get("header_xml", "")))
    return "|".join((_text(attrs.get("ensemble", "")), _text(attrs.get("cfg", "")), header))


def read_metadata(candidate: Candidate) -> Optional[PerambulatorFile]:
    """Return what the attributes of a candidate file say, or None if it is not a perambulator file.

    A perambulator file has a data set /peram of shape (T, Nev, Nev, 4, 4). Generalized perambulators (/genperamb)
    and eigenvectors (/eigvecs) are not perambulators: None. Raises OSError for a file that cannot be opened.
    """
    # h5py.File(path, "r") opens the file read-only; `with` closes it again at the end of the block.
    with h5py.File(candidate.path, "r") as handle:
        if PERAMBULATOR_DATASET not in handle:
            return None
        attrs = handle.attrs  # the attributes of the file's root group, read like a dict
        shape = handle[PERAMBULATOR_DATASET].shape
        header = _text(attrs.get("header_xml", ""))
        bc = FERMION_BC_RE.search(header)
        flavor = FLAVOR_RE.search(header)
        prefix = candidate.prefix or _text(attrs.get("slurm_job_id", "")) or "nojobid"
        return PerambulatorFile(
            path=candidate.path,
            # A file name must not get a "/" or a space from an attribute: anything else than JOBID_RE becomes "_".
            prefix=re.sub(r"[^A-Za-z0-9_.-]", "_", prefix),
            tsrc=int(attrs["src_time"]),
            nt=int(shape[0]),
            nev=int(shape[1]),
            ensemble=_text(attrs.get("ensemble", "?")),
            cfg=_text(attrs.get("cfg", "?")),
            flavor=flavor.group(1) if flavor else "?",
            boundary=bc.group(1).lower() if bc else "unknown",
            group=group_key(attrs),
            # None rather than 0 when the attribute is absent: a file that does not say how many records were
            # missing must not be blamed for its NaN (nan_mismatch() skips the comparison then).
            n_missing_records=int(attrs["n_missing_records"]) if "n_missing_records" in attrs else None,
        )


def slice_norm2(tau_t: np.ndarray) -> tuple:
    """Return (sum of |tau|^2 over all entries, number of NaN entries) of one time slice tau(t, t0).

    This is C(t) = Tr[tau tau^dag] for one sink time t (the module docstring, point 5). Missing records are NaN in
    the HDF5 file; np.nansum() skips them (counts them as 0), so an incomplete file still gives a curve, but a partial
    one: it is flagged in the plot. tau.real**2 + tau.imag**2 is |tau|^2 without the square root that np.abs() takes.
    """
    norm2 = tau_t.real**2 + tau_t.imag**2
    return float(np.nansum(norm2)), int(np.count_nonzero(np.isnan(norm2)))


def pion_correlator(peram: PerambulatorFile, keep_times) -> None:
    """Read /peram one sink time at a time: fill peram.correlator (C(t) for every t) and keep the slices `keep_times`.

    Reading time slice by time slice (h5py reads only the part of the file that is indexed) keeps the memory to
    one slice, Nev^2 * 16 complex numbers, also for large Nev and T. The kept slices, tau(t, t0) for t in
    keep_times, are what the gamma_5 checks compare.
    """
    correlator = np.zeros(peram.nt)
    nan_entries = 0
    with h5py.File(peram.path, "r") as handle:
        data = handle[PERAMBULATOR_DATASET]
        for t in range(peram.nt):
            # data[t] reads the time slice t: a numpy array of shape (Nev, Nev, 4, 4), axes [n_snk, k_src, s_snk,
            # s_src], complex numbers.
            tau_t = data[t]
            correlator[t], nan_t = slice_norm2(tau_t)
            nan_entries += nan_t
            if t in keep_times:
                peram.slices[t] = tau_t
    peram.correlator = correlator
    peram.nan_entries = nan_entries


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


def pair_files(files: list) -> list:
    """Return the pairs (a, b) of files of the cross-file check, as indices into `files`.

    Files are grouped by group_key(). Within a group, sorted by source time, each file is paired with the next
    one of another source time, and the last with the first (a cycle): every file is checked against up to two
    others, which needs only two kept slices per file (memory O(files), not O(files^2)), and a file whose data is
    wrong fails in both of its pairs.
    """
    groups = {}
    for index, peram in enumerate(files):
        groups.setdefault(peram.group, []).append(index)
    pairs = set()
    for members in groups.values():
        # One file per source time: a second file of the same source time (the same file listed twice, e.g. by two
        # jobs) adds no new check.
        by_tsrc = {}
        for index in sorted(members, key=lambda i: (files[i].tsrc, str(files[i].path))):
            by_tsrc.setdefault(files[index].tsrc, index)
        chain = list(by_tsrc.values())
        if len(chain) < 2:
            continue
        for position, index in enumerate(chain):
            other = chain[(position + 1) % len(chain)]
            pairs.add(tuple(sorted((index, other))))  # (a, b) and (b, a) are the same check
    return sorted(pairs)


def run_checks(files: list, pairs: list) -> None:
    """Fill in the equal-time and cross-file gamma_5-hermiticity checks (the module docstring, "The checks")."""
    for peram in files:
        tau = peram.slices.get(peram.tsrc)
        if tau is not None:
            # tau(t0, t0) = gamma_5 tau(t0, t0)^dag gamma_5
            peram.equal_time = relative_deviation(tau, gamma5_conjugate(tau))
    for first, second in pairs:
        a, b = files[first], files[second]
        # a has source time t0 = a.tsrc, b has t1 = b.tsrc. b's slice at t0 is tau(t0, t1); a's slice at t1 is
        # tau(t1, t0). gamma_5-hermiticity: tau(t0, t1) = gamma_5 tau(t1, t0)^dag gamma_5.
        deviation = relative_deviation(b.slices[a.tsrc], gamma5_conjugate(a.slices[b.tsrc]))
        a.cross.append((b.tsrc, deviation))
        b.cross.append((a.tsrc, deviation))


def check_passed(deviation: Optional[float], tolerance: float) -> Optional[bool]:
    """True/False whether a check passed, None if it could not be done (missing records)."""
    return None if deviation is None else deviation <= tolerance


def nan_mismatch(peram: PerambulatorFile) -> Optional[str]:
    """Return why the NaN of /peram are not just the records not on file, or None if they are (or it cannot be told).

    quda_laph writes NaN + NaN j for each of the Nev numbers of a record that is not on file (a record is
    the vector over the sink eigenvector n, for one sink time, source eigenvector, sink spin and source spin), and
    counts those records in the attribute n_missing_records. A sound file therefore has exactly
    n_missing_records * Nev NaN numbers. More of them are NaN inside records that are on file (e.g. from an inversion
    that broke down), which C(t) would silently skip; fewer mean that records counted as missing hold numbers. Either
    way the attribute does not describe the data. None also for a file without the attribute: nothing to compare.
    Needs nan_entries, i.e. pion_correlator() must have read the file.
    """
    if peram.n_missing_records is None:
        return None
    expected = peram.n_missing_records * peram.nev
    if peram.nan_entries == expected:
        return None
    what = "NaN in the data on file" if peram.nan_entries > expected else "records counted as missing hold numbers"
    return (
        f"{peram.nan_entries} NaN entries, but the {peram.n_missing_records} records not on file account for "
        f"{expected} ({peram.nev} each): {what}"
    )


def problems_of(peram: PerambulatorFile, tolerance: float) -> list:
    """Return the problems of an analysed file, as short texts (empty: all fine)."""
    problems = []
    mismatch = nan_mismatch(peram)
    if mismatch:
        problems.append(mismatch + ("; C(t) is a partial sum" if peram.nan_entries else ""))
    elif peram.nan_entries:
        problems.append(f"{peram.nan_entries} NaN entries (records not on file): C(t) is a partial sum")
    if check_passed(peram.equal_time, tolerance) is False:
        problems.append(f"equal-time gamma5 check failed ({peram.equal_time:.1e})")
    for other, deviation in peram.cross:
        if check_passed(deviation, tolerance) is False:
            problems.append(f"gamma5 check against tsrc {other} failed ({deviation:.1e})")
    return problems


# ---------------------------------------------------------------------------
# The plot
# ---------------------------------------------------------------------------


def _check_text(name: str, deviation: Optional[float], tolerance: float) -> str:
    """One line of the checks box, e.g. "tau(0,0) = g5 tau^dag g5 (equal times): 1.4e-12  passed"."""
    passed = check_passed(deviation, tolerance)
    if passed is None:
        return f"{name}: not done (missing records)"
    return f"{name}: {deviation:.1e}  {'passed' if passed else 'FAILED'}"


def plot_correlator(peram: PerambulatorFile, pdf_path: Path, tolerance: float) -> None:
    """Draw C(t) and the effective mass of one file into the PDF `pdf_path`.

    The page has three rows: C(t) against the absolute sink time t (log scale), the effective mass against the
    separation dt from the source, and a box with what the file is and the results of the checks. The PDF is written
    under a temporary name and then renamed, so that a PDF of that name is always complete.
    """
    # matplotlib's object-oriented interface: a Figure made directly (not through matplotlib.pyplot) needs no
    # window system and no global state, so it works on a compute node without a display. savefig() picks the PDF
    # writer from format="pdf".
    from matplotlib.figure import Figure

    nt, tsrc = peram.nt, peram.tsrc
    times = np.arange(nt)
    # layout="constrained": matplotlib places the panels so that labels and titles do not overlap. height_ratios:
    # the two plots are equally tall, the text box below them is smaller.
    figure = Figure(figsize=(8.27, 10.5), layout="constrained")
    plot_c, plot_m, box = figure.subplots(3, 1, gridspec_kw={"height_ratios": [3, 3, 1.25]})
    figure.suptitle(
        f"Pion correlator C(t) = Tr[τ τ†]   ensemble {peram.ensemble}, cfg {peram.cfg}, flavor {peram.flavor}\n"
        f"source time t_src = {tsrc}, N_ev = {peram.nev}, T = {nt}, job {peram.prefix}",
        fontsize=11,
    )

    # Top: C(t) on a log scale (semilogy: logarithmic y axis), one point per sink time; zero or NaN values (only
    # possible with missing records) cannot be drawn on a log scale and are left out.
    positive = peram.correlator > 0
    plot_c.semilogy(times[positive], peram.correlator[positive], "o", markersize=3, color="tab:blue", label="C(t)")
    plot_c.axvline(tsrc, linestyle="--", color="gray", label=f"source time t_src = {tsrc}")
    if peram.periodic:
        plot_c.axvline((tsrc + nt // 2) % nt, linestyle=":", color="gray", label="t_src + T/2 (cosh minimum)")
    plot_c.set_xlabel("sink time t")
    plot_c.set_ylabel(r"$C(t) = \sum_{n,k,a,b} |\tau(t, t_\mathrm{src})^{nk}_{ab}|^2$")
    plot_c.set_xlim(-0.5, nt - 0.5)
    plot_c.grid(True, which="major", alpha=0.3)
    plot_c.legend(loc="upper right", fontsize=8)

    # Middle: the effective mass of the two halves, against the separation dt.
    dt, forward, backward = effective_mass(peram.correlator, tsrc, peram.periodic)
    plot_m.plot(dt, forward, "o", markersize=3.5, color="tab:blue", label=r"forward: $t = t_\mathrm{src} + \Delta t$")
    plot_m.plot(
        dt,
        backward,
        "s",
        markersize=3.5,
        markerfacecolor="none",
        color="tab:orange",
        label=r"backward: $t = t_\mathrm{src} - \Delta t$",
    )
    plot_m.axhline(0.0, color="black", linewidth=0.6)
    plot_m.set_xlabel(r"separation $\Delta t$ from the source")
    plot_m.set_ylabel(r"$a\,m_\mathrm{eff}(\Delta t) = \ln[C(\Delta t) / C(\Delta t + 1)]$")
    values = np.concatenate([forward, backward])
    values = values[np.isfinite(values)]
    if values.size:
        # Show all points, but keep a few wild ones (open boundaries, missing records) from squeezing the plateau
        # into a line: the y range is cut at -1 and 3 (masses in lattice units are well below that).
        low, high = max(float(values.min()), -1.0), min(float(values.max()), 3.0)
        margin = 0.05 * max(high - low, 0.1)
        plot_m.set_ylim(min(low, 0.0) - margin, high + margin)
    plot_m.grid(True, alpha=0.3)
    plot_m.legend(loc="upper right", fontsize=8)

    # Bottom: the facts and the checks, as text in an empty panel (axis("off") hides its frame and ticks).
    box.axis("off")
    # The NaN line: the records not on file, or - when the NaN are not just those (nan_mismatch()) - the mismatch.
    if nan_mismatch(peram):
        expected = peram.n_missing_records * peram.nev
        nan_line = (
            f"NaN numbers: {peram.nan_entries}, but {peram.n_missing_records} records not on file account for "
            f"{expected} - INCONSISTENT" + (", C(t) is only a PARTIAL sum" if peram.nan_entries else "")
        )
    elif peram.nan_entries:
        nan_line = f"records not on file (NaN): {peram.nan_entries} numbers - C(t) is only a PARTIAL sum"
    else:
        nan_line = "records not on file (NaN): none"
    lines = [
        f"file: {peram.path.name}",
        f"fermion time boundary condition: {peram.boundary}"
        + ("" if peram.boundary in PERIODIC_BCS else " (correlator taken as periodic)" if peram.periodic else ""),
        nan_line,
        f"gamma5-hermiticity, relative deviation (tolerance {tolerance:.0e}):",
        "  "
        + _check_text(f"tau({tsrc},{tsrc}) vs g5 tau({tsrc},{tsrc})^dag g5 (equal times)", peram.equal_time, tolerance),
    ]
    for other, deviation in sorted(peram.cross):
        lines.append(
            "  "
            + _check_text(
                f"tau({other},{tsrc}) vs g5 tau({tsrc},{other})^dag g5 (file of tsrc {other})", deviation, tolerance
            )
        )
    if not peram.cross:
        lines.append("  no file of another source time to compare with")
    failed = bool(problems_of(peram, tolerance))
    box.text(
        0.0,
        1.0,
        "\n".join(lines),
        transform=box.transAxes,
        va="top",
        ha="left",
        family="monospace",
        fontsize=7.5,
        color="firebrick" if failed else "black",
    )

    # Write the PDF: into ".<name>.tmp" first (in the same folder, so that the rename stays on one file system),
    # then rename it over the final name in one step (os.replace).
    temporary = pdf_path.with_name(f".{pdf_path.name}.tmp")
    figure.savefig(
        temporary,
        format="pdf",
        metadata={"Title": f"{peram.prefix} {peram.path.name}", "Creator": "quda-laph-run/analyze_perambulators.py"},
    )
    os.replace(temporary, pdf_path)


# ---------------------------------------------------------------------------
# The whole analysis
# ---------------------------------------------------------------------------


@dataclass
class Report:
    """What happened to every candidate: the analysed files, and those that were skipped, missing or failed."""

    analysed: list = field(default_factory=list)  # PerambulatorFile, with .pdf set
    skipped: list = field(default_factory=list)  # (path, reason): not perambulators, or optional and absent
    missing: list = field(default_factory=list)  # required files that do not exist
    failed: list = field(default_factory=list)  # (path, error)


def analyse(candidates: list, output_dir: Path, tolerance: float) -> Report:
    """Analyse every candidate file and write its PDF into output_dir. Problems are recorded, never raised."""
    report = Report()
    files = []
    seen = set()
    for candidate in candidates:
        resolved = os.path.realpath(candidate.path)  # the same file reached by two paths (links) counts once
        if resolved in seen:
            continue
        seen.add(resolved)
        if not candidate.path.exists():
            if candidate.required:
                report.missing.append(candidate.path)
            else:
                report.skipped.append((candidate.path, "optional, not written by the job (its sink leg)"))
            continue
        try:
            peram = read_metadata(candidate)
        except (OSError, KeyError, ValueError) as err:  # not an HDF5 file, or no src_time attribute
            report.failed.append((candidate.path, f"cannot read it: {err}"))
            continue
        if peram is None:
            report.skipped.append((candidate.path, "not a perambulator file (no /peram)"))
            continue
        files.append(peram)

    # The slices each file must keep: its own source time (equal-time check) and the source time of each partner.
    pairs = pair_files(files)
    keep = {index: {peram.tsrc} for index, peram in enumerate(files)}
    for first, second in pairs:
        keep[first].add(files[second].tsrc)
        keep[second].add(files[first].tsrc)

    readable = []
    for index, peram in enumerate(files):
        try:
            pion_correlator(peram, keep[index])
            readable.append(index)
        except (OSError, ValueError) as err:
            report.failed.append((peram.path, f"cannot read /peram: {err}"))
    # Only pairs of two readable files can be compared.
    run_checks(files, [(a, b) for a, b in pairs if a in readable and b in readable])

    output_dir.mkdir(parents=True, exist_ok=True)
    names = {}
    for index in readable:
        peram = files[index]
        pdf = output_dir / f"{peram.prefix}_{peram.path.stem}.pdf"
        if pdf in names:
            report.failed.append((peram.path, f"its PDF name {pdf.name} is taken by {names[pdf]}"))
            continue
        names[pdf] = peram.path
        try:
            plot_correlator(peram, pdf, tolerance)
        except Exception as err:  # any failure of matplotlib: report it, go on with the next file
            report.failed.append((peram.path, f"cannot draw it: {type(err).__name__}: {err}"))
            continue
        peram.pdf = pdf
        peram.slices.clear()  # the kept time slices are no longer needed
        report.analysed.append(peram)
    return report


def summary(report: Report, source: str, output_dir: Path, tolerance: float, started: datetime) -> tuple:
    """Return (text, exit status) of the summary that is printed and appended to the run log."""
    lines = ["", "--- Perambulator analysis (wiki/Perambulator-analysis.md) ---"]
    lines.append(f"Started    : {started:%Y-%m-%d %H:%M:%S}")
    lines.append(f"Input      : {source}")
    lines.append(f"Output     : {output_dir}")
    lines.append("Files      :")
    problems = 0
    for peram in report.analysed:
        found = problems_of(peram, tolerance)
        problems += bool(found)
        checks = [f"equal times {peram.equal_time:.1e}" if peram.equal_time is not None else "equal times n/a"]
        checks += [
            f"vs tsrc {other} {dev:.1e}" if dev is not None else f"vs tsrc {other} n/a"
            for other, dev in sorted(peram.cross)
        ]
        status = "PROBLEM" if found else "ok"
        lines.append(f"  {status:<9} {peram.pdf}")
        lines.append(
            f"            tsrc {peram.tsrc}, C(tsrc) = {peram.correlator[peram.tsrc]:.4g}, gamma5 checks: "
            f"{', '.join(checks)}"
        )
        for problem in found:
            lines.append(f"            {problem}")
    for path in report.missing:
        lines.append(f"  {'MISSING':<9} {path}")
    for path, error in report.failed:
        lines.append(f"  {'FAILED':<9} {path}  ({error})")
    for path, reason in report.skipped:
        lines.append(f"  {'skipped':<9} {path}  ({reason})")
    problems += len(report.missing) + len(report.failed)
    if not report.analysed and not report.missing and not report.failed:
        lines.append("Status     : FAILED - no perambulator file found")
        status = EXIT_ERROR
    elif problems:
        lines.append(f"Status     : PROBLEMS - {problems} file(s) missing, unreadable or failing a check (see above)")
        status = EXIT_PROBLEMS
    else:
        lines.append(f"Status     : ok - {len(report.analysed)} PDF(s) written, every gamma5 check passed")
        status = EXIT_OK
    return "\n".join(lines) + "\n", status


def append_to_run_log(run_log: Optional[str], text: str) -> None:
    """Append `text` to a run log, if one is given (best effort: a failure is only printed)."""
    if not run_log:
        return
    try:
        with open(run_log, "a") as handle:  # "a": append to the end, never overwrite
            handle.write(text)
    except OSError as err:
        print(f"Warning: could not append the summary to the run log {run_log}: {err}", file=sys.stderr)


def parse_args(argv=None):
    """Return the command-line options as an argparse.Namespace (args.jobid, args.manifest, args.h5_dir, ...).

    `argv` is the list of arguments to parse; None (the default) means the script's own, sys.argv[1:], and the tests
    pass theirs. Besides the checks argparse makes itself (--manifest and --h5-dir exclude each other, --tolerance
    is a number), two are made here: at least one of --jobid, --manifest and --h5-dir must say which files to
    analyse, and a --jobid must match JOBID_RE, since it becomes part of a glob pattern (the search for the job's
    run log, find_run_log()) and of the PDF names. A failed check prints the usage and the reason, and exits with
    status 2 (parser.error(), as for argparse's own errors).
    """
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument(
        "--jobid",
        help="the SLURM job id: finds the job's run log and manifest (with --manifest or "
        "--h5-dir: only the prefix of the PDF names)",
    )
    # The two other sources: at most one of them (argparse refuses both together).
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--manifest", help="the manifest.json of the job's HDF5 files (in its HDF5 check's work dir)")
    source.add_argument("--h5-dir", help="a folder: every perambulator HDF5 file below it")
    parser.add_argument(
        "--output-dir", default=str(DEFAULT_OUTPUT_DIR), help="where the PDFs go (default: quda-laph-run/run_analysis/)"
    )
    parser.add_argument("--run-log", help="append the summary to this run log (the job passes its own)")
    parser.add_argument(
        "--tolerance",
        type=float,
        default=DEFAULT_TOLERANCE,
        help=f"largest relative deviation of a passed gamma5 check (default {DEFAULT_TOLERANCE:g})",
    )
    args = parser.parse_args(argv)
    if not (args.jobid or args.manifest or args.h5_dir):
        parser.error("say which files to analyse: --jobid, --manifest or --h5-dir")
    if args.jobid is not None and not JOBID_RE.fullmatch(args.jobid):
        parser.error(f"--jobid {args.jobid!r} is not a job id (letters, digits, '_', '.', '-')")
    return args


def main(argv=None, run_logs_dir: Optional[Path] = None) -> int:
    """Run the analysis; return the exit status. run_logs_dir: for the tests (default quda-laph-run/run_logs/)."""
    args = parse_args(argv)
    started = datetime.now()
    output_dir = Path(args.output_dir)
    try:
        candidates, source = resolve_candidates(args, run_logs_dir or repo_paths.local_run_logs_dir(HERE))
        report = analyse(candidates, output_dir, args.tolerance)
    except (AnalysisError, OSError) as err:
        # The analysis as a whole cannot run (no run log, no manifest, an output folder that cannot be made): one
        # line instead of a traceback, in the job's output file and in its run log.
        message = f"analyze_perambulators.py: {err}"
        print(message, file=sys.stderr)
        append_to_run_log(
            args.run_log,
            f"\n--- Perambulator analysis (wiki/Perambulator-analysis.md) ---\nStatus     : FAILED - {err}\n",
        )
        return EXIT_ERROR
    text, status = summary(report, source, output_dir.resolve(), args.tolerance, started)
    print(text, end="")
    append_to_run_log(args.run_log, text)
    return status


if __name__ == "__main__":
    sys.exit(main())

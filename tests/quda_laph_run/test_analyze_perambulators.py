#!/usr/bin/env python3
# /// script
# requires-python = ">=3.9"
# dependencies = [
#     "numpy",
#     "h5py",
#     "matplotlib",
# ]
# ///
"""Tests of the perambulator analysis: analyze_perambulators.py and scripts/peram_analysis.sh (with scripts/run_log.sh).

What is tested
--------------
  - the physics, on synthetic perambulator files built so that every answer is known exactly: C(t) is the squared
    norm of each time slice; the effective mass of a pure exponential is its mass, that of a cosh is symmetric in
    the two halves; gamma_5 is the one of quda_laph's Dirac-Pauli basis; the title names the correlator of the
    flavor (the pion only for light quarks);
  - the gamma_5-hermiticity checks: synthetic data that obey it pass (at equal times and across files), data with a
    gamma_4 left in (the convention bug the check is there for) fail, missing records (NaN) skip a check and are
    flagged, NaN that are not missing records (attribute n_missing_records) are flagged as inconsistent; the files
    are paired per family (same header) and source time, each with the next one;
  - the command line: --h5-dir (generalized perambulators and eigenvectors skipped, the PDFs named after the
    attribute slurm_job_id or --jobid), --manifest (missing required and absent optional files), --jobid (the run
    log and its "Manifest   :" line), the run-log summary, and the exit statuses 0, 1 and 2;
  - the job-script side: scripts/peram_analysis.sh with a fake `module` and `python3` (not requested, ok, problems,
    failures, skipped after a failed quda_laph: never a change of the job's exit status), the Result line of the run
    log, and once end to end, with the real analysis on synthetic files.

The tests need numpy and h5py, the plots also matplotlib; without them they are skipped - except HelperScriptTest,
which needs only bash.

Usage (from the root of the repository; see wiki/Testing.md):
    ./run_checks.sh tests                                       # every test of the repository, in the test venv
    python3 -m unittest discover tests                          # the same, with any python3
    python3 tests/quda_laph_run/test_analyze_perambulators.py   # run this file's tests
"""

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Optional

# This file is tests/quda_laph_run/test_analyze_perambulators.py: the root of the repository is two levels up, and the
# code under test is in quda-laph-run/ at that root.
TESTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TESTS_DIR.parents[1]
RUN_PACKAGE_DIR = REPO_ROOT / "quda-laph-run"
sys.path.insert(0, str(RUN_PACKAGE_DIR))

try:
    import h5py
    import numpy as np

    HAVE_H5 = True
except ImportError:  # the analysis needs both; the bash tests below need neither
    HAVE_H5 = False
try:
    import matplotlib  # noqa: F401  (only whether it can be imported)

    HAVE_MPL = True
except ImportError:
    HAVE_MPL = False

if HAVE_H5:
    import analyze_perambulators as ap  # noqa: E402  (needs numpy and h5py)

ANALYZER = RUN_PACKAGE_DIR / "analyze_perambulators.py"
PERAM_ANALYSIS_SH = RUN_PACKAGE_DIR / "scripts" / "peram_analysis.sh"
RUN_LOG_SH = RUN_PACKAGE_DIR / "scripts" / "run_log.sh"

# The synthetic lattice: T time slices, NEV LapH eigenvectors, so each time slice of a perambulator is a D x D matrix
# in (eigenvector, spin), D = 4 NEV.
NT, NEV = 8, 3
D = 4 * NEV
MASS = 0.4  # the "pion mass" of the synthetic correlator, in lattice units


def header(tsrc: int, flavor: str = "ud", bc: str = "antiperiodic", smearing: int = 20) -> str:
    """An XML header like the one quda_laph writes (attribute header_xml), shortened to what the analysis reads.

    <FileKey> holds the source time (and spin) of the one binary file it comes from: it differs from file to file and
    is ignored when files are grouped; `smearing` stands for everything else that must be equal to pair two files.
    """
    return (
        "<PerambulatorHandlerDataFile><GaugeConfigurationInfo><EnsembleName>test</EnsembleName>"
        f"<FermionTimeBC>{bc}</FermionTimeBC></GaugeConfigurationInfo>"
        f"<GluonStoutSmearingInfo><LinkIterations>{smearing}</LinkIterations></GluonStoutSmearingInfo>"
        f"<QuarkActionInfo><Name>WILSON_CLOVER</Name><Flavor>{flavor}</Flavor></QuarkActionInfo>"
        f"<FileKey><SourceTime>{tsrc}</SourceTime><SourceSpin>1</SourceSpin></FileKey>"
        "</PerambulatorHandlerDataFile>"
    )


def write_peram(path: Path, tsrc: int, peram, jobid: str = "4242", n_missing_records: Optional[int] = None,
                **header_args) -> Path:  # fmt: skip
    """Write a perambulator HDF5 file as quda_laph does: /peram (T, Nev, Nev, 4, 4) and its attributes.

    `n_missing_records` is the attribute of that name. None: counted as quda_laph counts it, so that every NaN of
    `peram` belongs to a missing record. A record is the vector over the sink eigenvector n (axis 1) for one
    (sink time, source eigenvector, sink spin, source spin): a record is missing when that vector is NaN. Give a
    number to write a file whose NaN are NOT all missing records (e.g. 0 for NaN inside the data on file).
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    if n_missing_records is None:
        n_missing_records = int(np.isnan(peram).any(axis=1).sum()) if peram is not None else 0
    with h5py.File(path, "w") as handle:
        handle.create_dataset("peram", data=peram)
        handle.attrs["src_time"] = tsrc
        handle.attrs["ensemble"] = "test"
        handle.attrs["cfg"] = 1
        handle.attrs["slurm_job_id"] = jobid
        handle.attrs["header_xml"] = header(tsrc, **header_args)
        handle.attrs["n_missing_records"] = n_missing_records
        handle.attrs["complete"] = n_missing_records == 0
    return path


def correlator_shape(t: int, tsrc: int) -> float:
    """The C(t) of the synthetic data: a periodic cosh, A cosh(m (dt - T/2)) with dt = (t - tsrc) mod T."""
    return 100.0 * float(np.cosh(MASS * (((t - tsrc) % NT) - NT / 2)))


class SyntheticLattice:
    """Perambulators of a made-up 'Dirac operator' that obey gamma_5-hermiticity exactly, with a known C(t).

    The full propagator, a (T D) x (T D) matrix, is taken as P = G5 H with H Hermitian and G5 = 1 (x) gamma_5 on
    every time slice. Then G5 P^dag G5 = G5 H G5 G5 = P, which is gamma_5-hermiticity. Each block is
    H(t, t0) = sqrt(c / D) W(t, t0), with W unitary (so |H(t, t0)|^2 = c, the squared Frobenius norm of a unitary
    D x D matrix being D), W(t0, t) = W(t, t0)^dag (H Hermitian), and W(t, t) Hermitian and unitary. So
    tau(t, t0) = gamma_5 H(t, t0) and C(t) = sum |tau(t, t0)|^2 = c = correlator_shape(t, t0), exactly.
    """

    def __init__(self, seed: int = 7):
        self.rng = np.random.default_rng(seed)
        self.unitaries = {}  # (t, t0) with t >= t0 -> W(t, t0)

    def _random_unitary(self) -> "np.ndarray":
        # The Q of the QR decomposition of a complex Gaussian matrix is unitary; the phases of R's diagonal make it
        # uniformly distributed (not needed here, but harmless).
        z = self.rng.normal(size=(D, D)) + 1j * self.rng.normal(size=(D, D))
        q, r = np.linalg.qr(z)
        return q * (np.diag(r) / np.abs(np.diag(r)))

    def unitary(self, t: int, t0: int) -> "np.ndarray":
        """W(t, t0), the same matrix every time it is asked for."""
        if t < t0:
            return self.unitary(t0, t).conj().T
        if (t, t0) not in self.unitaries:
            if t == t0:
                # Hermitian and unitary: Q diag(+-1) Q^dag.
                q = self._random_unitary()
                self.unitaries[t, t0] = q @ np.diag(self.rng.choice([-1.0, 1.0], size=D)) @ q.conj().T
            else:
                self.unitaries[t, t0] = self._random_unitary()
        return self.unitaries[t, t0]

    def perambulator(self, tsrc: int) -> "np.ndarray":
        """tau(t, tsrc) for every sink time t, as /peram stores it: shape (T, Nev, Nev, 4, 4), axes [t, n, k, a, b]."""
        g5 = np.kron(np.eye(NEV), ap.GAMMA5)  # gamma_5 on the spin index of every eigenvector: row (n, a)
        peram = np.empty((NT, NEV, NEV, 4, 4), dtype=complex)
        for t in range(NT):
            matrix = g5 @ (np.sqrt(correlator_shape(t, tsrc) / D) * self.unitary(t, tsrc))
            # The matrix has rows (n, a) and columns (k, b), the spin running fastest: reshape to (n, a, k, b), then
            # put the axes in the order of the file, (n, k, a, b).
            peram[t] = matrix.reshape(NEV, 4, NEV, 4).transpose(0, 2, 1, 3)
        return peram


class TempFolderTest(unittest.TestCase):
    """A temporary folder whose name holds a space (so every path below does)."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="peram analysis ")
        self.tmp = Path(self._tmp.name).resolve()

    def tearDown(self):
        self._tmp.cleanup()


# ---------------------------------------------------------------------------
# The physics
# ---------------------------------------------------------------------------


@unittest.skipUnless(HAVE_H5, "needs numpy and h5py")
class PhysicsTest(TempFolderTest):
    def test_gamma5_is_the_one_of_quda_laph(self):
        # quda_laph's Dirac-Pauli matrices, as it writes them into its generalized-perambulator files
        # (/gamma_matrices): gamma_4 = diag(1, 1, -1, -1), gamma_k = [[0, -i sigma_k], [i sigma_k, 0]].
        sigma = [np.array([[0, 1], [1, 0]]), np.array([[0, -1j], [1j, 0]]), np.array([[1, 0], [0, -1]])]
        zero = np.zeros((2, 2))
        gamma = [np.block([[zero, -1j * s], [1j * s, zero]]) for s in sigma]
        gamma4 = np.diag([1.0, 1.0, -1.0, -1.0])
        np.testing.assert_array_equal(ap.GAMMA5, gamma4 @ gamma[0] @ gamma[1] @ gamma[2])
        np.testing.assert_array_equal(ap.GAMMA5, ap.GAMMA5.conj().T)  # Hermitian
        np.testing.assert_array_equal(ap.GAMMA5 @ ap.GAMMA5, np.eye(4))  # squares to 1
        for g in gamma + [gamma4]:
            np.testing.assert_array_equal(ap.GAMMA5 @ g + g @ ap.GAMMA5, np.zeros((4, 4)))  # anticommutes

    def test_correlator_is_the_squared_norm_of_each_time_slice(self):
        path = write_peram(self.tmp / "p.h5", 3, SyntheticLattice().perambulator(3))
        peram = ap.read_metadata(ap.Candidate(path, None))
        ap.pion_correlator(peram, keep_times={3, 5})
        np.testing.assert_allclose(peram.correlator, [correlator_shape(t, 3) for t in range(NT)], rtol=1e-12)
        self.assertEqual(sorted(peram.slices), [3, 5])  # only the slices asked for are kept
        self.assertEqual(peram.nan_entries, 0)
        self.assertEqual((peram.tsrc, peram.nt, peram.nev, peram.flavor), (3, NT, NEV, "ud"))
        self.assertEqual((peram.boundary, peram.periodic, peram.prefix), ("antiperiodic", True, "4242"))

    def test_effective_mass_of_an_exponential_is_its_mass(self):
        # Open boundaries: C(t) = exp(-m |t - tsrc|), no wrapping around.
        tsrc = 5
        correlator = np.exp(-MASS * np.abs(np.arange(NT) - tsrc))
        dt, forward, backward = ap.effective_mass(correlator, tsrc, periodic=False)
        np.testing.assert_array_equal(dt, np.arange(NT - 1))
        # Forward: t = 5 + dt and 6 + dt must be inside 0..7, so dt = 0 and 1 only; backward: dt = 0 .. 4.
        np.testing.assert_allclose(forward[:2], MASS)
        self.assertTrue(np.isnan(forward[2:]).all())
        np.testing.assert_allclose(backward[:5], MASS)
        self.assertTrue(np.isnan(backward[5:]).all())

    def test_effective_mass_of_a_cosh(self):
        # Periodic: C(dt) = cosh(m (dt - T/2)); both halves give the same, ln[cosh(m(dt-T/2)) / cosh(m(dt+1-T/2))],
        # which is below m and reaches 0 at dt = T/2 (here: dt runs to T/2 - 1).
        tsrc = 6
        correlator = np.array([correlator_shape(t, tsrc) for t in range(NT)])
        dt, forward, backward = ap.effective_mass(correlator, tsrc, periodic=True)
        expected = np.log(np.cosh(MASS * (dt - NT / 2)) / np.cosh(MASS * (dt + 1 - NT / 2)))
        np.testing.assert_allclose(forward, expected, rtol=1e-12)
        np.testing.assert_allclose(backward, expected, rtol=1e-12)
        self.assertTrue((forward < MASS).all() and (forward > 0).all())

    def test_the_title_names_the_correlator_of_the_flavor(self):
        # Only the light quarks give the pion; for s and c the correlator is the connected part of a pseudoscalar of
        # two degenerate quarks. The spellings are those quda_laph accepts in <Flavor>.
        for flavors, name in ((("ud", "light", "u", "d", "l"), "Pion correlator"),
                              (("s", "strange"), "Connected s-sbar pseudoscalar correlator"),
                              (("c", "charm"), "Connected c-cbar pseudoscalar correlator"),
                              (("?",), "Pseudoscalar correlator")):  # fmt: skip
            for flavor in flavors:
                with self.subTest(flavor=flavor):
                    self.assertEqual(ap.correlator_name(flavor), name)


# ---------------------------------------------------------------------------
# The gamma_5-hermiticity checks
# ---------------------------------------------------------------------------


@unittest.skipUnless(HAVE_H5, "needs numpy and h5py")
class ChecksTest(TempFolderTest):
    def analyse_without_plots(self, paths: list) -> list:
        """Read the files, pair them and run the checks, as analyse() does, but draw nothing."""
        files = [ap.read_metadata(ap.Candidate(path, None)) for path in paths]
        pairs = ap.pair_files(files)
        for index, peram in enumerate(files):
            keep = {peram.tsrc} | {files[b if a == index else a].tsrc for a, b in pairs if index in (a, b)}
            ap.pion_correlator(peram, keep)
        ap.run_checks(files, pairs)
        return files

    def test_correct_data_passes_every_check(self):
        lattice = SyntheticLattice()
        files = self.analyse_without_plots([write_peram(self.tmp / f"p{t}.h5", t, lattice.perambulator(t))
                                            for t in (0, 3, 5)])  # fmt: skip
        for peram in files:
            self.assertLess(peram.equal_time, 1e-13)
            # Three source times: a cycle 0 - 3 - 5 - 0, so every file is compared with both others.
            self.assertEqual(sorted(other for other, _ in peram.cross), sorted({0, 3, 5} - {peram.tsrc}))
            self.assertTrue(all(deviation < 1e-13 for _, deviation in peram.cross))
            self.assertEqual(ap.problems_of(peram, ap.DEFAULT_TOLERANCE), [])

    def test_a_gamma4_left_in_fails(self):
        # quda_laph computes [tau gamma_4] and removes the gamma_4 by negating source spins 2 and 3. A file
        # where that did not happen (or happened twice) must fail both checks.
        lattice = SyntheticLattice()
        wrong = lattice.perambulator(3)
        wrong[..., 2:] *= -1  # axis -1 is the source spin b: times gamma_4 = diag(1, 1, -1, -1) from the right
        files = self.analyse_without_plots([write_peram(self.tmp / "p0.h5", 0, lattice.perambulator(0)),
                                            write_peram(self.tmp / "p3.h5", 3, wrong)])  # fmt: skip
        good, bad = files
        self.assertGreater(bad.equal_time, 0.1)
        self.assertLess(good.equal_time, 1e-13)
        ((_, deviation),) = good.cross
        self.assertGreater(deviation, 0.1)
        problems = ap.problems_of(bad, ap.DEFAULT_TOLERANCE)
        self.assertEqual(len(problems), 2)
        self.assertIn("equal-time gamma5 check failed", problems[0])
        self.assertIn("gamma5 check against tsrc 0 failed", problems[1])

    def test_missing_records_skip_a_check_and_are_flagged(self):
        lattice = SyntheticLattice()
        partial = lattice.perambulator(3)
        partial[3, :, 1] = np.nan  # the records of source eigenvector 1 at the sink time 3 = the source time
        files = self.analyse_without_plots([write_peram(self.tmp / "p0.h5", 0, lattice.perambulator(0)),
                                            write_peram(self.tmp / "p3.h5", 3, partial)])  # fmt: skip
        peram = files[1]
        self.assertIsNone(peram.equal_time)  # the slice tau(3, 3) has NaN: nothing to compare
        # 16 records are missing, one per (sink spin, source spin), each leaving its NEV numbers NaN: every NaN is a
        # missing record, so the file is consistent.
        self.assertEqual(peram.n_missing_records, 4 * 4)
        self.assertEqual(peram.nan_entries, NEV * 4 * 4)
        self.assertIsNone(ap.nan_mismatch(peram))
        # C(3) is the sum without the missing numbers: smaller than the full one, but no NaN.
        self.assertLess(peram.correlator[3], correlator_shape(3, 3))
        self.assertTrue(np.isfinite(peram.correlator).all())
        (problem,) = ap.problems_of(peram, ap.DEFAULT_TOLERANCE)
        self.assertEqual(problem, f"{NEV * 4 * 4} NaN entries (records not on file): C(t) is a partial sum")

    def test_nan_that_are_not_missing_records_are_flagged(self):
        # A missing record leaves exactly NEV NaN numbers, so a file with any other NaN count than
        # n_missing_records * NEV is inconsistent. More NaN: NaN inside a record that is on file (e.g. an inversion
        # that broke down), which C(t) would otherwise skip without a word.
        lattice = SyntheticLattice()
        broken = lattice.perambulator(3)
        broken[5, 0, 1, 2, 3] = np.nan  # one number of a record on file
        (peram,) = self.analyse_without_plots([write_peram(self.tmp / "p3.h5", 3, broken, n_missing_records=0)])
        self.assertEqual((peram.nan_entries, peram.n_missing_records), (1, 0))
        (problem,) = ap.problems_of(peram, ap.DEFAULT_TOLERANCE)
        self.assertEqual(problem, f"1 NaN entries, but the 0 records not on file account for 0 ({NEV} each): NaN in "
                                  "the data on file; C(t) is a partial sum")  # fmt: skip
        # Fewer NaN: records counted as missing hold numbers. C(t) is complete, so no "partial sum".
        (peram,) = self.analyse_without_plots([write_peram(self.tmp / "p3.h5", 3, lattice.perambulator(3),
                                                           n_missing_records=2)])  # fmt: skip
        (problem,) = ap.problems_of(peram, ap.DEFAULT_TOLERANCE)
        self.assertEqual(problem, f"0 NaN entries, but the 2 records not on file account for {2 * NEV} ({NEV} each): "
                                  "records counted as missing hold numbers")  # fmt: skip

    def test_a_file_without_n_missing_records_is_not_compared(self):
        # Without the attribute there is nothing to compare the NaN with: they are reported as before, as records
        # not on file, and never as an inconsistency (a default of 0 would blame every NaN on the data).
        partial = SyntheticLattice().perambulator(3)
        partial[3, :, 1] = np.nan
        path = write_peram(self.tmp / "p3.h5", 3, partial)
        with h5py.File(path, "a") as handle:  # "a": open for changing
            del handle.attrs["n_missing_records"]
        (peram,) = self.analyse_without_plots([path])
        self.assertIsNone(peram.n_missing_records)
        self.assertIsNone(ap.nan_mismatch(peram))
        (problem,) = ap.problems_of(peram, ap.DEFAULT_TOLERANCE)
        self.assertEqual(problem, f"{NEV * 4 * 4} NaN entries (records not on file): C(t) is a partial sum")

    def test_files_are_paired_within_their_family_only(self):
        def fake(tsrc, group, path="p"):
            return ap.PerambulatorFile(path=Path(f"{path}{tsrc}"), prefix="1", tsrc=tsrc, nt=NT, nev=NEV,
                                       ensemble="e", cfg="1", flavor="ud", boundary="periodic", group=group,
                                       n_missing_records=0)  # fmt: skip

        files = [fake(5, "a"), fake(0, "a"), fake(3, "b"), fake(2, "a"), fake(7, "b"), fake(4, "c"),
                 fake(0, "a", path="q")]  # fmt: skip
        # Family a: source times 0, 2, 5 -> the pairs 0-2, 2-5, 5-0. Of its two files of tsrc 0, the one whose path
        # sorts first ("p0", index 1, not "q0", index 6) is used: the second adds no new check. Family b: 3 and 7,
        # one pair (not two). Family c: a single file, nothing to compare.
        self.assertEqual(ap.pair_files(files), sorted([(1, 3), (0, 3), (0, 1), (2, 4)]))

    def test_the_family_key_ignores_only_the_file_key(self):
        lattice = SyntheticLattice()
        same = [write_peram(self.tmp / f"p{t}.h5", t, lattice.perambulator(t)) for t in (0, 3)]
        other_smearing = write_peram(self.tmp / "s.h5", 5, lattice.perambulator(5), smearing=30)
        other_flavor = write_peram(self.tmp / "f.h5", 5, lattice.perambulator(5), flavor="s")
        keys = [ap.read_metadata(ap.Candidate(path, None)).group for path in same + [other_smearing, other_flavor]]
        self.assertEqual(keys[0], keys[1])
        self.assertEqual(len(set(keys)), 3)


# ---------------------------------------------------------------------------
# The command line
# ---------------------------------------------------------------------------


@unittest.skipUnless(HAVE_H5 and HAVE_MPL, "needs numpy, h5py and matplotlib")
class CommandLineTest(TempFolderTest):
    def setUp(self):
        super().setUp()
        lattice = SyntheticLattice()
        self.data = self.tmp / "h5 data"
        self.p0 = write_peram(self.data / "perambulators" / "tsrc0" / "perambulator_ud_tsrc0.h5", 0,
                              lattice.perambulator(0))  # fmt: skip
        self.p3 = write_peram(self.data / "perambulators" / "tsrc3" / "perambulator_ud_tsrc3.h5", 3,
                              lattice.perambulator(3))  # fmt: skip
        # A generalized perambulator (n_gamma, N_q, n_t, Nev, Nev, 4, 4) and an eigenvector file: not perambulators,
        # skipped.
        with h5py.File(self.data / "gen_perambulator_ud_tsrc0_tsnk3.h5", "w") as handle:
            handle.create_dataset("genperamb", data=np.zeros((1, 7, 4, NEV, NEV, 4, 4), dtype=complex))
        with h5py.File(self.data / "eigenvector.h5", "w") as handle:
            handle.create_dataset("eigvecs", data=np.zeros((NT, NEV, 2, 2, 2, 3), dtype=complex))
        # An unfinished file of quda_laph (its temporary name): hidden, never looked at (it is not even an HDF5 file).
        (self.data / ".perambulator_ud_tsrc5.h5").write_text("not HDF5")
        self.out = self.tmp / "run analysis"
        self.run_logs = self.tmp / "run_logs"

    def main(self, *argv: str):
        """Run analyze_perambulators.main(); return (exit status, stdout, stderr)."""
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            status = ap.main(["--output-dir", str(self.out), *argv], run_logs_dir=self.run_logs)
        return status, stdout.getvalue(), stderr.getvalue()

    def manifest(self, units: list) -> Path:
        """A manifest of a job's HDF5 files (scripts/h5_manifest.py), with only what the analysis reads."""
        path = self.tmp / "work" / "manifest.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"manifest_version": 1, "units": units}))
        return path

    def assert_pdf(self, name: str) -> None:
        pdf = self.out / name
        self.assertTrue(pdf.read_bytes().startswith(b"%PDF"), name)

    def test_h5_dir(self):
        status, stdout, stderr = self.main("--h5-dir", str(self.data))
        self.assertEqual(status, ap.EXIT_OK, stdout + stderr)
        # Named "<the file's slurm_job_id>_<the HDF5 file's name>.pdf"; nothing else, no temporary file, is left.
        self.assertEqual(sorted(path.name for path in self.out.iterdir()),
                         ["4242_perambulator_ud_tsrc0.pdf", "4242_perambulator_ud_tsrc3.pdf"])  # fmt: skip
        self.assert_pdf("4242_perambulator_ud_tsrc0.pdf")
        self.assertIn("gen_perambulator_ud_tsrc0_tsnk3.h5  (not a perambulator file (no /peram))", stdout)
        self.assertIn("eigenvector.h5  (not a perambulator file", stdout)
        self.assertIn("Status     : ok - 2 PDF(s) written, every gamma5 check passed", stdout)

    def test_h5_dir_with_a_job_id(self):
        status, stdout, _ = self.main("--h5-dir", str(self.data), "--jobid", "99")
        self.assertEqual(status, ap.EXIT_OK, stdout)
        self.assert_pdf("99_perambulator_ud_tsrc3.pdf")

    def test_manifest_with_missing_files(self):
        units = [
            {"kind": "eigenvectors", "output": str(self.data / "eigenvector.h5"), "required": True},
            {"kind": "perambulators", "output": str(self.p0), "required": True},
            {"kind": "perambulators", "output": str(self.tmp / "absent sink leg.h5"), "required": False},
            {"kind": "perambulators", "output": str(self.tmp / "failed conversion.h5"), "required": True},
            {"kind": "gen_perambulators", "output": str(self.data / "gen.h5"), "required": True},
        ]
        run_log = self.tmp / "run log.log"
        run_log.write_text("header\n")
        status, stdout, _ = self.main("--manifest", str(self.manifest(units)), "--jobid", "777",
                                      "--run-log", str(run_log))  # fmt: skip
        self.assertEqual(status, ap.EXIT_PROBLEMS)  # a required file is missing
        self.assert_pdf("777_perambulator_ud_tsrc0.pdf")
        self.assertEqual(len(list(self.out.iterdir())), 1)  # only the perambulator units are analysed
        self.assertIn(f"MISSING   {self.tmp / 'failed conversion.h5'}", stdout)
        self.assertIn("absent sink leg.h5  (optional, not written by the job (its sink leg))", stdout)
        # The same summary is appended to the run log.
        log = run_log.read_text()
        self.assertTrue(log.startswith("header\n\n--- Perambulator analysis (wiki/Perambulator-analysis.md) ---\n"))
        self.assertIn("Status     : PROBLEMS - 1 file(s) missing", log)

    def test_jobid_finds_the_manifest_through_the_run_log(self):
        manifest = self.manifest([{"kind": "perambulators", "output": str(p), "required": True}
                                  for p in (self.p0, self.p3)])  # fmt: skip
        self.run_logs.mkdir()
        # The run log of job 123, as the HDF5 check leaves it: its summary block names the manifest. An older run log
        # of the same job id (job-id counter wrapped around) is not the job's: the newest one is.
        old = self.run_logs / "time_20200101_000000_jobid_123.log"
        old.write_text("Manifest   : /nowhere/manifest.json\n")
        os.utime(old, (1_000_000, 1_000_000))  # make it old
        (self.run_logs / "time_20260101_000000_jobid_123.log").write_text(
            f"Run log\n\n--- H5 check (wiki/HDF5-files.md) ---\nManifest   : {manifest}\nStatus     : ok\n"
        )
        status, stdout, _ = self.main("--jobid", "123")
        self.assertEqual(status, ap.EXIT_OK, stdout)
        self.assert_pdf("123_perambulator_ud_tsrc0.pdf")
        self.assert_pdf("123_perambulator_ud_tsrc3.pdf")
        self.assertIn(f"Manifest   : {manifest}", stdout)

    def test_jobid_reads_the_run_log_that_the_copy_names(self):
        manifest = self.manifest([{"kind": "perambulators", "output": str(p), "required": True}
                                  for p in (self.p0, self.p3)])  # fmt: skip
        self.run_logs.mkdir()
        # The run log itself, under the run-log stub, with the summary of the HDF5 check; and its copy in run_logs/,
        # from before the check (a job killed before it could bring its copies up to date). Both name the run log on
        # their "This file" line.
        real = self.tmp / "home" / "run logs" / "cfg2000_time_20260101_000000_jobid_125.log"
        real.parent.mkdir(parents=True)
        header = f"Run log\nThis file   : {real}\n"
        real.write_text(f"{header}\n--- H5 check (wiki/HDF5-files.md) ---\nManifest   : {manifest}\n")
        (self.run_logs / "time_20260101_000000_jobid_125.log").write_text(header)
        status, stdout, _ = self.main("--jobid", "125")
        self.assertEqual(status, ap.EXIT_OK, stdout)
        self.assertIn(f"Run log    : {real}\n", stdout)
        self.assert_pdf("125_perambulator_ud_tsrc0.pdf")
        # Once the run log itself is gone (purged from scratch), the copy is all there is: here it names no manifest.
        real.unlink()
        status, _, stderr = self.main("--jobid", "125")
        self.assertEqual(status, ap.EXIT_ERROR)
        self.assertIn(f"the run log {self.run_logs / 'time_20260101_000000_jobid_125.log'} names no manifest", stderr)

    def test_jobid_without_run_log_or_manifest(self):
        status, _, stderr = self.main("--jobid", "124")
        self.assertEqual(status, ap.EXIT_ERROR)
        self.assertIn("no run log of job 124", stderr)
        self.run_logs.mkdir()
        (self.run_logs / "time_20260101_000000_jobid_124.log").write_text("Run log of a checks job\n")
        status, _, stderr = self.main("--jobid", "124")
        self.assertEqual(status, ap.EXIT_ERROR)
        self.assertIn("names no manifest", stderr)
        # Every job type has an HDF5 check (eigvecs too): the hint is about the check, not about the job type.
        self.assertIn("the job has not reached its HDF5 check yet, or the check did not run", stderr)

    def test_a_failed_check_is_exit_status_1(self):
        wrong = SyntheticLattice().perambulator(3)
        wrong[..., 2:] *= -1  # a gamma_4 left in
        write_peram(self.p3, 3, wrong)
        status, stdout, _ = self.main("--h5-dir", str(self.data))
        self.assertEqual(status, ap.EXIT_PROBLEMS)
        self.assertIn("equal-time gamma5 check failed", stdout)
        self.assert_pdf("4242_perambulator_ud_tsrc3.pdf")  # still drawn: the plot shows what is wrong

    def test_nan_in_the_data_on_file_is_exit_status_1(self):
        broken = SyntheticLattice().perambulator(3)
        broken[5, 0, 1, 2, 3] = np.nan  # in a record on file: quda_laph computed every record
        write_peram(self.p3, 3, broken, n_missing_records=0)
        status, stdout, _ = self.main("--h5-dir", str(self.data))
        self.assertEqual(status, ap.EXIT_PROBLEMS)
        self.assertIn("NaN in the data on file", stdout)
        self.assert_pdf("4242_perambulator_ud_tsrc3.pdf")  # drawn, with the inconsistency in its text box

    def test_nothing_to_analyse(self):
        empty = self.tmp / "empty"
        empty.mkdir()
        status, stdout, _ = self.main("--h5-dir", str(empty))
        self.assertEqual(status, ap.EXIT_ERROR)
        self.assertIn("no perambulator file found", stdout)

    def test_the_source_must_be_given(self):
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            ap.parse_args([])
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            ap.parse_args(["--jobid", "1; rm -rf /"])  # not a job id


# ---------------------------------------------------------------------------
# The job-script side: scripts/peram_analysis.sh
# ---------------------------------------------------------------------------


class HelperScriptTest(TempFolderTest):
    """scripts/peram_analysis.sh, sourced as the job script does, with scripts/run_log.sh for the Result block.

    `module` and `python3` are bash functions standing in for Lmod and the analysis: a function wins over a program
    of the same name. python3 records its arguments in the file $CALLS and exits with $ANALYZER_STATUS; `python3 -c`
    (the import check) exits with $IMPORT_STATUS. Needs only bash.
    """

    FAKES = """\
module() { printf '%s\\n' module "$@" -- >> "$CALLS"; return "${MODULE_STATUS:-0}"; }
python3() {
    if [[ $1 == -c ]]; then return "${IMPORT_STATUS:-0}"; fi
    printf '%s\\n' python3 "$@" -- >> "$CALLS"
    return "${ANALYZER_STATUS:-0}"
}
"""

    def run_job_end(self, **env) -> tuple:
        """Run the end of a job script: run log, then the analysis; return (result, run log text, calls)."""
        self.calls_file = self.tmp / "calls"
        run_log_stub = self.tmp / "logs" / "cfg1"
        lines = [
            self.FAKES,
            f"RUN_LOG_STUB='{run_log_stub}'",
            f"source '{RUN_LOG_SH}'",
            f"init_run_log '{self.tmp / 'run_logs'}'",
            f"H5_STATUS={env.pop('H5_STATUS', 'ok')}",
            f"source '{PERAM_ANALYSIS_SH}'",
            f"run_perambulator_analysis '{self.tmp / 'repo' / 'analyze_perambulators.py'}' '{self.tmp / 'm.json'}' "
            f"'{self.tmp / 'out dir'}' matplotlib",
            'echo "function status $?"',
            "exit 0",  # the job's exit status, which the analysis must not change
        ]
        environment = dict(os.environ, CALLS=str(self.calls_file), SLURM_JOB_ID="777")
        environment.pop("QUDA_LAPH_RUN_ANALYZE", None)  # the test decides, not the shell that runs the tests
        environment.update(env)
        result = subprocess.run(["bash", "-c", "\n".join(lines)], capture_output=True, text=True, env=environment)
        (run_log,) = run_log_stub.parent.glob("cfg1_time_*_jobid_777.log")
        calls = self.calls_file.read_text().split("--\n") if self.calls_file.exists() else []
        return result, run_log.read_text(), [call.splitlines() for call in calls if call]

    def test_not_requested(self):
        result, run_log, calls = self.run_job_end()
        self.assertEqual(result.returncode, 0)
        self.assertIn("Perambulator analysis: not requested", result.stdout)
        self.assertEqual(calls, [])  # no module load, no python3
        self.assertNotIn("Analysis      :", run_log)  # and no line in the Result block
        result, _, calls = self.run_job_end(QUDA_LAPH_RUN_ANALYZE="0")
        self.assertIn("not requested", result.stdout)
        self.assertEqual(calls, [])

    def test_requested(self):
        result, run_log, calls = self.run_job_end(QUDA_LAPH_RUN_ANALYZE="1")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("function status 0", result.stdout)
        self.assertEqual(calls[0], ["module", "load", "matplotlib"])
        self.assertEqual(calls[1], [
            "python3", "-B", str(self.tmp / "repo" / "analyze_perambulators.py"),
            "--manifest", str(self.tmp / "m.json"), "--jobid", "777", "--output-dir", str(self.tmp / "out dir"), "--run-log", calls[1][-1],
        ])  # fmt: skip
        self.assertTrue(calls[1][-1].endswith("_jobid_777.log"))  # the job's own run log
        self.assertRegex(run_log, r"  Analysis      : \d+s \(ok\)\n")
        self.assertIn("Status    : success (exit code 0)", run_log)

    def test_problems_and_failures_never_change_the_job_status(self):
        for status, line in (("1", r"\d+s \(PROBLEMS found"), ("2", r"\d+s \(FAILED, exit code 2")):
            result, run_log, _ = self.run_job_end(QUDA_LAPH_RUN_ANALYZE="1", ANALYZER_STATUS=status)
            self.assertEqual(result.returncode, 0)
            self.assertIn("function status 0", result.stdout)
            self.assertRegex(run_log, "  Analysis      : " + line)
            self.assertIn("Status    : success (exit code 0)", run_log)
            # The command to run it again by hand, on stderr (the job's .out file). printf %q writes the spaces of the
            # path as "\ ", so the path is one word for bash.
            self.assertIn("Run it again with:\n  fyn run ", result.stderr)
            self.assertIn("/repo/analyze_perambulators.py --jobid 777\n", result.stderr)

    def test_no_matplotlib(self):
        for env, message in (({"MODULE_STATUS": "1"}, "could not load the modules 'matplotlib'"),
                             ({"IMPORT_STATUS": "1"}, "cannot import numpy, h5py and matplotlib")):  # fmt: skip
            result, run_log, calls = self.run_job_end(QUDA_LAPH_RUN_ANALYZE="1", **env)
            self.assertEqual(result.returncode, 0)
            self.assertIn(message, result.stderr)
            self.assertIn("Status     : FAILED - ", run_log)
            self.assertIn(message, run_log)
            self.assertIn("Rerun      : fyn run ", run_log)
            self.assertIn("  Analysis      : ", run_log)
            self.assertIn("(FAILED, exit code 3", run_log)
            self.assertNotIn("python3", [call[0] for call in calls])  # the analysis itself never started

    def test_skipped_after_a_failed_quda_laph(self):
        result, run_log, calls = self.run_job_end(QUDA_LAPH_RUN_ANALYZE="1", H5_STATUS="skipped")
        self.assertIn("Perambulator analysis skipped: quda_laph failed", result.stdout)
        self.assertEqual(calls, [])
        self.assertIn("  Analysis      : skipped (quda_laph failed)\n", run_log)


@unittest.skipUnless(HAVE_H5 and HAVE_MPL, "needs numpy, h5py and matplotlib")
class EndToEndTest(TempFolderTest):
    def test_job_end_with_the_real_analysis(self):
        # The end of a job, as slurm_job.sh.jinja writes it, with this test's python3 (which has numpy, h5py and
        # matplotlib) as `module load` would provide it, and the real analyze_perambulators.py.
        lattice = SyntheticLattice()
        outputs = [write_peram(self.tmp / "h5" / f"perambulator_ud_tsrc{t}.h5", t, lattice.perambulator(t))
                   for t in (1, 4)]  # fmt: skip
        manifest = self.tmp / "work" / "manifest.json"
        manifest.parent.mkdir()
        manifest.write_text(json.dumps({"units": [{"kind": "perambulators", "output": str(path), "required": True}
                                                  for path in outputs]}))  # fmt: skip
        bin_dir = self.tmp / "bin"
        bin_dir.mkdir()
        (bin_dir / "python3").write_text(f'#!/bin/bash\nexec "{sys.executable}" "$@"\n')
        os.chmod(bin_dir / "python3", 0o755)
        run_log_stub = self.tmp / "logs" / "cfg1"
        out = self.tmp / "run analysis"
        lines = [
            "module() { return 0; }",
            f"RUN_LOG_STUB='{run_log_stub}'",
            f"source '{RUN_LOG_SH}'",
            f"init_run_log '{self.tmp / 'run_logs'}'",
            "H5_STATUS=ok",
            "ANALYSIS_MODULES=(matplotlib)",
            f"source '{PERAM_ANALYSIS_SH}'",
            f"run_perambulator_analysis '{ANALYZER}' '{manifest}' '{out}' \"${{ANALYSIS_MODULES[@]}}\"",
            "exit 0",
        ]
        env = dict(os.environ, PATH=f"{bin_dir}:{os.environ['PATH']}", SLURM_JOB_ID="777", QUDA_LAPH_RUN_ANALYZE="1")
        result = subprocess.run(["bash", "-c", "\n".join(lines)], capture_output=True, text=True, env=env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(sorted(path.name for path in out.iterdir()),
                         ["777_perambulator_ud_tsrc1.pdf", "777_perambulator_ud_tsrc4.pdf"])  # fmt: skip
        (run_log,) = run_log_stub.parent.glob("cfg1_time_*_jobid_777.log")
        text = run_log.read_text()
        self.assertIn("--- Perambulator analysis (wiki/Perambulator-analysis.md) ---", text)
        self.assertIn("Status     : ok - 2 PDF(s) written, every gamma5 check passed", text)
        self.assertRegex(text, r"  Analysis      : \d+s \(ok\)\n")


if __name__ == "__main__":
    unittest.main()

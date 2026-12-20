#!/usr/bin/env python3
# /// script
# requires-python = ">=3.9"
# dependencies = [
#     "numpy",
#     "h5py",
#     "matplotlib",
# ]
# ///
"""Tests of the comparison of two jobs: compare_jobs.py, scripts/comparison/ and the job list of scripts/job_lookup.py.

What is tested
--------------
Two synthetic jobs are written into a temporary folder: run logs (and their copies in run_logs/), manifests, input
XMLs, quda_laph logs and every kind of HDF5 file, on a 4^3 x 6 lattice with 4 LapH eigenvectors. The data are built
so that every check has a known answer, independently of the code under test:
  - random SU(3) links; the plaquettes in the quda_laph log are computed here, site by site;
  - the eigenvectors are those of the Laplacian matrix built here from the links (numpy's eigh), with quda_laph's
    phase convention;
  - perambulators tau(t, t0) = G5 H(t, t0) with H Hermitian (H(t0, t) = H(t, t0)^dag), so that gamma_5-hermiticity
    holds exactly;
  - generalized perambulators whose gamma_4, q = 0 block is c(t) tau(t_snk, t_src), so that the three-point ratio is
    R(t) = c(t).
Then:
  - the job list and the default pair (the newest finished job and the newest earlier one of the same ensemble,
    config and job type; unfinished jobs and other configs skipped; the error when there is none);
  - the statistics (chunked totals equal one-shot ones, merge(), the verdict thresholds);
  - two identical jobs: every comparison IDENTICAL, every check of each job passed;
  - noise of 1e-13: NOISE everywhere, exit status 0;
  - injected bugs, each caught by the checks it should fail (exit status 1): gamma_4 left in the perambulators,
    transposed links, two Dirac matrices swapped in the generalized perambulators, a NaN, another kappa (SUSPECT);
  - a job of the time of the binary output (manifest version 3, no smeared gauge field, eigenvalues rounded by the
    log): compared where it can be, with SKIPPED and EXPECTED checks;
  - the command line: --jobids, --manifests, --list, --skip, the exit status 2, and the outputs (report.md with its
    sections and figures, summary.txt, results.json).

The tests need numpy and h5py (the figures also matplotlib); without them they are skipped.

Usage (from the root of the repository; see wiki/Testing.md):
    ./run_checks.sh tests                                 # every test of the repository, in the test venv
    python3 -m unittest discover tests                    # the same, with any python3
    python3 tests/quda_laph_run/test_compare_jobs.py      # run this file's tests
"""

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

# This file is tests/quda_laph_run/test_compare_jobs.py: the root of the repository is two levels up, and the code
# under test is in quda-laph-run/ at that root.
TESTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TESTS_DIR.parents[1]
RUN_PACKAGE_DIR = REPO_ROOT / "quda-laph-run"
sys.path.insert(0, str(RUN_PACKAGE_DIR))

from scripts import job_lookup  # noqa: E402  (stdlib only: imports without numpy and h5py)

try:
    import h5py
    import numpy as np

    import compare_jobs
    from scripts.comparison import driver, stats

    HAVE_H5 = True
except ImportError:  # the comparison needs both
    HAVE_H5 = False

try:
    import matplotlib  # noqa: F401  (only to know whether the figures can be drawn)

    HAVE_MPL = True
except ImportError:
    HAVE_MPL = False

# The synthetic lattice: L^3 x T sites, NEV eigenvectors, the perambulators of the source times SOURCES, and the
# generalized perambulators of (0, TSNK) with insertion times 0..TSNK, two Dirac matrices and two momenta.
L, T, NEV = 4, 6, 4
SOURCES = (0, 3)
TSNK = 3
GAMMAS = ["1", "gamma4"]
MOMENTA = [[0, 0, 0], [1, 0, 0]]
ENSEMBLE = "fake-l4t6"
GAMMA5 = np.array([[0, 0, 1, 0], [0, 0, 0, 1], [1, 0, 0, 0], [0, 1, 0, 0]], dtype=complex) if HAVE_H5 else None


def r_of_t(t) -> float:
    """The three-point ratio R(t) built into the synthetic generalized perambulators."""
    return 1.4 + 0.01 * t


class Physics:
    """The 'true' data of the synthetic jobs (see the module docstring), the same for every job built from it."""

    def __init__(self, seed: int = 11):
        rng = np.random.default_rng(seed)
        self.links = self.random_su3(rng, (4, T, L, L, L))  # [mu, t, z, y, x, 3, 3]
        self.eigenvalues, self.eigvecs = self.laph_eigensystem()
        self.perams = self.perambulators(rng)
        self.genperamb = self.generalized(rng)
        self.true_plaquettes = self.plaquettes(self.links)

    @staticmethod
    def random_su3(rng, shape) -> "np.ndarray":
        """Random SU(3) matrices: the Q of a QR decomposition is unitary; dividing by a cube root of det makes it SU(3)."""
        z = rng.normal(size=shape + (3, 3)) + 1j * rng.normal(size=shape + (3, 3))
        q, _ = np.linalg.qr(z)
        # |det q| = 1; dividing by a cube root of det (numpy's principal root of a complex number) makes det 1.
        return q / (np.linalg.det(q) ** (1 / 3))[..., None, None]

    def laph_eigensystem(self) -> tuple:
        """The NEV lowest eigenpairs of -Laplacian on every time slice, from a dense matrix built site by site."""
        n = L**3 * 3
        values = np.zeros((T, NEV))
        vectors = np.zeros((T, NEV, L, L, L, 3), dtype=complex)

        def index(z, y, x):
            return ((z % L) * L * L + (y % L) * L + (x % L)) * 3

        for t in range(T):
            m = np.zeros((n, n), dtype=complex)
            for z in range(L):
                for y in range(L):
                    for x in range(L):
                        s = index(z, y, x)
                        m[s : s + 3, s : s + 3] += 6 * np.eye(3)
                        for k, step in enumerate(((0, 0, 1), (0, 1, 0), (1, 0, 0))):  # x, y, z as (dz, dy, dx)
                            dz, dy, dx = step
                            fwd = index(z + dz, y + dy, x + dx)
                            bwd_site = ((z - dz) % L, (y - dy) % L, (x - dx) % L)
                            bwd = index(*bwd_site)
                            u = self.links[k, t, z, y, x]
                            u_back = self.links[(k, t) + bwd_site]
                            m[s : s + 3, fwd : fwd + 3] -= u
                            m[s : s + 3, bwd : bwd + 3] -= u_back.conj().T
            w, v = np.linalg.eigh(m)
            for i in range(NEV):
                vec = v[:, i]
                vec = vec * (abs(vec[0]) / vec[0])  # colour 0 of site (0, 0, 0) real and positive
                values[t, i], vectors[t, i] = w[i], vec.reshape(L, L, L, 3)
        return values, vectors

    @staticmethod
    def perambulators(rng) -> dict:
        """tau(t, t0) = G5 H(t, t0), H Hermitian as a whole: gamma_5-hermiticity holds exactly (module docstring)."""
        d = NEV * 4
        g5 = np.kron(np.eye(NEV), GAMMA5)  # gamma_5 on the spin of every eigenvector: rows (n, a), spin fastest
        blocks = {}
        for t in range(T):
            for t0 in range(T):
                if (t0, t) in blocks:
                    blocks[t, t0] = blocks[t0, t].conj().T
                elif t == t0:
                    r = rng.normal(size=(d, d)) + 1j * rng.normal(size=(d, d))
                    blocks[t, t0] = (r + r.conj().T) / 2
                else:
                    blocks[t, t0] = rng.normal(size=(d, d)) + 1j * rng.normal(size=(d, d))
        out = {}
        for t0 in SOURCES:
            tau = np.empty((T, NEV, NEV, 4, 4), dtype=complex)
            for t in range(T):
                # rows (n, a) and columns (k, b): reshape to (n, a, k, b), then the file's order (n, k, a, b)
                tau[t] = (g5 @ blocks[t, t0]).reshape(NEV, 4, NEV, 4).transpose(0, 2, 1, 3)
            out[t0] = tau
        return out

    def generalized(self, rng) -> "np.ndarray":
        """J[g, q, t]: random, except gamma_4 at q = 0, which is R(t) tau(t_snk, 0) (so that the ratio is R(t))."""
        nti = TSNK + 1
        j = rng.normal(size=(2, 2, nti, NEV, NEV, 4, 4)) + 1j * rng.normal(size=(2, 2, nti, NEV, NEV, 4, 4))
        for t in range(nti):
            j[GAMMAS.index("gamma4"), 0, t] = r_of_t(t) * self.perams[0][TSNK]
        return j

    def plaquettes(self, links) -> tuple:
        """The mean spatial and temporal plaquettes of a field [mu, t, z, y, x, 3, 3], site by site."""
        step = {0: (0, 0, 0, 1), 1: (0, 0, 1, 0), 2: (0, 1, 0, 0), 3: (1, 0, 0, 0)}  # (dt, dz, dy, dx)

        def at(mu, site, nu=None):
            s = site if nu is None else tuple((a + b) % n for a, b, n in zip(site, step[nu], (T, L, L, L)))
            return links[(mu,) + s]

        sums = {"spatial": 0.0, "temporal": 0.0}
        for site in np.ndindex(T, L, L, L):
            for mu, nu in ((0, 1), (0, 2), (1, 2), (0, 3), (1, 3), (2, 3)):
                loop = at(mu, site) @ at(nu, site, mu) @ at(mu, site, nu).conj().T @ at(nu, site).conj().T
                sums["temporal" if nu == 3 else "spatial"] += np.trace(loop).real / 3
        n = T * L**3 * 3
        return sums["spatial"] / n, sums["temporal"] / n


def write_h5(path: Path, datasets: dict, attrs: dict) -> None:
    """Write an HDF5 file with the given datasets and root attributes."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with h5py.File(path, "w") as handle:
        for name, value in datasets.items():
            handle[name] = value
        for name, value in attrs.items():
            handle.attrs[name] = value


def input_xml(kappa: str, root: Path) -> str:
    """A small input XML: physics tags, and output-file tags that name files of this job's folder."""
    return (
        f"<QudaLaph><Task><Name>LAPH_GENER_PERAMBULATORS</Name><GaugeConfigurationInfo><EnsembleName>{ENSEMBLE}"
        "</EnsembleName><FileName>/confs/copy/cfg1000</FileName></GaugeConfigurationInfo><QuarkActionInfo>"
        f"<Kappa>{kappa}</Kappa></QuarkActionInfo><FileListInfo><FileNameStub>{root}/gen.h5</FileNameStub>"
        f"<MinFileNumber>0</MinFileNumber></FileListInfo><SmearedQuarkFileStub>{root}/ev.h5</SmearedQuarkFileStub>"
        "</Task></QudaLaph>"
    )


def quda_laph_log(eigenvalues, plaquettes, gcr_iterations: int = 30, residual: float = 3.5e-12) -> str:
    """A quda_laph log with the lines the comparison reads (plaquettes, eigenvalues, GCR, timings)."""
    lines = [" Computed mean plaquette =  0.550000000000", "  spatial mean plaquette =  0.540000000000",
             " temporal mean plaquette =  0.560000000000"]  # fmt: skip
    if plaquettes is not None:
        spatial, temporal = plaquettes
        lines += [f" Computed mean plaquette =  {(spatial + temporal) / 2:.12f}",
                  f"  spatial mean plaquette =  {spatial:.12f}", f" temporal mean plaquette =  {temporal:.12f}"]  # fmt: skip
    for t in range(T):
        for n in range(NEV):
            lines.append(f" eigenvalue[{n:3d}](t={t:3d}) = {eigenvalues[t, n]:20.15f}")
    for n in range(8):
        lines.append(f"GCR: Convergence at {gcr_iterations} iterations, n = {n}, L2 relative residual: iterated = "
                     f"{residual:e}, true = {residual * (1 + 0.001 * n):e} (requested = 1.000000e-11)")  # fmt: skip
    lines += ["Task 1 done using time = 1.5 secs", "QUDA_LAPH: total time = 2.5 secs"]
    return "\n".join(lines) + "\n"


def write_job(base: Path, jobid: str, stamp: str, physics: "Physics", *, cfg: int = 1000, job_type: str = "gen_perams",
              mutate=None, kappa: str = "0.13944", manifest_version: int = 4, run_logs: Path) -> Path:  # fmt: skip
    """Write one synthetic job into base/<jobid>/ and its run-log copy into run_logs/; return its manifest.

    mutate(data): changes the arrays before they are written (data: a dict "links", "eigvecs", "eigenvalues",
    "perams", "genperamb", plus "eigvec_file_eigenvalues", "gcr_iterations", "residual"), to inject noise or bugs.
    manifest_version 3 writes a job of the time of the binary output: no smeared gauge field, and the eigenvector
    file's eigenvalues rounded to the 15 decimals of the log.
    """
    root = base / jobid
    data = {
        "links": physics.links.copy(),
        "eigvecs": physics.eigvecs.copy(),
        "eigenvalues": physics.eigenvalues.copy(),
        "perams": {t0: tau.copy() for t0, tau in physics.perams.items()},
        "genperamb": physics.genperamb.copy(),
        "gcr_iterations": 30,
        "residual": 3.5e-12,
    }
    data["eigvec_file_eigenvalues"] = data["eigenvalues"]
    if manifest_version < 4:
        data["eigvec_file_eigenvalues"] = np.vectorize(lambda x: float(f"{x:.15f}"))(physics.eigenvalues)
    if mutate is not None:
        mutate(data)
    attrs = {
        "ensemble": ENSEMBLE,
        "cfg": cfg,
        "slurm_job_id": jobid,
        "written_at": stamp,
        "header_xml": "<H><A>1</A></H>",
    }
    h5 = root / "h5_data"
    units = []
    if manifest_version >= 4:
        write_h5(h5 / "gauge.h5", {"gauge": data["links"]}, attrs)
        units.append({"kind": "smeared_gauge_field", "output": str(h5 / "gauge.h5"), "required": True})
    write_h5(h5 / "ev.h5", {"eigvecs": data["eigvecs"], "eigenvalues": data["eigvec_file_eigenvalues"]}, attrs)
    write_h5(h5 / "eval.h5", {"eigenvalues": data["eigenvalues"]}, attrs)
    units += [{"kind": "eigenvectors", "output": str(h5 / "ev.h5"), "required": True},
              {"kind": "eigenvalues", "output": str(h5 / "eval.h5"), "required": False}]  # fmt: skip
    for t0, tau in data["perams"].items():
        path = h5 / f"peram_tsrc{t0}.h5"
        write_h5(path, {"peram": tau}, dict(attrs, src_time=t0))
        units.append({"kind": "perambulators", "output": str(path), "required": True, "tsrc": t0})
    if job_type == "gen_perams":
        path = h5 / "gen.h5"
        write_h5(path, {"genperamb": data["genperamb"], "gamma_names": np.array(GAMMAS, dtype="S"),
                        "momenta": np.array(MOMENTA), "ins_times": np.arange(TSNK + 1)},
                 dict(attrs, src_time=0, snk_time=TSNK))  # fmt: skip
        units.append({"kind": "gen_perambulators", "output": str(path), "required": True, "tsrc": 0, "tsnk": TSNK})
    # quda_laph prints the plaquettes of the field it computed, i.e. of the true links: a bug that changes the links
    # only on their way into the file (mutate) must not change the log.
    plaquettes = physics.true_plaquettes if manifest_version >= 4 else None
    log = root / "quda_laph.log"
    log.write_text(quda_laph_log(data["eigenvalues"], plaquettes, data["gcr_iterations"], data["residual"]))
    xml = root / "input.xml"
    xml.write_text(input_xml(kappa, root))
    manifest = root / "manifest.json"
    manifest.write_text(json.dumps({
        "manifest_version": manifest_version, "job_name": f"{job_type}_cfg{cfg}", "job_type": job_type,
        "ensemble": ENSEMBLE, "cfg": cfg, "lattice_extents": [L, L, L, T], "nev": NEV,
        "quda_laph_log": str(log), "units": units}))  # fmt: skip
    # The run log itself, and its copy in run_logs/, as the submit script and the HDF5 check leave them.
    real = root / "run logs" / f"cfg{cfg}_time_{stamp}_jobid_{jobid}.log"
    real.parent.mkdir(parents=True)
    real.write_text(
        f"Run log: {job_type}_cfg{cfg}  (job id {jobid})\nThis file   : {real}\n"
        f"Input XML (input_xml_file)         : {xml}\n\n--- H5 check (wiki/HDF5-files.md) ---\n"
        f"Manifest   : {manifest}\nStatus     : ok\n\n--- Result ---\nStatus    : success (exit code 0)\n"
    )
    run_logs.mkdir(exist_ok=True)
    (run_logs / f"time_{stamp}_jobid_{jobid}.log").write_text(real.read_text())
    return manifest


@unittest.skipUnless(HAVE_H5, "needs numpy and h5py")
class ComparisonTestCase(unittest.TestCase):
    """A temporary folder whose name holds a space (so every path below does), and the synthetic physics."""

    physics = None  # built once for all tests: the eigensystem takes a moment

    @classmethod
    def setUpClass(cls):
        if ComparisonTestCase.physics is None:
            ComparisonTestCase.physics = Physics()

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="compare jobs ")
        self.tmp = Path(self._tmp.name)
        self.run_logs = self.tmp / "run_logs"
        self.out = self.tmp / "run analysis"

    def tearDown(self):
        self._tmp.cleanup()

    def job(self, jobid: str, stamp: str, **kwargs) -> Path:
        """Write a synthetic job (see write_job()); return its manifest."""
        return write_job(self.tmp / "jobs", jobid, stamp, self.physics, run_logs=self.run_logs, **kwargs)

    def main(self, *argv: str) -> tuple:
        """Run compare_jobs.main() with --run-logs-dir and --output-dir of the test; return (status, stdout, stderr)."""
        out, err = io.StringIO(), io.StringIO()
        args = ["--run-logs-dir", str(self.run_logs), "--output-dir", str(self.out), *argv]
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            status = compare_jobs.main(args)
        return status, out.getvalue(), err.getvalue()

    def results(self, a: str, b: str) -> dict:
        """{check name: verdict} of every check of the comparison of jobs a and b."""
        data = json.loads((self.out / f"comparison_{a}_{b}" / "results.json").read_text())
        return {c["name"]: c["verdict"] for s in data["sections"].values() for c in s["checks"]}


class JobListTest(ComparisonTestCase):
    def test_jobs_are_listed_newest_first(self):
        self.job("101", "20260101_100000")
        self.job("102", "20260102_100000")
        records = job_lookup.list_jobs(self.run_logs)
        self.assertEqual([r.jobid for r in records], ["102", "101"])
        self.assertEqual(records[0].name, "gen_perams_cfg1000")
        self.assertEqual(records[0].status, "success (exit code 0)")
        self.assertTrue(records[0].finished)
        self.assertEqual(records[0].input_xml.name, "input.xml")

    def test_default_pair_skips_other_configs_and_unfinished_jobs(self):
        self.job("201", "20260101_100000")  # the reference: the same config and job type as 204
        self.job("202", "20260102_100000", cfg=2000)  # another config: never paired with 204
        self.run_logs.mkdir(exist_ok=True)
        (self.run_logs / "time_20260103_100000_jobid_203.log").write_text("Run log: checks_cfg1000  (job id 203)\n")
        self.job("204", "20260104_100000")
        a, b = job_lookup.default_pair(job_lookup.list_jobs(self.run_logs), self.run_logs)
        self.assertEqual((a.jobid, b.jobid), ("201", "204"))

    def test_default_pair_needs_an_earlier_job_of_the_same_kind(self):
        self.job("301", "20260101_100000", cfg=2000)
        self.job("302", "20260102_100000")
        with self.assertRaises(job_lookup.JobLookupError) as caught:
            job_lookup.default_pair(job_lookup.list_jobs(self.run_logs), self.run_logs)
        self.assertIn("only finished job of its kind", str(caught.exception))
        status, _, stderr = self.main()
        self.assertEqual(status, compare_jobs.EXIT_ERROR)
        self.assertIn("--jobids or --manifests", stderr)

    def test_list(self):
        self.job("401", "20260101_100000")
        status, stdout, _ = self.main("--list")
        self.assertEqual(status, compare_jobs.EXIT_OK)
        self.assertIn("2026-01-01 10:00:00  401", stdout)
        self.assertIn("gen_perams_cfg1000", stdout)


class StatsTest(unittest.TestCase):
    @unittest.skipUnless(HAVE_H5, "needs numpy and h5py")
    def test_chunked_totals_equal_one_shot_totals(self):
        rng = np.random.default_rng(3)
        a = rng.normal(size=(6, 5)) + 1j * rng.normal(size=(6, 5))
        b = a * (1 + 1e-9 * rng.normal(size=(6, 5)))
        whole = stats.DiffAccumulator()
        whole.add(b, a)
        chunks, merged = stats.DiffAccumulator(), stats.DiffAccumulator()
        for i in range(0, 6, 2):
            chunks.add(b[i : i + 2], a[i : i + 2])
            one = stats.DiffAccumulator()
            one.add(b[i : i + 2], a[i : i + 2])
            merged.merge(one)
        for acc in (chunks, merged):
            self.assertAlmostEqual(acc.rel_frobenius(), whole.rel_frobenius(), delta=1e-20)
            self.assertEqual(acc.result()["histogram"], whole.result()["histogram"])
        self.assertAlmostEqual(whole.rel_frobenius(), float(np.linalg.norm(b - a) / np.linalg.norm(a)), delta=1e-20)

    @unittest.skipUnless(HAVE_H5, "needs numpy and h5py")
    def test_verdicts(self):
        self.assertEqual(stats.verdict(0.0, 1e-6, 1e-4), "IDENTICAL")
        self.assertEqual(stats.verdict(1e-8, 1e-6, 1e-4), "NOISE")
        self.assertEqual(stats.verdict(1e-5, 1e-6, 1e-4), "SUSPECT")
        self.assertEqual(stats.verdict(1e-4, 1e-6, 1e-4), "FAIL")
        self.assertEqual(stats.verdict(float("nan"), 1e-6, 1e-4), "FAIL")
        self.assertEqual(stats.overall(["IDENTICAL", "SKIPPED"]), "IDENTICAL")
        self.assertEqual(stats.overall(["IDENTICAL", "EXPECTED"]), "NOISE")
        self.assertEqual(stats.overall(["NOISE", "SUSPECT", "EXPECTED"]), "SUSPECT")

    @unittest.skipUnless(HAVE_H5, "needs numpy and h5py")
    def test_the_sections_of_skip_are_those_of_the_driver(self):
        self.assertEqual(compare_jobs.SECTION_KEYS, driver.SECTION_KEYS)


class ComparisonTest(ComparisonTestCase):
    def compare(self, mutate=None, **kwargs) -> tuple:
        """Write job 1 (the truth) and job 2 (mutated), compare them; return (status, stdout, {check: verdict})."""
        self.job("1", "20260101_100000")
        self.job("2", "20260102_100000", mutate=mutate, **kwargs)
        status, stdout, stderr = self.main()
        self.assertNotIn("Traceback", stderr)
        return status, stdout, self.results("1", "2")

    def assert_verdicts(self, verdicts: dict, expected: dict) -> None:
        """Every check whose name contains a key of `expected` has that verdict (and there is at least one)."""
        for part, verdict in expected.items():
            matching = {name: v for name, v in verdicts.items() if part in name}
            self.assertTrue(matching, f"no check named like {part!r}")
            for name, value in matching.items():
                self.assertEqual(value, verdict, f"{name}: {value}, expected {verdict}")

    def test_identical_jobs(self):
        status, stdout, verdicts = self.compare()
        self.assertEqual(status, compare_jobs.EXIT_OK, stdout)
        self.assert_verdicts(verdicts, {"job B vs job A": "IDENTICAL", "eigenvalue file = eigenvector file": "IDENTICAL",
                                        "Laplacian eigen-equation": "NOISE", "gamma5-hermiticity": "NOISE",
                                        "negative control": "NOISE", "plaquettes = log": "NOISE", "SU(3)": "NOISE",
                                        "orthonormality": "NOISE", "phase convention": "NOISE",
                                        "input XMLs": "IDENTICAL", "attributes": "IDENTICAL"})  # fmt: skip
        folder = self.out / "comparison_1_2"
        report = (folder / "report.md").read_text()
        for title in ("## Summary", "## Inputs and file structure", "## Smeared gauge field",
                      "## LapH eigenvalues and eigenvectors", "## Perambulators", "## Generalized perambulators",
                      "## How to read this report", "## Limitations"):  # fmt: skip
            self.assertIn(title, report)
        self.assertIn(f"Report     : {folder / 'report.md'}", stdout)
        self.assertEqual((folder / "summary.txt").read_text(), stdout[stdout.index("--- Comparison") :])
        if HAVE_MPL:
            for figure in ("eigen.png", "perambulators.png", "gen_perambulators.png"):
                self.assertTrue((folder / figure).is_file(), figure)
                self.assertIn(f"]({figure})", report)

    def test_noise(self):
        def noise(data):
            rng = np.random.default_rng(5)
            for key in ("links", "eigvecs", "genperamb"):
                data[key] = data[key] * (1 + 1e-13 * rng.normal(size=data[key].shape))
            data["perams"] = {t0: tau * (1 + 1e-13 * rng.normal(size=tau.shape)) for t0, tau in data["perams"].items()}
            data["eigenvalues"] = data["eigenvalues"] * (1 + 1e-14 * rng.normal(size=data["eigenvalues"].shape))
            data["eigvec_file_eigenvalues"] = data["eigenvalues"]
            data["residual"] = 3.501e-12

        status, stdout, verdicts = self.compare(noise)
        self.assertEqual(status, compare_jobs.EXIT_OK, stdout)
        self.assert_verdicts(verdicts, {"perambulators: job B vs job A": "NOISE", "spatial links": "NOISE",
                                        "eigenvectors: job B vs job A (||v_B - v_A||)": "NOISE",
                                        "tsrc 0 tsnk 3: job B vs job A": "NOISE", "final residuals": "NOISE"})  # fmt: skip

    def test_gamma4_left_in_the_perambulators(self):
        def bug(data):
            g4 = np.diag([1.0, 1.0, -1.0, -1.0])
            data["perams"] = {t0: np.einsum("tnkac,cb->tnkab", tau, g4) for t0, tau in data["perams"].items()}

        status, _, verdicts = self.compare(bug)
        self.assertEqual(status, compare_jobs.EXIT_DIFFERENCES)
        self.assert_verdicts(verdicts, {"perambulators: job B vs job A": "FAIL", "gamma5-hermiticity (job B)": "FAIL",
                                        "gamma5-hermiticity (job A)": "NOISE"})  # fmt: skip

    def test_transposed_links(self):
        def bug(data):
            data["links"] = np.swapaxes(data["links"], -1, -2).copy()

        status, _, verdicts = self.compare(bug)
        self.assertEqual(status, compare_jobs.EXIT_DIFFERENCES)
        # Both the plaquettes (the same links multiplied in another order) and the Laplacian see the transpose.
        self.assert_verdicts(verdicts, {"spatial links: job B vs job A": "FAIL", "plaquettes = log (job B)": "FAIL",
                                        "Laplacian eigen-equation (job B)": "FAIL",
                                        "Laplacian eigen-equation (job A)": "NOISE",
                                        "negative control: transposed links must fail (job B)": "FAIL"})  # fmt: skip

    def test_swapped_dirac_matrices(self):
        def bug(data):
            data["genperamb"] = data["genperamb"][::-1].copy()

        status, _, verdicts = self.compare(bug)
        self.assertEqual(status, compare_jobs.EXIT_DIFFERENCES)
        self.assert_verdicts(verdicts, {"tsrc 0 tsnk 3: job B vs job A": "FAIL", "worst (Dirac matrix": "FAIL",
                                        "three-point ratio": "FAIL"})  # fmt: skip

    def test_a_missing_record(self):
        def bug(data):
            data["perams"][3][2, 0, 1, 2, 3] = np.nan

        status, _, verdicts = self.compare(bug)
        self.assertEqual(status, compare_jobs.EXIT_DIFFERENCES)
        self.assert_verdicts(verdicts, {"perambulators: no missing records": "FAIL"})

    def test_another_input(self):
        status, stdout, verdicts = self.compare(kappa="0.13950")
        self.assertEqual(status, compare_jobs.EXIT_DIFFERENCES)
        self.assert_verdicts(verdicts, {"input XMLs": "SUSPECT", "perambulators: job B vs job A": "IDENTICAL"})
        report = (self.out / "comparison_1_2" / "report.md").read_text()
        self.assertIn("Kappa[1] = 0.13950", report)  # the differing line of the input is shown

    def test_a_job_of_the_binary_output(self):
        self.job("1", "20260101_100000", manifest_version=3)
        self.job("2", "20260102_100000")
        status, stdout, _ = self.main()
        self.assertEqual(status, compare_jobs.EXIT_OK, stdout)
        self.assert_verdicts(self.results("1", "2"), {
            "smeared gauge field: job B vs job A": "SKIPPED", "eigenvalue file = eigenvector file (job A)": "EXPECTED",
            "eigenvalue file = eigenvector file (job B)": "IDENTICAL", "Laplacian eigen-equation (job A)": "SKIPPED",
            "Laplacian eigen-equation (job B)": "NOISE", "perambulators: job B vs job A": "IDENTICAL"})  # fmt: skip


class CommandLineTest(ComparisonTestCase):
    def test_jobids_and_skip(self):
        self.job("11", "20260101_100000")
        self.job("12", "20260102_100000")
        self.job("13", "20260103_100000")
        status, _, _ = self.main("--jobids", "11", "13", "--skip", "gen_perambulators", "--skip", "logs")
        self.assertEqual(status, compare_jobs.EXIT_OK)
        data = json.loads((self.out / "comparison_11_13" / "results.json").read_text())
        self.assertEqual(sorted(data["sections"]), ["eigen", "gauge", "inputs", "perambulators"])
        self.assertEqual(data["skipped_sections"], ["logs", "gen_perambulators"])

    def test_manifests(self):
        a = self.job("21", "20260101_100000")
        b = self.job("22", "20260102_100000")
        status, _, _ = self.main("--manifests", str(a), str(b))
        self.assertEqual(status, compare_jobs.EXIT_OK)
        self.assertTrue((self.out / "comparison_21_22" / "report.md").is_file())  # job ids from slurm_job_id

    def test_jobs_that_cannot_be_compared(self):
        self.job("31", "20260101_100000")
        self.job("32", "20260102_100000", cfg=2000)
        status, _, stderr = self.main("--jobids", "31", "32")
        self.assertEqual(status, compare_jobs.EXIT_ERROR)
        self.assertIn("not runs of the same job: config 1000", stderr)
        self.run_logs.mkdir(exist_ok=True)
        (self.run_logs / "time_20260103_100000_jobid_33.log").write_text("Run log: checks_cfg1000  (job id 33)\n")
        status, _, stderr = self.main("--jobids", "31", "33")
        self.assertEqual(status, compare_jobs.EXIT_ERROR)
        self.assertIn("names no existing manifest", stderr)
        self.assertIn("the check did not run", stderr)  # every job type has an HDF5 check: no hint about the type
        status, _, stderr = self.main("--jobids", "31", "34")
        self.assertEqual(status, compare_jobs.EXIT_ERROR)
        self.assertIn("no run log of job 34", stderr)

    def test_a_job_id_must_be_a_job_id(self):
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            compare_jobs.parse_args(["--jobids", "1", "2; rm -rf /"])

    def test_help_works(self):
        with self.assertRaises(SystemExit) as caught, contextlib.redirect_stdout(io.StringIO()) as out:
            compare_jobs.parse_args(["--help"])
        self.assertEqual(caught.exception.code, 0)
        self.assertIn("--jobids OLD NEW", out.getvalue())


if __name__ == "__main__":
    # HDF5_USE_FILE_LOCKING: as compare_jobs.py sets it (h5py is already imported here, but the files are local).
    os.environ.setdefault("HDF5_USE_FILE_LOCKING", "FALSE")
    unittest.main()

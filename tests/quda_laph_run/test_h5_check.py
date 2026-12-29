#!/usr/bin/env python3
# /// script
# requires-python = ">=3.9"
# dependencies = [
#     "numpy",
#     "h5py",
# ]
# ///
"""Tests of the check of quda_laph's HDF5 files at the end of a job: scripts/h5_check.py, check_h5_files.py, the bash
helpers scripts/h5_check.sh and scripts/h5_conversion.sh (the compatibility layer for old jobs), and the record of
production files (scripts/production_data.py, format 2).

What is tested
--------------
  - check_unit() on small HDF5 files written the way quda_laph writes them (write_unit()): a complete file of each
    kind; a missing file (required: a failure; optional: "absent"); an incomplete file (a failure, except in testing
    mode); files that are not the expected ones (another layout_version, data set, shape, ensemble, config, source
    time, insertion times, Dirac matrices or q^2max; not HDF5 at all); a file of the earlier conversion (its
    converter_version is read as its layout_version); the size on disk of every file that exists (size_bytes);
  - run(): the summary (with the "Manifest   :" line the analysis reads, the size column of the file lines and the
    "Data       :" line of the total size per kind), the run log it is appended to, the exit codes, a manifest of
    another version or none at all;
  - the "Solves     :" line of run() (scripts/solver_log.py): the solves of the job's quda_laph log, the warning about
    those above the requested tolerance (in the summary, the run log and on stderr) that changes neither the exit
    code nor the record of production files, a log that cannot be read, no line for a job without perambulators;
  - the record of production files: written when every file is in order ("new" for the files of this job, by their
    slurm_job_id, "existing" for the others), not twice, not when a file failed (record_manifest() then records the
    good ones), a log of format 1 never appended to;
  - the command line of check_h5_files.py;
  - scripts/h5_check.sh with fake `module`, `srun` and `python3`, run like the end of a generated SLURM script with
    scripts/run_log.sh: the "H5 check      :" line of the run log's Result block (ok, failed, skipped, interrupted),
    the srun step, a failed module load;
  - scripts/h5_conversion.sh, as an old job script (workspace commit 6816368 or earlier) still in the queue calls it:
    the job keeps quda_laph's exit status, the run log explains, and the analysis is skipped.

The tests need numpy and h5py (the test venv has them); without them the file is skipped.

Usage (from the root of the repository; see wiki/Testing.md):
    ./run_checks.sh tests                                  # every test of the repository, in the test venv
    python3 -m unittest discover tests                     # the same, with any python3 that has numpy and h5py
    python3 tests/quda_laph_run/test_h5_check.py           # run this file's tests
"""

import contextlib
import io
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

# This file is tests/quda_laph_run/test_h5_check.py: the root of the repository is two levels up, and the code under
# test is in quda-laph-run/ at that root.
TESTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TESTS_DIR.parents[1]
RUN_PACKAGE_DIR = REPO_ROOT / "quda-laph-run"
sys.path.insert(0, str(RUN_PACKAGE_DIR))  # quda-laph-run/, for `from scripts import ...`

try:
    import h5py
    import numpy as np
except ImportError:  # the whole file is skipped below
    h5py = np = None

from scripts import devel_data, h5_check, h5_manifest, job_lookup  # noqa: E402  (import after the sys.path change above)

import check_h5_files  # noqa: E402  (quda-laph-run/check_h5_files.py, on sys.path above)

H5_CHECK_SH = RUN_PACKAGE_DIR / "scripts" / "h5_check.sh"
H5_CONVERSION_SH = RUN_PACKAGE_DIR / "scripts" / "h5_conversion.sh"
RUN_LOG_SH = RUN_PACKAGE_DIR / "scripts" / "run_log.sh"
PERAM_ANALYSIS_SH = RUN_PACKAGE_DIR / "scripts" / "peram_analysis.sh"

# A small lattice, so that every file is a few kilobytes: X = Y = Z = 2, T = 4, two LapH eigenvectors.
EXTENTS = [2, 2, 2, 4]
NEV = 2


def make_manifest(work: Path, testing_mode: bool = False, production_log=None) -> dict:
    """Return a manifest (version 4) of one gen_perams job on the small lattice, its files in `work`/data: the smeared
    gauge field, the eigenvectors, the eigenvalues (optional), two perambulator source times (12 optional, as the sink
    of a pair) and one generalized-perambulator pair (q^2max 1: 7 momenta)."""
    data = work / "data"
    units = [
        {"kind": "smeared_gauge_field", "output": str(data / "gauge.h5"), "required": True},
        {"kind": "eigenvectors", "output": str(data / "eigvecs.h5"), "required": True},
        {"kind": "eigenvalues", "output": str(data / "eigvals.h5"), "required": False},
        {"kind": "perambulators", "tsrc": 0, "output": str(data / "tsrc0" / "peram_tsrc0.h5"), "required": True},
        {"kind": "perambulators", "tsrc": 3, "output": str(data / "tsrc3" / "peram_tsrc3.h5"), "required": False},
        {"kind": "gen_perambulators", "tsrc": 0, "tsnk": 3, "output": str(data / "gen_tsrc0_tsnk3.h5"),
         "required": True, "ins_times": [0, 1, 2, 3], "gammas": ["gamma4", "gamma5"], "max_momentum_squared": 1},
    ]  # fmt: skip
    manifest = {
        "manifest_version": h5_manifest.MANIFEST_VERSION,
        "job_name": "gen_perams_cfg0007",
        "job_type": "gen_perams",
        "ensemble": "E1",
        "cfg": 7,
        "lattice_extents": list(EXTENTS),
        "nev": NEV,
        "cpu_precision": "double",
        "testing_mode": testing_mode,
        "quda_laph_log": str(work / "quda_laph.log"),
        "run_dir": str(work),
        "units": units,
    }
    if production_log:
        manifest["production_log"] = str(production_log)
    return manifest


def write_unit(unit: dict, manifest: dict, missing: int = 0, job_id: str = "777", **overrides) -> Path:
    """Write the HDF5 file of `unit` as quda_laph writes it (LaphH5Layout of tier3_io/laph_h5_layout.cc): its main
    data set (zeros, of the manifest's shape), and the attributes of the check - layout_version, ensemble, cfg, the
    times, the completeness, written_at, slurm_job_id - plus ins_times and gamma_names for a generalized perambulator.
    `missing` records are counted as missing. `overrides` replace attributes (a value None removes one) or, for the
    keys "dataset", "shape", "ins_times" and "gamma_names", the data sets."""
    path = Path(unit["output"])
    path.parent.mkdir(parents=True, exist_ok=True)
    kind = unit["kind"]
    shape = overrides.pop("shape", h5_manifest.output_shape(unit, manifest))
    dataset = overrides.pop("dataset", h5_check.DATASET_NAME[kind])
    attrs = {
        "format": "quda_laph HDF5 output (https://github.com/Tag-E/quda_laph/wiki/Output-files)",
        "layout_version": h5_check.EXPECTED_LAYOUT_VERSION[kind],
        "ensemble": manifest["ensemble"],
        "cfg": manifest["cfg"],
        "n_expected_records": 64,
        "n_missing_records": missing,
        "complete": missing == 0,
        "written_at": "2026-12-17T10:00:00",
        "slurm_job_id": job_id,
        "job_name": manifest["job_name"],
    }
    if kind in ("perambulators", "gen_perambulators"):
        attrs["src_time"] = unit["tsrc"]
    if kind == "gen_perambulators":
        attrs["snk_time"] = unit["tsnk"]
        attrs["max_momentum_squared"] = unit["max_momentum_squared"]
    ins_times = overrides.pop("ins_times", unit.get("ins_times"))
    gamma_names = overrides.pop("gamma_names", unit.get("gammas"))
    attrs.update(overrides)
    dtype = "<f8" if kind == "eigenvalues" else "<c16"
    with h5py.File(path, "w") as handle:
        handle.create_dataset(dataset, shape=tuple(shape), dtype=dtype)
        for key, value in attrs.items():
            if value is not None:
                handle.attrs[key] = value
        if kind == "gen_perambulators":
            handle.create_dataset("ins_times", data=np.asarray(ins_times, dtype=np.int64))
            # Variable-length UTF-8 strings, as h5py writes a list of str (and quda_laph's h5py-compatible types).
            handle.create_dataset("gamma_names", data=gamma_names, dtype=h5py.string_dtype())
    return path


@unittest.skipUnless(h5py, "needs numpy and h5py")
class CheckTestCase(unittest.TestCase):
    """A temporary folder with a manifest; helpers to write its files and to run the check."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.manifest = make_manifest(self.tmp)
        self.units = {(u["kind"], u.get("tsrc")): u for u in self.manifest["units"]}

    def tearDown(self):
        self._tmp.cleanup()

    def unit(self, kind: str, tsrc=None) -> dict:
        """The unit of `kind` (and source time `tsrc`) of the manifest."""
        return self.units[(kind, tsrc)]

    def write_all(self, skip=(), **overrides) -> None:
        """Write the file of every unit except those of the kinds in `skip`; `overrides` go to every write_unit()."""
        for unit in self.manifest["units"]:
            if unit["kind"] not in skip:
                write_unit(unit, self.manifest, **overrides)

    def save_manifest(self) -> Path:
        """Write the manifest as the job script does (its JSON text) and return its path."""
        path = self.tmp / "h5_check" / "manifest.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(h5_manifest.to_json(self.manifest))
        return path

    def run_check(self, run_log=None):
        """Run h5_check.run() on the saved manifest; return (exit code, stdout, stderr)."""
        path = self.save_manifest()
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = h5_check.run(str(path), run_log=str(run_log) if run_log else None)
        return code, stdout.getvalue(), stderr.getvalue()

    def check(self, unit: dict) -> "h5_check.UnitResult":
        """check_unit() of one unit."""
        return h5_check.check_unit(unit, self.manifest, h5py)


class CheckUnitTest(CheckTestCase):
    """check_unit() on files of every kind, and on files that are not what the unit expects."""

    def test_complete_files_of_every_kind_are_ok(self):
        self.write_all()
        for unit in self.manifest["units"]:
            with self.subTest(kind=unit["kind"], tsrc=unit.get("tsrc")):
                result = self.check(unit)
                self.assertEqual((result.status, result.failed, result.message), ("ok", False, ""))

    def test_missing_files(self):
        # A required file that is not there fails; an optional one is "absent", with the reason.
        self.assertEqual(self.check(self.unit("perambulators", 0)).status, "missing")
        self.assertTrue(self.check(self.unit("perambulators", 0)).failed)
        for kind, tsrc, reason in (("eigenvalues", None, "only when it computes the eigenvectors"),
                                   ("perambulators", 3, "only when quda_laph inverts the sink leg")):  # fmt: skip
            with self.subTest(kind=kind):
                result = self.check(self.unit(kind, tsrc))
                self.assertEqual((result.status, result.failed), ("absent", False))
                self.assertIn(reason, result.message)

    def test_incomplete_files_fail_except_in_testing_mode(self):
        unit = self.unit("perambulators", 0)
        write_unit(unit, self.manifest, missing=5)
        result = self.check(unit)
        self.assertEqual((result.status, result.failed), ("incomplete", True))
        self.assertIn("5 of 64 records missing (NaN in the file) - rerun the job to complete it", result.message)
        self.manifest["testing_mode"] = True  # testing mode computes subsets: reported, not a failure
        result = self.check(unit)
        self.assertEqual((result.status, result.failed), ("incomplete", False))
        self.assertIn("testing mode", result.message)

    def test_files_that_are_not_the_expected_ones(self):
        gen = self.unit("gen_perambulators", 0)
        peram = self.unit("perambulators", 0)
        cases = [
            (peram, {"layout_version": 1}, "layout_version is 1, a perambulators file has 2"),
            (peram, {"layout_version": None}, "layout_version is None"),
            (peram, {"dataset": "perambulator"}, "it has no data set peram"),
            (peram, {"shape": (4, 2, 2, 4, 2)}, "has the shape (4, 2, 2, 4, 2), expected (4, 2, 2, 4, 4)"),
            (peram, {"cfg": 8}, "its attribute cfg is '8', expected '7'"),
            (peram, {"ensemble": "E2"}, "its attribute ensemble is 'E2'"),
            (peram, {"src_time": 1}, "its attribute src_time is '1', expected '0'"),
            (peram, {"complete": None}, "it has no attribute complete"),
            (gen, {"snk_time": 2}, "its attribute snk_time is '2', expected '3'"),
            (gen, {"max_momentum_squared": 0}, "its attribute max_momentum_squared is '0', expected '1'"),
            (gen, {"ins_times": [0, 1, 2, 5]}, "its insertion times (data set ins_times) are [0, 1, 2, 5]"),
            (gen, {"gamma_names": ["gamma4", "gamma3"]}, "its Dirac matrices (data set gamma_names) are"),
        ]
        for unit, overrides, fragment in cases:
            with self.subTest(overrides=overrides):
                write_unit(unit, self.manifest, **overrides)
                result = self.check(unit)
                self.assertEqual((result.status, result.failed), ("invalid", True))
                self.assertIn(fragment, result.message)

    def test_a_file_that_is_not_hdf5(self):
        unit = self.unit("eigenvectors")
        Path(unit["output"]).parent.mkdir(parents=True)
        Path(unit["output"]).write_bytes(b"binary IOMap data, not HDF5")
        result = self.check(unit)
        self.assertEqual((result.status, result.failed), ("invalid", True))
        self.assertIn("cannot read it", result.message)

    def test_a_file_of_the_earlier_conversion_is_accepted(self):
        # quda_laph reads and completes the files of the earlier conversion (the same layout): their version is in
        # converter_version, which the check reads in place of layout_version.
        unit = self.unit("eigenvectors")
        write_unit(unit, self.manifest, layout_version=None, converter_version=2, written_at=None,
                   converted_at="2026-06-01T12:00:00")  # fmt: skip
        self.assertEqual(self.check(unit).status, "ok")

    def test_the_size_on_disk_of_every_file_that_exists(self):
        # size_bytes is the file's size on disk, whatever its status (ok, incomplete, invalid, not HDF5 at all); a
        # file that does not exist (missing or absent) has none.
        peram, gen = self.unit("perambulators", 0), self.unit("gen_perambulators", 0)
        eigvecs = self.unit("eigenvectors")
        write_unit(peram, self.manifest, missing=5)  # incomplete
        write_unit(gen, self.manifest, snk_time=2)  # invalid
        Path(eigvecs["output"]).write_bytes(b"not HDF5")  # invalid, cannot be read
        write_unit(self.unit("smeared_gauge_field"), self.manifest)  # ok
        for kind, tsrc, status in (("perambulators", 0, "incomplete"), ("gen_perambulators", 0, "invalid"),
                                   ("eigenvectors", None, "invalid"), ("smeared_gauge_field", None, "ok")):  # fmt: skip
            with self.subTest(kind=kind):
                unit = self.unit(kind, tsrc)
                result = self.check(unit)
                self.assertEqual(result.status, status)
                self.assertEqual(result.size_bytes, os.path.getsize(unit["output"]))
                self.assertGreater(result.size_bytes, 0)
        for kind, tsrc, status in (("eigenvalues", None, "absent"), ("perambulators", 3, "absent")):
            with self.subTest(kind=kind, tsrc=tsrc):
                result = self.check(self.unit(kind, tsrc))
                self.assertEqual((result.status, result.size_bytes), (status, None))
        os.remove(peram["output"])
        self.assertEqual((self.check(peram).status, self.check(peram).size_bytes), ("missing", None))

    def test_the_layout_versions_are_quda_laphs(self):
        # LaphH5Layout::layoutVersion: 1 for the smeared gauge field (no converted form), 2 for eigenvectors,
        # eigenvalues and perambulators, 3 for generalized perambulators (the momenta of the current).
        self.assertEqual(h5_check.EXPECTED_LAYOUT_VERSION, {"smeared_gauge_field": 1, "eigenvectors": 2,
                                                            "eigenvalues": 2, "perambulators": 2,
                                                            "gen_perambulators": 3})  # fmt: skip
        self.assertEqual(set(h5_check.DATASET_NAME), set(h5_manifest.KINDS))


class RunTest(CheckTestCase):
    """h5_check.run(): the summary, the run log and the exit codes."""

    def test_every_file_in_order(self):
        self.write_all(skip=("eigenvalues",))
        os.remove(self.unit("perambulators", 3)["output"])  # an optional one may be absent
        run_log = self.tmp / "run.log"
        run_log.write_text("header\n")
        code, stdout, _ = self.run_check(run_log)
        self.assertEqual(code, h5_check.EXIT_OK)
        self.assertIn("--- H5 check (wiki/HDF5-files.md) ---", stdout)
        self.assertIn(f"Manifest   : {self.tmp / 'h5_check' / 'manifest.json'}\n", stdout)
        self.assertIn("Files      : 4 ok, 2 absent\n", stdout)
        self.assertIn("  absent     eigenvalues (optional)", stdout)
        self.assertIn("  ok         gen_perambulators tsrc 0 tsnk 3", stdout)
        self.assertTrue(stdout.endswith("Status     : ok\n"))
        # The same summary is appended to the run log, where analyze_perambulators.py --jobid finds the manifest.
        self.assertEqual(run_log.read_text(), "header\n" + stdout)
        self.assertEqual(job_lookup.manifest_of_run_log(run_log), self.tmp / "h5_check" / "manifest.json")

    def test_the_sizes_of_the_files(self):
        # Every file line has the file's size on disk between its label and its path: right-aligned to the widest
        # size and two spaces before the path, blank for a file that does not exist (so the paths stay aligned). The
        # "Data       :" line, just before "Solves     :" (here: the test writes no quda_laph log) and "Status     :",
        # has the total and the size per kind, in the order of h5_manifest.KINDS (the absent eigenvalues are left out).
        self.write_all(skip=("eigenvalues",))
        os.remove(self.unit("perambulators", 3)["output"])
        _, stdout, _ = self.run_check()
        fmt = devel_data.format_size
        on_disk = [unit for unit in self.manifest["units"] if os.path.exists(unit["output"])]
        width = max(len(fmt(os.path.getsize(unit["output"]))) for unit in on_disk)
        for unit in self.manifest["units"]:
            with self.subTest(unit=h5_manifest.unit_label(unit)):
                size = fmt(os.path.getsize(unit["output"])) if unit in on_disk else ""
                self.assertIn(f" {size:>{width}}  {unit['output']}", stdout)
        per_kind = {}
        for unit in on_disk:
            per_kind[unit["kind"]] = per_kind.get(unit["kind"], 0) + os.path.getsize(unit["output"])
        total = sum(per_kind.values())
        kinds = ("smeared_gauge_field", "eigenvectors", "perambulators", "gen_perambulators")
        expected = (f"Data       : {fmt(total)} in {len(on_disk)} file(s) ("
                    + ", ".join(f"{kind} {fmt(per_kind[kind])}" for kind in kinds) + ")\n")  # fmt: skip
        self.assertIn(expected + "Solves     : not checked - cannot read the quda_laph log", stdout)
        self.assertTrue(stdout.endswith("\nStatus     : ok\n"), stdout)

    def test_the_sizes_when_no_file_exists(self):
        # Nothing on disk: no line has a size, and the "Data       :" line counts nothing.
        _, stdout, _ = self.run_check()
        self.assertIn("Data       : 0 B in 0 file(s)\n", stdout)
        for line in stdout.splitlines():
            if line.startswith("  "):  # a file line: status, label (letters, digits of the times), path
                self.assertNotRegex(line, r"\d+(\.\d+)? (B|kB|MB|GB|TB) ")

    def test_a_failed_file_fails_the_check(self):
        self.write_all(skip=("smeared_gauge_field",))
        code, stdout, _ = self.run_check()
        self.assertEqual(code, h5_check.EXIT_UNITS_FAILED)
        self.assertIn("  FAILED     smeared_gauge_field", stdout)
        self.assertIn("the file does not exist", stdout)
        self.assertIn("Status     : FAILED (1 file(s))", stdout)

    def test_the_check_cannot_run(self):
        # No manifest, and a manifest of the earlier conversion (version 3): exit code 2, with the reason in the run
        # log.
        run_log = self.tmp / "run.log"
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            code = h5_check.run(str(self.tmp / "nothing.json"), run_log=str(run_log))
        self.assertEqual(code, h5_check.EXIT_ERROR)
        self.assertIn("Status     : FAILED - cannot read the manifest", run_log.read_text())
        self.manifest["manifest_version"] = 3
        code, _, stderr = self.run_check()
        self.assertEqual(code, h5_check.EXIT_ERROR)
        self.assertIn("a manifest of version 3, this check reads version 4", stderr)
        self.assertIn("convert_to_h5.py of workspace commit 6816368", stderr)

    def test_the_command_line(self):
        self.write_all()
        path = self.save_manifest()
        with contextlib.redirect_stdout(io.StringIO()) as stdout:
            # An empty --run-log (what the job script passes without a run log) means none.
            self.assertEqual(check_h5_files.main(["run", "--manifest", str(path), "--run-log", ""]), 0)
        self.assertIn("Status     : ok", stdout.getvalue())
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as raised:
            check_h5_files.main(["run"])  # --manifest is required
        self.assertEqual(raised.exception.code, 2)
        result = subprocess.run([sys.executable, str(RUN_PACKAGE_DIR / "check_h5_files.py"), "--help"],
                                capture_output=True, text=True)  # fmt: skip
        self.assertEqual(result.returncode, 0)
        self.assertIn("Check the HDF5 files that one quda_laph job wrote", result.stdout)


def quda_laph_log(*residuals: str, tolerance: str = "1e-10") -> str:
    """The lines of a quda_laph log that the scan of the solves reads (scripts/solver_log.py, tested in
    test_solver_log.py): the "Inverter Info:" block of a perambulator task with its <Tolerance>, and one batch of the
    multi-source solver with a " Residual for src %d = %g" line per solve."""
    lines = [" *     Task LAPH_GENER_PERAMBULATORS     *", "", "Inverter Info:", "<InverterInfo>",
             "  <Name>GCR</Name>", f"  <Tolerance>{tolerance}</Tolerance>", "</InverterInfo>",
             "Inversions done:  number of iterations = 37"]  # fmt: skip
    lines += [f" Residual for src {index} = {value}" for index, value in enumerate(residuals)]
    return "\n".join(lines) + "\n"


class SolvesTest(CheckTestCase):
    """The "Solves     :" line of run(): the solves of the job's quda_laph log, a warning that never fails the check."""

    def write_log(self, text: str) -> Path:
        """Write the job's quda_laph log (the manifest's quda_laph_log) and return its path."""
        path = Path(self.manifest["quda_laph_log"])
        path.write_text(text)
        return path

    def test_every_solve_within_the_tolerance(self):
        self.write_all()
        self.write_log(quda_laph_log("5e-11", "9.9e-11"))
        run_log = self.tmp / "run.log"
        code, stdout, stderr = self.run_check(run_log)
        self.assertEqual(code, h5_check.EXIT_OK)
        line = "Solves     : 2, all within the requested tolerance 1e-10 (largest residual 9.9e-11)"
        # After the "Data       :" line, before the "Status     :" of the files; in the run log too; no warning.
        last = stdout.splitlines()[-3:]
        self.assertTrue(last[0].startswith("Data       : "), stdout)
        self.assertEqual(last[1:], [line, "Status     : ok"])
        self.assertIn(line + "\n", run_log.read_text())
        self.assertNotIn("Warning", stderr)

    def test_solves_above_the_tolerance_only_warn(self):
        self.write_all()
        log = self.write_log(quda_laph_log("5e-11", "3.3e-08"))
        run_log = self.tmp / "run.log"
        code, stdout, stderr = self.run_check(run_log)
        # The files are in order, so the check passes: the warning is the user's to judge.
        self.assertEqual(code, h5_check.EXIT_OK)
        self.assertTrue(stdout.endswith("Status     : ok\n"), stdout)
        warning = ("Solves     : WARNING - 1 of 2 ended above the requested tolerance 1e-10 (largest residual 3.3e-08, "
                   "first at line 10 of the quda_laph log) - see wiki/HDF5-files.md#solves-above-the-tolerance\n")  # fmt: skip
        self.assertIn(warning, stdout)
        self.assertIn(warning, run_log.read_text())
        self.assertIn(f"Warning: 1 of 2 solves in the quda_laph log {log} ended above the requested tolerance", stderr)
        # A failed file fails the check as before, whatever the solves.
        os.remove(self.unit("smeared_gauge_field")["output"])
        code, stdout, _ = self.run_check()
        self.assertEqual(code, h5_check.EXIT_UNITS_FAILED)
        self.assertIn(warning, stdout)

    def test_a_log_that_cannot_be_read(self):
        # The fixture writes no quda_laph log: the solves are not checked, and the check is not affected.
        self.write_all()
        code, stdout, stderr = self.run_check()
        self.assertEqual(code, h5_check.EXIT_OK)
        self.assertIn(f"Solves     : not checked - cannot read the quda_laph log {self.manifest['quda_laph_log']}: ",
                      stdout)  # fmt: skip
        self.assertNotIn("Warning", stderr)

    def test_no_line_for_a_job_that_solves_nothing(self):
        # An eigvecs job: no (generalized) perambulator file in its manifest, so no solves to look for.
        self.manifest["job_type"] = "eigvecs"
        self.manifest["units"] = [u for u in self.manifest["units"] if u["kind"] not in h5_manifest.COMPUTED_KINDS]
        self.write_all()
        self.write_log(quda_laph_log("3.3e-08"))
        code, stdout, _ = self.run_check()
        self.assertEqual(code, h5_check.EXIT_OK)
        self.assertNotIn("Solves", stdout)

    def test_job_solves(self):
        # The line's text for each case, without the files.
        self.assertEqual(h5_check.job_solves({"units": [{"kind": "eigenvectors"}]}), ("", None))
        text, scan = h5_check.job_solves({"units": [{"kind": "perambulators"}]})
        self.assertEqual((text, scan), ("not checked - the manifest names no quda_laph log", None))
        self.write_log(quda_laph_log("5e-11"))
        text, scan = h5_check.job_solves(self.manifest)
        self.assertEqual(scan.solves, 1)
        self.assertEqual(text, scan.summary())


class ProductionRecordTest(CheckTestCase):
    """The record of a production job's files in production_data.csv (format 2)."""

    def setUp(self):
        super().setUp()
        # No SLURM job, whatever the shell that runs the tests has set: the tests set SLURM_JOB_ID where they need it.
        patcher = mock.patch.dict(os.environ)
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop("SLURM_JOB_ID", None)
        self.log = self.tmp / "production_data.csv"
        self.manifest = make_manifest(self.tmp, production_log=self.log)
        self.units = {(u["kind"], u.get("tsrc")): u for u in self.manifest["units"]}

    def rows(self) -> list:
        """The data rows of the log, as dicts."""
        lines = [line for line in self.log.read_text().splitlines() if not line.startswith("#")]
        header = lines[0].split(",")
        return [dict(zip(header, line.split(","))) for line in lines[1:]]

    def test_files_in_order_are_recorded_once(self):
        self.write_all()
        # The eigenvectors were written by an earlier job (another slurm_job_id): "existing"; the others "new".
        write_unit(self.unit("eigenvectors"), self.manifest, job_id="555")
        with mock_job_id("777"):
            code, stdout, _ = self.run_check()
        self.assertEqual(code, 0)
        self.assertIn(f"Production : recorded in {self.log}: 5 new, 0 replaced, 1 existing (0 already recorded)",
                      stdout)  # fmt: skip
        rows = {row["kind"] + str(row["tsrc"]): row for row in self.rows()}
        self.assertEqual(rows["eigenvectors"]["status"], "existing")
        self.assertEqual(rows["perambulators0"]["status"], "new")
        self.assertEqual(rows["gen_perambulators0"]["shape"], "2x7x4x2x2x4x4")
        self.assertEqual(rows["gen_perambulators0"]["written_at"], "2026-12-17T10:00:00")
        self.assertEqual(rows["gen_perambulators0"]["layout_version"], "3")
        self.assertEqual(rows["smeared_gauge_field"]["dataset"], "gauge")
        self.assertIn("# format: 2", self.log.read_text())
        self.assertNotIn("signature", self.log.read_text().splitlines()[-7])  # the header row
        # The same files again: already recorded, no row.
        with mock_job_id("777"):
            _, stdout, _ = self.run_check()
        self.assertIn("0 new, 0 replaced, 0 existing (6 already recorded)", stdout)
        # quda_laph completes a file again (a later write): "replaced".
        write_unit(self.unit("perambulators", 0), self.manifest, written_at="2026-12-18T09:00:00", job_id="888")
        with mock_job_id("888"):
            _, stdout, _ = self.run_check()
        self.assertIn("0 new, 1 replaced, 0 existing (5 already recorded)", stdout)

    def test_solves_above_the_tolerance_do_not_stop_the_record(self):
        # The record is of files in order; the warning about the solves stands in the summary next to it.
        self.write_all()
        Path(self.manifest["quda_laph_log"]).write_text(quda_laph_log("3.3e-08"))
        with mock_job_id("777"):
            code, stdout, _ = self.run_check()
        self.assertEqual(code, 0)
        self.assertIn("Solves     : WARNING - 1 of 1 ended above the requested tolerance 1e-10", stdout)
        self.assertIn(f"Production : recorded in {self.log}: 6 new", stdout)
        self.assertEqual(len(self.rows()), 6)

    def test_nothing_is_recorded_when_a_file_failed(self):
        self.write_all()
        write_unit(self.unit("perambulators", 0), self.manifest, missing=3)
        code, stdout, _ = self.run_check()
        self.assertEqual(code, 1)
        self.assertIn(f"Production : not recorded in {self.log}: some files are not in order", stdout)
        self.assertFalse(self.log.exists())
        # `record` records the files that are in order (by hand, outside SLURM: "existing", no job of its own wrote
        # them), and its exit status says that one is not.
        path = self.save_manifest()
        with contextlib.redirect_stdout(io.StringIO()) as stdout:
            self.assertEqual(check_h5_files.main(["record", "--manifest", str(path)]), 1)
        self.assertIn("0 new, 0 replaced, 5 existing", stdout.getvalue())
        recorded = {row["path"] for row in self.rows()}
        self.assertNotIn(self.unit("perambulators", 0)["output"], recorded)
        self.assertIn(self.unit("perambulators", 3)["output"], recorded)

    def test_a_log_of_format_1_is_not_appended_to(self):
        self.log.write_text("# format: 1\nfile_name,converted_at,signature\n")
        self.write_all()
        code, stdout, _ = self.run_check()
        self.assertEqual(code, 0)  # recording never changes the exit status
        self.assertIn("NOT recorded in", stdout)
        self.assertIn("it is of format 1, this code writes format 2: move it aside", stdout)
        self.assertEqual(self.log.read_text(), "# format: 1\nfile_name,converted_at,signature\n")

    def test_record_needs_a_log(self):
        self.manifest = make_manifest(self.tmp)  # not a production job: no production_log
        path = self.save_manifest()
        with contextlib.redirect_stderr(io.StringIO()) as stderr:
            self.assertEqual(h5_check.record_manifest(str(path)), h5_check.EXIT_ERROR)
        self.assertIn("names no production log", stderr.getvalue())


@contextlib.contextmanager
def mock_job_id(job_id: str):
    """Set SLURM_JOB_ID for the duration of the `with` block (the check compares it with the files' slurm_job_id)."""
    old = os.environ.get("SLURM_JOB_ID")
    os.environ["SLURM_JOB_ID"] = job_id
    try:
        yield
    finally:
        if old is None:
            del os.environ["SLURM_JOB_ID"]
        else:
            os.environ["SLURM_JOB_ID"] = old


@unittest.skipUnless(h5py, "needs numpy and h5py")
class HelperScriptTest(unittest.TestCase):
    """scripts/h5_check.sh and scripts/h5_conversion.sh, sourced like the generated SLURM scripts do, with
    scripts/run_log.sh writing the run log, and fake `module`, `srun`, `sacct` and `python3` on PATH."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.bin = self.tmp / "fake bin"
        self.bin.mkdir()
        fakes = {
            # srun records its options and runs the command (one task).
            "srun": '#!/bin/bash\necho "$*" >> "$(dirname "$0")/srun_calls"\n'
                    'while [[ $1 == --* ]]; do shift; done\nexec "$@"\n',
            # python3 = this test's interpreter (which has numpy and h5py), as `module load` would provide it.
            "python3": f'#!/bin/bash\nexec "{sys.executable}" "$@"\n',
            "sacct": "#!/bin/bash\necho 'fake sacct output'\n",
        }  # fmt: skip
        for name, text in fakes.items():
            (self.bin / name).write_text(text)
            os.chmod(self.bin / name, 0o755)
        self.manifest = make_manifest(self.tmp)
        for unit in self.manifest["units"]:
            write_unit(unit, self.manifest)
        self.manifest_path = self.tmp / "work dir" / "manifest.json"
        self.manifest_path.parent.mkdir()
        self.manifest_path.write_text(h5_manifest.to_json(self.manifest))
        self.run_log_stub = self.tmp / "logs" / "cfg7"

    def tearDown(self):
        self._tmp.cleanup()

    def run_job(self, body: list, srun_exit: int = 0, module_status: int = 0):
        """Run the end of a generated SLURM script (run log, quda_laph's timing, `body`, exit status); return the
        completed process and the text of the run log."""
        lines = [
            # The module function of Lmod, replaced by one that prints its arguments and returns module_status.
            f'module() {{ echo "module $*" >> "{self.bin}/module_calls"; return {module_status}; }}',
            f"RUN_LOGS_DIR='{self.tmp / 'run_logs'}'",
            f"RUN_LOG_STUB='{self.run_log_stub}'",
            f"source '{RUN_LOG_SH}'",
            'init_run_log "$RUN_LOGS_DIR"',
            "QUDA_LAPH_START_EPOCH=$(date +%s)",
            f"SRUN_EXIT={srun_exit}",
            "QUDA_LAPH_SECONDS=7",
            "H5_MODULES=(Python SciPy-bundle h5py)",
            *body,
            "JOB_EXIT=$SRUN_EXIT",
            "if [[ $JOB_EXIT -eq 0 && $H5_STATUS != ok ]]; then JOB_EXIT=$H5_EXIT; fi",
            "exit $JOB_EXIT",
        ]
        env = dict(os.environ, PATH=f"{self.bin}:{os.environ['PATH']}", SLURM_JOB_ID="777")
        env.pop("QUDA_LAPH_RUN_ANALYZE", None)
        result = subprocess.run(["bash", "-c", "\n".join(lines)], capture_output=True, text=True, env=env)
        (run_log,) = self.run_log_stub.parent.glob("cfg7_time_*_jobid_777.log")
        return result, run_log.read_text()

    def check_lines(self) -> list:
        """The lines of a new job script that check the HDF5 files (jinja_templates/slurm_job.sh.jinja)."""
        return [
            f"source '{H5_CHECK_SH}'",
            "if [[ $SRUN_EXIT -eq 0 ]]; then",
            f"    run_h5_check '{RUN_PACKAGE_DIR / 'check_h5_files.py'}' '{self.manifest_path}' \"${{H5_MODULES[@]}}\"",
            "else",
            '    skip_h5_check "$SRUN_EXIT"',
            "fi",
        ]

    def test_the_check_runs_as_an_srun_step(self):
        result, run_log = self.run_job(self.check_lines())
        self.assertEqual(result.returncode, 0, result.stderr + run_log)
        self.assertIn("module load Python SciPy-bundle h5py", (self.bin / "module_calls").read_text())
        (call,) = (self.bin / "srun_calls").read_text().splitlines()
        self.assertTrue(call.startswith("--nodes=1 --ntasks=1 --wait=0 --kill-on-bad-exit=0 python3 -B "), call)
        self.assertIn("--- H5 check (wiki/HDF5-files.md) ---", run_log)
        self.assertIn(f"Manifest   : {self.manifest_path}", run_log)
        self.assertIn("  quda_laph     : 7s (srun exit code 0)\n", run_log)
        self.assertRegex(run_log, r"  H5 check      : \d+s \(ok\)\n")
        self.assertIn("Status    : success (exit code 0)", run_log)
        self.assertIn("H5 CHECK START", result.stdout)

    def test_a_failed_check_fails_the_job(self):
        os.remove(self.manifest["units"][0]["output"])  # the smeared gauge field (required)
        result, run_log = self.run_job(self.check_lines())
        self.assertEqual(result.returncode, h5_check.EXIT_UNITS_FAILED)
        self.assertIn("Status     : FAILED (1 file(s))", run_log)
        self.assertIn("(FAILED, exit code 1 - see the H5 check block above)", run_log)
        self.assertIn("Status    : failed (exit code 1)", run_log)
        self.assertIn("Check again with:", result.stderr)

    def test_failed_module_load_fails_the_job(self):
        result, run_log = self.run_job(self.check_lines(), module_status=1)
        self.assertEqual(result.returncode, 3)
        self.assertIn("could not load the modules 'Python SciPy-bundle h5py'", run_log)
        self.assertIn("Rerun      : module load Python SciPy-bundle h5py && python3 ", run_log)
        self.assertIn("Status    : failed (exit code 3)", run_log)

    def test_failed_quda_laph_skips_the_check(self):
        result, run_log = self.run_job(self.check_lines(), srun_exit=5)
        self.assertEqual(result.returncode, 5)
        self.assertIn("  H5 check      : skipped (quda_laph failed)\n", run_log)
        self.assertFalse((self.bin / "module_calls").exists())

    def test_interrupted_check(self):
        # The walltime ends the job during the check: H5_STATUS is still "running" when the EXIT trap fires.
        _, run_log = self.run_job(["H5_STEP=check", "H5_STATUS=running", "H5_START_EPOCH=$(date +%s)", "exit 143"])
        self.assertRegex(run_log, r"H5 check      : interrupted after \d+s \(the job ended during the check\)")

    def test_an_old_job_still_in_the_queue(self):
        # A job script of workspace commit 6816368 or earlier: it calls the conversion, which no longer exists. The
        # job ends with quda_laph's exit status, the run log says what happened (with the command that converts
        # binary files of a build of that time), and the analysis it then calls is skipped.
        manifest = self.tmp / "old work" / "manifest.json"
        lines = [
            f"source '{H5_CONVERSION_SH}'",
            "if [[ $SRUN_EXIT -eq 0 ]]; then",
            f"    run_h5_conversion /repo/quda-laph-run/convert_to_h5.py '{manifest}' 16 \"${{H5_MODULES[@]}}\"",
            "else",
            '    skip_h5_conversion "$SRUN_EXIT"',
            "fi",
            f"source '{PERAM_ANALYSIS_SH}'",
            f"QUDA_LAPH_RUN_ANALYZE=1 run_perambulator_analysis /repo/analyze.py '{manifest}' /repo/out",
        ]
        result, run_log = self.run_job(lines)
        self.assertEqual(result.returncode, 0, result.stderr + run_log)
        self.assertIn("--- H5 conversion (wiki/HDF5-files.md) ---", run_log)
        self.assertIn("the conversion was removed from the workspace after commit 6816368", run_log)
        self.assertIn("python3 <checkout>/quda-laph-run/convert_to_h5.py run --manifest", run_log)
        self.assertIn("  H5 conversion : not run (removed from the workspace", run_log)
        self.assertIn("Perambulator analysis skipped: the job's HDF5 conversion was removed", result.stdout)
        self.assertNotIn("Analysis      :", run_log)
        self.assertIn("Status    : success (exit code 0)", run_log)
        self.assertFalse((self.bin / "module_calls").exists())  # nothing was loaded or run
        # quda_laph failed: skipped, as before.
        result, run_log = self.run_job(lines, srun_exit=4)
        self.assertEqual(result.returncode, 4)
        self.assertIn("  H5 conversion : skipped (quda_laph failed)\n", run_log)


if __name__ == "__main__":
    unittest.main()

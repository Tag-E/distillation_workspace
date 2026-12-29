"""Tests of the scan of quda_laph logs for solves above the requested tolerance: scripts/solver_log.py, and its use on
request, h5_check.solve_report() and `check_h5_files.py solves`.

What is tested
--------------
  - solver_log.scan() on logs written line by line as quda_laph prints them (the format strings of
    perambulator_handler.cc and task_quark_perambulators.cc): the multi-source and the single-source residual lines;
    the tolerance of the "Inverter Info:" block, including the defaults that quda_laph fills in and the nested
    <Tolerance> of a multigrid solver's deflation, which must not be taken; several tasks with their own tolerances;
    residuals that are not numbers; a log without solves; residuals with no tolerance before them; a broken block; a
    log cut short; lines that only look like residual lines (QUDA's own summary among them); a log that does not exist;
  - SolveScan.summary(): the text of the "Solves     :" line of the HDF5 check;
  - solve_report() and the subcommand `solves`: logs named, logs of manifests (of any version), the logs of the
    production runs that succeeded or are merged (and not those of failures or eigvecs jobs, each log once), the exit
    statuses, the messages of a record or manifest that cannot be read;
  - that the subcommand needs only the standard library (no numpy, no h5py), and that h5_check.SOLVING_JOB_TYPES are
    the perambulator job types of schema.JOB_TYPES.

The scan itself is tested in the HDF5 check of a job (h5_check.run()) by tests/quda_laph_run/test_h5_check.py. Only the
standard library is needed here, except for the comparison with schema.JOB_TYPES (pyyaml).

Usage (from the root of the repository; see wiki/Testing.md):
    ./run_checks.sh tests                                  # every test of the repository, in the test venv
    python3 tests/quda_laph_run/test_solver_log.py         # run this file's tests
"""

import contextlib
import io
import json
import math
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
RUN_PACKAGE_DIR = REPO_ROOT / "quda-laph-run"
sys.path.insert(0, str(RUN_PACKAGE_DIR))  # quda-laph-run/, for `from scripts import ...`

from scripts import h5_check, production_runs, solver_log  # noqa: E402  (import after the sys.path change above)

import check_h5_files  # noqa: E402  (quda-laph-run/check_h5_files.py, on sys.path above)

try:
    from scripts import schema  # needs pyyaml, which the test venv has
except ImportError:
    schema = None

NOW = datetime(2026, 12, 29, 12, 0, 0)


# =================================================================================================================
# Logs as quda_laph writes them
# =================================================================================================================


def inverter_info(name: str = "GCR", tolerance="1e-10", deflation_tolerance=None) -> str:
    """The "Inverter Info:" block of a perambulator task: printLaph("\\nInverter Info:\\n" + invinfo.output()), the
    XML one tag per line. `tolerance` None leaves out <Tolerance> (quda_laph always writes it; tested as unreadable).
    `deflation_tolerance` adds a multigrid level with a <TRLMDeflation> that has its own <Tolerance>."""
    lines = ["", "Inverter Info:", "<InverterInfo>", f"  <Name>{name}</Name>"]
    if tolerance is not None:
        lines.append(f"  <Tolerance>{tolerance}</Tolerance>")
    lines.append("  <MaxIterations>500</MaxIterations>")
    if deflation_tolerance is not None:
        lines += ["  <Multigrid>", "    <NumLevels>2</NumLevels>", "    <Level1>",
                  "      <CoarseSolverTolerance>0.25</CoarseSolverTolerance>", "      <TRLMDeflation>",
                  f"        <Tolerance>{deflation_tolerance}</Tolerance>", "        <NumVectors>64</NumVectors>",
                  "      </TRLMDeflation>", "    </Level1>", "  </Multigrid>"]  # fmt: skip
    lines += ["</InverterInfo>", "All spin components used"]
    return "\n".join(lines) + "\n"


def multi_source_batch(*residuals: str, iterations: int = 37) -> str:
    """One batch of the multi-source solver: the lines quda_laph prints after invertMultiSrcQuda, among them one
    " Residual for src %d = %g" per solve; QUDA's own summary line (which the scan must not read) comes first."""
    lines = [f"GCR: Convergence at {iterations} iterations, L2 relative residual: iterated = 9.9e-11, true = 9.9e-11 "
             "(requested = 1e-10)",
             f"Inversions done:  number of iterations = {iterations}",
             f" Time for {len(residuals)} inversions was 1.25 seconds"]  # fmt: skip
    lines += [f" Residual for src {index} = {value}" for index, value in enumerate(residuals)]
    return "\n".join(lines) + "\n"


def single_source(residual: str, above: bool = False) -> str:
    """One solve of the single-source solver, with quda_laph's message when the residual is above the tolerance."""
    lines = [
        "Inversion done:  number of iterations = 80",
        f" Residual = {residual}",
        "  Inversion time was 0.4 seconds",
    ]
    if above:
        lines.append("Inverter failed to reach required tolerance")
    return "\n".join(lines) + "\n"


class LogTestCase(unittest.TestCase):
    """A temporary folder; helpers to write a log and scan it."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)

    def write_log(self, *parts: str, name: str = "quda_laph.log") -> Path:
        """Write the log `name` from `parts` (task banner first, as in a real log) and return its path."""
        path = self.tmp / name
        path.write_text(" *     Task LAPH_GENER_PERAMBULATORS     *\n" + "".join(parts))
        return path

    def scan(self, *parts: str) -> solver_log.SolveScan:
        """scan() of a log written from `parts`."""
        return solver_log.scan(str(self.write_log(*parts)))


# =================================================================================================================
# scan() and the summary
# =================================================================================================================


class ScanTest(LogTestCase):
    """solver_log.scan() and SolveScan.summary()."""

    def test_multi_source_all_within(self):
        scan = self.scan(inverter_info("GCR_MULTIGRID", "1e-11"), multi_source_batch("9.8e-12", "7.1e-12"),
                         multi_source_batch("8.5e-12", "1e-11"))  # fmt: skip
        self.assertEqual((scan.solves, scan.above, scan.not_compared, scan.not_finite), (4, 0, 0, 0))
        self.assertEqual(scan.tolerances, [1e-11])
        # Equal to the tolerance is within it: GCR stops at or below it, and %g never rounds a value above it.
        self.assertEqual(scan.summary(), "4, all within the requested tolerance 1e-11 (largest residual 1e-11)")

    def test_multi_source_one_above(self):
        path = self.write_log(inverter_info("GCR", "1e-10"), multi_source_batch("9.9e-11", "4.12e-09", "3e-09"))
        scan = solver_log.scan(str(path))
        self.assertEqual((scan.solves, scan.above), (3, 2))
        # The line number of the first solve above the tolerance, counted from 1.
        lines = path.read_text().splitlines()
        self.assertEqual(lines[scan.first_above_line - 1], " Residual for src 1 = 4.12e-09")
        self.assertEqual(
            scan.summary(),
            f"WARNING - 2 of 3 ended above the requested tolerance 1e-10 (largest residual 4.12e-09, first at line "
            f"{scan.first_above_line} of the quda_laph log) - see wiki/HDF5-files.md#solves-above-the-tolerance",
        )

    def test_single_source(self):
        # quda_laph's own message after a residual above the tolerance is not a solve of its own.
        scan = self.scan(inverter_info("BICGSTAB", "1e-10"), single_source("5e-11"), single_source("2e-08", above=True))
        self.assertEqual((scan.solves, scan.above), (2, 1))
        self.assertTrue(scan.summary().startswith("WARNING - 1 of 2 ended above the requested tolerance 1e-10"))

    def test_the_deflation_tolerance_of_a_multigrid_solver_is_not_taken(self):
        # The <Tolerance> of <TRLMDeflation> (1e-06) lies deeper in the XML than the inverter's own (1e-11): with it,
        # the residual 1e-09 would pass.
        scan = self.scan(inverter_info("GCR_MULTIGRID", "1e-11", deflation_tolerance="1e-06"),
                         multi_source_batch("1e-09"))  # fmt: skip
        self.assertEqual(scan.tolerances, [1e-11])
        self.assertEqual(scan.above, 1)

    def test_each_task_has_its_own_tolerance(self):
        # Two perambulator tasks in one log: each residual is compared with the tolerance of the block before it.
        scan = self.scan(inverter_info("GCR", "1e-10"), multi_source_batch("5e-11"),
                         inverter_info("GCR", "1e-12"), multi_source_batch("5e-11"))  # fmt: skip
        self.assertEqual((scan.solves, scan.above), (2, 1))
        self.assertEqual(scan.tolerances, [1e-10, 1e-12])
        self.assertIn("above the requested tolerances 1e-10, 1e-12 (", scan.summary())

    def test_residuals_that_are_not_numbers(self):
        # %g writes nan (or -nan) and inf: a failed solve, counted above the tolerance, also where none is known.
        scan = self.scan(multi_source_batch("nan"), inverter_info("GCR", "1e-10"), multi_source_batch("-nan", "inf"),
                         single_source("5e-11"))  # fmt: skip
        self.assertEqual((scan.solves, scan.above, scan.not_finite, scan.not_compared), (4, 3, 3, 0))
        self.assertEqual(scan.largest, 5e-11)
        self.assertIn("3 residual(s) not a number", scan.summary())

    def test_a_log_without_solves(self):
        # An eigvecs job, or a rerun that found every record on disk.
        scan = self.scan(" Task SMEAR_QUARK_FIELD\n", "Level 0 with max 63 done\n")
        self.assertEqual((scan.solves, scan.largest, scan.first_above_line), (0, None, None))
        self.assertEqual(scan.summary(), "none in the quda_laph log")

    def test_residuals_without_a_tolerance(self):
        # No "Inverter Info:" block before them: the residuals are counted, not compared.
        scan = self.scan(multi_source_batch("3e-11", "4e-11"))
        self.assertEqual((scan.solves, scan.above, scan.not_compared), (2, 0, 2))
        self.assertEqual(
            scan.summary(),
            "2, none compared with a tolerance: no Inverter Info with a Tolerance before them (largest residual 4e-11)",
        )
        # Some compared, some not.
        scan = self.scan(multi_source_batch("3e-11"), inverter_info("GCR", "1e-10"), multi_source_batch("4e-11"))
        self.assertEqual(scan.summary(), "2, 1 within the requested tolerance 1e-10 (largest residual 4e-11, 1 not "
                                         "compared: no Inverter Info with a Tolerance before them)")  # fmt: skip

    def test_blocks_that_cannot_be_read(self):
        broken = inverter_info("GCR", "1e-10").replace("</Name>", "</Nmae>")  # not well-formed XML
        no_tolerance = inverter_info("GCR", None)
        not_a_number = inverter_info("GCR", "small")
        for block in (broken, no_tolerance, not_a_number):
            with self.subTest(block=block):
                scan = self.scan(inverter_info("GCR", "1e-12"), block, multi_source_batch("5e-11"))
                # The tolerance of the task before does not carry over: the solve is not compared.
                self.assertEqual((scan.solves, scan.above, scan.not_compared), (1, 0, 1))
        # A block without its end, followed by residuals (output mixed or cut): the residuals are still counted.
        unended = inverter_info("GCR", "1e-10").replace("</InverterInfo>\n", "")
        scan = self.scan(unended, multi_source_batch("5e-11", "6e-11"))
        self.assertEqual((scan.solves, scan.not_compared), (2, 2))
        # A block without its end, followed by the block of the next task: that one is read.
        scan = self.scan(unended, inverter_info("GCR", "1e-12"), multi_source_batch("5e-11"))
        self.assertEqual((scan.solves, scan.above, scan.not_compared, scan.tolerances), (1, 1, 0, [1e-12]))

    def test_a_log_cut_short(self):
        # A job killed while printing the block: the scan reads as far as the log goes.
        cut = inverter_info("GCR", "1e-10").split("</InverterInfo>")[0]
        scan = self.scan(multi_source_batch("5e-11"), cut)
        self.assertEqual((scan.solves, scan.not_compared), (1, 1))

    def test_lines_that_only_look_like_residual_lines(self):
        scan = self.scan(inverter_info("GCR", "1e-10"),
                         "GCR: Convergence at 10 iterations, L2 relative residual: iterated = 1e-3, true = 1 "
                         "(requested = 1e-10)\n",
                         "Residual = 1\n",                       # no leading space
                         "  Residual = 1\n",                     # two leading spaces
                         " Residual for src 0 = 1 (iterated)\n",  # more after the value
                         " residual = 1\n",                       # lower case
                         "TRLM: residual of eigenvalue 0 = 1\n")  # fmt: skip
        self.assertEqual(scan.solves, 0)

    def test_a_log_that_does_not_exist(self):
        with self.assertRaises(solver_log.SolverLogError) as raised:
            solver_log.scan(str(self.tmp / "missing.log"))
        self.assertIn(f"cannot read the quda_laph log {self.tmp / 'missing.log'}: No such file", str(raised.exception))

    def test_add_counts_like_scan(self):
        # SolveScan.add() is the one place that judges a residual.
        scan = solver_log.SolveScan(path="x")
        scan.add(1e-9, 1e-10, 7)
        scan.add(math.inf, None, 9)
        scan.add(1e-12, 1e-10, 11)
        self.assertEqual((scan.solves, scan.above, scan.not_finite, scan.first_above_line), (3, 2, 1, 7))
        self.assertEqual(scan.largest, 1e-9)


# =================================================================================================================
# solve_report() and `check_h5_files.py solves`
# =================================================================================================================


class SolveReportTest(LogTestCase):
    """The scan on request: h5_check.solve_report() through the command line."""

    def solves(self, *args: str):
        """Run `check_h5_files.py solves <args>` in-process; return (exit status, stdout, stderr)."""
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = check_h5_files.main(["solves", *args])
        return code, stdout.getvalue(), stderr.getvalue()

    def good_log(self, name: str) -> Path:
        """A log whose solves are all within the tolerance."""
        return self.write_log(inverter_info("GCR", "1e-10"), multi_source_batch("5e-11"), name=name)

    def bad_log(self, name: str) -> Path:
        """A log with a solve above the tolerance."""
        return self.write_log(inverter_info("GCR", "1e-10"), multi_source_batch("5e-11", "2e-07"), name=name)

    def test_logs_named(self):
        good, bad = self.good_log("good.log"), self.bad_log("bad.log")
        code, stdout, _ = self.solves("--log", str(good))
        self.assertEqual(code, h5_check.EXIT_OK)
        self.assertEqual(stdout, f"{good}\n  Solves     : 1, all within the requested tolerance 1e-10 (largest "
                                 "residual 5e-11)\nLogs       : 1, 0 with solves above the requested tolerance, 0 not "
                                 "readable\n")  # fmt: skip
        # A log named twice is read once.
        code, stdout, _ = self.solves("--log", str(good), "--log", str(bad), "--log", str(good))
        self.assertEqual(code, h5_check.EXIT_SOLVES_ABOVE)
        self.assertEqual(stdout.count(f"{good}\n"), 1)
        self.assertIn(f"{bad}\n  Solves     : WARNING - 1 of 2 ended above", stdout)
        self.assertTrue(
            stdout.endswith("Logs       : 2, 1 with solves above the requested tolerance, 0 not readable\n")
        )

    def test_a_log_that_cannot_be_read(self):
        good, missing = self.good_log("good.log"), self.tmp / "missing.log"
        code, stdout, _ = self.solves("--log", str(good), "--log", str(missing))
        self.assertEqual(code, h5_check.EXIT_ERROR)
        self.assertIn(f"{missing}\n  Solves     : not checked - cannot read the quda_laph log {missing}", stdout)
        # Solves above the tolerance decide the exit status over an unreadable log.
        code, _, _ = self.solves("--log", str(self.bad_log("bad.log")), "--log", str(missing))
        self.assertEqual(code, h5_check.EXIT_SOLVES_ABOVE)

    def test_manifests(self):
        # Any manifest version names the job's quda_laph log; a manifest that cannot be read is an error.
        bad = self.bad_log("bad.log")
        manifest = self.tmp / "manifest.json"
        manifest.write_text(json.dumps({"manifest_version": 2, "quda_laph_log": str(bad), "units": []}))
        code, stdout, _ = self.solves("--manifest", str(manifest))
        self.assertEqual(code, h5_check.EXIT_SOLVES_ABOVE)
        self.assertIn(f"{bad}\n  Solves     : WARNING", stdout)
        code, stdout, stderr = self.solves("--manifest", str(self.tmp / "none.json"))
        self.assertEqual(code, h5_check.EXIT_ERROR)
        self.assertIn(f"Error: cannot read the quda_laph log of the manifest {self.tmp / 'none.json'}", stderr)
        self.assertIn("Error: no quda_laph log to read", stderr)

    def test_production_runs(self):
        log = self.tmp / "production_runs.csv"

        def run(job_id, status, job_type, quda_laph_log):
            """Record a run that was submitted and then reached `status`."""
            production_runs.mark(log, "submitted", job_id, {"job_name": f"{job_type}_cfg{job_id}", "job_type": job_type,
                                 "quda_laph_log": str(quda_laph_log)}, now=NOW)  # fmt: skip
            if status != "submitted":
                production_runs.mark(log, status, job_id, now=NOW)

        good, bad = self.good_log("perams.log"), self.bad_log("gen_perams.log")
        run("1", "success", "perams", good)
        run("2", "merged", "gen_perams", bad)
        run("3", "failure", "gen_perams", self.bad_log("failed.log"))  # computed again, its log deleted by clean
        run("4", "success", "eigvecs", self.bad_log("eigvecs.log"))  # solves nothing
        run("5", "submitted", "perams", self.bad_log("running.log"))  # not finished
        run("6", "success", "perams", good)  # a rerun of the same generation: the same log
        run("7", "success", "perams", "")  # a row without its quda_laph log: said, not read
        code, stdout, stderr = self.solves("--production-runs", str(log))
        self.assertEqual(code, h5_check.EXIT_SOLVES_ABOVE)
        self.assertIn(f"Production : 4 run(s) of perams or gen_perams jobs that succeeded or are merged, in {log}\n",
                      stdout)  # fmt: skip
        read = [line for line in stdout.splitlines() if line.endswith(".log")]
        self.assertEqual(read, [str(good), str(bad)])
        self.assertIn("Warning: the production run 7 (perams_cfg7) names no quda_laph log", stderr)
        # A record of another format is refused.
        log.write_text(log.read_text().replace("# format: 1", "# format: 9"))
        code, _, stderr = self.solves("--production-runs", str(log))
        self.assertEqual(code, h5_check.EXIT_ERROR)
        self.assertIn(f"Error: cannot read the record of production runs {log}: the log is of format 9", stderr)

    def test_production_runs_default_file(self):
        # "--production-runs" alone is quda-laph-run/production_runs.csv of this repository.
        args = check_h5_files.parse_args(["solves", "--production-runs"])
        self.assertEqual(args.production_runs, str(RUN_PACKAGE_DIR / "production_runs.csv"))
        self.assertIsNone(check_h5_files.parse_args(["solves", "--log", "x"]).production_runs)

    def test_nothing_to_read(self):
        code, _, stderr = self.solves()
        self.assertEqual(code, h5_check.EXIT_ERROR)
        self.assertIn("Error: give the logs to read: --log, --manifest or --production-runs", stderr)

    def test_only_the_standard_library_is_needed(self):
        # python3 -I: isolated mode (no user site-packages, no PYTHON* variables). The import of the entry script and
        # a scan must not import numpy or h5py, so that the system python3 of a login node runs `solves`.
        log = self.good_log("good.log")
        code = (f"import sys; sys.path.insert(0, {str(RUN_PACKAGE_DIR)!r}); import check_h5_files; "
                f"status = check_h5_files.main(['solves', '--log', {str(log)!r}]); "
                "assert not {'numpy', 'h5py'} & set(sys.modules), sorted(set(sys.modules) & {'numpy', 'h5py'}); "
                "sys.exit(status)")  # fmt: skip
        result = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Solves     : 1, all within", result.stdout)

    def test_help(self):
        result = subprocess.run([sys.executable, str(RUN_PACKAGE_DIR / "check_h5_files.py"), "solves", "--help"],
                                capture_output=True, text=True)  # fmt: skip
        self.assertEqual(result.returncode, 0)
        for option in ("--log", "--manifest", "--production-runs"):
            self.assertIn(option, result.stdout)


class JobTypesTest(unittest.TestCase):
    """h5_check.SOLVING_JOB_TYPES, a copy that keeps h5_check free of pyyaml."""

    @unittest.skipUnless(schema, "needs pyyaml")
    def test_the_job_types_that_solve(self):
        # Every job type of schema.JOB_TYPES but eigvecs (which runs the smearing only) computes perambulators.
        self.assertEqual(h5_check.SOLVING_JOB_TYPES, tuple(t for t in schema.JOB_TYPES if t != "eigvecs"))


if __name__ == "__main__":
    unittest.main()

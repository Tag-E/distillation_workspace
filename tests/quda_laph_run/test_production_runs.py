"""Tests of the record of production runs: scripts/production_runs.py, production_runs.py, and its callers.

What is tested:
  - mark(): the rows, the columns carried over from a job's previous row, h5_files read from the manifest, and the
    refusal of a log of another format;
  - update(): the jobs still "submitted" that ended without a row of their own, from a fake sacct;
  - clean(): the job files of a failure deleted, HDF5 files never, the stray .<name>.tmp-<job id> files removed, the
    end of the quda_laph log kept in the run log's copy, files of live jobs and protected files kept, --dry-run;
  - the EXIT trap of scripts/run_log.sh (_run_log_record_production): the outcome row, and that it never changes
    the job's exit code;
  - run_jobs.generation_files(): the files of a generation, as the record spells them.
Only the standard library is needed (the record imports nothing else).
"""

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
RUN_PACKAGE_DIR = REPO_ROOT / "quda-laph-run"
sys.path.insert(0, str(RUN_PACKAGE_DIR))  # quda-laph-run/, for `from scripts import ...`

from scripts import production_runs  # noqa: E402  (import after the sys.path change above)

NOW = datetime(2026, 1, 2, 3, 4, 5)


def fake_sacct(states: dict):
    """Return a stand-in of production_runs.query_sacct() that answers `states` ({job id: (state, exit code)})."""

    def sacct(job_ids):
        """Answer the ids that `states` knows, like sacct, which says nothing about unknown jobs."""
        return {job_id: states[job_id] for job_id in job_ids if job_id in states}

    return sacct


class RecordTestCase(unittest.TestCase):
    """A temporary folder with a log and the files of one failed production job."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.log = self.tmp / "production_runs.csv"
        # The files of a job, as in the production tree (the folders do not matter for the record).
        self.files = {kind: self.tmp / "home" / f"{kind}.txt" for kind in production_runs.DELETED_FILE_TYPES}
        (self.tmp / "home").mkdir()
        self.h5 = self.tmp / "home" / "perambulator_ud_tsrc0_ensA653_cfg100.h5"
        self.files["h5_manifest"] = self.tmp / "home" / "h5_check" / "perams_cfg0100_timestamp1" / "manifest.json"
        self.files["h5_manifest"].parent.mkdir(parents=True)
        self.files["h5_manifest"].write_text(json.dumps({"units": [{"output": str(self.h5)}]}))
        self.copy = self.tmp / "run_logs" / "time_1_jobid_42.log"
        self.copy.parent.mkdir()

    def write_job_files(self):
        """Create every file of the job, a partial HDF5 file and its stray temporary file, and the run-log copy."""
        for kind, path in self.files.items():
            if kind != "h5_manifest":
                path.write_text(f"{kind}\n")
        self.files["quda_laph_log"].write_text("".join(f"line {i}\n" for i in range(100)) + "ERROR: out of memory\n")
        self.h5.write_bytes(b"partial")
        (self.h5.parent / f".{self.h5.name}.tmp-42").write_bytes(b"tmp")
        self.copy.write_text("This file   : run log\n")

    def mark(self, status, job_id="42", **values):
        """production_runs.mark() on the test's log, at NOW."""
        return production_runs.mark(self.log, status, job_id, values, now=NOW)

    def submit(self, job_id="42"):
        """Record the submission of the job, with every file, like the submit script."""
        values = {kind: str(path) for kind, path in self.files.items()}
        return self.mark("submitted", job_id, job_name="perams_cfg100", cfg="100", job_folder="perams_cfg0100_timestamp1",
                         run_log_copy=str(self.copy), **values)  # fmt: skip

    def state(self, job_id="42"):
        """The last row of the job."""
        return production_runs.latest(production_runs.read_log(self.log))[job_id]


class MarkTest(RecordTestCase):
    def test_rows_carry_the_job_and_its_files_over(self):
        self.submit()
        row = self.mark("failure", exit_code="143", reason="walltime")
        self.assertEqual(row["status"], "failure")
        self.assertEqual(row["input_xml"], str(self.files["input_xml"]))
        self.assertEqual(row["job_name"], "perams_cfg100")
        self.assertEqual(row["h5_files"], str(self.h5))  # read from the manifest
        self.assertEqual(self.state()["reason"], "walltime")
        self.assertEqual(len(production_runs.read_log(self.log)), 2)
        # The reason belongs to the row that sets it.
        self.assertEqual(self.mark("deleted")["reason"], "")

    def test_the_log_has_a_comment_block_and_a_header(self):
        self.submit()
        text = self.log.read_text()
        self.assertTrue(text.startswith("# production_runs.csv"))
        self.assertIn(f"# format: {production_runs.FORMAT_VERSION}\n", text)
        self.assertIn(",".join(production_runs.COLUMNS) + "\n", text)

    def test_a_log_of_another_format_is_refused(self):
        self.log.write_text("# format: 99\na,b\n")
        with self.assertRaisesRegex(production_runs.ProductionRunsError, "format 99"):
            self.submit()

    def test_unknown_status_and_column_are_refused(self):
        with self.assertRaises(production_runs.ProductionRunsError):
            self.mark("done")
        with self.assertRaises(production_runs.ProductionRunsError):
            self.mark("success", colour="blue")


class UpdateTest(RecordTestCase):
    def test_ended_jobs_get_a_final_row(self):
        for job_id in ("1", "2", "3", "4", "5"):
            self.submit(job_id)
        self.mark("success", "5")  # recorded by the job itself: sacct is not asked to change it
        sacct = fake_sacct({"1": ("TIMEOUT", "0:15"), "2": ("COMPLETED", "0:0"), "3": ("RUNNING", "0:0"),
                            "5": ("FAILED", "1:0")})  # fmt: skip
        written = production_runs.update(self.log, sacct=sacct, now=NOW)
        self.assertEqual([row["slurm_job_id"] for row in written], ["1", "2"])
        self.assertEqual(self.state("1")["status"], "failure")
        self.assertIn("TIMEOUT", self.state("1")["reason"])
        self.assertEqual(self.state("2")["status"], "success")
        self.assertEqual(self.state("3")["status"], "submitted")  # still running
        self.assertEqual(self.state("4")["status"], "submitted")  # unknown to sacct
        self.assertEqual(self.state("5")["status"], "success")

    def test_parse_sacct(self):
        text = "42|CANCELLED by 1234|0:15\n43|COMPLETED|0:0\n\n"
        self.assertEqual(production_runs.parse_sacct(text), {"42": ("CANCELLED", "0:15"), "43": ("COMPLETED", "0:0")})


class CleanTest(RecordTestCase):
    def clean(self, **options):
        """production_runs.clean() on the test's log, quietly."""
        options.setdefault("sacct", None)
        with redirect_stdout(io.StringIO()):
            return production_runs.clean(self.log, self.tmp, now=NOW, **options)

    def test_a_failure_is_deleted_except_its_hdf5_files(self):
        self.write_job_files()
        self.submit()
        self.mark("failure", exit_code="143", reason="walltime")
        result = self.clean()
        self.assertEqual(result.jobs, ["42"])
        for kind, path in self.files.items():
            self.assertFalse(path.exists(), kind)
        self.assertFalse(self.files["h5_manifest"].parent.exists())  # the manifest's folder, left empty
        self.assertTrue(self.h5.exists())  # the checkpoint of the rerun
        self.assertFalse((self.h5.parent / f".{self.h5.name}.tmp-42").exists())
        # The reason of the failure stays readable in the copy of the run log.
        self.assertIn("ERROR: out of memory", self.copy.read_text())
        self.assertNotIn("line 49\n", self.copy.read_text())  # only the last 50 lines
        self.assertEqual(self.state()["status"], "deleted")
        # A second clean has nothing to do.
        self.assertEqual(self.clean().jobs, [])

    def test_dry_run_deletes_nothing(self):
        self.write_job_files()
        self.submit()
        self.mark("failure")
        result = self.clean(dry_run=True)
        self.assertIn(str(self.files["input_xml"]), result.deleted)
        self.assertTrue(all(path.exists() for path in self.files.values()))
        self.assertEqual(self.state()["status"], "failure")
        self.assertNotIn("out of memory", self.copy.read_text())

    def test_files_of_live_jobs_and_protected_files_are_kept(self):
        self.write_job_files()
        self.submit("42")
        self.mark("failure", "42")
        # A rerun of the same generation (same input XML, scripts, .out and quda_laph log) is running.
        self.submit("43")
        result = self.clean()
        self.assertTrue(self.files["input_xml"].exists())
        self.assertTrue(self.files["quda_laph_log"].exists())
        self.assertIn((str(self.files["input_xml"]), "job 43 references it too"), result.kept)
        # The generation about to be submitted: the failure is left for later.
        self.submit("44")
        self.mark("failure", "44")
        result = self.clean(protected=[self.files["submit_script"]])
        self.assertEqual(result.skipped, [("44", "its files belong to a job being submitted now")])
        self.assertEqual(self.state("44")["status"], "failure")

    def test_update_runs_first(self):
        self.write_job_files()
        self.submit()
        self.clean(sacct=fake_sacct({"42": ("NODE_FAIL", "0:0")}))
        self.assertEqual(self.state()["status"], "deleted")
        self.assertFalse(self.files["input_xml"].exists())


class RunLogTrapTest(RecordTestCase):
    """_run_log_record_production of scripts/run_log.sh, called by its EXIT trap."""

    def run_trap(self, exit_code: int, script=None, **variables) -> subprocess.CompletedProcess:
        """Source run_log.sh in bash, set the job's variables, and call the function with `exit_code`.

        PRODUCTION_RUNS_SCRIPT is a wrapper of production_runs.py that points it at the test's log (--log must come
        before the subcommand, so it cannot go into PRODUCTION_RUNS_ARGS).
        """
        if script is None:
            script = self.tmp / "wrapper.py"
            real = RUN_PACKAGE_DIR / "production_runs.py"
            script.write_text(
                "import runpy, sys\n"
                f"sys.argv = [{str(real)!r}, '--log', {str(self.log)!r}] + sys.argv[1:]\n"
                f"runpy.run_path({str(real)!r}, run_name='__main__')\n"
            )
        env = dict(os.environ, SLURM_JOB_ID="42", **variables)
        bash = (
            f'source "{RUN_PACKAGE_DIR / "scripts" / "run_log.sh"}"\n'
            f'PRODUCTION_RUNS_SCRIPT="{script}"\n'
            "PRODUCTION_RUNS_ARGS=(--job-name perams_cfg100 --file input_xml=/fake/in.xml)\n"
            "RUN_LOG_STUB=/fake/cfg100; RUN_LOG_FILE=/fake/cfg100_time_1_jobid_42.log; RUN_LOG_COPIES_DIR=/fake/c\n"
            f'_run_log_record_production {exit_code}; echo "status $?"\n'
        )
        return subprocess.run(["bash", "-c", bash], capture_output=True, text=True, env=env)

    def test_the_outcome_is_recorded(self):
        cases = [(0, {}, "success", "ran through"), (143, {}, "failure", "SIGTERM"),
                 (1, {"SRUN_EXIT": "1"}, "failure", "quda_laph failed"),
                 (2, {"SRUN_EXIT": "0", "H5_STATUS": "failed", "H5_EXIT": "2"}, "failure", "HDF5 check failed")]  # fmt: skip
        for exit_code, variables, status, reason in cases:
            with self.subTest(exit_code=exit_code):
                result = self.run_trap(exit_code, **variables)
                self.assertIn("status 0", result.stdout, result.stderr)
                row = self.state()
                self.assertEqual((row["status"], row["exit_code"]), (status, str(exit_code)))
                self.assertIn(reason, row["reason"])
                self.assertEqual(row["input_xml"], "/fake/in.xml")
                self.assertEqual(row["run_log"], "/fake/cfg100_time_1_jobid_42.log")
                self.assertEqual(row["run_log_copy"], "/fake/c/time_1_jobid_42.log")

    def test_a_failure_to_record_only_warns(self):
        result = self.run_trap(1, script=self.tmp / "missing.py")
        self.assertIn("status 0", result.stdout)
        self.assertIn("Warning: the outcome of this production job (failure) could not be recorded", result.stderr)


class GenerationFilesTest(unittest.TestCase):
    def test_the_link_targets_as_written(self):
        import run_jobs  # noqa: PLC0415 - needs pyyaml and jinja2 (through scripts.schema), like run_jobs.py

        with tempfile.TemporaryDirectory() as tmp:
            job_dir = Path(tmp) / "jobs" / "perams_cfg100_timestamp1"
            job_dir.mkdir(parents=True)
            (job_dir / "submit_job.sh").symlink_to("/p/scratch/x//submit_script/a.sh")  # need not exist
            (job_dir / "notes.txt").write_text("not a link")
            self.assertEqual(run_jobs.generation_files(job_dir), {"/p/scratch/x/submit_script/a.sh"})


if __name__ == "__main__":
    unittest.main()

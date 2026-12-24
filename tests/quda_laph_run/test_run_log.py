#!/usr/bin/env python3
# /// script
# requires-python = ">=3.9"
# dependencies = [
#     "pyyaml",
#     "jinja2",
# ]
# ///
"""Tests of the run logs: written by the submit script, continued by scripts/run_log.sh, reported by run_jobs.py.

What is tested
--------------
  - the submit script (jinja_templates/submit_job.sh.jinja), run for real with bash and a fake `sbatch`, in a
    temporary folder whose name has a space: the run log at <run_log_stub>_time_<ts>_jobid_<id>.log with the
    header, its real copies (not symbolic links) in run_logs/ and as most_recent_run_log.log, the RUN_LOG= line;
    a run log that the job already started is continued instead of doubled; a run log that cannot be written
    leaves the submission a success, with a warning; a file that is not a run-log copy is never replaced; a link
    left by older code is replaced, never written through; sbatch's "<id>;<cluster>" output;
  - scripts/run_log.sh, sourced by a small stand-in for the SLURM job script: it appends to the run log the submit
    script started, builds a header (and the two copies) when there is none, brings the copies up to date
    (most_recent_run_log.log only while it is the job's own copy), and keeps working for jobs generated before
    RUN_LOG_STUB existed (run log as a plain file in run_logs/, no copies);
  - the SLURM job script itself (jinja_templates/slurm_job.sh.jinja), rendered and run with bash, with a stand-in
    for config.sh in a fake repository and fake srun and sacct: quda_laph gets its executable and input XML as one
    argument each (paths with spaces), runs in config.sh's environment with the yaml's thread settings, and a module
    set-up that fails with `exit 1` still ends the run log with its runtime block, Result section and sacct footer;
  - run_jobs.py: the run log of a current submit script is only reported; a submit script of the old layout (no
    RUN_LOG_STUB= line) still gets its header from scripts/run_log.py; dangling links in jobs/ are named.

Usage (from the root of the repository; see wiki/Testing.md):
    ./run_checks.sh tests                                  # every test of the repository, in the test venv
    python3 -m unittest discover tests                     # the same, with any python3
    python3 tests/quda_laph_run/test_run_log.py            # run this file's tests
"""

import contextlib
import io
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

import yaml

# This file is tests/quda_laph_run/test_run_log.py: its folder holds the fixtures, and the root of the repository is
# two levels up. The code under test is in quda-laph-run/ at that root.
TESTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TESTS_DIR.parents[1]
RUN_PACKAGE_DIR = REPO_ROOT / "quda-laph-run"
# quda-laph-run/, put on sys.path so that `from scripts import ...` and `import run_jobs` work however the test is
# started (the same trick generate_jobs.py and run_jobs.py use).
sys.path.insert(0, str(RUN_PACKAGE_DIR))

import run_jobs  # noqa: E402  (imports after the sys.path change above)
from scripts import h5_manifest, path_policy, render, repo_paths, schema  # noqa: E402

FIXTURES_DIR = TESTS_DIR / "fixtures"
GENERATED_AT = datetime(2026, 1, 1, 12, 30, 45)
# The folder in jobs/ of full.yaml's perams job for config 2000, generated at GENERATED_AT: the job's name and the
# generation's {timestamp}, as generate_jobs.py names it (it also names the work directory of the HDF5 conversion).
JOB_FOLDER = schema.job_folder_name("perams_cfg2000", path_policy.clock_values(GENERATED_AT)["timestamp"])
RUN_LOG_SH = RUN_PACKAGE_DIR / "scripts" / "run_log.sh"
PERAM_ANALYSIS_SH = RUN_PACKAGE_DIR / "scripts" / "peram_analysis.sh"


class TempFolderTest(unittest.TestCase):
    """A temporary folder whose name holds a space (every path below inherits it), and a fake `sbatch`."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="run log test ")
        self.tmp = Path(self._tmp.name).resolve()
        # The quda-laph-run/ folder of the test: run_logs/ and most_recent_run_log.log go there.
        self.package = self.tmp / "quda laph run"
        self.package.mkdir()
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        self.set_sbatch_output("4242")

    def tearDown(self):
        for folder, _, _ in os.walk(self.tmp):  # give back write permission a test may have taken away
            os.chmod(folder, stat.S_IRWXU)
        self._tmp.cleanup()

    def set_sbatch_output(self, text: str, status: int = 0) -> None:
        """Make the fake `sbatch` print `text` (what --parsable prints: the job id) and exit with `status`."""
        (self.bin / "sbatch").write_text(f"#!/bin/bash\necho '{text}'\nexit {status}\n")
        os.chmod(self.bin / "sbatch", 0o755)

    def env(self, **extra) -> dict:
        """The environment of the scripts: the fake programs in self.bin come first on PATH.

        Shell functions exported by the shell that runs the tests are left out: bash passes an exported function to
        its children as an environment variable named BASH_FUNC_<name>%%, and a function wins over a program of the
        same name on PATH. On HPC systems such as JURECA, `module` (Lmod) is such a function, so without this the
        real `module` would run instead of the fake one of SlurmJobScriptAnalysisTest.
        """
        inherited = {name: value for name, value in os.environ.items() if not name.startswith("BASH_FUNC_")}
        return dict(inherited, PATH=f"{self.bin}:{os.environ['PATH']}", **extra)

    def assert_copy_of(self, copy: Path, run_log: Path) -> None:
        """Check that `copy` is a real copy of `run_log`: a regular file, not a symbolic link, with the same bytes.

        The copies in quda-laph-run/ must be real files (wiki/Run-logs.md#where-the-run-logs-are): a link to a path
        of the cluster shows nothing on a laptop that mounts the folder with sshfs.
        """
        self.assertFalse(copy.is_symlink(), f"{copy} is a symbolic link")
        self.assertTrue(copy.is_file(), f"{copy} is not a file")
        self.assertEqual(copy.read_bytes(), run_log.read_bytes(), f"{copy} differs from {run_log}")


# ---------------------------------------------------------------------------
# The submit script
# ---------------------------------------------------------------------------


class SubmitScriptRunLogTest(TempFolderTest):
    """The generated submit script, run with bash, writes the run log and its two links."""

    def setUp(self):
        super().setUp()
        # full.yaml's perams job, with its job files in the temporary folder - with quotes, & and $ in them.
        config = schema.load_yaml(FIXTURES_DIR / "full.yaml")
        files = self.tmp / "files 'q' & $x"
        config["paths"]["output_dir"] = str(self.tmp / "runs")
        config["paths"]["input_xml_file"] = f"{files}/in_{{job}}_{{cfg}}.xml"
        config["paths"]["submit_script_file"] = f"{files}/submit_{{job}}_{{cfg}}.sh"
        config["paths"]["slurm_job_file"] = f"{files}/job_{{job}}_{{cfg}}.sh"
        config["paths"]["slurm_out_file"] = f"{files}/out/{{job}}_{{cfg}}.out"
        config["paths"]["quda_laph_log_file"] = f"{files}/log/{{job}}_{{cfg}}.log"
        config["paths"]["run_log_stub"] = f"{files}/run logs/cfg{{cfg}}"
        self.config = config
        self.resolved = path_policy.resolve_job(config, config["jobs"][0], 2000, GENERATED_AT, where="jobs[0]")
        self.stub = self.resolved.job_files["run_log_stub"]
        self.script = Path(self.resolved.job_files["submit_script_file"])
        self.script.parent.mkdir(parents=True)
        self.script.write_text(
            render.render_submit_script(
                resolved=self.resolved,
                name="perams_cfg2000",
                cluster=config["cluster"],
                yaml_path=self.tmp / "run.yaml",
                generated_at=GENERATED_AT,
                run_dir=self.tmp / "runs" / "cfg2000",
                run_package_dir=self.package,
                job_folder=JOB_FOLDER,
                production_runs=None,
            )
        )

    def submit(self) -> subprocess.CompletedProcess:
        """Run the submit script as run_jobs.py does (bash <script>) and return the result."""
        return subprocess.run(["bash", str(self.script)], capture_output=True, text=True, env=self.env())

    def run_logs(self, jobid: str = "4242") -> list:
        """The run logs of job `jobid` under the stub."""
        return sorted(Path(self.stub).parent.glob(f"{Path(self.stub).name}_time_*_jobid_{jobid}.log"))

    def test_run_log_and_copies(self):
        result = self.submit()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        (run_log,) = self.run_logs()
        lines = result.stdout.splitlines()
        self.assertIn("JOBID=4242", lines)
        self.assertIn(f"RUN_DIR={self.tmp / 'runs' / 'cfg2000'}", lines)
        self.assertIn(f"RUN_LOG_STUB={self.stub}", lines)
        self.assertIn(f"RUN_LOG={run_log}", lines)
        # The folders of the run directory and of the files written while the job runs exist now.
        self.assertTrue((self.tmp / "runs" / "cfg2000").is_dir())
        for key in ("slurm_out_file", "quda_laph_log_file"):
            self.assertTrue(Path(self.resolved.job_files[key]).parent.is_dir(), key)

        # The local copy has the old name of the run logs; both copies are real files with the run log's content
        # and permissions, and no temporary file of the copying is left next to them.
        local_copy = self.package / "run_logs" / run_log.name[len("cfg2000_") :]
        most_recent = self.package / "most_recent_run_log.log"
        self.assertRegex(local_copy.name, r"^time_\d{8}_\d{6}_jobid_4242\.log$")
        for copy in (local_copy, most_recent):
            self.assert_copy_of(copy, run_log)
            # stat.S_IMODE() keeps only the permission bits of st_mode (e.g. 0o644), without the file type.
            self.assertEqual(stat.S_IMODE(copy.stat().st_mode), stat.S_IMODE(run_log.stat().st_mode))
        self.assertEqual(sorted(path.name for path in self.package.iterdir()), ["most_recent_run_log.log", "run_logs"])
        self.assertEqual([path.name for path in (self.package / "run_logs").iterdir()], [local_copy.name])

        content = run_log.read_text()
        self.assertTrue(content.startswith("=" * 70 + "\nRun log: perams_cfg2000  (job id 4242)\n"))
        self.assertIn(f"\nThis file   : {run_log}\n", content)
        self.assertIn(f"\nLocal copy  : {local_copy}\n", content)
        self.assertIn(f"\nSubmitted via : {self.script}\n", content)
        # The part rendered at generation time comes through the here-document unchanged: no $ was expanded.
        self.assertIn("Generated   : 2026-01-01 12:30:45 ({date} = 20260101, {timestamp} = 20260101_123045)\n", content)
        self.assertIn(f"Input XML (input_xml_file)         : {self.resolved.job_files['input_xml_file']}\n", content)
        self.assertIn("files 'q' & $x", content)
        self.assertTrue(content.endswith("=" * 70 + "\n"))

        # The next submission makes most_recent_run_log.log the copy of its own run log; the first job's copy stays.
        self.set_sbatch_output("4243")
        self.assertEqual(self.submit().returncode, 0)
        (second,) = self.run_logs("4243")
        self.assert_copy_of(most_recent, second)
        self.assert_copy_of(local_copy, run_log)

    def test_a_run_log_the_job_started_is_continued(self):
        # The job started before the header was written, and scripts/run_log.sh began a run log of its own.
        started = Path(f"{self.stub}_time_20260101_000000_jobid_4242.log")
        started.parent.mkdir(parents=True)
        started.write_text("header of run_log.sh\n")
        result = self.submit()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.run_logs(), [started])  # no second run log for the same job id
        self.assertTrue(started.read_text().startswith("header of run_log.sh\n====="))
        # The copies hold both headers.
        self.assert_copy_of(self.package / "run_logs" / "time_20260101_000000_jobid_4242.log", started)
        self.assert_copy_of(self.package / "most_recent_run_log.log", started)

    def test_a_run_log_that_cannot_be_written_only_warns(self):
        # The run logs' folder exists but is read-only, so the run log cannot be created in it. (The submit script
        # makes that folder before sbatch already; a folder that cannot be made at all stops it there, under
        # `set -e`, before anything is submitted.)
        run_logs_folder = Path(self.stub).parent
        run_logs_folder.mkdir(parents=True)
        os.chmod(run_logs_folder, stat.S_IRUSR | stat.S_IXUSR)  # r-x: no new files
        if os.access(run_logs_folder, os.W_OK):
            self.skipTest("this user can write into read-only folders (root)")
        result = self.submit()
        self.assertEqual(result.returncode, 0, result.stderr)  # the job was submitted: that is what counts
        self.assertIn("JOBID=4242", result.stdout.splitlines())
        self.assertNotIn("RUN_LOG=", result.stdout)
        self.assertIn("Warning: the run log of job 4242 could not be written completely", result.stderr)

    def test_a_file_that_is_not_a_run_log_copy_is_never_replaced(self):
        (self.package / "most_recent_run_log.log").write_text("my notes")
        result = self.submit()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.package / "most_recent_run_log.log").read_text(), "my notes")
        self.assertIn("most_recent_run_log.log is not a copy of a run log - not replaced", result.stderr)
        # The other copy is written all the same, and the run log is reported.
        (run_log,) = self.run_logs()
        self.assert_copy_of(self.package / "run_logs" / run_log.name[len("cfg2000_") :], run_log)
        self.assertIn(f"RUN_LOG={run_log}", result.stdout.splitlines())

    def test_a_link_made_before_the_copies_is_replaced_not_followed(self):
        # most_recent_run_log.log as the code before the copies left it: a symbolic link to an older job's run log.
        # Copying "onto" the link must replace the link itself, never write into the older run log.
        older = self.tmp / "older run log.log"
        older.write_text("This file   : older run log\n")
        most_recent = self.package / "most_recent_run_log.log"
        most_recent.symlink_to(older)
        result = self.submit()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        (run_log,) = self.run_logs()
        self.assert_copy_of(most_recent, run_log)
        self.assertEqual(older.read_text(), "This file   : older run log\n")  # untouched

    def test_federation_job_id_and_failed_sbatch(self):
        # On a federation of clusters, sbatch --parsable prints "<jobid>;<cluster>": only the id is kept.
        self.set_sbatch_output("4242;jureca")
        result = self.submit()
        self.assertIn("JOBID=4242", result.stdout.splitlines())
        self.assertEqual(len(self.run_logs()), 1)
        # A refused submission fails the script (set -e), before any run log is written.
        self.set_sbatch_output("sbatch: error: invalid account", status=1)
        result = self.submit()
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("RUN_LOG_STUB=", result.stdout)


# ---------------------------------------------------------------------------
# scripts/run_log.sh
# ---------------------------------------------------------------------------


class RunLogShTest(TempFolderTest):
    """scripts/run_log.sh, sourced by a stand-in for the SLURM job script, on a fake compute node."""

    def setUp(self):
        super().setUp()
        # A fake sacct, so that the footer does not depend on whether this machine has SLURM.
        (self.bin / "sacct").write_text("#!/bin/bash\necho 'fake sacct output'\n")
        os.chmod(self.bin / "sacct", 0o755)
        self.run_logs_dir = self.package / "run_logs"
        self.stub = self.tmp / "home" / "run logs" / "cfg2000"

    def run_job(self, with_stub: bool = True, exit_code: int = 0, extra=()) -> subprocess.CompletedProcess:
        """Run the part of a SLURM job script that concerns the run log, as job 777, ending with `exit_code`.

        `extra` are bash lines run before run_log.sh is sourced (e.g. the variables of a production job).
        """
        variables = {
            "RUN_LOGS_DIR": self.run_logs_dir,
            "RUN_LOG_JOB_TYPE": "perams",
            "RUN_LOG_NAME": "perams_cfg2000",
            "RUN_LOG_XML_PATH": self.tmp / "in.xml",
            "RUN_LOG_SUBMIT_PATH": self.tmp / "submit.sh",
        }
        if with_stub:
            variables["RUN_LOG_STUB"] = self.stub
            variables["RUN_LOG_MOST_RECENT"] = self.package / "most_recent_run_log.log"
        # Every value is a path without a single quote, so '...' quotes it for bash.
        lines = [f"{name}='{value}'" for name, value in variables.items()] + list(extra)
        lines += [f"source '{RUN_LOG_SH}'", 'init_run_log "$RUN_LOGS_DIR"', f"exit {exit_code}"]
        return subprocess.run(["bash", "-c", "\n".join(lines)], capture_output=True, text=True,
                              env=self.env(SLURM_JOB_ID="777", SLURM_JOB_NODELIST="node[01-02]"))  # fmt: skip

    def test_appends_to_the_run_log_of_the_submit_script(self):
        header = Path(f"{self.stub}_time_20260102_030405_jobid_777.log")
        header.parent.mkdir(parents=True)
        # Like every run log, the header names the run log on its "This file" line, which the copies hold too.
        header.write_text(f"header written at submission\nThis file   : {header}\n")
        result = self.run_job(exit_code=3)
        self.assertEqual(result.returncode, 3)  # the job's own exit status is kept
        self.assertIn(f"Run log      : {header}", result.stdout)
        content = header.read_text()
        self.assertTrue(
            content.startswith(
                f"header written at submission\nThis file   : {header}\n\n--- Runtime (compute node) ---\n"
            )
        )
        self.assertIn("Node(s)         : node[01-02]\n", content)
        self.assertIn("Status    : failed (exit code 3)\n", content)
        self.assertIn("fake sacct output\n", content)
        # The copy in run_logs/ is written (again) and follows the run log to its end, sacct footer included.
        self.assert_copy_of(self.run_logs_dir / "time_20260102_030405_jobid_777.log", header)
        # most_recent_run_log.log is not made here: it was the submit script's to make when the run log was created,
        # and a job only brings it up to date while it is still a copy of its own run log.
        self.assertFalse((self.package / "most_recent_run_log.log").exists())

    def test_a_production_job_records_its_outcome_before_sacct(self):
        # The EXIT trap records a production job's outcome before the Result block, whose sacct call can be slow:
        # after SLURM's SIGTERM at the walltime (exit code 143), a SIGKILL may end the job during that call. A fake
        # production_runs.py and a fake sacct each append a word to one file, which gives the order of the calls.
        order = self.tmp / "order.txt"
        (self.bin / "sacct").write_text(f"#!/bin/bash\necho sacct >> '{order}'\n")
        recorder = self.tmp / "production_runs.py"
        recorder.write_text(f"with open({str(order)!r}, 'a') as handle:\n    handle.write('record\\n')\n")
        production = [f"PRODUCTION_RUNS_SCRIPT='{recorder}'", "PRODUCTION_RUNS_ARGS=(--job-name perams_cfg2000)"]
        result = self.run_job(exit_code=143, extra=production)
        self.assertEqual(result.returncode, 143, result.stderr)
        self.assertEqual(order.read_text().split(), ["record", "sacct"])

    def test_most_recent_is_refreshed_only_while_it_is_this_jobs_copy(self):
        header = Path(f"{self.stub}_time_20260102_030405_jobid_777.log")
        header.parent.mkdir(parents=True)
        header.write_text(f"header written at submission\nThis file   : {header}\n")
        most_recent = self.package / "most_recent_run_log.log"
        local_copy = self.run_logs_dir / "time_20260102_030405_jobid_777.log"
        # 1. It is the copy of this run log that the submit script made: it follows the run log to its end.
        most_recent.write_text(header.read_text())
        self.assertEqual(self.run_job().returncode, 0)
        self.assert_copy_of(most_recent, header)
        self.assertIn("Status    : success (exit code 0)\n", most_recent.read_text())
        # 2. It is the copy of a run log created later (a job submitted after this one): it stays as it is.
        newer = "header of a newer job\nThis file   : /home/run_logs/cfg2004_time_20260103_000000_jobid_778.log\n"
        most_recent.write_text(newer)
        self.assertEqual(self.run_job().returncode, 0)
        self.assertEqual(most_recent.read_text(), newer)
        self.assert_copy_of(local_copy, header)  # this job's own copy is written all the same
        # 3. Both are symbolic links to this run log, as the code before the copies made them (a job still in the
        # queue when the copies came): they become copies.
        for link in (most_recent, local_copy):
            link.unlink()
            link.symlink_to(header)
        result = self.run_job()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        self.assert_copy_of(most_recent, header)
        self.assert_copy_of(local_copy, header)
        self.assertEqual(sorted(path.name for path in self.run_logs_dir.iterdir()), [local_copy.name])

    def test_copies_that_cannot_be_written_change_nothing_else(self):
        # run_logs/ is read-only, so no copy can be made there: the run log itself is complete all the same, and the
        # job keeps its own exit status.
        header = Path(f"{self.stub}_time_20260102_030405_jobid_777.log")
        header.parent.mkdir(parents=True)
        header.write_text(f"header written at submission\nThis file   : {header}\n")
        self.run_logs_dir.mkdir()
        os.chmod(self.run_logs_dir, stat.S_IRUSR | stat.S_IXUSR)  # r-x: no new files
        if os.access(self.run_logs_dir, os.W_OK):
            self.skipTest("this user can write into read-only folders (root)")
        result = self.run_job(exit_code=3)
        self.assertEqual(result.returncode, 3)
        self.assertIn("Status    : failed (exit code 3)\n", header.read_text())
        self.assertIn("fake sacct output\n", header.read_text())
        self.assertEqual(list(self.run_logs_dir.iterdir()), [])

    def test_builds_header_and_copies_when_none_was_written(self):
        result = self.run_job()
        self.assertEqual(result.returncode, 0, result.stderr)
        (run_log,) = self.stub.parent.glob("cfg2000_time_*_jobid_777.log")
        content = run_log.read_text()
        self.assertIn("Note        : no submission-time header found", content)
        self.assertIn(f"Submit script : {self.tmp / 'submit.sh'}\n", content)
        self.assertIn(f"This file   : {run_log}\n", content)
        self.assertIn("Status    : success (exit code 0)\n", content)
        # A new run log: both copies are made, and they hold the whole run log, sacct footer included.
        self.assert_copy_of(self.run_logs_dir / run_log.name[len("cfg2000_") :], run_log)
        self.assert_copy_of(self.package / "most_recent_run_log.log", run_log)

    def test_jobs_generated_before_the_stub_keep_their_old_run_log(self):
        # A job generated (and maybe submitted) with the old code: its SLURM script sets no RUN_LOG_STUB, and its
        # run log is a plain file in run_logs/.
        self.run_logs_dir.mkdir()
        old = self.run_logs_dir / "time_20260102_030405_jobid_777.log"
        old.write_text("header written by run_jobs.py\n")
        result = self.run_job(with_stub=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("--- Runtime (compute node) ---", old.read_text())
        self.assertFalse(self.stub.parent.exists())
        # The run log itself is in run_logs/: no copy is made, neither there nor as most_recent_run_log.log.
        self.assertEqual(list(self.run_logs_dir.iterdir()), [old])
        self.assertFalse((self.package / "most_recent_run_log.log").exists())
        # Without a header, the fallback header goes into run_logs/ as a plain file, as before.
        old.unlink()
        self.run_job(with_stub=False)
        (fallback,) = self.run_logs_dir.glob("time_*_jobid_777.log")
        self.assertFalse(fallback.is_symlink())
        self.assertIn("no submission-time header found", fallback.read_text())
        self.assertEqual(list(self.run_logs_dir.iterdir()), [fallback])
        self.assertFalse((self.package / "most_recent_run_log.log").exists())


# ---------------------------------------------------------------------------
# The generated SLURM job script
# ---------------------------------------------------------------------------


class SlurmJobScriptTest(TempFolderTest):
    """The SLURM job script rendered from jinja_templates/slurm_job.sh.jinja, run with bash on a fake compute node.

    The script sources quda-laph-build/aux_scripts/config.sh and quda-laph-run/scripts/run_log.sh from the
    repository root it was generated for. Here that root is a fake one in the temporary folder: its config.sh is a
    stand-in (the real one loads modules and creates folders in the build tree), its run_log.sh a link to the real
    one. srun and sacct are fakes on PATH; srun records its arguments, one per line, and two variables of the
    environment quda_laph would run in.

    The fake root's folder name holds characters that bash treats specially even inside double quotes ($, ") or
    that end a single-quoted word ('), so the tests that run the script also check that every path built from the
    root (config.sh, the quda_laph executable, the run-log helper, ...) reaches bash literally.
    """

    FAKE_SRUN = """#!/bin/bash
printf '%s\\n' "$@" > "$(dirname "$0")/srun_args"
printf '%s\\n' "FAKE_BUILD_ENV=${FAKE_BUILD_ENV:-}" "OMP_NUM_THREADS=${OMP_NUM_THREADS:-}" > "$(dirname "$0")/srun_env"
"""

    def setUp(self):
        super().setUp()
        for name, text in (("srun", self.FAKE_SRUN), ("sacct", "#!/bin/bash\necho 'fake sacct output'\n")):
            (self.bin / name).write_text(text)
            os.chmod(self.bin / name, 0o755)
        # The fake repository root, with the two files the job script sources from it. Its name has a space, a "$HOME"
        # that bash would expand inside double quotes, double quotes that would end them, and a single quote, which
        # shlex.quote() (the template's shell_quote filter) has to escape: see the class docstring.
        self.repo = self.tmp / 'repo $HOME "it\'s"'
        (self.repo / "quda-laph-run" / "scripts").mkdir(parents=True)
        (self.repo / "quda-laph-run" / "scripts" / "run_log.sh").symlink_to(RUN_LOG_SH)
        self.config_sh = self.repo / "quda-laph-build" / "aux_scripts" / "config.sh"
        self.config_sh.parent.mkdir(parents=True)
        # A stand-in for a successful environment set-up: it exports a variable of its own, and a thread count that
        # the yaml's settings must override (the script exports those after sourcing config.sh).
        self.config_sh.write_text("export FAKE_BUILD_ENV=loaded OMP_NUM_THREADS=99\n")
        # full.yaml's perams job (4 nodes x 4 GPUs, npartitions 2 2 2 2, no GPU monitor), with its job files in the
        # temporary folder, whose name has spaces.
        config = schema.load_yaml(FIXTURES_DIR / "full.yaml")
        files = self.tmp / "job files"
        config["paths"]["output_dir"] = str(self.tmp / "runs")
        for key, name in (("input_xml_file", "in_{job}_{cfg}.xml"), ("submit_script_file", "submit_{job}_{cfg}.sh"),
                          ("slurm_job_file", "job_{job}_{cfg}.sh"), ("slurm_out_file", "out/{job}_{cfg}.out"),
                          ("quda_laph_log_file", "log/{job}_{cfg}.log"), ("run_log_stub", "run logs/cfg{cfg}")):  # fmt: skip
            config["paths"][key] = f"{files}/{name}"
        resolved = path_policy.resolve_job(config, config["jobs"][0], 2000, GENERATED_AT, where="jobs[0]")
        self.resolved = resolved
        self.job_files = resolved.job_files
        self.exec_path = repo_paths.quda_laph_exec_path(self.repo)  # need not exist: srun is a fake
        self.script = Path(self.job_files["slurm_job_file"])
        self.script.parent.mkdir(parents=True)
        # Rendered as generate_jobs.py does it (render_job_files()); h5_manifest=None: a job without HDF5 conversion.
        self.script.write_text(
            render.render_slurm_script(
                resolved.job,
                resolved.config["cluster"],
                "perams_cfg2000",
                2000,
                self.repo,
                self.exec_path,
                self.tmp / "runs" / "cfg2000",
                self.tmp / "run.yaml",
                job_files=self.job_files,
                run_package_dir=self.package,
                h5_manifest=None,
                job_folder=JOB_FOLDER,
                production_runs=None,
            )
        )
        # The folders the submit script makes before sbatch: the job script writes quda_laph's log into the first.
        Path(self.job_files["quda_laph_log_file"]).parent.mkdir(parents=True)
        Path(self.job_files["run_log_stub"]).parent.mkdir(parents=True)

    def run_script(self) -> subprocess.CompletedProcess:
        """Run the job script with bash, as SLURM would run job 777 (minus #SBATCH, which bash reads as comments)."""
        return subprocess.run(["bash", str(self.script)], capture_output=True, text=True, cwd=self.tmp,
                              env=self.env(SLURM_JOB_ID="777", SLURM_JOB_NODELIST="node[01-04]"))  # fmt: skip

    def run_log(self) -> Path:
        """The run log of job 777 under the job's run_log_stub (exactly one)."""
        stub = Path(self.job_files["run_log_stub"])
        (run_log,) = stub.parent.glob(f"{stub.name}_time_*_jobid_777.log")
        return run_log

    def test_quda_laph_gets_its_executable_and_input_as_single_arguments(self):
        result = self.run_script()
        self.assertEqual(result.returncode, 0, result.stderr)
        # srun -n <nodes x gpus_per_node> <quda_laph> -i <input XML> -npartitions X Y Z T. The executable and the
        # input XML have spaces in their paths, and must still arrive as one argument each.
        self.assertEqual(
            (self.bin / "srun_args").read_text().splitlines(),
            ["-n", "16", str(self.exec_path), "-i", self.job_files["input_xml_file"], "-npartitions", "2", "2", "2", "2"],
        )  # fmt: skip
        self.assertIn("Status    : success (exit code 0)\n", self.run_log().read_text())

    def test_quda_laph_runs_in_the_build_environment_with_the_yaml_settings(self):
        self.assertEqual(self.run_script().returncode, 0)
        # srun ran in the environment config.sh set up, and with the yaml's thread count (full.yaml: omp_threads 16)
        # instead of config.sh's 99: the script exports its own settings after sourcing config.sh.
        self.assertEqual((self.bin / "srun_env").read_text().splitlines(),
                         ["FAKE_BUILD_ENV=loaded", "OMP_NUM_THREADS=16"])  # fmt: skip

    def test_a_failed_environment_set_up_still_ends_the_run_log(self):
        # setup_env.sh, sourced by config.sh, ends the job with `exit 1` when the CUDA or FlexiBLAS module did not
        # load. The run log must still get its runtime block, Result section and sacct footer: config.sh is
        # sourced after init_run_log has installed the EXIT trap that writes them.
        self.config_sh.write_text(
            "echo 'setup_env.sh: could not determine CUDA toolkit root (CUDA_HOME/CUDA_ROOT/EBROOTCUDA all unset); "
            "is the CUDA module loaded?' >&2\n"
            "exit 1\n"
        )
        # The header the submit script wrote at submission, as in every job submitted with its submit script.
        stub = Path(self.job_files["run_log_stub"])
        header = Path(f"{stub}_time_20260102_030405_jobid_777.log")
        header.write_text(f"header written at submission\nThis file   : {header}\n")
        result = self.run_script()
        self.assertEqual(result.returncode, 1)  # setup_env.sh's exit status is the job's
        self.assertIn("could not determine CUDA toolkit root", result.stderr)  # the reason: in SLURM's output file
        self.assertEqual(self.run_log(), header)  # continued, not a second run log
        content = header.read_text()
        self.assertTrue(
            content.startswith(
                f"header written at submission\nThis file   : {header}\n\n--- Runtime (compute node) ---\n"
            )
        )
        self.assertIn("Status    : failed (exit code 1)\n", content)
        self.assertIn("fake sacct output\n", content)
        self.assertNotIn("quda_laph     :", content)  # quda_laph never started ...
        self.assertFalse((self.bin / "srun_args").exists())  # ... and srun was never called
        # The copy in run_logs/ ends the same way: it was written again at the end, after the Result section.
        self.assert_copy_of(self.package / "run_logs" / header.name[len("cfg2000_") :], header)


class SlurmJobScriptAnalysisTest(SlurmJobScriptTest):
    """The perambulator analysis at the end of a job script that checks its HDF5 files (wiki/Perambulator-analysis.md).

    The same job as SlurmJobScriptTest (whose tests also run again on this script), rendered with its HDF5 manifest,
    so that the script ends with the HDF5 check and the analysis step. The check is a stand-in that only reports
    success (it is tested in test_h5_check.py); scripts/peram_analysis.sh is the real one. `module` and `python3`
    are fakes on PATH: python3 records its arguments and exits with $FAKE_ANALYZER_STATUS, `python3 -c` (the import
    check) succeeds.
    """

    def setUp(self):
        super().setUp()
        scripts = self.repo / "quda-laph-run" / "scripts"
        (scripts / "h5_check.sh").write_text(
            'run_h5_check() { H5_STATUS=ok; H5_EXIT=0; echo "fake check"; }\n'
            "skip_h5_check() { H5_STATUS=skipped; H5_EXIT=0; }\n"
        )
        (scripts / "peram_analysis.sh").symlink_to(PERAM_ANALYSIS_SH)
        for name, text in (
            ("module", '#!/bin/bash\necho "module $*" >> "$(dirname "$0")/module_calls"\n'),
            ("python3", '#!/bin/bash\n[[ $1 == -c ]] && exit 0\nprintf "%s\\n" "$@" > "$(dirname "$0")/python3_args"\n'
                        'exit "${FAKE_ANALYZER_STATUS:-0}"\n'),
        ):  # fmt: skip
            (self.bin / name).write_text(text)
            os.chmod(self.bin / name, 0o755)
        self.run_dir = self.tmp / "runs" / "cfg2000"
        manifest = h5_manifest.build_manifest(self.resolved, "perams_cfg2000", self.run_dir)
        self.script.write_text(
            render.render_slurm_script(
                self.resolved.job, self.resolved.config["cluster"], "perams_cfg2000", 2000, self.repo,
                self.exec_path, self.run_dir, self.tmp / "run.yaml", job_files=self.job_files,
                run_package_dir=self.package, h5_manifest=manifest, job_folder=JOB_FOLDER,
                production_runs=None,
            )
        )  # fmt: skip

    def run_script(self, **extra) -> subprocess.CompletedProcess:
        """Run the job script as job 777, with the analysis switch and the fake analyzer's status in `extra`."""
        env = self.env(SLURM_JOB_ID="777", SLURM_JOB_NODELIST="node[01-04]")
        env.pop("QUDA_LAPH_RUN_ANALYZE", None)  # the test decides, not the shell that runs the tests
        env.update(extra)
        return subprocess.run(["bash", str(self.script)], capture_output=True, text=True, cwd=self.tmp, env=env)

    def test_the_analysis_runs_only_when_requested(self):
        result = self.run_script()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("fake check", result.stdout)
        self.assertIn("Perambulator analysis: not requested", result.stdout)
        self.assertFalse((self.bin / "python3_args").exists())
        self.assertNotIn("Analysis      :", self.run_log().read_text())

    def test_the_analysis_gets_the_jobs_manifest_and_the_repositorys_folders(self):
        result = self.run_script(QUDA_LAPH_RUN_ANALYZE="1")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.bin / "module_calls").read_text(), "module load matplotlib\n")
        self.assertEqual((self.bin / "python3_args").read_text().splitlines(), [
            "-B", str(self.repo / "quda-laph-run" / "analyze_perambulators.py"),
            "--manifest", str(self.run_dir / "h5_check" / JOB_FOLDER / "manifest.json"),
            "--jobid", "777", "--output-dir", str(self.repo / "quda-laph-run" / "run_analysis"),
            "--run-log", str(self.run_log()),
        ])  # fmt: skip
        run_log = self.run_log().read_text()
        self.assertRegex(run_log, r"  Analysis      : \d+s \(ok\)\n")
        self.assertIn("Status    : success (exit code 0)", run_log)
        # The copies in quda-laph-run/ hold the whole run log, with what was appended after the job started (the
        # Analysis line, the Result block): finalize_run_log wrote them again at the end. (No submit script ran, so
        # the job made the run log, and both copies, itself.)
        self.assert_copy_of(self.package / "run_logs" / self.run_log().name[len("cfg2000_") :], self.run_log())
        self.assert_copy_of(self.package / "most_recent_run_log.log", self.run_log())

    def test_a_failed_analysis_keeps_the_jobs_exit_status(self):
        result = self.run_script(QUDA_LAPH_RUN_ANALYZE="1", FAKE_ANALYZER_STATUS="2")
        self.assertEqual(result.returncode, 0, result.stderr)
        run_log = self.run_log().read_text()
        self.assertIn("(FAILED, exit code 2", run_log)
        self.assertIn("Status    : success (exit code 0)", run_log)


# ---------------------------------------------------------------------------
# run_jobs.py
# ---------------------------------------------------------------------------


class RunJobsTest(TempFolderTest):
    """run_jobs.main() with the submissions replaced by canned submit-script output (no SLURM needed)."""

    def setUp(self):
        super().setUp()
        config = schema.load_yaml(FIXTURES_DIR / "full.yaml")
        config["jobs"] = [config["jobs"][0]]  # only the perams job: one submission per config
        self.yaml_path = self.tmp / "run.yaml"
        self.yaml_path.write_text(yaml.safe_dump(config))
        # The job's folder as generate_jobs.py makes it: one per generation, jobs/<name>_timestamp<timestamp>/.
        self.submit_script = self.package / "jobs" / JOB_FOLDER / "submit_job.sh"
        self.submit_script.parent.mkdir(parents=True)

    def run_main(self, submit_output: str, *options: str):
        """Run run_jobs.main() for config 2000; return (stdout, stderr, exit status, the commands run).

        `options` are added to the command line, e.g. "--analyze". The environment each submit script got is kept in
        self.envs, one per command.
        """
        commands = []
        self.envs = []

        def fake_run(command, **kwargs):
            commands.append(command)
            self.envs.append(kwargs.get("env"))
            return subprocess.CompletedProcess(command, 0, stdout=submit_output, stderr="")

        stdout, stderr, status = io.StringIO(), io.StringIO(), None
        argv = ["run_jobs.py", "--yaml", str(self.yaml_path), "--cfg", "2000", *options]
        with mock.patch.object(run_jobs, "HERE", self.package), \
                mock.patch.object(run_jobs.subprocess, "run", side_effect=fake_run), \
                mock.patch.object(sys, "argv", argv), \
                contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):  # fmt: skip
            try:
                run_jobs.main()
            except SystemExit as exit_:
                status = exit_.code
        return stdout.getvalue(), stderr.getvalue(), status, commands

    def test_current_submit_scripts_write_their_own_run_log(self):
        self.submit_script.write_text("# stands in for a generated submit script\n")
        output = "JOBID=55\nRUN_DIR=/fake/run dir/cfg2000\nRUN_LOG_STUB=/h/run_logs/A/cfg2000\n" \
                 "RUN_LOG=/h/run_logs/A/cfg2000_time_20260101_000000_jobid_55.log\n"  # fmt: skip
        stdout, stderr, status, commands = self.run_main(output)
        self.assertIsNone(status, stderr)
        self.assertEqual(commands, [["bash", str(self.submit_script)]])  # through bash, not executed directly
        self.assertIn("    Run log: /h/run_logs/A/cfg2000_time_20260101_000000_jobid_55.log\n", stdout)
        self.assertFalse((self.package / "run_logs").exists())  # run_jobs.py wrote no header of its own
        # A submit script whose run log could not be written: a warning, nothing else.
        stdout, stderr, status, _ = self.run_main("JOBID=55\nRUN_DIR=/r/cfg2000\nRUN_LOG_STUB=/h/cfg2000\n")
        self.assertIsNone(status, stderr)
        self.assertIn("could not write its run log", stderr)
        self.assertFalse((self.package / "run_logs").exists())

    def test_old_submit_scripts_still_get_a_header(self):
        self.submit_script.write_text("# an old submit_job.sh\n")
        stdout, stderr, status, _ = self.run_main("Submitted batch job 56\nJOBID=56\nRUN_DIR=/fake/runs/cfg2000\n")
        self.assertIsNone(status, stderr)
        (header,) = (self.package / "run_logs").glob("time_*_jobid_56.log")
        self.assertIn(f"    Run log: {header}\n", stdout)
        # The paths of the old layout: the job's files in the run directory.
        self.assertIn("XML path    : /fake/runs/cfg2000/in_params_perams_cfg2000.xml\n", header.read_text())

    def test_dangling_links_are_named(self):
        self.submit_script.symlink_to(self.tmp / "purged" / "submit.sh")
        _, stderr, status, commands = self.run_main("")
        self.assertEqual(status, 1)
        self.assertEqual(commands, [])  # nothing is submitted
        self.assertIn("The submit scripts of the following jobs no longer exist (their links point nowhere):", stderr)
        self.assertIn(f"perams_cfg2000: {self.submit_script} -> {self.tmp / 'purged' / 'submit.sh'}", stderr)

    # --- Which generation of a job is submitted (jobs/<name>_timestamp<timestamp>/) ---

    def make_generation(self, folder: str) -> Path:
        """Create jobs/<folder>/submit_job.sh, standing in for the submit script of a generated job; return it."""
        script = self.package / "jobs" / folder / "submit_job.sh"
        script.parent.mkdir(parents=True, exist_ok=True)
        script.write_text("# stands in for a generated submit script\n")
        return script

    def test_the_newest_generation_is_submitted(self):
        self.submit_script.write_text("# stands in for a generated submit script\n")  # JOB_FOLDER: 20260101_123045
        self.make_generation("perams_cfg2000_timestamp20251231_235959")  # an older generation
        self.make_generation("perams_cfg2000")  # a folder of older code (before the timestamp)
        self.make_generation("perams_cfg20000_timestamp20270101_000000")  # another job (config 20000), newer
        stdout, stderr, status, commands = self.run_main(self.SUBMIT_OUTPUT)
        self.assertIsNone(status, stderr)
        self.assertEqual(commands, [["bash", str(self.submit_script)]])
        self.assertIn("Note: perams_cfg2000: submitting its newest generation, 20260101_123045; jobs/ also holds 1 "
                      "older one(s) (20251231_235959) - pick one with --timestamp\n", stdout)  # fmt: skip
        self.assertIn(f"--- Submitting perams_cfg2000 (jobs/{JOB_FOLDER}/) ---\n", stdout)

    def test_timestamp_picks_a_generation(self):
        self.submit_script.write_text("# stands in for a generated submit script\n")
        older = self.make_generation("perams_cfg2000_timestamp20251231_235959")
        stdout, stderr, status, commands = self.run_main(self.SUBMIT_OUTPUT, "--timestamp", "20251231_235959")
        self.assertIsNone(status, stderr)
        self.assertEqual(commands, [["bash", str(older)]])
        self.assertNotIn("Note:", stdout)  # the generation was asked for: nothing to explain

    def test_a_missing_generation_stops_the_batch(self):
        self.submit_script.write_text("# stands in for a generated submit script\n")
        _, stderr, status, commands = self.run_main(self.SUBMIT_OUTPUT, "--timestamp", "20250101_000000")
        self.assertEqual(status, 1)
        self.assertEqual(commands, [])  # nothing is submitted
        self.assertIn("The following jobs have not been generated at 20250101_000000 (missing "
                      "jobs/<name>_timestamp20250101_000000/submit_job.sh):", stderr)  # fmt: skip
        # The generations the job does have, to correct a wrong timestamp with.
        self.assertIn("  - perams_cfg2000 (its generations in jobs/: 20260101_123045)\n", stderr)
        self.assertIn("(with the --timestamp it prints)", stderr)

    def test_a_malformed_timestamp_is_refused(self):
        # Not YYYYMMDD_HHMMSS, or no real date and time (month 13): argparse's usage error (exit status 2).
        for value in ("2026-01-01", "20260101", "20261301_000000", "20260101_123045x", "20260101_1230456"):
            with self.subTest(value=value):
                _, stderr, status, commands = self.run_main(self.SUBMIT_OUTPUT, "--timestamp", value)
                self.assertEqual(status, 2)
                self.assertEqual(commands, [])
                self.assertIn("is not a timestamp YYYYMMDD_HHMMSS", stderr)

    def test_jobs_of_older_code_are_still_submitted(self):
        # A job generated before the job folders got the timestamp has its links in jobs/<name>/: without a
        # timestamped folder of the job, that one is submitted, with a note.
        self.submit_script.parent.rmdir()
        old = self.make_generation("perams_cfg2000")
        stdout, stderr, status, commands = self.run_main(self.SUBMIT_OUTPUT)
        self.assertIsNone(status, stderr)
        self.assertEqual(commands, [["bash", str(old)]])
        self.assertIn("Note: perams_cfg2000: submitting jobs/perams_cfg2000/, generated before the job folders got "
                      "the timestamp of their generation\n", stdout)  # fmt: skip
        # It has no timestamp, so --timestamp never picks it.
        _, stderr, status, commands = self.run_main(self.SUBMIT_OUTPUT, "--timestamp", "20260101_123045")
        self.assertEqual(status, 1)
        self.assertEqual(commands, [])
        self.assertIn("  - perams_cfg2000 (its generations in jobs/: none)\n", stderr)

    def test_jobs_that_were_never_generated(self):
        # The newest generation's folder exists, but without its submit script (e.g. an interrupted generation): it
        # is named, and nothing is submitted - not even an older generation, which might not be the one meant.
        self.make_generation("perams_cfg2000_timestamp20251231_235959")
        _, stderr, status, commands = self.run_main(self.SUBMIT_OUTPUT)
        self.assertEqual(status, 1)
        self.assertEqual(commands, [])
        self.assertIn(f"  - perams_cfg2000 (its newest folder, jobs/{JOB_FOLDER}/, has no submit_job.sh)\n", stderr)
        # No folder of the job at all.
        self.submit_script.parent.rmdir()
        for older in (self.package / "jobs").glob("perams_cfg2000_*"):
            (older / "submit_job.sh").unlink()
            older.rmdir()
        _, stderr, status, commands = self.run_main(self.SUBMIT_OUTPUT)
        self.assertEqual(status, 1)
        self.assertEqual(commands, [])
        self.assertIn("The following jobs have not been generated yet (missing jobs/<name>_timestamp<timestamp>/"
                      "submit_job.sh, and no jobs/<name>/submit_job.sh of older code either):", stderr)  # fmt: skip
        self.assertIn("  - perams_cfg2000\n", stderr)

    # --- --analyze (wiki/Perambulator-analysis.md) ---

    SUBMIT_OUTPUT = "JOBID=57\nRUN_DIR=/r/cfg2000\nRUN_LOG_STUB=/h/cfg2000\nRUN_LOG=/h/cfg2000_jobid_57.log\n"

    def write_job_script(self, text: str) -> None:
        """The job's SLURM script, where generate_jobs.py links it: jobs/<name>/in_job_<name>.sh."""
        self.submit_script.write_text("# stands in for a generated submit script\n")
        (self.submit_script.parent / schema.sh_filename("perams_cfg2000")).write_text(text)

    def test_analyze_switches_the_analysis_on_through_the_environment(self):
        self.write_job_script("run_h5_check ...\nrun_perambulator_analysis ...\n")
        stdout, stderr, status, commands = self.run_main(self.SUBMIT_OUTPUT, "--analyze")
        self.assertIsNone(status, stderr)
        self.assertEqual(len(commands), 1)
        self.assertEqual(self.envs[0][run_jobs.ANALYZE_ENV], "1")
        self.assertEqual(self.envs[0]["PATH"], os.environ["PATH"])  # the rest of the environment is passed on
        self.assertIn(f"    Analysis: on - PDFs at the end of the job in {run_jobs.ANALYSIS_DIR}/57_*.pdf\n", stdout)
        # Without --analyze: 0, also when the shell has it set from an earlier session - only the option decides.
        with mock.patch.dict(os.environ, {run_jobs.ANALYZE_ENV: "1"}):
            stdout, stderr, status, _ = self.run_main(self.SUBMIT_OUTPUT)
        self.assertIsNone(status, stderr)
        self.assertEqual(self.envs[0][run_jobs.ANALYZE_ENV], "0")
        self.assertNotIn("Analysis:", stdout)

    def test_jobs_generated_for_the_conversion_are_refused(self):
        # Generated by workspace commit 6816368 or earlier: the script ends with the HDF5 conversion (with or without
        # the analysis), and its input names the binary files of a quda_laph that did not write HDF5. Refused with or
        # without --analyze, before anything is submitted.
        for text in ("run_h5_conversion ...\n", "run_h5_conversion ...\nrun_perambulator_analysis ...\n"):
            for options in ((), ("--analyze",), ("--dry-run",)):
                with self.subTest(text=text, options=options):
                    self.write_job_script(text)
                    _, stderr, status, commands = self.run_main(self.SUBMIT_OUTPUT, *options)
                    self.assertEqual(status, 1)
                    self.assertEqual(commands, [])  # nothing is submitted
                    self.assertIn("generated by workspace commit 6816368 or earlier", stderr)
                    self.assertIn("  - perams_cfg2000\n", stderr)
                    self.assertIn("fyn run generate_jobs.py", stderr)

    def test_analyze_notes_jobs_without_a_conversion(self):
        self.write_job_script("srun quda_laph ...\n")  # a checks or merge job of earlier code: no HDF5 check
        stdout, stderr, status, commands = self.run_main(self.SUBMIT_OUTPUT, "--analyze")
        self.assertIsNone(status, stderr)
        self.assertEqual(len(commands), 1)
        self.assertIn("Note: perams_cfg2000 writes no perambulator HDF5 files", stdout)
        self.assertNotIn("Analysis: on", stdout)

    def test_analyze_warns_when_sbatch_may_not_pass_the_switch_on(self):
        self.write_job_script("run_h5_check ...\nrun_perambulator_analysis ...\n")
        with mock.patch.dict(os.environ, {"SBATCH_EXPORT": "NONE"}):
            _, stderr, status, _ = self.run_main(self.SUBMIT_OUTPUT, "--analyze")
        self.assertIsNone(status, stderr)
        self.assertIn("SBATCH_EXPORT=NONE is set", stderr)
        with mock.patch.dict(os.environ, {"SBATCH_EXPORT": "ALL,OTHER=1"}):
            _, stderr, _, _ = self.run_main(self.SUBMIT_OUTPUT, "--analyze")
        self.assertNotIn("SBATCH_EXPORT", stderr)

    def test_analyze_dry_run(self):
        self.write_job_script("run_h5_check ...\nrun_perambulator_analysis ...\n")
        stdout, stderr, status, commands = self.run_main("", "--analyze", "--dry-run")
        self.assertIsNone(status, stderr)
        self.assertEqual(commands, [])
        self.assertIn(f"  {self.submit_script}  (with the perambulator analysis)\n", stdout)


if __name__ == "__main__":
    unittest.main()

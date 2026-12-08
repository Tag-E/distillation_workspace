#!/usr/bin/env python3
"""Tests of the record of development runs and of its cleanup (scripts/devel_data.py, clean_devel_data.py).

What is tested
--------------
  - walk_up(): the topmost missing folder of a path (the "root" a generation creates), the folders of the repository
    that count as existing, and a folder that cannot be looked at (EACCES), which gives no root;
  - production_relation(): the production home folders of every account and user (at, inside, above), also through
    a symbolic link of the literal start of the layout, and the production homes recorded with a generation;
  - the ledger: records written and read back (also a path with a newline or a tab), the comment header, a
    half-written line, malformed lines, and the lock, which a second process cannot take while the first holds it;
  - plan_generation(): one root for a fresh home folder, the new folders of an existing one, the folders created at
    run time, and the paths that are never recorded (near a production home, too close to /);
  - discover_submissions(): the run logs of a job found by their content (SLURM script and {timestamp}), the shorter
    header of scripts/run_log.sh, a copy whose run log was purged, a copy of another job with the same id, the most
    recent copy, the PDFs of the analysis (exact names only) and the GPU logs;
  - plan_deletion(): the two tiers (a shared folder is kept until all its users are selected; a generation's own
    files always go), equal paths, a folder made at run time by a generation whose jobs never ran, and targets that
    are not on disk ("gone") or whose file system is not there ("unreachable");
  - the safety checks: check_target() (too close to /, a path that changed, production homes, the repository, the
    user's home folder, the type of a target, files of another user), measure() (hard links once, links never
    followed), queued_jobs() and queue_conflicts() with a fake squeue;
  - execute(): what is deleted, in which order, the records and the deletion log, a folder that can only be deleted in
    part, a refused target, and a job that appears in the queue half-way;
  - clean_devel_data.py: --list, --dry-run, --timestamp, --yaml, --all --yes, the questions of the interactive mode,
    and the refusal when the queue cannot be checked.
generate_jobs.py's side (what a development run records, and a full generate -> submit -> clean cycle) is tested in
test_path_policy.py:GenerateJobsEndToEndTest, which has the machinery to run generate_jobs.main().

Every path is in a temporary folder: the home folder of the user, the repository and the production layout are
injected or patched, so that no test can delete anything outside it.

Usage (from the root of the repository; see wiki/Testing.md):
    ./run_checks.sh tests                                  # every test of the repository, in the test venv
    python3 -m unittest discover tests                     # the same, with any python3
    python3 tests/quda_laph_run/test_devel_data.py         # run this file's tests
"""

import contextlib
import fcntl
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

# This file is tests/quda_laph_run/test_devel_data.py: the root of the repository is two levels up, and the code under
# test is in quda-laph-run/ at that root.
TESTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TESTS_DIR.parents[1]
RUN_PACKAGE_DIR = REPO_ROOT / "quda-laph-run"
# quda-laph-run/, put on sys.path so that `from scripts import ...` and `import clean_devel_data` work however the test
# is started (the same trick the scripts themselves use).
sys.path.insert(0, str(RUN_PACKAGE_DIR))

import clean_devel_data  # noqa: E402  (imports after the sys.path change above)
from scripts import devel_data, path_policy  # noqa: E402

# The generations of the tests: <timestamp>-<pid>, as plan_generation() names them.
G1, G2, G3 = "20260101_100000-11", "20260102_100000-22", "20260103_100000-33"
NOW = datetime(2026, 1, 5, 9, 0, 0)
# The tests that make a folder unreadable or read-only cannot work as root, who may read and delete anything.
AS_ROOT = os.geteuid() == 0


class SandboxTest(unittest.TestCase):
    """A temporary folder with a fake repository (repo/quda-laph-run/ with jobs/ and run_logs/), a fake home folder
    of the user and a folder for the data, and helpers to write records of the ledger."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        # resolve(): the ledger stores real paths, so compare against the same spelling.
        self.tmp = Path(self._tmp.name).resolve()
        self.pkg = self.tmp / "repo" / "quda-laph-run"
        (self.pkg / "jobs").mkdir(parents=True)
        (self.pkg / "run_logs").mkdir()
        self.home = self.tmp / "user_home"
        self.home.mkdir()
        self.data = self.tmp / "data"
        self.data.mkdir()

    def tearDown(self):
        # Give back the permissions some tests take away, so that the temporary folder can be removed.
        for folder, _subfolders, _files in os.walk(self.tmp):
            os.chmod(folder, 0o755)
        self._tmp.cleanup()

    def add(self, generation: str, kind: str, path=None, **fields) -> None:
        """Append one record to the ledger of the fake repository."""
        if path is not None:
            fields["path"] = str(path)
        timestamp = generation.split("-")[0]
        devel_data.append_records(self.pkg, [devel_data.make_record(generation, timestamp, kind, NOW, **fields)])

    def generation(self, generation: str, *, roots=(), runtime_roots=(), writes=(), job=None, job_files=None,
                   complete: bool = True) -> None:  # fmt: skip
        """Record a generation: its roots (made by generate_jobs.py, or `runtime_roots` by its jobs), the folders it
        writes into, and one job named `job` with its folder in jobs/ and its job files ({key: path})."""
        self.add(generation, devel_data.KIND_GENERATION, self.tmp / "run.yaml", homefolder=str(self.data / "home"),
                 production_home=str(self.tmp / "nowhere" / "production"), user="doe1", host="login")  # fmt: skip
        for root in roots:
            self.add(generation, devel_data.KIND_ROOT, root, anchor=str(Path(root).parent),
                     made_by=devel_data.MADE_BY_GENERATE)  # fmt: skip
        for root in runtime_roots:
            self.add(generation, devel_data.KIND_ROOT, root, anchor=str(Path(root).parent),
                     made_by=devel_data.MADE_BY_RUNTIME)  # fmt: skip
        for folder in writes:
            self.add(generation, devel_data.KIND_WRITES, folder)
        if job:
            self.add(generation, devel_data.KIND_JOB_FOLDER, self.pkg / "jobs" / job, job=job)
            for key, path in (job_files or {}).items():
                kind = devel_data.KIND_RUN_LOG_STUB if key == "run_log_stub" else devel_data.KIND_JOB_FILE
                self.add(generation, kind, path, job=job, key=key, spelled=str(path))
        if complete:
            self.add(generation, devel_data.KIND_COMPLETE)

    def entries(self) -> dict:
        """Read the ledger back, with the files of the submitted jobs found."""
        records, warnings = devel_data.read_records(self.pkg)
        self.assertEqual(warnings, [])
        entries = devel_data.read_entries(records)
        devel_data.discover_submissions(entries, self.pkg)
        return entries

    @staticmethod
    def write(path: Path, text: str = "x") -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path


# ---------------------------------------------------------------------------
# walk_up() and the production homes
# ---------------------------------------------------------------------------


class WalkUpTest(SandboxTest):
    def test_the_topmost_missing_folder_is_the_root(self):
        root, anchor = devel_data.walk_up(self.data / "home" / "input_xml" / "A653")
        self.assertEqual((root, anchor), (str(self.data / "home"), str(self.data)))
        # An existing folder is no root; a missing one right inside an existing one is its own root.
        self.assertIsNone(devel_data.walk_up(self.data))
        (self.data / "home").mkdir()
        self.assertEqual(devel_data.walk_up(self.data / "home" / "input_xml")[0], str(self.data / "home" / "input_xml"))

    def test_the_folders_of_the_repository_count_as_existing(self):
        # A fresh clone has no run_analysis/ yet: a job file put inside it never makes run_analysis/ itself a root.
        protected = devel_data.protected_folders(self.pkg)
        root, anchor = devel_data.walk_up(self.pkg / "run_analysis" / "x" / "y", protected)
        self.assertEqual((root, anchor), (str(self.pkg / "run_analysis" / "x"), str(self.pkg / "run_analysis")))
        self.assertIsNone(devel_data.walk_up(self.pkg / "run_analysis", protected))

    @unittest.skipIf(AS_ROOT, "root may look into any folder")
    def test_a_folder_that_cannot_be_looked_at_gives_no_root(self):
        locked = self.tmp / "locked"
        locked.mkdir()
        os.chmod(locked, 0o000)  # nobody may look inside: lstat() of anything in it fails with EACCES, not ENOENT
        self.assertEqual(devel_data.lstat_state(str(locked / "a")), devel_data.UNKNOWN)
        self.assertIsNone(devel_data.walk_up(locked / "a" / "b"))


class ProductionRelationTest(SandboxTest):
    def test_the_layout_of_jsc(self):
        relation = devel_data.production_relation
        self.assertEqual(relation("/p/scratch/proj/doe1/production"), "at")
        self.assertEqual(relation("/p/scratch/otherproj/someone/production/binary_data/A653"), "inside")
        self.assertEqual(relation("/p/scratch/proj/doe1"), "above")
        self.assertEqual(relation("/p/scratch"), "above")
        self.assertIsNone(relation("/p/scratch/proj/doe1/devel"))
        self.assertIsNone(relation("/p/project/proj/doe1/production"))
        # A production home recorded with a generation (e.g. of an older layout) counts too.
        self.assertEqual(relation(str(self.data / "old" / "x"), [str(self.data / "old")]), "inside")
        self.assertEqual(relation(str(self.data), [str(self.data / "old")]), "above")

    def test_a_patched_layout_and_a_linked_spelling(self):
        # The layout is read at every call: patching the table (as a change of the layout would) is followed.
        real_scratch = self.tmp / "real_scratch"
        real_scratch.mkdir()
        os.symlink(real_scratch, self.tmp / "scratch")  # tmp/scratch -> tmp/real_scratch, like a link on a cluster
        layout_home = str(self.tmp / "scratch" / "{account}" / "{userid}" / "production")
        with mock.patch.dict(path_policy.PRODUCTION_LAYOUT, {"homefolder": layout_home}):
            self.assertEqual(devel_data.production_relation(str(self.tmp / "scratch" / "p" / "u" / "production")), "at")
            # The real path of a target goes through the link: the resolved spelling of the layout matches it.
            self.assertEqual(devel_data.production_relation(str(real_scratch / "p" / "u" / "production" / "x")),
                             "inside")  # fmt: skip
            self.assertEqual(devel_data.production_relation(str(real_scratch / "p")), "above")
            self.assertIsNone(devel_data.production_relation(str(real_scratch / "p" / "u" / "devel")))


# ---------------------------------------------------------------------------
# The ledger
# ---------------------------------------------------------------------------


class LedgerTest(SandboxTest):
    def test_records_are_written_and_read_back(self):
        odd = str(self.data / "a\nb\tc é")  # a newline, a tab and a non-ASCII letter in one path
        self.add(G1, devel_data.KIND_ROOT, odd, anchor=str(self.data), made_by="generate_jobs")
        ledger = devel_data.ledger_path(self.pkg)
        text = ledger.read_text()
        self.assertTrue(text.startswith("# devel_data.log - the record of what development runs"))
        self.assertEqual(len([line for line in text.splitlines() if not line.startswith("#")]), 1)
        records, warnings = devel_data.read_records(self.pkg)
        self.assertEqual(warnings, [])
        self.assertEqual(records[0]["path"], odd)
        self.assertEqual(records[0]["generation"], G1)
        self.assertEqual(records[0]["time"], "2026-01-05 09:00:00")

    def test_a_half_written_line_and_malformed_lines_are_skipped(self):
        self.add(G1, devel_data.KIND_COMPLETE)
        ledger = devel_data.ledger_path(self.pkg)
        with open(ledger, "a") as handle:
            handle.write('{"generation": "cut sh')  # a write that was cut short: no newline at the end
        self.add(G2, devel_data.KIND_COMPLETE)  # starts on a line of its own
        with open(ledger, "a") as handle:
            handle.write('["a list"]\n{"kind": "root"}\n')
        records, warnings = devel_data.read_records(self.pkg)
        self.assertEqual([record["generation"] for record in records], [G1, G2])
        self.assertEqual(len(warnings), 3)
        self.assertIn("is not a record of the ledger - skipped", warnings[0])

    def test_the_lock_keeps_a_second_process_out(self):
        # A second python process takes the lock, says so, and holds it until its input is closed.
        code = ("import sys; sys.path.insert(0, sys.argv[1]); from scripts import devel_data; from pathlib import Path\n"
                "with devel_data.ledger_lock(Path(sys.argv[2])):\n    print('held', flush=True); sys.stdin.read()")  # fmt: skip
        holder = subprocess.Popen([sys.executable, "-c", code, str(RUN_PACKAGE_DIR), str(self.pkg)],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)  # fmt: skip
        try:
            self.assertEqual(holder.stdout.readline().strip(), "held")
            fd = os.open(devel_data.devel_data_dir(self.pkg) / devel_data.LOCK_NAME, os.O_RDWR)
            try:
                with self.assertRaises(OSError):
                    fcntl.lockf(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                holder.stdin.close()
                holder.wait(timeout=30)
                fcntl.lockf(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)  # free again once the holder is gone
            finally:
                os.close(fd)
        finally:
            if holder.poll() is None:
                holder.kill()
            holder.wait()


# ---------------------------------------------------------------------------
# plan_generation()
# ---------------------------------------------------------------------------


class PlanGenerationTest(SandboxTest):
    def job(self, home: Path, run_dir: Path, **changes) -> devel_data.JobPaths:
        """A JobPaths with the default job files under `home`."""
        files = {key: str(home / kind / f"cfg1_perams_timestamp20260101_100000_{kind}") for key, kind in
                 (("input_xml_file", "input_xml"), ("submit_script_file", "submit_script"),
                  ("slurm_job_file", "slurm_job"), ("slurm_out_file", "slurm_out"),
                  ("quda_laph_log_file", "quda_laph_log"))}  # fmt: skip
        files["run_log_stub"] = str(home / "run_logs" / "cfg1")
        fields = dict(folder="perams_cfg0001_timestamp20260101_100000",
                      job_dir=str(self.pkg / "jobs" / "perams_cfg0001_timestamp20260101_100000"), job_files=files,
                      run_dir=str(run_dir), write_dirs=sorted({str(Path(p).parent) for p in files.values()}),
                      runtime_dirs=[str(run_dir)], outputs=[str(home / "eig" / "eigenvector")], h5_outputs=[],
                      h5_work_dir=None)  # fmt: skip
        fields.update(changes)
        return devel_data.JobPaths(**fields)

    def plan(self, home: Path, folders: list, jobs: list, production_home=None) -> devel_data.GenerationPlan:
        return devel_data.plan_generation(
            run_package_dir=self.pkg, timestamp="20260101_100000", yaml_path=self.tmp / "run.yaml",
            homefolder=str(home), production_home=str(production_home or self.tmp / "nowhere" / "production"),
            folders_to_create=[str(f) for f in folders], jobs=jobs, home=str(self.home), pid=7, now=NOW,
        )  # fmt: skip

    def roots(self, plan) -> dict:
        return {r["path"]: r["made_by"] for r in plan.records if r["kind"] == devel_data.KIND_ROOT}

    def test_a_fresh_home_folder_is_one_root(self):
        home = self.data / "home"
        run_dir = home / "runs" / "cfg0001"
        plan = self.plan(home, [home / "input_xml", home / "runs", home / "eig"], [self.job(home, run_dir)])
        self.assertEqual(plan.generation, "20260101_100000-7")
        self.assertEqual(self.roots(plan), {str(home): devel_data.MADE_BY_GENERATE})
        kinds = [r["kind"] for r in plan.records]
        self.assertEqual(kinds[0], devel_data.KIND_GENERATION)
        self.assertEqual(kinds.count(devel_data.KIND_JOB_FILE), 5)
        self.assertEqual(kinds.count(devel_data.KIND_RUN_LOG_STUB), 1)
        self.assertNotIn(devel_data.KIND_COMPLETE, kinds)  # appended by generate_jobs.py once the files are written
        job_file = next(r for r in plan.records if r.get("key") == "slurm_job_file")
        self.assertEqual(
            job_file["spelled"], str(home / "slurm_job" / "cfg1_perams_timestamp20260101_100000_slurm_job")
        )
        self.assertEqual(plan.warnings, [])

    def test_an_existing_home_folder_gives_its_new_folders_and_the_runtime_ones(self):
        home = self.data / "home"
        (home / "runs").mkdir(parents=True)  # the folder of the run directories exists from an earlier run
        run_dir = home / "runs" / "cfg0001"
        job = self.job(home, run_dir, runtime_dirs=[str(run_dir), str(home / "h5" / "tsrc0")])
        plan = self.plan(home, [home / "input_xml" / "A", home / "slurm_job" / "A"], [job])
        self.assertEqual(self.roots(plan), {str(home / "input_xml"): devel_data.MADE_BY_GENERATE,
                                            str(home / "slurm_job"): devel_data.MADE_BY_GENERATE,
                                            str(run_dir): devel_data.MADE_BY_RUNTIME,
                                            str(home / "h5"): devel_data.MADE_BY_RUNTIME})  # fmt: skip

    def test_paths_near_a_production_home_or_too_close_to_root_are_not_recorded(self):
        layout_home = str(self.data / "scratch" / "{account}" / "{userid}" / "production")
        home = self.data / "scratch" / "proj" / "doe1" / "production"
        with mock.patch.dict(path_policy.PRODUCTION_LAYOUT, {"homefolder": layout_home}):
            plan = self.plan(home, [home / "input_xml"], [self.job(home, home / "runs" / "cfg0001")])
        self.assertEqual(self.roots(plan), {})
        # Only the job's folder in quda-laph-run/jobs/ is recorded: it holds nothing but links, outside the production
        # home (deleting a link never touches what it points to).
        self.assertEqual([r["kind"] for r in plan.records], [devel_data.KIND_GENERATION, devel_data.KIND_JOB_FOLDER])
        self.assertIn("is inside a production home folder, but paths.production is false", plan.warnings[0])
        self.assertIn("not recorded for clean_devel_data.py (", plan.warnings[1])
        # A root right below / (only possible on a system that is not set up) is far too much to record.
        plan = self.plan(self.data / "home", ["/zz_no_such_folder_devel_data_test/a"], [])
        self.assertEqual(self.roots(plan), {})
        self.assertIn("far too much to delete", plan.warnings[0])


# ---------------------------------------------------------------------------
# discover_submissions()
# ---------------------------------------------------------------------------


def run_log_text(this_file: str, slurm_script: str, timestamp: str = "20260101_100000", short: bool = False) -> str:
    """The lines of a run log that discover_submissions() reads: the header of the submit script (with the generation's
    {timestamp} and the padded SLURM-script row), or with `short` the one of scripts/run_log.sh."""
    if short:
        return f"Run log: job 42\nScript path : {slurm_script}\nThis file   : {this_file}\n"
    return (f"Run log: perams_cfg0001  (job id 42)\nThis file   : {this_file}\n"
            f"Generated   : 2026-01-01 10:00:00 ({{date}} = 20260101, {{timestamp}} = {timestamp})\n"
            f"SLURM job script (slurm_job_file)   : {slurm_script}\n")  # fmt: skip


class DiscoveryTest(SandboxTest):
    def setUp(self):
        super().setUp()
        self.job = "perams_cfg0001_timestamp20260101_100000"
        self.stub = self.data / "home" / "run_logs" / "cfg1"
        self.slurm = self.data / "home" / "slurm_job" / "s.sh"
        self.run_dir = self.data / "home" / "runs" / "cfg0001"
        self.h5 = self.data / "home" / "h5" / "perambulator_tsrc0.h5"
        self.generation(G1, roots=[self.data / "home"], job=self.job,
                        job_files={"slurm_job_file": self.slurm, "run_log_stub": self.stub})  # fmt: skip
        self.add(G1, devel_data.KIND_RUN_DIR, self.run_dir, job=self.job)
        self.add(G1, devel_data.KIND_OUTPUT, self.h5, job=self.job, h5=True)

    def found(self) -> dict:
        return {(item.kind, item.path) for item in self.entries()[G1].found}

    def test_the_files_of_a_submitted_job_are_found(self):
        run_log = self.write(Path(f"{self.stub}_time_20260101_100500_jobid_42.log"),
                             run_log_text(f"{self.stub}_time_20260101_100500_jobid_42.log", str(self.slurm)))  # fmt: skip
        copy = self.write(self.pkg / "run_logs" / "time_20260101_100500_jobid_42.log", run_log.read_text())
        most_recent = self.write(self.pkg / "most_recent_run_log.log", run_log.read_text())
        pdf = self.write(self.pkg / "run_analysis" / "42_perambulator_tsrc0.pdf")
        self.write(self.pkg / "run_analysis" / "42_something_else.pdf")  # not a file of this job: never found
        gpu_log = self.write(self.run_dir / "gpu_usage_42.csv")
        self.assertEqual(self.found(), {("run_log", str(run_log)), ("run_log_copy", str(copy)),
                                        ("most_recent_run_log", str(most_recent)), ("analysis_pdf", str(pdf)),
                                        ("gpu_log", str(gpu_log))})  # fmt: skip

    def test_run_logs_of_other_generations_and_jobs_are_not_found(self):
        # The same SLURM script (a path without {timestamp}), but another generation: told apart by the timestamp.
        name = f"{self.stub}_time_20260102_100500_jobid_43.log"
        self.write(Path(name), run_log_text(name, str(self.slurm), timestamp="20260102_100000"))
        # Another job's SLURM script.
        name = f"{self.stub}_time_20260102_100500_jobid_44.log"
        self.write(Path(name), run_log_text(name, str(self.data / "other.sh")))
        # A copy with the job id of this generation's job, but of a run log elsewhere (another cluster, say).
        other = str(self.data / "elsewhere" / "cfg1_time_20260101_100500_jobid_42.log")
        self.write(self.pkg / "run_logs" / "time_20260101_100500_jobid_42.log", run_log_text(other, str(self.slurm)))
        self.assertEqual(self.found(), set())

    def test_the_short_header_and_a_purged_run_log(self):
        # The header scripts/run_log.sh writes for a job submitted with sbatch directly: no {timestamp}, "Script path".
        name = f"{self.stub}_time_20260101_100500_jobid_45.log"
        self.write(Path(name), run_log_text(name, str(self.slurm), short=True))
        # A run log purged from scratch: only its copy in run_logs/ is left, and found by its content.
        purged = f"{self.stub}_time_20260101_110000_jobid_46.log"
        copy = self.write(self.pkg / "run_logs" / "time_20260101_110000_jobid_46.log",
                          run_log_text(purged, str(self.slurm)))  # fmt: skip
        self.assertEqual(self.found(), {("run_log", name), ("run_log_copy", str(copy))})


# ---------------------------------------------------------------------------
# plan_deletion(): the two tiers
# ---------------------------------------------------------------------------


class PlanDeletionTest(SandboxTest):
    def decisions(self, selected) -> dict:
        plan = devel_data.plan_deletion(self.entries(), selected)
        return {Path(d.target.path).relative_to(self.tmp).as_posix(): (d.action, d.users) for d in plan.decisions}

    def test_a_shared_root_waits_for_all_its_users(self):
        home = self.data / "home"
        own1, own2 = self.write(home / "input_xml" / "g1.xml"), self.write(home / "input_xml" / "g2.xml")
        self.generation(G1, roots=[home], writes=[home / "input_xml"], job="j1", job_files={"input_xml_file": own1})
        self.generation(G2, writes=[home / "input_xml"], job="j2", job_files={"input_xml_file": own2})
        (self.pkg / "jobs" / "j1").mkdir()
        (self.pkg / "jobs" / "j2").mkdir()
        # G1 alone: its own files go, the home folder it created stays (G2 uses it).
        self.assertEqual(self.decisions([G1]), {"data/home": ("kept", [G2]),
                                                "repo/quda-laph-run/jobs/j1": ("delete", []),
                                                "data/home/input_xml/g1.xml": ("delete", [])})  # fmt: skip
        # Both: the home folder goes, and the files inside it with it.
        decisions = self.decisions([G1, G2])
        self.assertEqual(decisions["data/home"], ("delete", []))
        self.assertEqual(decisions["data/home/input_xml/g1.xml"], ("covered", []))
        self.assertEqual(decisions["data/home/input_xml/g2.xml"], ("covered", []))
        self.assertEqual(decisions["repo/quda-laph-run/jobs/j2"], ("delete", []))
        # G2 alone: its own files only; it created nothing.
        self.assertEqual(set(self.decisions([G2])), {"repo/quda-laph-run/jobs/j2", "data/home/input_xml/g2.xml"})

    def test_equal_paths_and_files_without_timestamp(self):
        # Two generations that both recorded the same run directory as a root (both predicted it), and the same job
        # file (its path has no {timestamp}): neither goes with one generation alone.
        run_dir = self.data / "runs" / "cfg0001"
        shared = self.write(self.data / "jobfiles" / "in_params.xml")
        self.write(run_dir / "out")
        out = self.write(self.data / "jobfiles" / "job.out")  # a job ran: the evidence for the runtime root
        files = {"input_xml_file": shared, "slurm_out_file": out}
        self.generation(G1, runtime_roots=[run_dir], job="j1", job_files=files)
        self.generation(G2, runtime_roots=[run_dir], job="j2", job_files=files)
        decisions = self.decisions([G1])
        self.assertEqual(decisions["data/runs/cfg0001"], ("kept", [G2]))
        self.assertEqual(decisions["data/jobfiles/in_params.xml"], ("kept", [G2]))
        decisions = self.decisions([G1, G2])
        self.assertEqual(decisions["data/runs/cfg0001"], ("delete", []))
        self.assertEqual(decisions["data/jobfiles/in_params.xml"], ("delete", []))

    def test_a_runtime_root_needs_a_job_that_ran(self):
        run_dir = self.data / "runs" / "cfg0001"
        self.write(run_dir / "someone_elses")
        out = self.data / "jobfiles" / "job.out"
        self.generation(G1, runtime_roots=[run_dir], job="j1", job_files={"slurm_out_file": out})
        # No job of G1 ran: the run directory was made by someone else - left alone, only recorded as done.
        self.assertEqual(self.decisions([G1])["data/runs/cfg0001"][0], "disowned")
        self.write(out)  # SLURM wrote the .out: a job of G1 ran, so the run directory is its own
        self.assertEqual(self.decisions([G1])["data/runs/cfg0001"][0], "delete")

    def test_the_evidence_outlives_the_files_it_comes_from(self):
        # G1's job ran (its .out exists) in a run directory G2 uses too. G1 alone: its .out goes, the run directory
        # stays for G2. Later, both: the run directory goes, although the .out that proved G1's job ran is gone.
        run_dir = self.data / "runs" / "cfg0001"
        self.write(run_dir / "data")
        out = self.write(self.data / "jobfiles" / "g1.out")
        self.generation(G1, runtime_roots=[run_dir], job="j1", job_files={"slurm_out_file": out})
        # G2 has a file of its own left (as every real generation has, until it is deleted): it is alive, and uses the
        # run directory.
        g2_file = self.write(self.data / "jobfiles" / "g2.xml")
        self.generation(G2, writes=[run_dir], job="j2", job_files={"input_xml_file": g2_file})
        entries = self.entries()
        plan = devel_data.plan_deletion(entries, [G1])
        devel_data.execute(plan, entries, self.pkg, measures={}, home=str(self.home), now=NOW)
        self.assertFalse(out.exists())
        self.assertTrue(run_dir.exists())
        self.assertTrue(self.entries()[G1].ran_before)
        self.assertEqual(self.decisions([G1, G2])["data/runs/cfg0001"][0], "delete")

    def test_targets_that_are_not_on_disk(self):
        # Never written (the .out of a job that never ran): "gone", whoever else uses the folder.
        self.generation(G1, roots=[self.data / "never"], job="j1",
                        job_files={"slurm_out_file": self.data / "never.out"})  # fmt: skip
        self.generation(G2, writes=[self.data / "never" / "x"])
        decisions = self.decisions([G1])
        self.assertEqual(decisions["data/never"][0], "gone")
        self.assertEqual(decisions["data/never.out"][0], "gone")
        # A path whose file system is not there at all (nothing exists below /): "unreachable", nothing is decided.
        target = devel_data.Target(path="/zz_no_such_mount/scratch/x/y", kind=devel_data.KIND_ROOT, is_folder=True,
                                   anchor="/zz_no_such_mount/scratch/x")  # fmt: skip
        self.assertEqual(devel_data.missing_state(target), "unreachable")


# ---------------------------------------------------------------------------
# Safety: check_target(), measure(), the queue
# ---------------------------------------------------------------------------


class SafetyTest(SandboxTest):
    def target(self, path, is_folder=True) -> devel_data.Target:
        return devel_data.Target(path=str(path), kind=devel_data.KIND_ROOT, is_folder=is_folder)

    def check(self, target, **kwargs):
        return devel_data.check_target(target, self.pkg, home=str(self.home), **kwargs)

    def test_refusals(self):
        folder = self.data / "home"
        folder.mkdir()
        self.assertIsNone(self.check(self.target(folder)))
        self.assertIn("fewer than 3 folder levels", self.check(self.target("/zz/a")))
        # A folder on the way replaced by a link: the recorded path now leads elsewhere.
        moved = self.tmp / "moved"
        (moved / "home").mkdir(parents=True)
        (self.tmp / "data2").symlink_to(moved)
        self.assertIn("a symbolic link on the way changed", self.check(self.target(self.tmp / "data2" / "home")))
        # The production homes: of the layout (patched into the temporary folder), and recorded ones.
        with mock.patch.dict(path_policy.PRODUCTION_LAYOUT,
                             {"homefolder": str(self.data / "{account}" / "{userid}" / "production")}):  # fmt: skip
            self.assertIn("above a production home folder", self.check(self.target(folder)))
        self.assertIn("inside a production home folder",
                      self.check(self.target(folder), production_homes=[str(self.data)]))  # fmt: skip
        # The repository, its folders, the record itself and the user's home folder.
        self.assertIn("a folder of the repository", self.check(self.target(self.pkg / "jobs")))
        self.assertIn("a folder of the repository", self.check(self.target(self.tmp / "repo")))
        self.assertIn("inside devel_data/", self.check(self.target(self.pkg / "devel_data" / "deletion_logs")))
        self.assertIn("your home folder", self.check(self.target(self.home)))
        self.assertIsNone(self.check(self.target(self.pkg / "jobs" / "one_job")))  # a job folder is fine
        # A folder target that became a link: its real path changed, which says it already. A file target that is a
        # folder now.
        (self.data / "link").symlink_to(folder)
        self.assertIn("a symbolic link on the way changed", self.check(self.target(self.data / "link")))
        self.assertIn("should be a file", self.check(self.target(folder, is_folder=False)))
        # Files of another user inside.
        foreign = devel_data.measure(str(folder), uid=os.getuid() + 1)
        self.assertIn("holds files of another user", self.check(self.target(folder), measured=foreign))

    def test_measure_counts_hard_links_once_and_never_follows_links(self):
        folder = self.data / "m"
        big = self.write(self.tmp / "outside.bin", "y" * 10000)
        self.write(folder / "a.bin", "z" * 100)
        os.link(folder / "a.bin", folder / "b.bin")  # a hard link: the same 100 bytes again
        (folder / "link").symlink_to(big)  # a link to 10000 bytes outside: only the link itself counts
        measured = devel_data.measure(str(folder))
        self.assertEqual(measured.files, 3)
        self.assertEqual(measured.size, 100 + len(str(big)))
        self.assertEqual(measured.top, ["a.bin", "b.bin", "link"])
        self.assertFalse(devel_data.measure(str(self.data / "nothing")).exists)

    def test_the_queue(self):
        squeue = self.tmp / "squeue"
        squeue.write_text("#!/bin/bash\n"
                          f"echo '101|{self.data}/runs/cfg0001|{self.data}/slurm_job/s.sh'\n"
                          "echo '202_3|/elsewhere|/elsewhere/s.sh'\n"
                          "echo '303|/elsewhere|/elsewhere/s.sh'\n")  # fmt: skip
        os.chmod(squeue, 0o755)
        jobs = devel_data.queued_jobs(str(squeue), user="doe1")
        self.assertEqual([job.job_id for job in jobs], ["101", "202_3", "303"])
        conflicts = devel_data.queue_conflicts(jobs, {"202"}, [str(self.data / "runs")])
        self.assertEqual(len(conflicts), 2)
        self.assertIn(f"job 101: its working directory {self.data}/runs/cfg0001 is in {self.data}/runs", conflicts[0])
        self.assertIn("job 202_3: it is a job of the selection", conflicts[1])
        # A pending job whose script is a FILE about to be deleted (e.g. an input XML it will read) conflicts too.
        conflicts = devel_data.queue_conflicts(jobs, set(), [f"{self.data}/slurm_job/s.sh"])
        self.assertEqual(
            conflicts, [f"job 101: its script {self.data}/slurm_job/s.sh is in {self.data}/slurm_job/s.sh"]
        )
        # squeue missing, or failing: the queue cannot be checked.
        with self.assertRaises(devel_data.QueueCheckError):
            devel_data.queued_jobs(str(self.tmp / "no_squeue"))
        squeue.write_text("#!/bin/bash\necho 'slurm_load_jobs error' >&2\nexit 1\n")
        with self.assertRaisesRegex(devel_data.QueueCheckError, "slurm_load_jobs error"):
            devel_data.queued_jobs(str(squeue))


# ---------------------------------------------------------------------------
# execute()
# ---------------------------------------------------------------------------


class ExecuteTest(SandboxTest):
    def setUp(self):
        super().setUp()
        self.root = self.data / "home"
        self.write(self.root / "binary_data" / "eig.0", "e" * 1000)
        self.submit = self.write(self.root / "submit_script" / "s.sh")
        self.outside = self.write(self.tmp / "keep_me.txt")
        job_dir = self.pkg / "jobs" / "j1"
        job_dir.mkdir()
        (job_dir / "submit_job.sh").symlink_to(self.submit)
        (job_dir / "outside").symlink_to(self.outside)  # a link to a file outside: deleted, never followed
        self.left = self.write(self.data / "existing" / "perambs.0")  # data in a folder that existed before
        self.generation(G1, roots=[self.root], job="j1", job_files={"submit_script_file": self.submit})
        self.add(G1, devel_data.KIND_OUTPUT, self.data / "existing" / "perambs", job="j1", h5=False)

    def run_execute(self, recheck=None):
        entries = self.entries()
        plan = devel_data.plan_deletion(entries, [G1])
        result = devel_data.execute(plan, entries, self.pkg, measures={}, recheck_queue=recheck, home=str(self.home),
                                    command="clean_devel_data.py --all", now=NOW)  # fmt: skip
        return result, result.log_path.read_text()

    def test_everything_goes_and_is_recorded(self):
        result, log = self.run_execute(recheck=lambda folders: [])
        self.assertEqual((result.deleted, result.refused, result.failed, result.stopped), (2, 0, 0, ""))
        self.assertFalse(self.root.exists())
        self.assertFalse((self.pkg / "jobs" / "j1").exists())
        self.assertTrue(self.outside.exists())
        self.assertEqual(result.log_path.name, "deletion_20260105_090000.log")
        self.assertIn("Command     : clean_devel_data.py --all", log)
        self.assertRegex(log, r"deleted +job_folder +folder")
        self.assertRegex(log, r"deleted +root +folder +\d")
        self.assertIn("--- Left in place: 1 data file(s) in folders no development run created ---", log)
        self.assertIn(str(self.left), log)
        self.assertIn("2 path(s)); 0 gone; 0 unreachable; 0 kept; 0 refused; 0 failed", log)
        # Recorded: the generation has nothing left, also its submit script inside the root ("with" the root).
        entries = self.entries()
        self.assertFalse(devel_data.is_live(entries[G1]))
        records, _ = devel_data.read_records(self.pkg)
        deleted = {r["path"]: r for r in records if r["kind"] == devel_data.KIND_DELETED}
        self.assertEqual(deleted[str(self.submit)]["with"], str(self.root))
        self.assertEqual(deleted[str(self.root)]["log"], result.log_path.name)

    def test_a_job_in_the_queue_stops_before_the_data(self):
        result, log = self.run_execute(recheck=lambda folders: [f"job 7: its working directory is in {folders[0]}"])
        self.assertEqual(result.stopped, "jobs in the queue use what is about to be deleted")
        self.assertFalse((self.pkg / "jobs" / "j1").exists())  # the entry points went first
        self.assertTrue(self.root.exists())  # the data did not
        self.assertIn("STOPPED before deleting the data", log)
        self.assertIn("job 7: its working directory", log)
        self.assertTrue(devel_data.is_live(self.entries()[G1]))

    @unittest.skipIf(AS_ROOT, "root may delete anything")
    def test_a_folder_deleted_in_part_is_not_recorded(self):
        stuck = self.write(self.root / "stuck" / "file")
        os.chmod(stuck.parent, 0o500)  # r-x: the file inside cannot be deleted
        result, log = self.run_execute()
        self.assertEqual(result.failed, 1)
        self.assertIn("FAILED", log)
        self.assertIn(f"{stuck}: Permission denied", log)
        self.assertTrue(stuck.exists())
        self.assertTrue(devel_data.is_live(self.entries()[G1]))  # still to delete, once fixed

    def test_paths_decided_as_not_on_disk_or_disowned_are_never_deleted(self):
        late = self.data / "late.out"
        self.add(G1, devel_data.KIND_JOB_FILE, late, job="j1", key="slurm_out_file", spelled=str(late))
        other = self.write(self.data / "runs" / "cfg0002" / "theirs")
        self.add(G1, devel_data.KIND_ROOT, other.parent, anchor=str(other.parent.parent),
                 made_by=devel_data.MADE_BY_RUNTIME)  # fmt: skip
        entries = self.entries()
        plan = devel_data.plan_deletion(entries, [G1])
        self.write(late)  # written after the plan was made, which decided it was not on disk
        result = devel_data.execute(plan, entries, self.pkg, measures={}, home=str(self.home), now=NOW)
        log = result.log_path.read_text()
        self.assertTrue(late.exists())
        self.assertIn("appeared after the plan was made", log)
        # The folder no job of G1 made (G1's .out did not exist when the plan was made) stays, recorded as done.
        self.assertTrue(other.exists())
        self.assertRegex(log, r"disowned +root")
        self.assertIn(str(other.parent), self.entries()[G1].done)

    def test_a_refused_target_is_left_alone(self):
        # The root's parent replaced by a link to a copy: the recorded path leads elsewhere now.
        os.rename(self.data, self.tmp / "data_moved")
        (self.tmp / "data").symlink_to(self.tmp / "data_moved")
        result, log = self.run_execute()
        self.assertEqual(result.refused, 1)
        self.assertIn("REFUSED", log)
        self.assertTrue((self.tmp / "data_moved" / "home" / "binary_data" / "eig.0").exists())


# ---------------------------------------------------------------------------
# clean_devel_data.py
# ---------------------------------------------------------------------------


class CleanDevelDataTest(SandboxTest):
    def setUp(self):
        super().setUp()
        # Two generations sharing a home folder created by the first.
        self.root = self.data / "home"
        self.f1 = self.write(self.root / "input_xml" / "g1.xml")
        self.f2 = self.write(self.root / "input_xml" / "g2.xml")
        self.generation(G1, roots=[self.root], writes=[self.root / "input_xml"], job="j1",
                        job_files={"input_xml_file": self.f1})  # fmt: skip
        self.generation(G2, writes=[self.root / "input_xml"], job="j2", job_files={"input_xml_file": self.f2})
        self.queue = []  # what the patched devel_data.queued_jobs() returns (or raises, if an exception)

    def main(self, *argv, answers=()):
        """Run clean_devel_data.main(argv) on the fake repository; return (status, stdout, stderr)."""
        answers = list(answers)

        def fake_input(prompt):
            if not answers:
                raise AssertionError(f"unexpected question: {prompt}")
            return answers.pop(0)

        def fake_queue(*_args, **_kwargs):
            if isinstance(self.queue, Exception):
                raise self.queue
            return self.queue

        stdout, stderr = io.StringIO(), io.StringIO()
        with mock.patch.object(clean_devel_data, "HERE", self.pkg), \
                mock.patch.object(devel_data, "queued_jobs", side_effect=fake_queue), \
                mock.patch.dict(os.environ, {"HOME": str(self.home)}), \
                mock.patch("builtins.input", side_effect=fake_input), \
                contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):  # fmt: skip
            try:
                status = clean_devel_data.main(list(argv))
            except SystemExit as exit_:
                status = exit_.code
        self.assertEqual(answers, [], "not every answer was asked for")
        return status, stdout.getvalue(), stderr.getvalue()

    def test_list_and_dry_run_delete_nothing(self):
        status, stdout, _ = self.main("--list")
        self.assertEqual(status, 0)
        self.assertIn(f"[1] 20260101_100000  {self.tmp / 'run.yaml'}  1 job(s), 0 submitted", stdout)
        self.assertIn("[2] 20260102_100000", stdout)
        status, stdout, _ = self.main("--timestamp", "20260101_100000", "--dry-run")
        self.assertEqual(status, 0)
        self.assertIn(f"Kept: {self.root} (still used by other generations: 20260102_100000)", stdout)
        self.assertIn(str(self.f1), stdout)  # a dry run lists every path
        self.assertIn("Dry run: nothing deleted.", stdout)
        self.assertTrue(self.f1.exists())
        self.assertFalse(devel_data.deletion_logs_dir(self.pkg).exists())

    def test_selections_by_option(self):
        status, _, stderr = self.main("--yes")
        self.assertEqual(status, 1)
        self.assertIn("--yes needs a selection", stderr)
        status, _, _ = self.main("--timestamp", "20991231_000000")
        self.assertIn("no development run with this timestamp is recorded", status)
        # Asked before deleting: anything but y aborts.
        status, stdout, _ = self.main("--timestamp", "20260101_100000", answers=["n"])
        self.assertEqual(status, 1)
        self.assertIn("Aborted.", stdout)
        self.assertTrue(self.f1.exists())
        status, stdout, _ = self.main("--yaml", str(self.tmp / "run.yaml"), "--yes")  # both generations
        self.assertEqual(status, 0, stdout)
        self.assertFalse(self.root.exists())
        status, stdout, _ = self.main("--list")
        self.assertIn("Nothing to clean up", stdout)

    def test_interactive_select_and_add_the_users_of_a_kept_folder(self):
        # [s]elect: yes to the first, no to the second; the home folder is kept for the second, which is offered and
        # added; then the final question.
        status, stdout, _ = self.main(answers=["s", "y", "n", "y", "y"])
        self.assertEqual(status, 0, stdout)
        self.assertIn("1 folder(s) are kept because other runs still use them: 20260102_100000", stdout)
        self.assertFalse(self.root.exists())
        self.assertEqual(len(list(devel_data.deletion_logs_dir(self.pkg).iterdir())), 1)

    def test_interactive_all_and_quit(self):
        status, _, _ = self.main(answers=["q"])
        self.assertEqual(status, 1)
        self.assertTrue(self.root.exists())
        status, stdout, _ = self.main(answers=["a", "y"])
        self.assertEqual(status, 0, stdout)
        self.assertFalse(self.root.exists())

    def test_the_queue_must_be_checkable(self):
        self.queue = devel_data.QueueCheckError("cannot run squeue: no such file")
        status, _, stderr = self.main("--all", "--yes")
        self.assertEqual(status, 1)
        self.assertIn("cannot check the queue (cannot run squeue: no such file)", stderr)
        self.assertTrue(self.root.exists())
        # A job running in a folder of the selection: refused too.
        self.queue = [devel_data.QueuedJob("9", str(self.root / "input_xml"), "/x/s.sh")]
        status, _, stderr = self.main("--all", "--yes")
        self.assertEqual(status, 1)
        self.assertIn("job 9: its working directory", stderr)
        # --no-queue-check: the check is skipped, on the user's own responsibility.
        status, stdout, _ = self.main("--all", "--yes", "--no-queue-check")
        self.assertEqual(status, 0, stdout)
        self.assertFalse(self.root.exists())
        log = next(devel_data.deletion_logs_dir(self.pkg).iterdir()).read_text()
        self.assertIn("Command     : clean_devel_data.py --all --yes --no-queue-check", log)
        records = [json.loads(line) for line in devel_data.ledger_path(self.pkg).read_text().splitlines()
                   if line.startswith("{")]  # fmt: skip
        self.assertTrue(any(r["kind"] == devel_data.KIND_DELETED and r["path"] == str(self.root) for r in records))


if __name__ == "__main__":
    unittest.main()

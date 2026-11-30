#!/usr/bin/env python3
"""Tests of the build probes in scripts/repo_paths.py: which quda_laph builds may run which job types.

generate_jobs.py refuses a job type before writing anything if the installed quda_laph cannot run it
(repo_paths.require_task_supported()). For 'gen_perams' jobs that takes three probes of the binary's bytes, tried in
this order:
  1. the task name LAPH_GENER_PERAMBULATORS (the task exists only on private branches that add it);
  2. "PerambulatorFileListInfo" (quda_laph commit beacecc: the task also writes the ordinary perambulators);
  3. "TestingMode" (quda_laph commit 5a27c74: the full set by default, subsets only in testing mode - the generated
     XML leaves out <InsertionGammas> and the insertion times, which older builds of the task reject).
'perams' jobs need none of these: every build computes all eigenvectors by default and ignores <TestingMode>.

No real build is needed: the tests write small fake "binaries" that hold the probed literals the way an optimized
build stores them (only the first 16 bytes of a long literal are guaranteed to be in one piece, see
repo_paths._literal_probe()), and nothing else.

Only Python's standard library is used. Usage (from the root of the repository; see docs/Testing.md):
    ./run_checks.sh tests                                  # every test of the repository, in the test venv
    python3 -m unittest discover tests                     # the same, with any python3
    python3 tests/quda_laph_run/test_repo_paths.py         # run this file's tests
"""

import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path

# This file is tests/quda_laph_run/test_repo_paths.py: the root of the repository is two levels up, and the code under
# test is in quda-laph-run/ at that root.
TESTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TESTS_DIR.parents[1]
RUN_PACKAGE_DIR = REPO_ROOT / "quda-laph-run"
# quda-laph-run/, put on sys.path so that `from scripts import ...` works however the test is started (the same trick
# generate_jobs.py and run_jobs.py use).
sys.path.insert(0, str(RUN_PACKAGE_DIR))

from scripts import repo_paths  # noqa: E402  (import after the sys.path change above)

# Byte strings as an optimized build holds them. A literal longer than 16 bytes that is used to build a std::string
# may only keep its first 16 bytes together, so that is all the fake binaries get of the task name and of the
# PerambulatorFileListInfo tag. "TestingMode" is shorter than 16 bytes; it is put inside one of the long error
# messages of quda_laph commit 5a27c74, which are stored in one piece.
TASK_NAME = b"LAPH_GENER_PERAM"  # LAPH_GENER_PERAMBULATORS
BEACECC_TAG = b"PerambulatorFile"  # PerambulatorFileListInfo
TESTING_MODE_MESSAGE = (
    b").  Selecting a subset is only allowed in testing mode: add <TestingMode>true</TestingMode> to the <Task>"
)


class LayoutProbeTest(unittest.TestCase):
    """require_task_supported() on fake binaries of the successive versions of LAPH_GENER_PERAMBULATORS."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def fake_binary(self, *pieces: bytes) -> Path:
        """Write a fake executable holding `pieces` between filler bytes; return its path."""
        path = self.tmp / "quda_laph"
        # NUL bytes between the pieces, like the separators between string literals in a real binary, so that no
        # probe can match across two pieces.
        path.write_bytes(b"\x7fELF\x00" + b"\x00".join(pieces) + b"\x00filler\x00")
        return path

    def refusal(self, variant: str, job_type: str, exec_path: Path):
        """Return require_task_supported()'s message if it refuses `job_type`, or None if it accepts it.

        The function prints its explanation to stderr and calls sys.exit(1), which raises SystemExit; that is caught
        here, and the captured text returned.
        """
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            try:
                repo_paths.require_task_supported(variant, job_type, exec_path)
            except SystemExit as exit_:
                self.assertEqual(exit_.code, 1)
                return stderr.getvalue()
        return None

    def test_testing_mode_probe_is_the_whole_literal(self):
        # 11 bytes: shorter than the 16-byte probe prefix, so the complete name is searched for.
        self.assertEqual(repo_paths._literal_probe("TestingMode"), b"TestingMode")

    def test_current_build_runs_gen_perams(self):
        exec_path = self.fake_binary(TASK_NAME, BEACECC_TAG, TESTING_MODE_MESSAGE)
        self.assertIsNone(self.refusal("develop", "gen_perams", exec_path))

    def test_build_before_5a27c74_is_refused(self):
        exec_path = self.fake_binary(TASK_NAME, BEACECC_TAG)
        message = self.refusal("develop", "gen_perams", exec_path)
        self.assertIsNotNone(message)
        self.assertIn("This quda_laph build has an older version of LAPH_GENER_PERAMBULATORS", message)
        self.assertIn("quda_laph commit 5a27c74 or later", message)
        self.assertIn(f"'TestingMode' is not in {exec_path}", message)

    def test_build_before_beacecc_is_refused_with_the_oldest_missing_change(self):
        # Both later literals are missing: the message names the first change the build lacks.
        exec_path = self.fake_binary(TASK_NAME)
        message = self.refusal("develop", "gen_perams", exec_path)
        self.assertIsNotNone(message)
        self.assertIn("quda_laph commit beacecc or later", message)
        self.assertIn("'PerambulatorFileListInfo' is not in", message)
        self.assertNotIn("5a27c74", message)

    def test_build_without_the_task_is_refused(self):
        exec_path = self.fake_binary(BEACECC_TAG, TESTING_MODE_MESSAGE)
        message = self.refusal("develop", "gen_perams", exec_path)
        self.assertIsNotNone(message)
        self.assertIn("does not support 'gen_perams' jobs (LAPH_GENER_PERAMBULATORS is not registered", message)

    def test_perams_runs_on_builds_without_testing_mode(self):
        # Upstream develop and ccmake_compat know no <TestingMode>: they compute all eigenvectors by default and any
        # subset anyway, so perams jobs are never refused for that.
        exec_path = self.fake_binary(b"LAPH_CHECK_PERAM", b"PrintCoefficient")
        for variant in ("develop", "ccmake_compat", "unknown"):
            with self.subTest(variant=variant):
                self.assertIsNone(self.refusal(variant, "perams", exec_path))


if __name__ == "__main__":
    unittest.main()

#!/usr/bin/env python3
"""Tests of the build probes in scripts/repo_paths.py: which quda_laph builds the workspace generates jobs for.

generate_jobs.py refuses every job before writing anything if the installed quda_laph is not commit 5deb7e3 or later
of the fork (repo_paths.require_supported_build()): the binary must hold the literal "default_ins_times", which that
commit introduced. Older builds of the fork - also the ones that already wrote HDF5 (3710ed8) - and upstream's builds
are refused. The second probe never refuses a build by itself: the error message of quda_laph commit 94c6c4f that only
a build against a QUDA without the exponentiated clover term has (repo_paths.refuses_exponential_clover());
generate_jobs.py decides from its answer and the yaml's action.

No real build is needed: the tests write small fake "binaries" that hold the probed literals the way an optimized
build stores them (only the first 16 bytes of a long literal are guaranteed to be in one piece, see
repo_paths._literal_probe()), and nothing else.

Only Python's standard library is used. Usage (from the root of the repository; see wiki/Testing.md):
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
# may only keep its first 16 bytes together, so that is all the fake binaries get of it.
TASK_NAME = b"LAPH_GENER_PERAM"  # LAPH_GENER_PERAMBULATORS, the task of gen_perams jobs
HDF5_LITERAL = b"n_missing_record"  # n_missing_records, the attribute of every HDF5 file (quda_laph commit 3710ed8)
MIN_VERSION_PIECE = b"default_ins_time"  # default_ins_times (quda_laph commit 5deb7e3), the minimum-version probe
# A build of the known-good commit: the task, HDF5 output, and the literal of 5deb7e3.
CURRENT_BUILD = (TASK_NAME, HDF5_LITERAL, MIN_VERSION_PIECE)


def write_fake_binary(folder: Path, *pieces: bytes) -> Path:
    """Write a fake executable quda_laph into `folder`, holding `pieces` between filler bytes; return its path.

    NUL bytes go between the pieces, like the separators between string literals in a real binary, so that no probe
    can match across two pieces.
    """
    path = folder / "quda_laph"
    path.write_bytes(b"\x7fELF\x00" + b"\x00".join(pieces) + b"\x00filler\x00")
    return path


class ProbeTestCase(unittest.TestCase):
    """A temporary folder for the fake binaries of one test (self.tmp), removed afterwards."""

    def setUp(self):
        tmp_handle = tempfile.TemporaryDirectory()
        # addCleanup runs even when the test fails.
        self.addCleanup(tmp_handle.cleanup)
        self.tmp = Path(tmp_handle.name)

    def fake_binary(self, *pieces: bytes) -> Path:
        """write_fake_binary() into this test's folder."""
        return write_fake_binary(self.tmp, *pieces)


class MinimumVersionTest(ProbeTestCase):
    """require_supported_build() on fake binaries of successive versions of quda_laph."""

    def refusal(self, exec_path: Path):
        """Return require_supported_build()'s message if it refuses the binary, or None if it accepts it.

        The function prints its explanation to stderr and calls sys.exit(1), which raises SystemExit; that is caught
        here, and the captured text returned.
        """
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            try:
                repo_paths.require_supported_build(exec_path)
            except SystemExit as exit_:
                self.assertEqual(exit_.code, 1)
                return stderr.getvalue()
        return None

    def test_the_probe_is_the_first_16_bytes_of_the_literal(self):
        self.assertEqual(repo_paths._literal_probe(repo_paths.MIN_VERSION_LITERAL), MIN_VERSION_PIECE)
        self.assertEqual(repo_paths.MIN_QUDA_LAPH_COMMIT, "5deb7e3")

    def test_the_build_script_uses_the_same_minimum(self):
        # build-quda-laph.sh refuses an older source with the same commit and literal (aux_scripts/versions.sh): the
        # two sides must not drift apart.
        versions = (REPO_ROOT / "quda-laph-build" / "aux_scripts" / "versions.sh").read_text()
        self.assertIn(f'QUDA_LAPH_MIN_COMMIT="{repo_paths.MIN_QUDA_LAPH_COMMIT}"\n', versions)
        self.assertIn(f'QUDA_LAPH_MIN_VERSION_LITERAL="{repo_paths.MIN_VERSION_LITERAL}"\n', versions)

    def test_current_build_is_accepted(self):
        self.assertIsNone(self.refusal(self.fake_binary(*CURRENT_BUILD)))
        # The literal alone is enough: nothing else is looked at.
        self.assertIsNone(self.refusal(self.fake_binary(MIN_VERSION_PIECE)))

    def test_older_and_upstream_builds_are_refused(self):
        # The fork at 3710ed8 (HDF5 output, binary generalized perambulators), the fork before it (binary output),
        # and an upstream develop build (with its check task and PrintCoefficients, no HDF5).
        for pieces in ((TASK_NAME, HDF5_LITERAL), (TASK_NAME,), (b"LAPH_CHECK_PERAM", b"PrintCoefficient")):
            with self.subTest(pieces=pieces):
                exec_path = self.fake_binary(*pieces)
                message = self.refusal(exec_path)
                self.assertIsNotNone(message)
                self.assertIn("This quda_laph build is older than commit 5deb7e3 of https://github.com/Tag-E/quda_laph",
                              message)  # fmt: skip
                self.assertIn(f"'default_ins_times' is not in {exec_path}", message)
                self.assertIn("./quda-laph-build/build-quda-laph.sh", message)
                self.assertIn(f"convert_to_h5.py of workspace commit {repo_paths.LAST_CONVERTER_COMMIT}", message)
                self.assertIn("wiki/Build-variant-detection.md#the-minimum-version", message)


# The error message with which a build of quda_laph commit 94c6c4f against a QUDA without the exponentiated clover term
# stops a perambulator task whose action has <ExponentialClover/>. About 200 bytes, so stored in one piece; the probe
# is a piece from its middle (see repo_paths.EXPONENTIAL_CLOVER_REFUSAL).
EXPONENTIAL_CLOVER_MESSAGE = (
    b"<ExponentialClover> needs a QUDA with the exponentiated clover term (the field clover_exponential of "
    b"QudaInvertParam), but this build of quda_laph uses a QUDA without it: see "  # + a page of quda_laph's wiki
)
# The two messages about the tag that every build since quda_laph e97e4e8 has, with or without the term.
EXPONENTIAL_CLOVER_TAG_MESSAGES = (
    b"At most one <ExponentialClover> tag is allowed",
    b"Invalid <ExponentialClover> value: must be empty, true or false",
)


class ExponentialCloverProbeTest(ProbeTestCase):
    """refuses_exponential_clover() on fake binaries with and without the error message of quda_laph 94c6c4f."""

    def test_the_probe_lies_in_the_message(self):
        # The 16 bytes searched for are in the message, and not at its start: the start, "<ExponentialClov", is also
        # the start of the messages that every build has.
        probe = repo_paths._literal_probe(repo_paths.EXPONENTIAL_CLOVER_REFUSAL)
        self.assertEqual(probe, b"needs a QUDA wit")
        self.assertIn(probe, EXPONENTIAL_CLOVER_MESSAGE)
        self.assertFalse(EXPONENTIAL_CLOVER_MESSAGE.startswith(probe))

    def test_build_without_the_term_refuses_it(self):
        binary = self.fake_binary(*CURRENT_BUILD, *EXPONENTIAL_CLOVER_TAG_MESSAGES, EXPONENTIAL_CLOVER_MESSAGE)
        self.assertTrue(repo_paths.refuses_exponential_clover(binary))

    def test_build_with_the_term_does_not(self):
        # A build against a QUDA with the term: the tag messages, without the error.
        binary = self.fake_binary(*CURRENT_BUILD, *EXPONENTIAL_CLOVER_TAG_MESSAGES)
        self.assertFalse(repo_paths.refuses_exponential_clover(binary))

    def test_it_is_not_a_version_probe(self):
        # Such a build still runs every job (with the linear clover term): require_supported_build() must not refuse
        # it - generate_jobs.exponential_clover_support() decides, from the yaml's action.
        binary = self.fake_binary(*CURRENT_BUILD, EXPONENTIAL_CLOVER_MESSAGE)
        with contextlib.redirect_stderr(io.StringIO()):
            repo_paths.require_supported_build(binary)  # no SystemExit


if __name__ == "__main__":
    unittest.main()

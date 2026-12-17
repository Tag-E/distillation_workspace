#!/usr/bin/env python3
"""Tests of the build probes in scripts/repo_paths.py: which quda_laph builds may run which job types.

generate_jobs.py refuses a job type before writing anything if the installed quda_laph cannot run it
(repo_paths.require_task_supported()). Every job type first needs a build that writes HDF5 files: the literal
"n_missing_records" (quda_laph commit 3710ed8; repo_paths.writes_hdf5()). 'gen_perams' jobs then take four more probes
of the binary's bytes, tried in this order:
  1. the task name LAPH_GENER_PERAMBULATORS (the task exists only on private branches that add it);
  2. "PerambulatorFileListInfo" (quda_laph commit beacecc: the task also writes the ordinary perambulators);
  3. "TestingMode" (quda_laph commit 5a27c74: the full set by default, subsets only in testing mode - the generated
     XML leaves out <InsertionGammas> and the insertion times, which older builds of the task reject);
  4. "default_ins_times" (quda_laph commit 5deb7e3: the generalized perambulators in HDF5 too).
'perams' jobs need none of these four: every build computes all eigenvectors by default and ignores <TestingMode>.
Three more probes never refuse a job type by themselves; generate_jobs.py decides from their answer: the LapH eigenvalue
tag of quda_laph commit 54bb727 (repo_paths.supports_laph_eigenvalues()), the momentum tag of commit 5bec64d
(repo_paths.supports_insertion_momenta()), and the error message of commit 94c6c4f that only a build against a QUDA
without the exponentiated clover term has (repo_paths.refuses_exponential_clover()).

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
# may only keep its first 16 bytes together, so that is all the fake binaries get of the task name and of the
# PerambulatorFileListInfo tag. "TestingMode" is shorter than 16 bytes; it is put inside one of the long error
# messages of quda_laph commit 5a27c74, which are stored in one piece.
TASK_NAME = b"LAPH_GENER_PERAM"  # LAPH_GENER_PERAMBULATORS
BEACECC_TAG = b"PerambulatorFile"  # PerambulatorFileListInfo
TESTING_MODE_MESSAGE = (
    b").  Selecting a subset is only allowed in testing mode: add <TestingMode>true</TestingMode> to the <Task>"
)
# The literals of the HDF5 builds, as an optimized build holds them (17 bytes each, used to build a std::string, so
# only their first 16 bytes are sure to be in one piece): the attribute n_missing_records of every file (quda_laph
# commit 3710ed8) and the attribute default_ins_times of the generalized perambulator files (commit 5deb7e3).
HDF5_LITERAL = b"n_missing_record"
GEN_HDF5_LITERAL = b"default_ins_time"
# A current build of the gen-peramb branch: every literal that the gen_perams probes look for.
CURRENT_GEN_BUILD = (TASK_NAME, BEACECC_TAG, TESTING_MODE_MESSAGE, HDF5_LITERAL, GEN_HDF5_LITERAL)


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

    def test_hdf5_probes_are_the_first_16_bytes(self):
        self.assertEqual(repo_paths._literal_probe(repo_paths.HDF5_OUTPUT_LITERAL), HDF5_LITERAL)
        self.assertEqual(repo_paths._literal_probe("default_ins_times"), GEN_HDF5_LITERAL)

    def test_current_build_runs_gen_perams(self):
        exec_path = self.fake_binary(*CURRENT_GEN_BUILD)
        self.assertIsNone(self.refusal("develop", "gen_perams", exec_path))

    def test_builds_without_hdf5_are_refused_for_every_job_type(self):
        # An upstream develop build (binary IOMap files), and a gen-peramb build from before 3710ed8: every job type
        # is refused, with the last workspace commit of the conversion in the message, whatever the variant.
        for pieces in ((b"LAPH_CHECK_PERAM", b"PrintCoefficient"), (TASK_NAME, BEACECC_TAG, TESTING_MODE_MESSAGE)):
            exec_path = self.fake_binary(*pieces)
            for variant in ("develop", "ccmake_compat"):
                for job_type in ("perams", "gen_perams", "checks", "merge"):
                    with self.subTest(pieces=pieces, variant=variant, job_type=job_type):
                        message = self.refusal(variant, job_type, exec_path)
                        self.assertIsNotNone(message)
                        self.assertIn("This quda_laph build does not write HDF5 files", message)
                        self.assertIn("commit 3710ed8 or later", message)
                        self.assertIn(f"convert_to_h5.py of workspace commit {repo_paths.LAST_CONVERTER_COMMIT}",
                                      message)  # fmt: skip

    def test_build_with_hdf5_perambulators_but_binary_gen_files_is_refused_for_gen_perams(self):
        # quda_laph 3710ed8 writes everything in HDF5 but the generalized perambulators (5deb7e3).
        exec_path = self.fake_binary(TASK_NAME, BEACECC_TAG, TESTING_MODE_MESSAGE, HDF5_LITERAL)
        message = self.refusal("develop", "gen_perams", exec_path)
        self.assertIn("quda_laph commit 5deb7e3 or later", message)
        self.assertIn("'default_ins_times' is not in", message)
        self.assertIsNone(self.refusal("develop", "perams", exec_path))

    def test_build_before_5a27c74_is_refused(self):
        exec_path = self.fake_binary(TASK_NAME, BEACECC_TAG, HDF5_LITERAL, GEN_HDF5_LITERAL)
        message = self.refusal("develop", "gen_perams", exec_path)
        self.assertIsNotNone(message)
        self.assertIn("This quda_laph build has an older version of LAPH_GENER_PERAMBULATORS", message)
        self.assertIn("quda_laph commit 5a27c74 or later", message)
        self.assertIn(f"'TestingMode' is not in {exec_path}", message)

    def test_build_before_beacecc_is_refused_with_the_oldest_missing_change(self):
        # Both later literals are missing: the message names the first change the build lacks.
        exec_path = self.fake_binary(TASK_NAME, HDF5_LITERAL, GEN_HDF5_LITERAL)
        message = self.refusal("develop", "gen_perams", exec_path)
        self.assertIsNotNone(message)
        self.assertIn("quda_laph commit beacecc or later", message)
        self.assertIn("'PerambulatorFileListInfo' is not in", message)
        self.assertNotIn("5a27c74", message)

    def test_build_without_the_task_is_refused(self):
        exec_path = self.fake_binary(BEACECC_TAG, TESTING_MODE_MESSAGE, HDF5_LITERAL)
        message = self.refusal("develop", "gen_perams", exec_path)
        self.assertIsNotNone(message)
        self.assertIn("does not support 'gen_perams' jobs (LAPH_GENER_PERAMBULATORS is not registered", message)

    def test_perams_runs_on_builds_without_testing_mode(self):
        # A build without <TestingMode> computes all eigenvectors by default and any subset anyway, so perams jobs are
        # never refused for that - only for writing binary files (the HDF5 literal is given here).
        exec_path = self.fake_binary(b"LAPH_CHECK_PERAM", b"PrintCoefficient", HDF5_LITERAL)
        for variant in ("develop", "ccmake_compat", "unknown"):
            with self.subTest(variant=variant):
                self.assertIsNone(self.refusal(variant, "perams", exec_path))


# The LapH eigenvalue tag as an optimized build of quda_laph commit 54bb727 holds it: only the first 16 bytes of
# "LaphEigenvaluesFileName" stay together where it builds a std::string (xml_tag_count(), xmlreadif()), and the whole
# tag inside the long messages of that version, which are stored in one piece.
EIGENVALUES_TAG_PREFIX = b"LaphEigenvaluesF"
EIGENVALUES_MESSAGE = b"SMEAR_QUARK_FIELD: the tag <LaphEigenvaluesFileName> may appear at most once"


class EigenvalueProbeTest(unittest.TestCase):
    """supports_laph_eigenvalues() on fake binaries with and without the <LaphEigenvaluesFileName> literal."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    # The same fake binaries as LayoutProbeTest's (the function only uses self.tmp). Taken over as a plain function,
    # not by inheritance, so that LayoutProbeTest's tests do not run a second time here.
    fake_binary = LayoutProbeTest.fake_binary

    def test_the_probe_is_the_first_16_bytes_of_the_tag(self):
        self.assertEqual(repo_paths._literal_probe(repo_paths.LAPH_EIGENVALUES_TAG), EIGENVALUES_TAG_PREFIX)

    def test_build_from_54bb727_saves_the_eigenvalues(self):
        # The split literal alone, and the whole tag inside a message alone: either is found.
        for piece in (EIGENVALUES_TAG_PREFIX, EIGENVALUES_MESSAGE):
            with self.subTest(piece=piece):
                self.assertTrue(repo_paths.supports_laph_eigenvalues(self.fake_binary(TASK_NAME, piece)))

    def test_older_and_upstream_builds_do_not(self):
        # The private branch before 54bb727 (with the gen_perams task of 5a27c74) and an upstream develop build.
        for pieces in ((TASK_NAME, BEACECC_TAG, TESTING_MODE_MESSAGE), (b"LAPH_CHECK_PERAM", b"PrintCoefficient")):
            with self.subTest(pieces=pieces):
                self.assertFalse(repo_paths.supports_laph_eigenvalues(self.fake_binary(*pieces)))
        # The eigenvalue FILE ID of that version alone does not count: the probe is the tag, which the input reads.
        self.assertFalse(repo_paths.supports_laph_eigenvalues(self.fake_binary(b"Laph--SmearedQuarkEigenvalues")))


# The momentum tag as an optimized build of quda_laph commit 5bec64d holds it: only the first 16 bytes of
# "InsertionMomentumSquaredMax" stay together where it builds a std::string (xml_tag_count(), xmlread()), and the whole
# tag inside the long messages of that version, which are stored in one piece.
MOMENTA_TAG_PREFIX = b"InsertionMomentu"
MOMENTA_MESSAGE = b"More than one <InsertionMomentumSquaredMax> tag in <ComputationSet>"


class MomentumProbeTest(unittest.TestCase):
    """supports_insertion_momenta() on fake binaries with and without the <InsertionMomentumSquaredMax> literal."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    fake_binary = LayoutProbeTest.fake_binary  # as in EigenvalueProbeTest

    def test_the_probe_is_the_first_16_bytes_of_the_tag(self):
        self.assertEqual(repo_paths._literal_probe(repo_paths.INSERTION_MOMENTA_TAG), MOMENTA_TAG_PREFIX)

    def test_build_from_5bec64d_computes_momenta(self):
        # The split literal alone, and the whole tag inside a message alone: either is found.
        for piece in (MOMENTA_TAG_PREFIX, MOMENTA_MESSAGE):
            with self.subTest(piece=piece):
                binary = self.fake_binary(TASK_NAME, BEACECC_TAG, TESTING_MODE_MESSAGE, EIGENVALUES_MESSAGE, piece)
                self.assertTrue(repo_paths.supports_insertion_momenta(binary))

    def test_older_and_upstream_builds_do_not(self):
        # The private branch at 54bb727 (gen_perams task with eigenvalues, before the momenta), an upstream develop
        # build, and a binary with only the word "Insertion" of the older tags (e.g. <InsertionGammas>).
        for pieces in ((TASK_NAME, BEACECC_TAG, TESTING_MODE_MESSAGE, EIGENVALUES_MESSAGE),
                       (b"LAPH_CHECK_PERAM", b"PrintCoefficient"), (TASK_NAME, b"InsertionGammas")):  # fmt: skip
            with self.subTest(pieces=pieces):
                self.assertFalse(repo_paths.supports_insertion_momenta(self.fake_binary(*pieces)))

    def test_it_is_not_a_layout_probe(self):
        # A build before 5bec64d still runs gen_perams jobs (at zero momentum): require_task_supported() must not
        # refuse it - generate_jobs.momentum_support() decides, from what the yaml asks for.
        binary = self.fake_binary(*CURRENT_GEN_BUILD)
        with contextlib.redirect_stderr(io.StringIO()):
            repo_paths.require_task_supported("develop", "gen_perams", binary)  # no SystemExit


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


class ExponentialCloverProbeTest(unittest.TestCase):
    """refuses_exponential_clover() on fake binaries with and without the error message of quda_laph 94c6c4f."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    fake_binary = LayoutProbeTest.fake_binary  # as in EigenvalueProbeTest

    def test_the_probe_lies_in_the_message(self):
        # The 16 bytes searched for are in the message, and not at its start: the start, "<ExponentialClov", is also
        # the start of the messages that every build has.
        probe = repo_paths._literal_probe(repo_paths.EXPONENTIAL_CLOVER_REFUSAL)
        self.assertEqual(probe, b"needs a QUDA wit")
        self.assertIn(probe, EXPONENTIAL_CLOVER_MESSAGE)
        self.assertFalse(EXPONENTIAL_CLOVER_MESSAGE.startswith(probe))

    def test_build_without_the_term_refuses_it(self):
        binary = self.fake_binary(
            TASK_NAME, MOMENTA_MESSAGE, *EXPONENTIAL_CLOVER_TAG_MESSAGES, EXPONENTIAL_CLOVER_MESSAGE
        )
        self.assertTrue(repo_paths.refuses_exponential_clover(binary))

    def test_builds_with_the_term_and_older_builds_do_not(self):
        # A build of 94c6c4f against a QUDA with the term (the tag messages, without the error), a build from before
        # 94c6c4f (the same), and an upstream develop build (none of them).
        for pieces in ((TASK_NAME, MOMENTA_MESSAGE, *EXPONENTIAL_CLOVER_TAG_MESSAGES),
                       (b"LAPH_CHECK_PERAM", b"PrintCoefficient")):  # fmt: skip
            with self.subTest(pieces=pieces):
                self.assertFalse(repo_paths.refuses_exponential_clover(self.fake_binary(*pieces)))

    def test_it_is_not_a_layout_probe(self):
        # Such a build still runs every job type (with the linear clover term): require_task_supported() must not
        # refuse it - generate_jobs.exponential_clover_support() decides, from the yaml's action.
        binary = self.fake_binary(*CURRENT_GEN_BUILD, EXPONENTIAL_CLOVER_MESSAGE)
        with contextlib.redirect_stderr(io.StringIO()):
            repo_paths.require_task_supported("develop", "gen_perams", binary)  # no SystemExit


if __name__ == "__main__":
    unittest.main()

#!/usr/bin/env python3
"""Tests of quda-laph-build/clean-quda-laph.sh: its options are read before anything is created, loaded or removed.

The script deletes quda_laph's source, build and install folders, so these tests never run it where it lives: each
test copies it ALONE into a temporary folder and runs the copy with bash, with stdin from /dev/null (so no question
can be answered). There is no aux_scripts/config.sh next to the copy: a script that got past its options would stop
at `source config.sh` (which creates the build folders and loads the cluster's modules), so nothing outside the
temporary folder can be touched, whatever the script does. Only the option parsing is tested; the clean-up itself
needs the cluster.

What is tested:
  - -h and --help print the comment block at the top of the script (its help) and exit with status 0;
  - any other argument (a typo of --yes, a bare word, a wrong option after a right one) is refused with exit
    status 1, the message "Unknown option: ..." and the help on stderr, before the list of what would be removed.

The same tests as tests/quda_build/test_clean_quda.py, for the other build package's clean script.

Only Python's standard library is used. Usage (from the root of the repository; see wiki/Testing.md):
    ./run_checks.sh tests                                    # every test of the repository, in the test venv
    python3 -m unittest discover tests                       # the same, with any python3
    python3 tests/quda_laph_build/test_clean_quda_laph.py    # run this file's tests
"""

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

# This file is tests/quda_laph_build/test_clean_quda_laph.py: the root of the repository is two levels up.
REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "quda-laph-build" / "clean-quda-laph.sh"
# The first line of the script's help: the first comment line after "#!/bin/bash", without its "# ".
HELP_START = "Wipe the whole quda_laph build tree"


class CleanQudaLaphOptionsTest(unittest.TestCase):
    """The options of clean-quda-laph.sh, on a copy of the script in a temporary folder (see the module docstring)."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.copy = Path(self._tmp.name) / SCRIPT.name
        shutil.copy2(SCRIPT, self.copy)  # copy2: the file and its permissions

    def tearDown(self):
        self._tmp.cleanup()

    def run_copy(self, *args: str) -> subprocess.CompletedProcess:
        """Run the copy of the script with `args`; return the finished process (returncode, stdout, stderr)."""
        return subprocess.run(["bash", str(self.copy), *args], stdin=subprocess.DEVNULL, capture_output=True,
                              text=True)  # fmt: skip

    def test_help_prints_the_header_and_exits(self):
        for option in ("-h", "--help"):
            with self.subTest(option=option):
                result = self.run_copy(option)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stderr, "")
                self.assertTrue(result.stdout.startswith(HELP_START), result.stdout)
                self.assertIn("-y, --yes", result.stdout)
                self.assertNotIn("permanently removed", result.stdout)  # nothing was listed, so nothing removed

    def test_an_unknown_argument_is_refused(self):
        # The message comes from the option parsing: had the script gone on to `source config.sh`, which does not
        # exist next to the copy, bash would have complained about that file instead.
        for args in (["--yse"], ["now"], ["-y", "--force"]):
            with self.subTest(args=args):
                result = self.run_copy(*args)
                self.assertEqual(result.returncode, 1)
                self.assertTrue(result.stderr.startswith(f"Unknown option: {args[-1]}\n{HELP_START}"), result.stderr)
                self.assertEqual(result.stdout, "")


if __name__ == "__main__":
    unittest.main()

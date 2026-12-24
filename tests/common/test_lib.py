#!/usr/bin/env python3
"""Tests of guard_existing_build in common/lib.sh: the question before a build cleans up an earlier one.

guard_existing_build <package> <clean script> <folder>... returns at once when none of the folders exists. Otherwise
it lists them and asks whether to run the clean script; "y" runs it with --yes, any other answer ends the build
script with exit status 1. The tests source lib.sh in bash with `set -euo pipefail`, as the build scripts do, and
give it a fake clean script in a temporary folder that only writes down its arguments, so nothing real is removed.

What is tested:
  - at the end of the input (stdin from /dev/null, as when a build runs from another program) the answer counts as
    "no": the function says "Aborting." and the exit status is 1, instead of `set -e` ending the script silently;
  - "y" runs the clean script with --yes;
  - the loop variable and the answer stay local to the function (they used to become variables of the build script).

Only Python's standard library is used. Usage (from the root of the repository; see wiki/Testing.md):
    ./run_checks.sh tests                  # every test of the repository, in the test venv
    python3 tests/common/test_lib.py       # run this file's tests
"""

import subprocess
import tempfile
import unittest
from pathlib import Path

# This file is tests/common/test_lib.py: the root of the repository is two levels up.
REPO_ROOT = Path(__file__).resolve().parents[2]
LIB_SH = REPO_ROOT / "common" / "lib.sh"


class GuardExistingBuildTest(unittest.TestCase):
    """guard_existing_build, sourced into bash with the options of the build scripts (see the module docstring)."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.existing = self.tmp / "build"  # an earlier build's folder
        self.existing.mkdir()
        self.calls = self.tmp / "clean_calls.txt"  # where the fake clean script writes its arguments
        self.clean = self.tmp / "clean-fake.sh"
        self.clean.write_text(f"#!/bin/bash\necho \"$*\" >> '{self.calls}'\n")
        self.clean.chmod(0o755)

    def guard(self, answer, *folders: Path, after: str = "") -> subprocess.CompletedProcess:
        """Run guard_existing_build on `folders` with `answer` on stdin (None: stdin is /dev/null), then `after`."""
        listed = " ".join(f"'{folder}'" for folder in folders)  # the paths of the test hold no single quote
        script = f"set -euo pipefail\nsource '{LIB_SH}'\nguard_existing_build fakepkg '{self.clean}' {listed}\n{after}"
        stdin = subprocess.DEVNULL if answer is None else None
        return subprocess.run(["bash", "-c", script], input=answer, stdin=stdin, capture_output=True, text=True)

    def test_the_end_of_the_input_counts_as_no(self):
        result = self.guard(None, self.existing, after="echo 'went on'")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("Aborting.", result.stderr)
        self.assertNotIn("went on", result.stdout)
        self.assertFalse(self.calls.exists())  # the clean script did not run

    def test_yes_runs_the_clean_script(self):
        result = self.guard("y\n", self.existing, after="echo 'went on'")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.calls.read_text(), "--yes\n")
        self.assertIn("went on", result.stdout)

    def test_its_variables_stay_local(self):
        # ${name-unset}: the value of the variable, or "unset" if the build script has no such variable.
        show = 'echo "d=${d-unset} reply=${reply-unset}"'
        result = self.guard("y\n", self.existing, self.tmp / "missing", after=show)
        self.assertIn("d=unset reply=unset", result.stdout, result.stderr)
        # Nothing to clean: no question at all.
        result = self.guard(None, self.tmp / "missing", after=show)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("Found an existing", result.stdout)
        self.assertIn("d=unset reply=unset", result.stdout)


if __name__ == "__main__":
    unittest.main()

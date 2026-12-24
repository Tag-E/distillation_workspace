"""The tests of common/ (the helpers shared by the build scripts): guard_existing_build of common/lib.sh.

tests/ mirrors the layout of the repository: this folder holds the tests of common/. The other helpers of lib.sh
(fetching, copying, the build configuration log) run inside the build scripts, which need the cluster (its modules,
compilers and GPUs), and are not tested here (see wiki/Testing.md).

This file only makes the folder a Python package, and it is empty on purpose:
  - `python3 -m unittest discover tests`, run from the root of the repository, only looks into the sub-folders of
    tests/ that are packages; without this file it would silently skip every test in this folder;
  - pytest then imports the test files as common.test_lib, so that their names cannot clash with test files of the
    same name in other sub-folders of tests/.
"""

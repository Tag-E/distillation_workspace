"""The tests of quda-build/ (the build package of QUDA): only the option parsing of clean-quda.sh.

tests/ mirrors the layout of the repository: this folder holds the tests of quda-build/. The folder is named with
underscores, not as quda-build/, because Python cannot import a name with "-" in it. The build itself, and the
clean-up itself, need the cluster (its modules, compilers and GPUs) and are not tested here (see wiki/Testing.md).

This file only makes the folder a Python package, and it is empty on purpose:
  - `python3 -m unittest discover tests`, run from the root of the repository, only looks into the sub-folders of
    tests/ that are packages; without this file it would silently skip every test in this folder;
  - pytest then imports the test files as quda_build.test_clean_quda, ..., so that their names cannot clash with test
    files of the same name in other sub-folders of tests/.
"""

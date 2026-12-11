"""The tests of quda-laph-build/ (the build package of quda_laph): only the option parsing of clean-quda-laph.sh.

tests/ mirrors the layout of the repository: this folder holds the tests of quda-laph-build/. The folder is named with
underscores, not as quda-laph-build/, because Python cannot import a name with "-" in it. The build itself, and the
clean-up itself, need the cluster (its modules, compilers and GPUs) and are not tested here (see wiki/Testing.md).

This file only makes the folder a Python package, and it is empty on purpose:
  - `python3 -m unittest discover tests`, run from the root of the repository, only looks into the sub-folders of
    tests/ that are packages; without this file it would silently skip every test in this folder;
  - pytest then imports the test files as quda_laph_build.test_clean_quda_laph, ..., so that their names cannot clash
    with test files of the same name in other sub-folders of tests/.
"""

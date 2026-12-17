"""The tests of quda-laph-run/ (the job tools: generate_jobs.py, run_jobs.py, check_h5_files.py and scripts/).

tests/ mirrors the layout of the repository: this folder holds the tests of quda-laph-run/, with their fixture yamls
(fixtures/) and the golden outputs of every template (golden/). The folder is named with underscores, not as
quda-laph-run/, because Python cannot import a name with "-" in it.

This file only makes the folder a Python package, and it is empty on purpose:
  - `python3 -m unittest discover tests`, run from the root of the repository, only looks into the sub-folders of
    tests/ that are packages; without this file it would silently skip every test in this folder;
  - pytest then imports the test files as quda_laph_run.test_render, ..., so that their names cannot clash with test
    files of the same name in other sub-folders of tests/.

Each test file puts quda-laph-run/ on sys.path itself (see the top of each file), so that it also runs on its own,
e.g. `python3 tests/quda_laph_run/test_render.py --update`, which does not import this package.
"""

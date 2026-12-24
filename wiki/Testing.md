The tests and checks of this repository are tools for development: they run on a development machine (a laptop, a
workstation) before a change is committed. Nothing on the cluster needs them: there, only the build scripts and the
job tools run. So they live apart from those, at the root of the repository:

| Path | What it is |
| --- | --- |
| `tests/` | the tests, laid out like the repository: `tests/test_wiki.py` and one sub-folder per package with tests |
| `setup_test_venv.sh` | sets up the test venv, `.venv/` at the root (git-ignored) |
| `run_checks.sh` | runs every test and check, in the test venv |
| `requirements-dev.txt` | the packages of the test venv |
| `pytest.ini`, `ruff.toml` | the settings of pytest (where the tests are) and of ruff (line length, rules) |

The tests are plain Python `unittest`:

| Tests | What they check |
| --- | --- |
| `tests/quda_laph_run/` | `quda-laph-run/`: the generated files, the yaml validation, the rules about paths, the run logs, the probes of the quda_laph build and the HDF5 check |
| `tests/quda_build/`, `tests/quda_laph_build/` | the options of the clean scripts `clean-quda.sh` and `clean-quda-laph.sh` |
| `tests/common/` | `guard_existing_build` of `common/lib.sh`: the question before a build cleans up an earlier one |
| `tests/test_wiki.py` | these documentation pages, and the references to them in the code |

A package's tests are in a sub-folder of `tests/` named like the package, with `_` in place of `-`, since Python
cannot import a name with `-` in it: `tests/quda_laph_run/` for `quda-laph-run/`. The build scripts of
`quda-build/` and `quda-laph-build/` have no tests, since they need the cluster, its modules and its GPUs; the
[linter of the bash scripts](#shellcheck) reads their code. Only the option parsing of their clean scripts is tested
(see [The tests of the clean scripts](#the-tests-of-the-clean-scripts)): it runs before anything of the cluster is
loaded. A package that gets tests gets its own sub-folder, with an empty `__init__.py` (see
`tests/quda_laph_run/__init__.py` for why it is needed).

## The test venv

```bash
./setup_test_venv.sh
```

creates `.venv/` at the root of the repository: a Python virtual environment with every package that the tests and
checks need, as listed in `requirements-dev.txt`:

- `pyyaml`, `jinja2`, `numpy`, `h5py` and `matplotlib`, which the job tools import, so that every test runs (none
  is skipped for a missing package);
- `pytest`, which runs the tests; `ruff` and `shellcheck`, the [linters](#linters). These three are pinned to exact
  versions (see [Updating the pinned tools](#updating-the-pinned-tools)).

Run it once on every development machine. Running it again is safe, and quick: it only does what is missing. A venv
that no longer works (e.g. after an upgrade of the system Python) is created again, and packages that are already
installed are left alone, without downloading anything. The exception is a pinned tool at a version other than its
pin (after the pins were changed): it is replaced by the pinned version. `run_checks.sh` runs it by itself when
`.venv/` is missing or `requirements-dev.txt` changed since the last set-up, so on a new machine `./run_checks.sh` is
enough.

```bash
./setup_test_venv.sh --python python3.12   # create the venv with another interpreter (Python >= 3.9)
./setup_test_venv.sh --recreate            # delete .venv/ and create it from scratch
./setup_test_venv.sh --upgrade             # also upgrade pip and the libraries to their newest versions, not the tools
```

It needs a `python3` (≥ 3.9) with its `venv` module (on Debian and Ubuntu, the package `python3-venv`), and access to
PyPI the first time. Editors find the venv on their own: VS Code, for example, offers `.venv/bin/python` as the
interpreter of the workspace.

### Updating the pinned tools

The three tools are pinned to exact versions in `requirements-dev.txt`: `ruff==…`, `shellcheck-py==…`, and
`pytest==…` twice, once for Python 3.9 and once for newer Pythons, since pytest 9 needs Python ≥ 3.10. Without the
pins, every venv would get whatever version was newest on the day it was set up. A new version can judge the same
code differently: in particular, ruff's formatter lays out some code differently in each minor release, so
`ruff format --check` could pass in one venv and fail in another set up a few weeks later. With the pins,
`./run_checks.sh` gives the same result everywhere. Nothing moves them by itself, not even
`./setup_test_venv.sh --upgrade`.

Bump them deliberately, in a commit of their own:

1. Write the new versions into `requirements-dev.txt`. `.venv/bin/python -m pip index versions ruff` lists the
   versions on PyPI.
2. Run `./run_checks.sh`. It sets the venv up again first, since `requirements-dev.txt` is now newer than the last
   set-up, and so installs the new versions.
3. If the check `format` fails: `.venv/bin/ruff format .` lays the code out the way the new ruff wants. Review the
   result with `git diff`. Only the layout may change, and the lines laid out by hand (`# fmt: skip`, see
   [ruff](#ruff)) must stay as they are.
4. Fix whatever `ruff check` or shellcheck newly report, if anything, and run `./run_checks.sh` again.
5. Commit the new pins together with the re-formatting, apart from any other change, so that the reformatted lines
   do not hide real changes in a review or in `git blame`.

## Running the tests and checks

From the root of the repository:

```bash
./run_checks.sh                # every test and check: tests, ruff, format, shellcheck
./run_checks.sh tests          # only the tests
./run_checks.sh ruff format    # only the checks of the Python code
```

Every check runs even when one before it fails, and a summary follows at the end; the exit status is 1 if any check
failed. Without the script, with the venv activated (`source .venv/bin/activate`, once per shell):

```bash
pytest                                          # every test
pytest tests/quda_laph_run/test_render.py       # the tests of one file
pytest -k production                            # the tests whose name contains "production"
```

The tests are plain `unittest`, so they also run without the venv, with any `python3` (≥ 3.9) that has `pyyaml` and
`jinja2`, e.g. a system `python3`; the tests that need `numpy` and `h5py` are then skipped:

```bash
python3 -m unittest discover tests              # every test
python3 tests/quda_laph_run/test_render.py      # the tests of one file
fyn run tests/quda_laph_run/test_render.py      # the same, with fyn providing the packages of the file
```

The test files find the code from their own location, so they run from any folder; the paths in these commands are
relative to the root.

On GitHub, the workflow `.github/workflows/checks.yml` runs `./run_checks.sh` after every push to `main` and on
every pull request, on Ubuntu with Python 3.9 (the version of the system `python3` on JURECA) and Python 3.12. The
"Checks" badge of the README shows the result of the last run on `main`, and a pull request shows the result of
each version as a status check.

## The tests of `quda-laph-run`

They are in `tests/quda_laph_run/`, with their fixture yamls (`fixtures/`), the golden outputs of every template
(`golden/`). They need `pyyaml` and `jinja2`, like the scripts (see
[Running quda_laph jobs](https://github.com/Tag-E/distillation_workspace/wiki/Running-quda_laph-jobs#python-and-fyn)), and nothing else: no quda_laph build, no SLURM. The
tests of the [HDF5 check](https://github.com/Tag-E/distillation_workspace/wiki/HDF5-files#the-check-at-the-end-of-a-job), `test_h5_check.py`, also need numpy and h5py
(like the check itself); without them they are skipped. The tests of the [perambulator analysis](https://github.com/Tag-E/distillation_workspace/wiki/Perambulator-analysis),
`test_analyze_perambulators.py`, need numpy and h5py too, and matplotlib for the plots; without them they are
skipped, except those of its bash helper. So do the tests of the [comparison of two jobs](https://github.com/Tag-E/distillation_workspace/wiki/Comparing-jobs),
`test_compare_jobs.py`. The test venv has all five.

Run them after any change to a template, to `scripts/render.py`, `scripts/schema.py`, `scripts/path_policy.py`,
`scripts/repo_paths.py`, `scripts/run_log.sh`, `scripts/run_log.py`, or to the check: `check_h5_files.py`,
`scripts/h5_check.py`, `scripts/h5_manifest.py`, `scripts/h5_check.sh`, `scripts/h5_conversion.sh` or
`scripts/production_data.py`, or to the
analysis: `analyze_perambulators.py`, `scripts/peram_analysis.sh`, `scripts/perambulator_math.py` or
`scripts/job_lookup.py`, or to the comparison: `compare_jobs.py` or `scripts/comparison/`, or to the record of
development runs: `clean_devel_data.py` or `scripts/devel_data.py` (all of them in `quda-laph-run/`).

### `test_render.py`

For the three fixture yamls in `tests/quda_laph_run/fixtures/` (`full.yaml`, in testing mode with subset
selections; `edge.yaml`, with the optional keys and edge cases, also in testing mode, including `{date}` and
`{timestamp}` in the paths and a relative path with a space whose folder the submit script creates; and
`production.yaml`, with production mode, every path of the production layout written with placeholders or spelled
out, and only full-set computations, with and without selection keys; `full.yaml` and `production.yaml` also hold
the two jobs of production, an `eigvecs` job without a smeared gauge file and a job with `run_smearing: false`), the
test renders every generated file of every (config, job) pair: the input XML,
the SLURM script, the submit script (with the run-log header it writes), the header `run_jobs.py` writes for jobs
of older code, and the warnings printed while rendering. Each file is titled with the path it is written to and its
link in `jobs/<name>_timestamp<timestamp>/`. The paths are filled in as `generate_jobs.py` does it. `full.yaml` gives the six
[job files](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml#job-files) so that they reproduce the layout of the time before they had their
own paths, `edge.yaml` gives them with characters the shell treats specially, and `production.yaml` leaves some out
(their defaults) and spells others out. The result is compared byte for byte with
`tests/quda_laph_run/golden/<fixture>.txt`, and
a failure prints the difference. Fixed fake paths, generation and submission times, hosts and job ids keep the output
independent of where and when the test runs.

It also checks that the three example yamls of `run_details/` render (and that the two jobs of production give
exactly the smearing tasks, then exactly the perambulator task, with the same smearing parameters), that `<TestingMode>true</TestingMode>` is written into
exactly the perambulator tasks in testing mode (and nowhere otherwise) and no selection tag is written that the yaml
does not ask for, the name and content of a run-log file, and the float formatting of `xml_text()`. With every path
spelled through a symbolic link in a temporary folder, it checks how the SLURM script gets its absolute paths, as
the docstring of `render_slurm_script()` describes. The run directory and the yaml are resolved (the link is
followed). The job files are only normalized, so they keep the spelling of the yaml. The paths of the repository
are placed as given.

If a change of the output is intended, rewrite the golden files, then review the change with `git diff` before
committing it:

```bash
python3 tests/quda_laph_run/test_render.py --update
git diff tests/quda_laph_run/golden/
```

`--update` only works when the file is run directly like this, not through pytest or `unittest discover`.

### `test_schema.py`

The central promise of the yaml validation is that **a yaml which passes it always renders**: every key a
template reads without a default has been checked, so a missing key gives a one-line message before anything is
written, never a template error halfway through generation. The test checks this systematically: it deletes each
key of the fixture yamls in turn, and every yaml that `scripts/schema.py` still accepts must render. If a template starts reading a new key, this test fails until the key is either required in
`schema.py` or read with a default (`.get("key", default)`) in the template.

It also pins down the messages for the ensemble keys and the rules of `ensemble.eigensolver`, and the rules of
[testing mode](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml#testing-mode): the key itself (a boolean, default `false`, refused in
production mode), and, without it, which selections of source eigenvectors, insertion times and Dirac matrices are
refused as subsets and which are accepted as the full set, as quda_laph decides it. Finally, it checks that values
of the wrong yaml type (a number, string or list where a mapping or list belongs: `jobs` and its entries, a perams
task's `computation_set` and `computations`, and `inverter.mg_preconditioner`) get a one-line message, not a Python
traceback. And it checks the rules of the [LapH eigenvalue file](https://github.com/Tag-E/distillation_workspace/wiki/Job-types#the-laph-eigenvalue-file): the key
is optional, must be a path, may not be the smeared gauge file or the eigenvector file (with `.h5` appended where
quda_laph appends it), and jobs that share an eigenvector file must share it; and that every computation of one
generalized-perambulator pair selects the same insertion times and Dirac matrices. And the rules of the
[momenta of the current](https://github.com/Tag-E/distillation_workspace/wiki/Generalized-perambulators#momenta-of-the-current), `insertion_momentum_squared_max`:
required in production mode only, allowed with and without testing mode, an integer ≥ 0 (not a yaml bool), no
aliasing in any spatial direction (143 accepted and 144 refused on 24³), one value per generalized-perambulator stub
(a left-out key counting as 0), and the tag in the XML right after `<NumEigsInProjectBatch>`, only when given.

### `test_repo_paths.py`

The probes of the installed quda_laph binary (see
[Build variant detection](https://github.com/Tag-E/distillation_workspace/wiki/Build-variant-detection)). Small fake
binaries, holding the probed literals the way an optimized build stores them, stand in for real builds: a build of
the minimum version `5deb7e3` or later is accepted; the fork at `3710ed8`, the fork before it and an upstream build
are refused, with the rebuild commands and the last workspace commit of the conversion in the message; the minimum
of `quda-laph-build/aux_scripts/versions.sh` is the same as the job tools'. The exponential clover probe finds its
message in a build without the term only, and never refuses a build by itself. It only needs Python's standard
library.

### `test_path_policy.py`

The rules about paths of `scripts/path_policy.py` (see
[Placeholders in paths](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml#placeholders-in-paths) and
[Production mode](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml#production-mode)), and how the scripts apply them:

- the yaml checks: the keys `cluster.userid`, `paths.homefolder` and `paths.production`, every malformed or
  misplaced placeholder, the names used in paths (also through the defaults), each rule of the production layout
  and the refused job types, and generalized perambulator stubs that are ordinary ones spelled differently;
- the [job files](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml#job-files): their defaults, `{job}`, the absolute-path rule, control
  characters, the characters of `slurm_out_file`, the production layout, and files shared by several jobs;
- filling in the placeholders, and which folders are created, by which script;
- the file-system helpers, on a temporary folder: folders to create, missing gauge configurations, folders that
  cannot be created;
- the shell quoting of the folders the submit script creates, and the `RUN_DIR=` line `run_jobs.py` reads;
- `generate_jobs.py` from end to end, with the quda_laph build replaced by a small fake binary that the real probes
  read, so that no build is needed: a
  normal run (files at their yaml paths, links in `jobs/<name>_timestamp<timestamp>/`), a later run that keeps the
  files of an earlier one (and `run_jobs.py` choosing between the two), the single overwrite question (and that a
  link is never written through), old `jobs/<name>/` folders left alone, a dry run, shared job files, a missing
  gauge configuration, a
  production run, a build older than `5deb7e3` (refused before anything is written), the LapH eigenvalue file of
  every job, and the momenta of the current (printed with their number, written into the XML and the manifest). A generated submit script is then run for real, with a stand-in for `sbatch`, and
  the run log and its two links are checked. The `run_jobs.py` command printed at the end quotes a yaml path with
  a space and parentheses as one shell word. The record of [development runs](https://github.com/Tag-E/distillation_workspace/wiki/Devel-data): what a run records
  (and a dry run or a production run does not), two runs within one second, and a whole cycle of two generations,
  a real submission and `clean_devel_data.py`, first for the older generation alone, then for all;
- guards: no template fills in placeholders itself, every string with a placeholder in the fixtures and in
  `run_details/example.yaml` is a path the field tables of `scripts/path_policy.py` know, and the comment at the
  top of `run_details/example.yaml` and the table of [Production mode](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml#production-mode)
  list every entry of the production layout;
- the rule of production mode itself: every path a `perams` or `gen_perams` job writes has its place in the
  production layout, and the only path left free is the input, `paths.gauge_config_file`. A new path key without
  a layout entry makes this test fail;
- that `run_details/example.yaml` follows the production layout: with `production: true` and the production home
  folder, it must pass the checks of production mode; and that the two workflow examples,
  `example_compute_eigvec.yaml` and `example_compute_genper.yaml`, are valid production yamls as they are, with the
  same ensemble, config numbers and eigenvector file;
- the `eigvecs` job and `run_smearing: false`: the eigenvector file of a job without the smearing is a path it only
  reads (no folder created, no clock placeholder, the production layout all the same), the warning about such
  files that do not exist yet (`path_policy.missing_eigenvector_files()`, and once in `generate_jobs.py`), and the
  smeared gauge field left out (no path, no file).

### `test_run_log.py`

The [run logs](https://github.com/Tag-E/distillation_workspace/wiki/Run-logs), with the real bash code, in a temporary folder whose name holds a space:

- the submit script, run with a stand-in for `sbatch`: the run log under the stub with its header, its two copies
  (real files, not links) and the `RUN_LOG=` line; a run log that the job already began is continued, not doubled;
  a run log that cannot be written leaves the submission a success, with a warning; a file that is not a copy of a
  run log is never replaced, and a link of older code is replaced, never written through; `sbatch`'s
  `<id>;<cluster>` output; a refused submission;
- `scripts/run_log.sh`, sourced by a stand-in for the SLURM job script with a fake `sacct`: it continues the run log
  of the submit script, builds a header and the copies when there is none, brings the copies up to date (and
  `most_recent_run_log.log` only while it is the job's own copy), records the exit status, copies that cannot be
  written change nothing else, and it keeps the old behaviour for jobs generated before `RUN_LOG_STUB` existed;
- the SLURM job script itself, rendered from the template and run with bash, with a stand-in for `config.sh` in a
  fake repository and fake `srun` and `sacct`: quda_laph gets its executable and input XML as one argument each
  (their paths have spaces), runs in the environment of `config.sh` with the yaml's thread settings, and a module
  set-up that fails (`exit 1`) still ends the run log with its result section;
- the same job script rendered with its HDF5 manifest, with stand-ins for the HDF5 check, `module` and `python3`:
  the perambulator analysis runs only when `QUDA_LAPH_RUN_ANALYZE` is 1, gets the job's manifest, job id, output
  folder and run log, and a failed analysis leaves the job's exit status alone;
- `run_jobs.py`: it only reports the run log of a current submit script, writes the header for a `submit_job.sh` of
  older code, and names dangling links in `jobs/`; with `--analyze` it passes `QUDA_LAPH_RUN_ANALYZE=1` (and `0`
  without it), notes jobs without an HDF5 check, and warns about `SBATCH_EXPORT`; it refuses, before submitting
  anything, job scripts generated for the earlier HDF5 conversion (workspace commit `6816368` or earlier).

### `test_h5_manifest.py`

The generation side of the [HDF5 check](https://github.com/Tag-E/distillation_workspace/wiki/HDF5-files#the-check-at-the-end-of-a-job): the manifest of each job (the
HDF5 files quda_laph writes, named as quda_laph names them - `{tsrc}`/`{tsnk}` replaced or `_tsrc<t>…` appended,
`.h5` appended unless the name ends in `.h5`/`.hdf5` -, required or optional - the eigenvalue file only with a build
that writes it -, merged listings of one file, insertion times of forward, backward and testing-mode pairs,
canonical Dirac-matrix names, the q²max of the momenta of the current - 0 when left out -, relative paths made
absolute); the port of quda_laph's list of momenta (its order for q²max 1, the counts 1, 7, 19, 27, 33, 57, 81, …,
closed under q → −q) and the shapes and sizes with the momentum axis; one file as two kinds, or one pair with two sets
of Dirac matrices, q²max or insertion times, refused within a job and across a batch; the files that two jobs write
(a warning); the yaml rules: the keys of the earlier conversion refused (`h5_conversion`, `paths.h5_*`) or only warned
about (the file numbers, `cluster.h5_tasks_per_node`), `{tsrc}`/`{tsnk}` only in the (generalized) perambulator
stubs and without format spec, `cluster.h5_modules` / `cluster.analysis_modules`; that every rendered SLURM script is
valid bash (`bash -n`), ends with the check for every job (with the perambulator analysis for every job but
`eigvecs`) and embeds exactly the manifest's JSON; the manifests of the two jobs of production (the eigenvectors
and eigenvalues of the `eigvecs` job, only the perambulators of the job without the smearing); and that only the manifests of production jobs name the log of production files.

### `test_h5_check.py`

The check itself, on small HDF5 files written the way quda_laph writes them (needs numpy and h5py):

- a complete file of every kind is `ok`; a missing file fails (an optional one is `absent`, with the reason); an
  incomplete file fails, except in testing mode; files that are not the expected ones fail with a message: another
  `layout_version`, data set, shape, ensemble, config, source or sink time, q²max, insertion times or Dirac matrices,
  no attribute `complete`, not HDF5 at all; a file of the earlier conversion (`converter_version`) is accepted; the
  layout versions are quda_laph's;
- the summary with the `Manifest   :` line, appended to the run log; the exit codes; a manifest of another version
  or none; the command line of `check_h5_files.py`;
- the [record of production files](https://github.com/Tag-E/distillation_workspace/wiki/HDF5-files#the-record-of-production-files) (format 2): rows written when every
  file is in order, `new` for the files of the job (by their `slurm_job_id`) and `existing` for the others, no row
  for a file already recorded, `replaced` for a later write, nothing when a file failed (`record` then records the
  good ones), a log of format 1 left alone;
- `scripts/h5_check.sh` and `scripts/run_log.sh` with a fake `module` and a fake `srun`: the srun step, the run log's
  check block and its `H5 check      :` line (ok, failed, skipped, interrupted), a failed module load;
- `scripts/h5_conversion.sh` as a job of workspace commit `6816368` or earlier calls it: the job keeps quda_laph's
  exit status, the run log explains (`H5 conversion : not run …`), and the analysis is skipped.

### `test_analyze_perambulators.py`

The [perambulator analysis](https://github.com/Tag-E/distillation_workspace/wiki/Perambulator-analysis), on synthetic perambulator files of a made-up Dirac operator
that obeys $`{\gamma_5}`$-hermiticity exactly and has a known correlator (a cosh):

- the physics: $`{C(t)}`$ is the squared norm of each time slice; the effective mass of an exponential is its mass,
  the two halves of a cosh agree; the $`{\gamma_5}`$ of the analysis is quda_laph's (Dirac-Pauli, from its
  $`{\gamma_\mu}`$);
- the checks: correct data pass at equal times and across files, a $`{\gamma_4}`$ left in fails both, missing
  records skip a check and are flagged, and NaN that are not missing records (more or fewer than
  `n_missing_records` × $`{N_\mathrm{ev}}`$) are flagged as inconsistent; files are paired within their family only;
- the command line: `--h5-dir`, `--manifest` (missing and optional files) and `--jobid` (through a run log), the
  names of the PDFs, the summary in the run log, the exit statuses;
- `scripts/peram_analysis.sh` with a fake `module` and `python3`: not requested, ok, problems, failures, skipped
  after a failed quda_laph, never a change of the job's exit status; and once end to end, with the real analysis.

### `test_compare_jobs.py`

The [comparison of two jobs](https://github.com/Tag-E/distillation_workspace/wiki/Comparing-jobs) (`compare_jobs.py`,
`scripts/comparison/`, and the job list of `scripts/job_lookup.py`). The tests write synthetic jobs on a
$`{4^3 \times 6}`$ lattice whose answers are known exactly:
- random SU(3) links, with the plaquettes in the quda_laph log computed site by site;
- the eigenvectors of the Laplacian matrix, built in the test;
- perambulators that obey $`{\gamma_5}`$-hermiticity exactly;
- generalized perambulators with a known three-point ratio.

They test:
- the default pair (the newest finished job, and the newest earlier job of the same ensemble, configuration and job
  type), `--jobids`, `--manifests`, `--list` and `--skip`;
- the statistics and the verdict thresholds;
- two identical jobs (every comparison IDENTICAL), and noise of $`{10^{-13}}`$ (NOISE everywhere);
- injected bugs, each caught by the checks it should fail: a $`{\gamma_4}`$ left in the perambulators, transposed
  links, two Dirac matrices swapped, a NaN, and another κ in the input (SUSPECT);
- a job of the time of the binary output (no smeared gauge field, eigenvalues rounded by the log);
- the outputs: `report.md` with its sections and figures, `summary.txt` and `results.json`.

### `test_devel_data.py`

The record of [development runs](https://github.com/Tag-E/distillation_workspace/wiki/Devel-data) and its cleanup (`scripts/devel_data.py`, `clean_devel_data.py`),
in a temporary folder with a fake repository, home folder and production layout, so that nothing outside it can be
deleted:

- the roots: the topmost missing folder of a path, the folders of the repository that count as existing, and a
  folder that cannot be looked at, which gives none; the production home folders of every account and user (at,
  inside, above, also through a symbolic link);
- the ledger: records written and read back (also paths with a newline or a tab), a half-written line, malformed
  lines, and the lock, which a second process cannot take while the first holds it;
- what a generation records: one root for a fresh home folder, the new folders of an existing one, the folders made
  at run time, and nothing near a production home folder or right below `/`;
- the files of submitted jobs, found by their content: run logs (also the shorter header of `scripts/run_log.sh`, and
  a copy whose run log was purged), never those of another generation or job; the PDFs and GPU logs by job id;
- the two tiers: a shared folder kept until all its users are selected, files at one path recorded by two
  generations, a folder made at run time by a generation whose jobs never ran, paths that are not on disk or whose
  file system is not there;
- the safety checks (production homes, the repository, the home folder, a path that changed, files of another user),
  the measurement of sizes (hard links once, links never followed), and the queue, with a fake `squeue`;
- the deletion: everything recorded and logged, a job that appears in the queue half-way, a folder that can only be
  deleted in part, a refused path; and the command line: `--list`, `--dry-run`, the selections, the questions of
  the interactive mode, and the refusal when the queue cannot be checked.

## The tests of the clean scripts

`tests/quda_build/test_clean_quda.py` and `tests/quda_laph_build/test_clean_quda_laph.py` test the options of
[the clean scripts](https://github.com/Tag-E/distillation_workspace/wiki/Cleaning-up): `-h` and `--help` print the help and exit with status 0, and any other
argument (a typo of `--yes`, a bare word, a wrong option after `-y`) is refused with exit status 1 before the list
of what would be removed. The scripts delete the build folders, so a test never runs one where it lives. It copies
the script alone into a temporary folder and runs the copy, with no answer on its input. With no
`aux_scripts/config.sh` next to the copy, a script that got past its options would stop there, so nothing outside
the temporary folder can be touched. They need only bash. The clean-up itself needs the cluster and is not tested.

`tests/common/test_lib.py` tests `guard_existing_build` of `common/lib.sh`, which a build script calls before it
builds over an earlier build. It sources `lib.sh` into bash with `set -euo pipefail`, as the build scripts do, and
gives it a fake clean script that only writes down its arguments: "y" runs the clean script with `--yes`; the end of
the input counts as "no" (the build stops with "Aborting." and exit status 1, not silently); and its variables stay
local to the function.

## Linters

`run_checks.sh` also runs two linters, which read the code without running it. They report; they change nothing.

### ruff

[ruff](https://docs.astral.sh/ruff/) checks the Python code of the whole repository (the job tools and the tests),
with the settings of `ruff.toml`: lines of up to 120 characters, Python 3.9 as the oldest version to support, and
the rules F, E4, E7 and E9 (named explicitly, since the default set grows with new versions of ruff), which find
mistakes such as unused imports and variables or undefined names. A line that breaks a rule on purpose carries a `# noqa: <rule>` comment, e.g. the imports after the
`sys.path` change at the top of the tests (`# noqa: E402`).

```bash
./run_checks.sh ruff format    # "ruff check ." and "ruff format --check ."
ruff check . --fix             # in the venv: fix what ruff can fix safely by itself
ruff format --diff .           # in the venv: show how ruff format would lay out the code
```

The check `format` only reports the files that `ruff format` would lay out differently. Lines that are laid out by
hand on purpose (tables of values, for example) carry a `# fmt: skip` comment. ruff obeys it only at the end of a
whole statement, i.e. on its last line (e.g. the `)` that closes a multi-line call or tuple). On an argument or an
element inside the brackets, ruff ignores it, and lays the statement out its own way.

### shellcheck

[shellcheck](https://www.shellcheck.net/) checks every bash script under version control: the build scripts and
their `aux_scripts/`, `common/lib.sh`, the scripts of `quda-laph-run/scripts/`, and the two scripts of the test venv.
It is the only automated check of the build scripts, which cannot be tested away from the cluster. It finds, for
example, a missing pair of quotes that would split a path with a space in it. `run_checks.sh` runs it as bash, and
lets it follow the files a script sources (`config.sh`, `lib.sh`, ...) to know their variables. A line that is right
as it is carries a `# shellcheck disable=SC<code>` comment, with the reason.

## Checks of the wiki

```bash
python3 tests/test_wiki.py      # only these checks, from the root of the repository
```

These pages are the files of the `wiki/` folder of the repository. Nothing else reads them before people do, so
`tests/test_wiki.py` catches the usual ways in which documentation goes stale:

- `Home.md`, `_Sidebar.md` and `_Footer.md` exist, no page starts with a `# Title` line (the wiki shows the page
  name as the title), page names are valid, and the sidebar lists every page;
- every link points to something that exists, and every `#section` to an existing heading: links to wiki pages,
  to files of the repository and to sections of the README, in these pages, in the README, in `CLAUDE.md` (the
  instructions for Claude Code) and in the Markdown files of `.github/`, and the `wiki/…` references (and wiki
  addresses) in the code and comments of the repository;
- links in these pages are full addresses (the wiki is a separate git repository, in which a relative path would
  point nowhere), the README and `CLAUDE.md` link to pages by their wiki address, and `[[` appears only in code,
  since a wiki reads `[[Name]]` as a link to a page;
- the paths of the repository named in the pages (`quda-laph-run/scripts/schema.py`, …) exist;
- the command-line options shown with one of the scripts (`build-quda.sh --repo-path …`) are options of that
  script, and every other option named in the text is an option of one of the scripts (or of a known external
  command);
- the formulas are written so that GitHub renders them: closed delimiters, inline formulas in braces, no macros
  GitHub refuses, no display formulas inside lists or quotes.

Run them after changing a page, renaming a file or a section, or renaming an option of a script. They run with
every other test (`./run_checks.sh tests`), and only need Python's standard library. The conventions they check
are listed in the
[contributing guide](https://github.com/Tag-E/distillation_workspace/blob/main/.github/CONTRIBUTING.md#documentation-wiki).

The workflow `.github/workflows/wiki.yml` publishes the pages: after every push to `main` that changes `wiki/` (and
on demand, "Run workflow" on the Actions tab), it copies the folder, unchanged, into the wiki's own git repository,
removing the pages that are no longer in `wiki/`, and commits as `github-actions[bot]`. A page edited in the web
editor of the wiki is overwritten by the next publication, so only collaborators can edit the wiki.

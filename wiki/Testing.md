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
| `tests/quda_laph_run/` | `quda-laph-run/`: the generated files, the yaml validation, the rules about paths, the run logs, the probes of the quda_laph build and the HDF5 conversion |
| `tests/quda_build/`, `tests/quda_laph_build/` | the options of the clean scripts `clean-quda.sh` and `clean-quda-laph.sh` |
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
(`golden/`) and `fake_iomap.py`, which writes the binary files of the conversion tests. They need `pyyaml` and
`jinja2`, like the scripts (see [Running quda_laph jobs](https://github.com/Tag-E/distillation_workspace/wiki/Running-quda_laph-jobs#python-and-fyn)), and nothing
else: no quda_laph build, no SLURM. The tests of the [HDF5 conversion](https://github.com/Tag-E/distillation_workspace/wiki/H5-conversion), `test_h5_convert.py`, also
need numpy and h5py (like the conversion itself); without them they are skipped, except the check of the rerun
command, which needs only bash. The tests of the [perambulator analysis](https://github.com/Tag-E/distillation_workspace/wiki/Perambulator-analysis),
`test_analyze_perambulators.py`, need numpy and h5py too, and matplotlib for the plots; without them they are
skipped, except those of its bash helper. The test venv has all five.

Run them after any change to a template, to `scripts/render.py`, `scripts/schema.py`, `scripts/path_policy.py`,
`scripts/repo_paths.py`, `scripts/run_log.sh`, `scripts/run_log.py`, or to the conversion: `convert_to_h5.py`,
`scripts/h5_convert.py`, `scripts/h5_manifest.py`, `scripts/iomap.py` or `scripts/h5_conversion.sh`, or to the
analysis: `analyze_perambulators.py` or `scripts/peram_analysis.sh`, or to the record of development runs:
`clean_devel_data.py` or `scripts/devel_data.py` (all of them in `quda-laph-run/`).

### `test_render.py`

For the three fixture yamls in `tests/quda_laph_run/fixtures/` (`full.yaml`, in testing mode with subset
selections; `edge.yaml`, with the optional keys and edge cases, also in testing mode, including `{date}` and
`{timestamp}` in the paths and a relative path with a space whose folder the submit script creates; and
`production.yaml`, with production mode, every path of the production layout written with placeholders or spelled
out, and only full-set computations, with and without selection keys) and both quda_laph variants
(`develop`, `ccmake_compat`), the test renders every generated file of every (config, job) pair: the input XML,
the SLURM script, the submit script (with the run-log header it writes), the header `run_jobs.py` writes for jobs
of older code, and the warnings printed while rendering. Each file is titled with the path it is written to and its
link in `jobs/<name>_timestamp<timestamp>/`. The paths are filled in as `generate_jobs.py` does it. `full.yaml` gives the six
[job files](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml#job-files) so that they reproduce the layout of the time before they had their
own paths, `edge.yaml` gives them with characters the shell treats specially, and `production.yaml` leaves some out
(their defaults) and spells others out. `checks` and `merge` jobs are rendered for `develop` only, since only it
can run them. The result is compared byte for byte with `tests/quda_laph_run/golden/<fixture>.<variant>.txt`, and
a failure prints the difference. Fixed fake paths, generation and submission times, hosts and job ids keep the output
independent of where and when the test runs.

It also checks that `run_details/example.yaml` renders, that `<TestingMode>true</TestingMode>` is written into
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
key of the fixture yamls in turn, and every yaml that `scripts/schema.py` still accepts must render, for both
variants. If a template starts reading a new key, this test fails until the key is either required in
`schema.py` or read with a default (`.get("key", default)`) in the template.

It also pins down the messages for the ensemble keys and the rules of `ensemble.eigensolver`, and the rules of
[testing mode](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml#testing-mode): the key itself (a boolean, default `false`, refused in
production mode), and, without it, which selections of source eigenvectors, insertion times and Dirac matrices are
refused as subsets and which are accepted as the full set, as quda_laph decides it. Finally, it checks that values
of the wrong yaml type (a number, string or list where a mapping or list belongs: `jobs` and its entries, a perams
task's `computation_set` and `computations`, and `inverter.mg_preconditioner`) get a one-line message, not a Python
traceback. And it checks the rules of the [LapH eigenvalue file](https://github.com/Tag-E/distillation_workspace/wiki/Job-types#the-laph-eigenvalue-file): the key
is optional, must be a path, may not be the smeared gauge file or an eigenvector file `<stub>_level.<k>`, and jobs
that share an eigenvector stub must share it. And the rules of the
[momenta of the current](https://github.com/Tag-E/distillation_workspace/wiki/Generalized-perambulators#momenta-of-the-current), `insertion_momentum_squared_max`:
required in production mode only, allowed with and without testing mode, an integer ≥ 0 (not a yaml bool), no
aliasing in any spatial direction (143 accepted and 144 refused on 24³), one value per generalized-perambulator stub
(a left-out key counting as 0), and the tag in the XML right after `<NumEigsInProjectBatch>`, only when given.

### `test_repo_paths.py`

The probes of the installed quda_laph binary that decide whether a job type can run (see
[Build variant detection](https://github.com/Tag-E/distillation_workspace/wiki/Build-variant-detection#the-gen_perams-probes)). Small fake binaries, holding the
probed names the way an optimized build stores them, stand in for real builds: a `gen_perams` job is accepted with
the current version of `LAPH_GENER_PERAMBULATORS`, and refused, with the right message, without the task, with the
version from before commit `beacecc`, and with the one from before commit `5a27c74`; a `perams` job runs on any
build. The [eigenvalue probe](https://github.com/Tag-E/distillation_workspace/wiki/Build-variant-detection#the-eigenvalue-probe) finds `<LaphEigenvaluesFileName>`
in a build of commit `54bb727` (split or inside a message) and not in older or upstream builds; the
[momentum probe](https://github.com/Tag-E/distillation_workspace/wiki/Build-variant-detection#the-momentum-probe) likewise finds `<InsertionMomentumSquaredMax>` in a
build of commit `5bec64d` and not in older ones, and does not make `gen_perams` jobs refused on those. It only needs
Python's standard library.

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
- `generate_jobs.py` from end to end, with the quda_laph build replaced by mocks so that no build is needed: a
  normal run (files at their yaml paths, links in `jobs/<name>_timestamp<timestamp>/`), a later run that keeps the
  files of an earlier one (and `run_jobs.py` choosing between the two), the single overwrite question (and that a
  link is never written through), old `jobs/<name>/` folders left alone, a dry run, shared job files, a missing
  gauge configuration, a
  production run, a quda_laph build that cannot save the LapH eigenvalues (jobs without them and a warning,
  or a refusal in production), and the momenta of the current (printed with their number, written into the XML
  and the manifest; with a build from before commit `5bec64d`, a refusal for q²max > 0 and in production, and a
  warning at zero momentum). A generated submit script is then run for real, with a stand-in for `sbatch`, and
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
- that `run_details/example.yaml` follows the production layout: with `production: true`, the production home
  folder and only its `perams` and `gen_perams` jobs, it must pass the checks of production mode.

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
- the same job script rendered with its HDF5 manifest, with stand-ins for the conversion, `module` and `python3`:
  the perambulator analysis runs only when `QUDA_LAPH_RUN_ANALYZE` is 1, gets the job's manifest, job id, output
  folder and run log, and a failed analysis leaves the job's exit status alone;
- `run_jobs.py`: it only reports the run log of a current submit script, writes the header for a `submit_job.sh` of
  older code, and names dangling links in `jobs/`; with `--analyze` it passes `QUDA_LAPH_RUN_ANALYZE=1` (and `0`
  without it), refuses job scripts generated before the analysis existed before submitting anything, notes jobs
  without a conversion, and warns about `SBATCH_EXPORT`.

### `test_h5_manifest.py`

The generation side of the [HDF5 conversion](https://github.com/Tag-E/distillation_workspace/wiki/H5-conversion): the manifest of each job (its HDF5 files, from
which binary file sets, required or optional - the eigenvalue file only with a build that writes it -, merged
computations, insertion times of forward, backward and
testing-mode pairs, canonical Dirac-matrix names, the q²max of the momenta of the current - 0 when left out, refused
when one pair has two values -, relative stubs made absolute); the port of quda_laph's list of momenta (its order
for q²max 1, the counts 1, 7, 19, 27, 33, 57, 81, …, closed under q → −q) and the shapes and sizes with the momentum
axis; collisions within a job and across a batch; the yaml rules of `h5_conversion`, the `paths.h5_*` keys and `cluster.h5_modules` /
`cluster.h5_tasks_per_node` / `cluster.analysis_modules`; that every rendered SLURM script is valid bash (`bash -n`) and embeds exactly the
manifest's JSON; that only the manifests of production jobs name the log of production files; and, where numpy is
installed, that the converter's own list of the 16 default Dirac matrices
equals the one of `scripts/schema.py`.

### `test_h5_convert.py`

The conversion itself, on binary files written byte by byte by `tests/quda_laph_run/fake_iomap.py` (which does not
use the reader under test):

- the IOMap reader: shuffled records, gaps, checksums, unsorted maps, short reads; broken files are refused;
  records of another length are refused; the `<InsertionMomenta>` header block is read (none means zero momentum)
  and every self-contradicting block is refused;
- perambulators, generalized perambulators (forward, backward, subsets, other insertion times ignored; files from
  before quda_laph commit `5bec64d` as one momentum, and files with 7 momenta of the current, each at its index
  `i_q`, NaN for every momentum of a missing record) and eigenvectors (double and single precision): the HDF5 data
  equal the binary data bit for bit, with source spins 2 and 3 negated, NaN for missing records, and the documented
  attributes (the data set `momenta`); files with other momenta than the job's fail only their own HDF5 file; the
  eigenvalues of the log;
- the LapH eigenvalue file: transposed into `/eigenvalues[t, n]` bit for bit (shuffled records, checksums, one or
  many tasks), up to date on a second run, *absent* (and the job a success) when there is none, and a failed file
  for an unfinished one, another file ID, another number of eigenvectors, time extent or config, a missing
  level, or a header (ensemble, smearing) that differs from the job's eigenvector files; a manifest of version 1
  (a job generated before) still converts;
- one worker and many workers with tiny tasks give byte-identical files, also when the tasks of a generalized
  perambulator split its Dirac matrices (one insertion time above the memory bound); the task split tiles every
  data set, cuts along the Dirac matrices in even chunks only for the memory bound, never for a unit without them;
- the source signatures: frozen values of converter version 2 for the eigenvector, eigenvalue and perambulator
  files (which version 3 must not convert again), and a changed one for the generalized perambulators, the same for
  a unit of a version 2 manifest and one with q²max 0;
- up-to-date files are skipped, changed inputs and `--force` convert again, a file of another stub is kept;
- the [record of production files](https://github.com/Tag-E/distillation_workspace/wiki/H5-conversion#the-record-of-production-files): the rows of a production
  conversion (shape, size, `converted_at`, signature, … read from the files), no row for a file already recorded, a
  `replaced` row when a file is written again, `existing` for files up to date but not recorded, nothing for a
  conversion that partly failed or a manifest without a log, `convert_to_h5.py record` (also for a backfill), a log
  of another format left alone, a cut line skipped, odd paths quoted, and a log locked by another process given up
  on without failing the conversion;
- a failing task fails only its file (no half-written file, an older one untouched), and is retried once; a file
  that fails while it is being created in the plan phase leaves no temporary file behind;
- the spot check at the end of the conversion reads the record map of each input file only once, checks the same
  records for the same seed, and finds data that differ from the binary files, also in the last momentum of a
  record only;
- `scripts/h5_conversion.sh` and `scripts/run_log.sh` with a fake `module` and a fake `srun` that starts the
  requested number of processes: the run log's conversion block and Result lines, and the job's exit status;
- the command `scripts/h5_conversion.sh` prints to convert again by hand, pasted into a new bash: python3 gets the
  converter and the manifest as single arguments, even with spaces, quotes, `$` or `&` in their paths, and
  `module load` comes only with modules;
- if the sibling repository `quda_laph_conversion` is there (or `QUDA_LAPH_CONVERSION_DIR` points to it): its real
  quda_laph output, compared with its reference converters; the 1.3 GB eigenvector set only with
  `H5_TEST_REAL_EIGENVECTORS=1`.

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

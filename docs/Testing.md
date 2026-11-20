# Testing

The repository has two sets of tests, both plain Python `unittest`, which run on a JURECA login node with its
system `python3`:

| Tests | Where to run them | Checks |
| --- | --- | --- |
| `quda-laph-run/tests/` | `quda-laph-run/` | the generated files, the yaml validation, the rules about paths, the run logs and the probes of the quda_laph build |
| `tests/test_docs.py` | the root of the repository | these documentation pages |

The build scripts have no automated tests: they need the cluster, its modules and its GPUs.

## The tests of `quda-laph-run`

```bash
cd quda-laph-run
python3 -m unittest discover tests      # all of them
python3 tests/test_render.py            # one file
fyn run tests/test_render.py            # the same, with fyn providing pyyaml and jinja2
```

They need `pyyaml` and `jinja2`, like the scripts (see
[Running quda_laph jobs](Running-quda_laph-jobs.md#python-and-fyn)), and nothing else: no quda_laph build, no
SLURM. The tests of the [HDF5 conversion](H5-conversion.md), `test_h5_convert.py`, also need numpy and h5py (like
the conversion itself); without them they are skipped, except the check of the rerun command, which needs only bash.
`fyn run tests/test_h5_convert.py` provides them.

Run them after any change to a template, to `scripts/render.py`, `scripts/schema.py`, `scripts/path_policy.py`,
`scripts/repo_paths.py`, `scripts/run_log.sh`, `scripts/run_log.py`, or to the conversion: `convert_to_h5.py`,
`scripts/h5_convert.py`, `scripts/h5_manifest.py`, `scripts/iomap.py` or `scripts/h5_conversion.sh`.

### `test_render.py`

For the three fixture yamls in `tests/fixtures/` (`full.yaml`, in testing mode with subset selections; `edge.yaml`,
with the optional keys and edge cases, also in testing mode, including `{date}` and `{timestamp}` in the paths and
a relative path with a space whose folder the submit script creates; and `production.yaml`, with production mode,
every path of the production layout written with placeholders or spelled out, and only full-set computations, with
and without selection keys) and both quda_laph variants
(`develop`, `ccmake_compat`), the test renders every generated file of every (config, job) pair: the input XML,
the SLURM script, the submit script (with the run-log header it writes), the header `run_jobs.py` writes for jobs
of older code, and the warnings printed while rendering. Each file is titled with the path it is written to and its
link in `jobs/<name>/`. The paths are filled in as `generate_jobs.py` does it. `full.yaml` gives the six
[job files](The-run_details-yaml.md#job-files) so that they reproduce the layout of the time before they had their
own paths, `edge.yaml` gives them with characters the shell treats specially, and `production.yaml` leaves some out
(their defaults) and spells others out. `checks` and `merge` jobs are rendered for `develop` only, since only it
can run them. The result is compared byte for byte with `tests/golden/<fixture>.<variant>.txt`, and a failure
prints the difference. Fixed fake paths, generation and submission times, hosts and job ids keep the output
independent of where and when the test runs.

It also checks that `run_details/example.yaml` renders, that `<TestingMode>true</TestingMode>` is written into
exactly the perambulator tasks in testing mode (and nowhere otherwise) and no selection tag is written that the yaml
does not ask for, the name and content of a run-log file, and the float formatting of `xml_text()`.

If a change of the output is intended, rewrite the golden files, then review the change with `git diff` before
committing it:

```bash
python3 tests/test_render.py --update
git diff tests/golden/
```

`--update` only works when the file is run directly like this, not through `unittest discover`.

### `test_schema.py`

The central promise of the yaml validation is that **a yaml which passes it always renders**: every key a
template reads without a default has been checked, so a missing key gives a one-line message before anything is
written, never a template error halfway through generation. The test checks this systematically: it deletes each
key of the fixture yamls in turn, and every yaml that `scripts/schema.py` still accepts must render, for both
variants. If a template starts reading a new key, this test fails until the key is either required in
`schema.py` or read with a default (`.get("key", default)`) in the template.

It also pins down the messages for the ensemble keys and the rules of `ensemble.eigensolver`, and the rules of
[testing mode](The-run_details-yaml.md#testing-mode): the key itself (a boolean, default `false`, refused in
production mode), and, without it, which selections of source eigenvectors, insertion times and Dirac matrices are
refused as subsets and which are accepted as the full set, as quda_laph decides it. Finally, it checks that values
of the wrong yaml type (a number, string or list where a mapping or list belongs: `jobs` and its entries, a perams
task's `computation_set` and `computations`, and `inverter.mg_preconditioner`) get a one-line message, not a Python
traceback.

### `test_repo_paths.py`

The probes of the installed quda_laph binary that decide whether a job type can run (see
[Build variant detection](Build-variant-detection.md#the-gen_perams-probes)). Small fake binaries, holding the
probed names the way an optimized build stores them, stand in for real builds: a `gen_perams` job is accepted with
the current version of `LAPH_GENER_PERAMBULATORS`, and refused, with the right message, without the task, with the
version from before commit `beacecc`, and with the one from before commit `5a27c74`; a `perams` job runs on any
build. It only needs Python's standard library.

### `test_path_policy.py`

The rules about paths of `scripts/path_policy.py` (see
[Placeholders in paths](The-run_details-yaml.md#placeholders-in-paths) and
[Production mode](The-run_details-yaml.md#production-mode)), and how the scripts apply them:

- the yaml checks: the keys `cluster.userid`, `paths.homefolder` and `paths.production`, every malformed or
  misplaced placeholder, the names used in paths (also through the defaults), each rule of the production layout
  and the refused job types, and generalized perambulator stubs that are ordinary ones spelled differently;
- the [job files](The-run_details-yaml.md#job-files): their defaults, `{job}`, the absolute-path rule, control
  characters, the characters of `slurm_out_file`, the production layout, and files shared by several jobs;
- filling in the placeholders, and which folders are created, by which script;
- the file-system helpers, on a temporary folder: folders to create, missing gauge configurations, folders that
  cannot be created;
- the shell quoting of the folders the submit script creates, and the `RUN_DIR=` line `run_jobs.py` reads;
- `generate_jobs.py` from end to end, with the quda_laph build replaced by mocks so that no build is needed: a
  normal run (files at their yaml paths, links in `jobs/<name>/`), the single overwrite question (and that a link is
  never written through), old `jobs/<name>/` folders, a dry run, shared job files, a missing gauge configuration, a
  production run. A generated submit script is then run for real, with a stand-in for `sbatch`, and the run log and
  its two links are checked;
- guards: no template fills in placeholders itself, every string with a placeholder in the fixtures and in
  `run_details/example.yaml` is a path the field tables of `scripts/path_policy.py` know, and the comment at the
  top of `run_details/example.yaml` and the table of [Production mode](The-run_details-yaml.md#production-mode)
  list every entry of the production layout;
- the rule of production mode itself: every path a `perams` or `gen_perams` job writes has its place in the
  production layout, and the only path left free is the input, `paths.gauge_config_file`. A new path key without
  a layout entry makes this test fail;
- that `run_details/example.yaml` follows the production layout: with `production: true`, the production home
  folder and only its `perams` and `gen_perams` jobs, it must pass the checks of production mode.

### `test_run_log.py`

The [run logs](Run-logs.md), with the real bash code, in a temporary folder whose name holds a space:

- the submit script, run with a stand-in for `sbatch`: the run log under the stub with its header, its two links
  and the `RUN_LOG=` line; a run log that the job already began is continued, not doubled; a run log that cannot be
  written leaves the submission a success, with a warning; a real file is never replaced by a link; `sbatch`'s
  `<id>;<cluster>` output; a refused submission;
- `scripts/run_log.sh`, sourced by a stand-in for the SLURM job script with a fake `sacct`: it continues the run log
  of the submit script, builds a header and the links when there is none, records the exit status, and keeps the
  old behaviour for jobs generated before `RUN_LOG_STUB` existed;
- the SLURM job script itself, rendered from the template and run with bash, with a stand-in for `config.sh` in a
  fake repository and fake `srun` and `sacct`: quda_laph gets its executable and input XML as one argument each
  (their paths have spaces), runs in the environment of `config.sh` with the yaml's thread settings, and a module
  set-up that fails (`exit 1`) still ends the run log with its result section;
- `run_jobs.py`: it only reports the run log of a current submit script, writes the header for a `submit_job.sh` of
  older code, and names dangling links in `jobs/`.

### `test_h5_manifest.py`

The generation side of the [HDF5 conversion](H5-conversion.md): the manifest of each job (its HDF5 files, from
which binary file sets, required or optional, merged computations, insertion times of forward, backward and
testing-mode pairs, canonical Dirac-matrix names, relative stubs made absolute); collisions within a job and across
a batch; the yaml rules of `h5_conversion`, the `paths.h5_*` keys and `cluster.h5_modules` /
`cluster.h5_tasks_per_node`; that every rendered SLURM script is valid bash (`bash -n`) and embeds exactly the
manifest's JSON; and, where numpy is installed, that the converter's own list of the 16 default Dirac matrices
equals the one of `scripts/schema.py`.

### `test_h5_convert.py`

The conversion itself, on binary files written byte by byte by `tests/fake_iomap.py` (which does not use the reader
under test):

- the IOMap reader: shuffled records, gaps, checksums, unsorted maps, short reads; broken files are refused;
- perambulators, generalized perambulators (forward, backward, subsets, other insertion times ignored) and
  eigenvectors (double and single precision): the HDF5 data equal the binary data bit for bit, with source spins 2
  and 3 negated, NaN for missing records, and the documented attributes; the eigenvalues of the log;
- one worker and many workers with tiny tasks give byte-identical files; the task split tiles every data set;
- up-to-date files are skipped, changed inputs and `--force` convert again, a file of another stub is kept;
- a failing task fails only its file (no half-written file, an older one untouched), and is retried once; a file
  that fails while it is being created in the plan phase leaves no temporary file behind;
- the spot check at the end of the conversion reads the record map of each input file only once, checks the same
  records for the same seed, and finds data that differ from the binary files;
- `scripts/h5_conversion.sh` and `scripts/run_log.sh` with a fake `module` and a fake `srun` that starts the
  requested number of processes: the run log's conversion block and Result lines, and the job's exit status;
- the command `scripts/h5_conversion.sh` prints to convert again by hand, pasted into a new bash: python3 gets the
  converter and the manifest as single arguments, even with spaces, quotes, `$` or `&` in their paths, and
  `module load` comes only with modules;
- if the sibling repository `quda_laph_conversion` is there (or `QUDA_LAPH_CONVERSION_DIR` points to it): its real
  quda_laph output, compared with its reference converters; the 1.3 GB eigenvector set only with
  `H5_TEST_REAL_EIGENVECTORS=1`.

## Checks of the documentation

```bash
python3 -m unittest discover tests      # from the root of the repository
```

Nothing else reads these Markdown pages before people do, so `tests/test_docs.py` catches the usual ways in which
documentation goes stale:

- every page starts with its title, and is listed in the index, `docs/README.md`;
- every link to a page or to a file of the repository points to something that exists, and every `#section` to
  an existing heading. This also covers the README and the `docs/…` references in the code and comments of the
  scripts;
- links between pages use the file name (`Run-logs.md#section`), and links to the repository `../path`, so that
  the pages can become a wiki without rewriting (see [About these pages](README.md#about-these-pages));
- the paths of the repository named in the pages (`quda-laph-run/scripts/schema.py`, …) exist;
- the command-line options shown with one of the scripts (`build-quda.sh --repo-path …`) are options of that
  script, and every other option named in the text is an option of one of the scripts (or of a known external
  command);
- the formulas are written so that GitHub renders them: closed delimiters, inline formulas in braces, no macros
  GitHub refuses, no display formulas inside lists or quotes.

Run them after changing a page, renaming a file or a section, or renaming an option of a script. They only need
Python's standard library.

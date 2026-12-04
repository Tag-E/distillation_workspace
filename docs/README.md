# distillation_workspace documentation

These pages document **distillation_workspace**: the scripts that build
[QUDA](https://github.com/lattice/quda) and [quda_laph](https://github.com/cosmon-collaboration/quda_laph) on
JURECA, the GPU cluster of the Jülich Supercomputing Centre (JSC), and the `quda-laph-run/` tools that turn one
yaml file into quda_laph jobs and submit them. The [README](../README.md) of the repository is the short overview.
These pages give the details: every option, every yaml key, what each script does step by step, and why.

## Where to start

| If you want to… | Read |
| --- | --- |
| build everything and run a first job | [Getting started](Getting-started.md) |
| build another branch, the branch tip, a pinned commit, a fork or a local checkout | [Choosing a branch, commit, or fork](Choosing-a-branch-commit-or-fork.md) |
| write the yaml that describes your jobs | [The run_details yaml](The-run_details-yaml.md), then [Job types](Job-types.md) |
| compute generalized perambulators | [Generalized perambulators](Generalized-perambulators.md) |
| read the results in Python: the HDF5 files every job writes | [H5 conversion](H5-conversion.md) |
| check quickly that a run's perambulators are sane (pion correlator plots) | [Perambulator analysis](Perambulator-analysis.md) |
| run several dependent jobs (perambulators in parts, then a merge) | [Job types](Job-types.md#several-jobs-for-the-same-config) and [Submitting jobs](Submitting-jobs.md#dependent-jobs) |
| delete the files of old development runs (`production: false`) | [Devel data](Devel-data.md) |
| list the HDF5 files that production runs wrote | [The record of production files](H5-conversion.md#the-record-of-production-files) |
| find the files of a job: its input XML, scripts, `.out`, `.log` and run log | [Job files](The-run_details-yaml.md#job-files), [Production mode](The-run_details-yaml.md#production-mode) and [Run logs](Run-logs.md#where-the-run-logs-are) |
| find out what a message means | [Troubleshooting](Troubleshooting.md) |
| change a generated file or the yaml validation | [Templates](Templates.md) and [Testing](Testing.md) |
| support another cluster or GPU | [Configuring the build scripts](Configuring-the-build-scripts.md) |

## Pages

### Getting started

- [Getting started](Getting-started.md): requirements, the two builds, and a first job from start to end

### Building QUDA and quda_laph

- [Building QUDA](Building-QUDA.md): what `build-quda.sh` does, its options and its CMake configuration
- [Building quda_laph](Building-quda_laph.md): what `build-quda-laph.sh` does, and the two build layouts
- [Choosing a branch, commit, or fork](Choosing-a-branch-commit-or-fork.md): `--branch`, `--commit`,
  `--interactive`, `--repo-url`, `--repo-path`, and private quda_laph branches that add tasks
- [Build configuration logs](Build-configuration-logs.md): the record that every build leaves behind
- [Cleaning up](Cleaning-up.md): what the clean scripts remove, and what they keep
- [Configuring the build scripts](Configuring-the-build-scripts.md): modules, compilers, GPU architecture,
  allow-listed branches and known-good commits
- [Adding a new external library](Adding-a-new-external-library.md): the package layout and the shared helpers

### Running quda_laph jobs

- [Running quda_laph jobs](Running-quda_laph-jobs.md): overview, and setting up fyn
- [The run_details yaml](The-run_details-yaml.md): reference of the `cluster`, `paths`, `ensemble` and `jobs`
  sections, the placeholders of paths, where the files of each job go, the folders that are created, production
  mode and testing mode
- [Job types](Job-types.md): `perams`, `checks` and `merge` jobs
- [Generalized perambulators](Generalized-perambulators.md): `gen_perams` jobs
- [Generating jobs](Generating-jobs.md): `generate_jobs.py`, the generated files, and the rounding of floats
- [Submitting jobs](Submitting-jobs.md): the submit script, `run_jobs.py`, run directories and job order
- [Run logs](Run-logs.md): the log of every submitted job, where it is and its copies, and the GPU monitor
- [H5 conversion](H5-conversion.md): the HDF5 files every `perams` and `gen_perams` job writes at its end, their
  layout and conventions, how the parallel conversion works, and the record of production files
- [Perambulator analysis](Perambulator-analysis.md): a quick look at a run's perambulators, the pion correlator of
  each file with checks of the data, at the end of the job (`run_jobs.py --analyze`) or by hand
- [Devel data](Devel-data.md): the record of what development runs (`production: false`) produce, and
  `clean_devel_data.py`, which shows that data and deletes it
- [Build variant detection](Build-variant-detection.md): how the tools find out which quda_laph is installed
- [Templates](Templates.md): the Jinja templates of every generated file
- [Testing](Testing.md): the test venv for development machines, the regression tests, the linters and the
  checks of these pages

### Reference

- [Clover term build options](Clover-term-build-options.md): `QUDA_CLOVER_DYNAMIC`, `QUDA_CLOVER_RECONSTRUCT`
  and the exponential clover term
- [quda_laph branches](quda_laph-branches.md): `develop` and `ccmake_compat`, and the workarounds for the latter
- [Troubleshooting](Troubleshooting.md): error messages, their causes and their fixes, and known limitations

## About these pages

The pages are Markdown files in the `docs/` folder of the repository, written so that they can become
the pages of a GitHub wiki without rewriting.

- The file name is the page name: `Run-logs.md` is the page "Run logs". The first line of each page is its title,
  the file name with `-` read as a space (punctuation and capitals may differ).
- Pages link to each other by file name, `[text](Run-logs.md#section)`, to files of the repository with a path
  that starts with `../`, and to the README with `../README.md#section`. The section is the heading in lower case,
  with spaces replaced by `-` and punctuation removed.
- Every page is listed in [Pages](#pages) above.
- Inline formulas are written `` $`{…}`$ `` (with the braces), display formulas in a ` ```math ` block outside
  lists and quotes. GitHub renders both, in the repository as in a wiki.
- `tests/test_docs.py` checks all of this: links, sections, the list of pages, the paths and the command-line
  options named in the pages, and the formulas. Run it with every other test, from the root of the repository, with
  `./run_checks.sh tests` or `python3 -m unittest discover tests`. See
  [Testing](Testing.md#checks-of-the-documentation).

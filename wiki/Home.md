These pages document **distillation_workspace**: the scripts that build
[QUDA](https://github.com/lattice/quda) and quda_laph - the fork [Tag-E/quda_laph](https://github.com/Tag-E/quda_laph)
of [cosmon-collaboration/quda_laph](https://github.com/cosmon-collaboration/quda_laph) - on JURECA, the GPU cluster of the Jülich Supercomputing Centre (JSC), and the `quda-laph-run/` tools that turn one
yaml file into quda_laph jobs and submit them. The [README](https://github.com/Tag-E/distillation_workspace) of the repository is the short overview.
These pages give the details: every option, every yaml key, what each script does step by step, and why.

## Where to start

| If you want to… | Read |
| --- | --- |
| build everything and run a first job | [Getting started](https://github.com/Tag-E/distillation_workspace/wiki/Getting-started) |
| build another branch, the branch tip, a pinned commit, a fork or a local checkout | [Choosing a branch, commit, or fork](https://github.com/Tag-E/distillation_workspace/wiki/Choosing-a-branch-commit-or-fork) |
| write the yaml that describes your jobs | [The run_details yaml](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml), then [Job types](https://github.com/Tag-E/distillation_workspace/wiki/Job-types) |
| compute generalized perambulators | [Generalized perambulators](https://github.com/Tag-E/distillation_workspace/wiki/Generalized-perambulators) |
| read the results in Python: the HDF5 files quda_laph writes | [HDF5 files](https://github.com/Tag-E/distillation_workspace/wiki/HDF5-files) |
| check quickly that a run's perambulators are sane (pion correlator plots) | [Perambulator analysis](https://github.com/Tag-E/distillation_workspace/wiki/Perambulator-analysis) |
| check that two runs of the same job agree, e.g. before and after an update of quda_laph | [Comparing jobs](https://github.com/Tag-E/distillation_workspace/wiki/Comparing-jobs) |
| run several dependent jobs (perambulators in parts, then a merge) | [Job types](https://github.com/Tag-E/distillation_workspace/wiki/Job-types#several-jobs-for-the-same-config) and [Submitting jobs](https://github.com/Tag-E/distillation_workspace/wiki/Submitting-jobs#dependent-jobs) |
| delete the files of old development runs (`production: false`) | [Devel data](https://github.com/Tag-E/distillation_workspace/wiki/Devel-data) |
| list the HDF5 files that production runs wrote | [The record of production files](https://github.com/Tag-E/distillation_workspace/wiki/HDF5-files#the-record-of-production-files) |
| merge the production results into one file per config on project, with metadata | [Merging production data](https://github.com/Tag-E/distillation_workspace/wiki/Merging-production-data) |
| find the files of a job: its input XML, scripts, `.out`, `.log` and run log | [Job files](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml#job-files), [Production mode](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml#production-mode) and [Run logs](https://github.com/Tag-E/distillation_workspace/wiki/Run-logs#where-the-run-logs-are) |
| find out what a message means | [Troubleshooting](https://github.com/Tag-E/distillation_workspace/wiki/Troubleshooting) |
| change a generated file or the yaml validation | [Templates](https://github.com/Tag-E/distillation_workspace/wiki/Templates) and [Testing](https://github.com/Tag-E/distillation_workspace/wiki/Testing) |
| support another cluster or GPU | [Configuring the build scripts](https://github.com/Tag-E/distillation_workspace/wiki/Configuring-the-build-scripts) |
| read about quda_laph itself, e.g. the layout of its sources | the [wiki of the fork Tag-E/quda_laph](https://github.com/Tag-E/quda_laph/wiki) |

## Pages

### Getting started

- [Getting started](https://github.com/Tag-E/distillation_workspace/wiki/Getting-started): requirements, the two builds, and a first job from start to end

### Building QUDA and quda_laph

- [Building QUDA](https://github.com/Tag-E/distillation_workspace/wiki/Building-QUDA): what `build-quda.sh` does, its options and its CMake configuration
- [Building quda_laph](https://github.com/Tag-E/distillation_workspace/wiki/Building-quda_laph): what `build-quda-laph.sh` does, its options and its CMake configuration
- [Choosing a branch, commit, or fork](https://github.com/Tag-E/distillation_workspace/wiki/Choosing-a-branch-commit-or-fork): `--commit`,
  `--interactive`, `--repo-path`, and for QUDA `--branch` and `--repo-url`; building a local checkout of the fork
  with the generalized perambulators
- [Build configuration logs](https://github.com/Tag-E/distillation_workspace/wiki/Build-configuration-logs): the record that every build leaves behind
- [Cleaning up](https://github.com/Tag-E/distillation_workspace/wiki/Cleaning-up): what the clean scripts remove, and what they keep
- [Configuring the build scripts](https://github.com/Tag-E/distillation_workspace/wiki/Configuring-the-build-scripts): modules, compilers, GPU architecture,
  allow-listed branches and known-good commits
- [Adding a new external library](https://github.com/Tag-E/distillation_workspace/wiki/Adding-a-new-external-library): the package layout and the shared helpers

### Running quda_laph jobs

- [Running quda_laph jobs](https://github.com/Tag-E/distillation_workspace/wiki/Running-quda_laph-jobs): overview, and setting up fyn
- [The run_details yaml](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml): reference of the `cluster`, `paths`, `ensemble` and `jobs`
  sections, the placeholders of paths, where the files of each job go, the folders that are created, production
  mode and testing mode
- [Job types](https://github.com/Tag-E/distillation_workspace/wiki/Job-types): `eigvecs` and `perams` jobs, the two jobs per config of production
  (`run_smearing: false`), and the removed `checks` and `merge` jobs
- [Generalized perambulators](https://github.com/Tag-E/distillation_workspace/wiki/Generalized-perambulators): `gen_perams` jobs
- [Generating jobs](https://github.com/Tag-E/distillation_workspace/wiki/Generating-jobs): `generate_jobs.py`, the generated files, and the rounding of floats
- [Submitting jobs](https://github.com/Tag-E/distillation_workspace/wiki/Submitting-jobs): the submit script, `run_jobs.py`, run directories and job order
- [Run logs](https://github.com/Tag-E/distillation_workspace/wiki/Run-logs): the log of every submitted job, where it is and its copies, and the GPU monitor
- [HDF5 files](https://github.com/Tag-E/distillation_workspace/wiki/HDF5-files): the HDF5 files quda_laph writes, their names, layout and conventions, the
  check at the end of every job, concurrent jobs, restarts and memory, and the record of
  production files
- [Merging production data](https://github.com/Tag-E/distillation_workspace/wiki/Merging-production-data): one file per kind and config on project, with metadata and
  provenance, and the cleanup of scratch
- [Perambulator analysis](https://github.com/Tag-E/distillation_workspace/wiki/Perambulator-analysis): a quick look at a run's perambulators, the pion correlator of
  each file with checks of the data, at the end of the job (`run_jobs.py --analyze`) or by hand
- [Comparing jobs](https://github.com/Tag-E/distillation_workspace/wiki/Comparing-jobs): `compare_jobs.py`, which compares two runs of the same job (gauge field,
  eigenvectors, perambulators, generalized perambulators, logs) and writes a report of where they differ
- [Devel data](https://github.com/Tag-E/distillation_workspace/wiki/Devel-data): the record of what development runs (`production: false`) produce, and
  `clean_devel_data.py`, which shows that data and deletes it
- [Build variant detection](https://github.com/Tag-E/distillation_workspace/wiki/Build-variant-detection): the probes of the installed quda_laph (its minimum version, the exponentiated clover term)
- [Templates](https://github.com/Tag-E/distillation_workspace/wiki/Templates): the Jinja templates of every generated file
- [Testing](https://github.com/Tag-E/distillation_workspace/wiki/Testing): the test venv for development machines, the regression tests, the linters and the
  checks of these pages

### Reference

- [Clover term build options](https://github.com/Tag-E/distillation_workspace/wiki/Clover-term-build-options): `QUDA_CLOVER_DYNAMIC`, `QUDA_CLOVER_RECONSTRUCT`,
  the exponential clover term, and the QUDA it needs
- [quda_laph branches](https://github.com/Tag-E/distillation_workspace/wiki/quda_laph-branches): the fork's `gen-peramb`, the only quda_laph supported, and
  what became of upstream's `develop` and `ccmake_compat`
- [Troubleshooting](https://github.com/Tag-E/distillation_workspace/wiki/Troubleshooting): error messages, their causes and their fixes, and known limitations

## About these pages

These pages are the Markdown files of the [`wiki/`](https://github.com/Tag-E/distillation_workspace/tree/main/wiki)
folder of the repository: they change together with the code, in the same commits, and are checked by the tests. At
every change of that folder on `main`, a workflow copies it to this wiki, so a page is changed by editing its file in
`wiki/`, never here: the next publication would overwrite the change. The
[contributing guide](https://github.com/Tag-E/distillation_workspace/blob/main/.github/CONTRIBUTING.md#documentation-wiki)
lists the conventions of the pages, and [Testing](https://github.com/Tag-E/distillation_workspace/wiki/Testing#checks-of-the-wiki)
what `tests/test_wiki.py` checks in them.

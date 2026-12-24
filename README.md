# distillation_workspace

[![Checks](https://github.com/Tag-E/distillation_workspace/actions/workflows/checks.yml/badge.svg)](https://github.com/Tag-E/distillation_workspace/actions/workflows/checks.yml)
[![Documentation](https://img.shields.io/badge/docs-wiki-blue.svg)](https://github.com/Tag-E/distillation_workspace/wiki)
[![License: GPL v3 or later](https://img.shields.io/badge/license-GPL--3.0--or--later-blue.svg)](LICENSE)
![Platform: JURECA](https://img.shields.io/badge/platform-JURECA%20(JSC)-76B900.svg)
![GPU: NVIDIA A100](https://img.shields.io/badge/GPU-NVIDIA%20A100-76B900.svg)

Self-contained, reproducible build scripts for [QUDA](https://github.com/lattice/quda) and
[quda_laph](https://github.com/Tag-E/quda_laph) on **JURECA**, the GPU cluster of the Jülich
Supercomputing Centre (JSC), and the tools to run quda_laph's distillation (LapH) workflow there. The goal is a
clean path from a checkout to results: one command per package to build it, and one yaml file plus two commands
to generate and submit the jobs. No manual `cmake` invocations, no hand-edited XML inputs or job scripts.

- **One command per build.** QUDA and quda_laph are fetched, configured for JURECA's A100 GPUs, built and
  installed by one script each. They build a pinned, known-good commit by default, and on request the branch tip,
  another commit or a local checkout (for QUDA also another allow-listed branch or a fork).
- **Jobs from one yaml file.** `quda-laph-run/` writes the quda_laph input XML and the SLURM script of every job
  for every gauge configuration: the LapH eigenvectors (`eigvecs`), perambulators (`perams`) and generalized
  perambulators (`gen_perams`), in one job or in the two jobs per config of production. quda_laph writes its
  output in HDF5, and every job checks its files at its end. Account names and data paths stay in a git-ignored
  file.
- **Mistakes caught before the queue.** The yaml is checked against the rules quda_laph enforces, and the
  installed quda_laph binary is probed for its version, before anything is written or submitted.
- **A record of everything.** Every build leaves a build configuration log (commit, modules, CMake commands), and
  every submitted job a run log (nodes, duration, status, `sacct`).

## TL;DR

To build QUDA and quda_laph on JURECA, run:

```bash
git clone https://github.com/Tag-E/distillation_workspace.git
cd distillation_workspace
./quda-build/build-quda.sh
./quda-laph-build/build-quda-laph.sh
```

Once quda_laph is built, to generate and submit jobs (see
[The run_details yaml](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml) for how to write
`run_details/my_run.yaml`):

```bash
cd quda-laph-run
python3 -m pip install --user fyn      # one-time setup, see wiki/Running-quda_laph-jobs.md
export PATH="$HOME/.local/bin:$PATH"   # where pip --user puts fyn; add this line to ~/.bashrc
cp run_details/example.yaml run_details/my_run.yaml   # then edit it
fyn run generate_jobs.py --yaml run_details/my_run.yaml
fyn run run_jobs.py --yaml run_details/my_run.yaml
```

[Getting started](https://github.com/Tag-E/distillation_workspace/wiki/Getting-started) walks through these steps
one by one.

In production (`paths.production: true`), `run_jobs.py` first deletes the files of failed runs. Once a batch has
finished, merge its results into one file per kind and config on project storage, then delete the scratch copies
(see [Merging production data](https://github.com/Tag-E/distillation_workspace/wiki/Merging-production-data)):

```bash
fyn run production_runs.py list                # every production run: submitted, success, failure, merged, ...
fyn run production_runs.py clean --dry-run     # the files of failed runs; run_jobs.py does this before submitting
fyn run merge_production.py --dry-run          # then without --dry-run: merge onto project
fyn run cleanup_production.py --dry-run        # then without --dry-run: delete the merged copies on scratch
                                               # (eigenvectors only with --delete-eigenvectors, once no job needs them)
```

Development runs (`paths.production: false`) are recorded too, and deleted on request (see
[Devel data](https://github.com/Tag-E/distillation_workspace/wiki/Devel-data)):

```bash
fyn run clean_devel_data.py --list             # the development runs, with their size
fyn run clean_devel_data.py --all --dry-run    # then without --dry-run: delete all of them (it asks first)
```

## Contents

- [TL;DR](#tldr)
- [Documentation](#documentation)
- [Repository layout](#repository-layout)
- [Requirements](#requirements)
- [Tests](#tests)
- [Upstream projects](#upstream-projects)
- [Contributing and security](#contributing-and-security)
- [Citing](#citing)
- [License](#license)
- [Acknowledgments](#acknowledgments)

## Documentation

The documentation is in the [wiki](https://github.com/Tag-E/distillation_workspace/wiki) of this repository. Its
pages are the files of the [`wiki/`](wiki) folder, which change together with the code, in the same commits, and are
published to the wiki after every change (see the
[contributing guide](.github/CONTRIBUTING.md#documentation-wiki)).

| | |
| --- | --- |
| **Getting started** | [Getting started](https://github.com/Tag-E/distillation_workspace/wiki/Getting-started): requirements, the two builds, a first job |
| **Building** | [Building QUDA](https://github.com/Tag-E/distillation_workspace/wiki/Building-QUDA) · [Building quda_laph](https://github.com/Tag-E/distillation_workspace/wiki/Building-quda_laph) · [Choosing a branch, commit, or fork](https://github.com/Tag-E/distillation_workspace/wiki/Choosing-a-branch-commit-or-fork) · [Build configuration logs](https://github.com/Tag-E/distillation_workspace/wiki/Build-configuration-logs) · [Cleaning up](https://github.com/Tag-E/distillation_workspace/wiki/Cleaning-up) · [Configuring the build scripts](https://github.com/Tag-E/distillation_workspace/wiki/Configuring-the-build-scripts) · [Adding a new external library](https://github.com/Tag-E/distillation_workspace/wiki/Adding-a-new-external-library) |
| **Running jobs** | [Running quda_laph jobs](https://github.com/Tag-E/distillation_workspace/wiki/Running-quda_laph-jobs) · [The run_details yaml](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml) · [Job types](https://github.com/Tag-E/distillation_workspace/wiki/Job-types) · [Generalized perambulators](https://github.com/Tag-E/distillation_workspace/wiki/Generalized-perambulators) · [Generating jobs](https://github.com/Tag-E/distillation_workspace/wiki/Generating-jobs) · [Submitting jobs](https://github.com/Tag-E/distillation_workspace/wiki/Submitting-jobs) · [Run logs](https://github.com/Tag-E/distillation_workspace/wiki/Run-logs) · [HDF5 files](https://github.com/Tag-E/distillation_workspace/wiki/HDF5-files) · [Merging production data](https://github.com/Tag-E/distillation_workspace/wiki/Merging-production-data) · [Perambulator analysis](https://github.com/Tag-E/distillation_workspace/wiki/Perambulator-analysis) · [Comparing jobs](https://github.com/Tag-E/distillation_workspace/wiki/Comparing-jobs) · [Devel data](https://github.com/Tag-E/distillation_workspace/wiki/Devel-data) · [Build variant detection](https://github.com/Tag-E/distillation_workspace/wiki/Build-variant-detection) · [Templates](https://github.com/Tag-E/distillation_workspace/wiki/Templates) · [Testing](https://github.com/Tag-E/distillation_workspace/wiki/Testing) |
| **Reference** | [Clover term build options](https://github.com/Tag-E/distillation_workspace/wiki/Clover-term-build-options) · [quda_laph branches](https://github.com/Tag-E/distillation_workspace/wiki/quda_laph-branches) · [Troubleshooting](https://github.com/Tag-E/distillation_workspace/wiki/Troubleshooting) |

Every script also explains itself in its header comment, and `--help` prints its options.

## Repository layout

Each package is built independently, under its own directory, with an identical internal structure:

```text
distillation_workspace/
├── common/
│   └── lib.sh                 # shared fetch/copy/build-guard/build-log helpers, used by every package below
│
├── quda-build/
│   ├── build-quda.sh          # fetch or copy, configure, build, install QUDA
│   ├── clean-quda.sh          # remove QUDA's source/build/install/autotuning cache
│   └── aux_scripts/
│       ├── config.sh          # directory layout, sourced by the scripts above
│       ├── setup_env.sh       # modules, compilers, cmake flags for JURECA
│       └── versions.sh        # allow-listed remotes/branches/known-good commits
│
├── quda-laph-build/
│   ├── build-quda-laph.sh     # fetch or copy, configure, build, install quda_laph
│   ├── clean-quda-laph.sh     # remove quda_laph's source/build/install
│   └── aux_scripts/
│       ├── config.sh          # directory layout, sourced by the scripts above (and by every job)
│       ├── setup_env.sh       # modules, compilers, cmake flags for JURECA
│       └── versions.sh        # allow-listed remotes/branches/known-good commits
│
├── quda-laph-run/
│   ├── generate_jobs.py       # reads a run_details yaml, writes each job's input XML, SLURM job script
│   │                          # and submit script (by default under paths.homefolder), linked from
│   │                          # jobs/<name>_timestamp<timestamp>/ (one folder per job and run)
│   ├── run_jobs.py            # submits every job generated for a given run_details yaml
│   ├── check_h5_files.py      # checks the HDF5 files a job wrote (run by every job; see wiki/HDF5-files.md)
│   ├── analyze_perambulators.py  # plots the pion correlator of each perambulator file, by hand or at the end of a
│   │                          # job with run_jobs.py --analyze (see wiki/Perambulator-analysis.md)
│   ├── compare_jobs.py        # compares two runs of the same job and writes a report of where they differ
│   │                          # (see wiki/Comparing-jobs.md)
│   ├── clean_devel_data.py    # shows and deletes what development runs (production: false) produced
│   │                          # (see wiki/Devel-data.md)
│   ├── production_runs.py     # lists the production runs (success / failure) and deletes the failed ones
│   │                          # (see wiki/The-run_details-yaml.md)
│   ├── merge_production.py    # merges the production results into one file per kind and config on project
│   ├── cleanup_production.py  # deletes the merged scratch copies (see wiki/Merging-production-data.md)
│   ├── scripts/               # yaml validation (schema.py), path placeholders, folders and the
│   │                          # production layout (path_policy.py), template rendering (render.py),
│   │                          # quda_laph build detection (repo_paths.py), the HDF5 files of each job
│   │                          # and their check (h5_manifest.py, h5_check.py), run-log helpers, the
│   │                          # record of development runs (devel_data.py) and of production files
│   │                          # (production_data.py) and runs (production_runs.py), the merge onto
│   │                          # project (merge.py, merge_layout.py, merged_data.py) and the cleanup of
│   │                          # scratch (production_cleanup.py); comparison/: the package of
│   │                          # compare_jobs.py
│   ├── jinja_templates/       # the layout of every generated file (see wiki/Templates.md)
│   │   ├── input_file.xml.jinja
│   │   ├── input_file_xml_imports/   # the XML's building blocks: shared blocks + one file per task
│   │   ├── slurm_job.sh.jinja
│   │   ├── submit_job.sh.jinja
│   │   ├── run_log_info.log.jinja
│   │   └── run_log_header.log.jinja
│   ├── run_details/
│   │   ├── example.yaml       # documented example, everything in one yaml: copy it, don't edit it in place
│   │   ├── example_compute_eigvec.yaml  # production, job 1: the LapH eigenvectors and eigenvalues
│   │   ├── example_compute_genper.yaml  # production, job 2: the (generalized) perambulators from them
│   │   └── *.yaml             # your own run configs: git-ignored (account names, paths, ...)
│   ├── jobs/                  # generated per-job folders, links to the job files: git-ignored
│   ├── run_logs/              # copies of the per-job run logs (see wiki/Run-logs.md): git-ignored
│   ├── run_analysis/          # the PDFs of the perambulator analysis and the job comparisons: git-ignored
│   ├── devel_data/            # the record of development runs, and the deletion logs: git-ignored
│   ├── production_data.csv    # the HDF5 files of every production run (see wiki/HDF5-files.md): git-ignored
│   ├── production_runs.csv    # every production run, its files and its outcome: git-ignored
│   ├── merged_data.csv        # every data set and job file copied to project: git-ignored
│   └── most_recent_run_log.log  # copy of the newest run log: git-ignored
│
├── wiki/                      # the documentation: the pages of the wiki (start at wiki/Home.md)
│
│   # development only (tests and checks, never needed on the cluster; see wiki/Testing.md):
├── tests/                     # the tests, laid out like the repository
│   ├── test_wiki.py           # checks of the wiki pages: links, sections, sidebar, paths, options, formulas
│   ├── common/                # the tests of common/: guard_existing_build of lib.sh
│   ├── quda_build/            # the tests of quda-build/: the options of clean-quda.sh
│   ├── quda_laph_build/       # the tests of quda-laph-build/: the options of clean-quda-laph.sh
│   └── quda_laph_run/         # the tests of quda-laph-run/: fixture yamls + golden outputs of every
│                              # template, the yaml validation, the rules about paths, the run logs,
│                              # the build probes and the HDF5 check
├── setup_test_venv.sh         # sets up the test venv, .venv/ (git-ignored), on a development machine
├── run_checks.sh              # runs every test and the linters (ruff, shellcheck) in the test venv
├── requirements-dev.txt       # the packages of the test venv
├── pytest.ini                 # the settings of pytest (where the tests are)
├── ruff.toml                  # the settings of ruff (line length, rules)
├── CITATION.cff               # how to cite this repository (GitHub's "Cite this repository")
├── CLAUDE.md                  # the instructions for Claude Code (an AI coding assistant) in this repository
└── .github/                   # GitHub: the workflows (checks, publication of the wiki), Dependabot, the
                               # security policy, the contributing guide, the issue and pull-request templates
```

Only the scripts, the templates, the three example yamls of `run_details/` (`example.yaml`,
`example_compute_eigvec.yaml` and `example_compute_genper.yaml`), the documentation and the development tools (the
tests, `setup_test_venv.sh`, `run_checks.sh` and their three settings files), plus `.github/`, `CITATION.cff`
and `CLAUDE.md`, are version-controlled (`.gitignore` ignores everything it does not list). The stage folders
`quda-build/`, `quda-laph-build/` and `quda-laph-run/` hold only what runs on the cluster. Running the build scripts
creates `source/`, `build/` and `install/` in each package directory, plus QUDA's `quda_resources/` autotuning cache
and the [build configuration logs](https://github.com/Tag-E/distillation_workspace/wiki/Build-configuration-logs)
`compile.log` and `compile_logs/`. Running the job tools creates `jobs/`, `run_logs/`, `devel_data/`,
`production_data.csv`, `production_runs.csv`, `merged_data.csv` and `most_recent_run_log.log` under `quda-laph-run/`, and the files of every job where the yaml
says, by default under its `paths.homefolder` (see
[Job files](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml#job-files)).
`setup_test_venv.sh` creates `.venv/` at the root, and the checks the caches `.pytest_cache/` and `.ruff_cache/`. All
of these are generated and git-ignored.

## Requirements

- Access to **JURECA** with the `Stages/2026` module environment. The scripts load their own toolchain
  (`GCC/14.3.0`, `CMake`, `CUDA`, `OpenMPI`, `MPI-settings/CUDA`, `HDF5` and `FlexiBLAS`), so nothing needs to be
  loaded by hand.
- **NVIDIA A100 GPUs** (`sm_80`). `quda-build/aux_scripts/setup_env.sh` is the place to change the architecture
  for another GPU generation.
- Network access to GitHub from the build node, or local copies of the sources (`--repo-path`).
- **Python ≥ 3.9** for the job tools, with [fyn](https://github.com/duriantaco/fyn) (recommended), uv, or a
  `python3` that has `pyyaml` and `jinja2`.
- For development only (the tests and checks, on your own machine): **Python ≥ 3.9** with its `venv` module, and
  access to PyPI the first time `setup_test_venv.sh` runs.

See [Getting started](https://github.com/Tag-E/distillation_workspace/wiki/Getting-started#requirements) for details.

## Tests

The tests and checks are for development machines (a laptop, a workstation), not for the cluster. From the root of
the repository:

```bash
./setup_test_venv.sh       # once per machine: the test venv .venv/ (run_checks.sh also does it when needed)
./run_checks.sh            # every test (pytest), and the linters ruff and shellcheck
```

The tests are plain `unittest`, so `python3 -m unittest discover tests` also runs them, with any `python3` that has
`pyyaml` and `jinja2`. [Testing](https://github.com/Tag-E/distillation_workspace/wiki/Testing) explains what they
check, and how to update the golden files after an intended change of a template. On GitHub, the same checks run on
every push to `main` and every pull request (the "Checks" badge above).

## Upstream projects

This repository contains only build and job scripts. [QUDA](https://github.com/lattice/quda) and
[quda_laph](https://github.com/cosmon-collaboration/quda_laph) are developed by their own authors, and are fetched
from their repositories at build time: they are not part of this repository and are distributed under their own
licenses. Please cite and acknowledge them as their authors ask when you publish results obtained with them.

The quda_laph that is built is the branch `gen-peramb` of [Tag-E/quda_laph](https://github.com/Tag-E/quda_laph), a
fork of [quda_laph](https://github.com/cosmon-collaboration/quda_laph) by the author of this repository that keeps the
full history of the original, with the generalized perambulators, the saved LapH eigenvalues, the momenta of the
current and all output in HDF5. The build script fetches its known-good commit by default, or copies a local clone;
see [Choosing a branch, commit, or fork](https://github.com/Tag-E/distillation_workspace/wiki/Choosing-a-branch-commit-or-fork#the-fork-with-the-generalized-perambulators).
Upstream's own branches were supported until workspace commit `5f70b9d`.
The fork's own [wiki](https://github.com/Tag-E/quda_laph/wiki) documents quda_laph itself, starting with the layout
of its sources.

## Contributing and security

Bug reports, questions and pull requests are welcome: see the
[contributing guide](.github/CONTRIBUTING.md) for how to run the checks and where the documentation lives. Please do
not report security problems in public issues: the [security policy](.github/SECURITY.md) explains how to report them
privately.

## Citing

If you use distillation_workspace in your work, please cite it: GitHub's "Cite this repository" button, made from
[`CITATION.cff`](CITATION.cff), gives the reference in several formats. Please cite QUDA and quda_laph too, as their
authors ask.

## License

distillation_workspace is free software: you can redistribute it and/or modify it under the terms of the GNU General
Public License as published by the Free Software Foundation, either version 3 of the License, or (at your option)
any later version. It is distributed in the hope that it will be useful, but WITHOUT ANY WARRANTY; without even the
implied warranty of MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See [LICENSE](LICENSE) for the full text
(SPDX: `GPL-3.0-or-later`).

## Acknowledgments

Development of these build scripts was accelerated with the assistance of
[Anthropic's Claude](https://www.anthropic.com/claude), used as a coding aid for drafting, debugging, and
refining the automation in this repository.

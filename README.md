# distillation_workspace

![License: GPL v3](https://img.shields.io/badge/license-GPLv3-blue.svg)
![Platform: JURECA](https://img.shields.io/badge/platform-JURECA%20(JSC)-76B900.svg)
![GPU: NVIDIA A100](https://img.shields.io/badge/GPU-NVIDIA%20A100-76B900.svg)
[![Documentation](https://img.shields.io/badge/docs-docs%2F-blue.svg)](docs/README.md)

Self-contained, reproducible build scripts for [QUDA](https://github.com/lattice/quda) and
[quda_laph](https://github.com/cosmon-collaboration/quda_laph) on **JURECA**, the GPU cluster of the Jülich
Supercomputing Centre (JSC), and the tools to run quda_laph's distillation (LapH) workflow there. The goal is a
clean path from a checkout to results: one command per package to build it, and one yaml file plus two commands
to generate and submit the jobs. No manual `cmake` invocations, no hand-edited XML inputs or job scripts.

- **One command per build.** QUDA and quda_laph are fetched, configured for JURECA's A100 GPUs, built and
  installed by one script each. They build a pinned, known-good commit by default, and any allow-listed branch,
  branch tip, commit, fork or local checkout on request.
- **Jobs from one yaml file.** `quda-laph-run/` writes the quda_laph input XML and the SLURM script of every job
  for every gauge configuration: perambulators (`perams`), checks, merges, and generalized perambulators
  (`gen_perams`). Account names and data paths stay in a git-ignored file.
- **Mistakes caught before the queue.** The yaml is checked against the rules quda_laph enforces, and the
  installed quda_laph binary is probed for the tasks each job needs, before anything is written or submitted.
- **A record of everything.** Every build leaves a build configuration log (commit, modules, CMake commands), and
  every submitted job a run log (nodes, duration, status, `sacct`).

## TL;DR

To build QUDA and quda_laph on JURECA, run:

```bash
git clone git@github.com:Tag-E/distillation_workspace.git
cd distillation_workspace
./quda-build/build-quda.sh
./quda-laph-build/build-quda-laph.sh
```

Once quda_laph is built, to generate and submit jobs (see
[The run_details yaml](docs/The-run_details-yaml.md) for how to write `run_details/my_run.yaml`):

```bash
cd quda-laph-run
python3 -m pip install --user fyn      # one-time setup, see docs/Running-quda_laph-jobs.md
export PATH="$HOME/.local/bin:$PATH"   # where pip --user puts fyn; add this line to ~/.bashrc
cp run_details/example.yaml run_details/my_run.yaml   # then edit it
fyn run generate_jobs.py --yaml run_details/my_run.yaml
fyn run run_jobs.py --yaml run_details/my_run.yaml
```

[Getting started](docs/Getting-started.md) walks through these steps one by one.

## Contents

- [TL;DR](#tldr)
- [Documentation](#documentation)
- [Repository layout](#repository-layout)
- [Requirements](#requirements)
- [Tests](#tests)
- [Upstream projects](#upstream-projects)
- [License](#license)
- [Acknowledgments](#acknowledgments)

## Documentation

The documentation is in the [`docs/`](docs/README.md) folder:

| | |
| --- | --- |
| **Getting started** | [Getting started](docs/Getting-started.md): requirements, the two builds, a first job |
| **Building** | [Building QUDA](docs/Building-QUDA.md) · [Building quda_laph](docs/Building-quda_laph.md) · [Choosing a branch, commit, or fork](docs/Choosing-a-branch-commit-or-fork.md) · [Build configuration logs](docs/Build-configuration-logs.md) · [Cleaning up](docs/Cleaning-up.md) · [Configuring the build scripts](docs/Configuring-the-build-scripts.md) · [Adding a new external library](docs/Adding-a-new-external-library.md) |
| **Running jobs** | [Running quda_laph jobs](docs/Running-quda_laph-jobs.md) · [The run_details yaml](docs/The-run_details-yaml.md) · [Job types](docs/Job-types.md) · [Generalized perambulators](docs/Generalized-perambulators.md) · [Generating jobs](docs/Generating-jobs.md) · [Submitting jobs](docs/Submitting-jobs.md) · [Run logs](docs/Run-logs.md) · [H5 conversion](docs/H5-conversion.md) · [Perambulator analysis](docs/Perambulator-analysis.md) · [Devel data](docs/Devel-data.md) · [Build variant detection](docs/Build-variant-detection.md) · [Templates](docs/Templates.md) · [Testing](docs/Testing.md) |
| **Reference** | [Clover term build options](docs/Clover-term-build-options.md) · [quda_laph branches](docs/quda_laph-branches.md) · [Troubleshooting](docs/Troubleshooting.md) |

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
│   ├── convert_to_h5.py       # converts a job's binary output to HDF5 (run by every job; see docs/H5-conversion.md)
│   ├── analyze_perambulators.py  # plots the pion correlator of each perambulator file, by hand or at the end of a
│   │                          # job with run_jobs.py --analyze (see docs/Perambulator-analysis.md)
│   ├── clean_devel_data.py    # shows and deletes what development runs (production: false) produced
│   │                          # (see docs/Devel-data.md)
│   ├── scripts/               # yaml validation (schema.py), path placeholders, folders and the
│   │                          # production layout (path_policy.py), template rendering (render.py),
│   │                          # quda_laph build detection (repo_paths.py), run-log helpers, the record
│   │                          # of development runs (devel_data.py) and of production files
│   │                          # (production_data.py)
│   ├── jinja_templates/       # the layout of every generated file (see docs/Templates.md)
│   │   ├── input_file.xml.jinja
│   │   ├── input_file_xml_imports/   # the XML's building blocks: shared blocks + one file per task
│   │   ├── slurm_job.sh.jinja
│   │   ├── submit_job.sh.jinja
│   │   ├── run_log_info.log.jinja
│   │   └── run_log_header.log.jinja
│   ├── run_details/
│   │   ├── example.yaml       # documented example: copy it, don't edit it in place
│   │   └── *.yaml             # your own run configs: git-ignored (account names, paths, ...)
│   ├── jobs/                  # generated per-job folders, links to the job files: git-ignored
│   ├── run_logs/              # copies of the per-job run logs (see docs/Run-logs.md): git-ignored
│   ├── run_analysis/          # the PDFs of the perambulator analysis: git-ignored
│   ├── devel_data/            # the record of development runs, and the deletion logs: git-ignored
│   ├── production_data.csv    # the HDF5 files of every production run (see docs/H5-conversion.md): git-ignored
│   └── most_recent_run_log.log  # copy of the newest run log: git-ignored
│
├── docs/                      # the documentation (start at docs/README.md)
│
│   # development only (tests and checks, never needed on the cluster; see docs/Testing.md):
├── tests/                     # the tests, laid out like the repository
│   ├── test_docs.py           # checks of the documentation: links, sections, paths, options
│   └── quda_laph_run/         # the tests of quda-laph-run/: fixture yamls + golden outputs of every
│                              # template, the yaml validation, the rules about paths, the run logs,
│                              # the build probes and the HDF5 conversion
├── setup_test_venv.sh         # sets up the test venv, .venv/ (git-ignored), on a development machine
├── run_checks.sh              # runs every test and the linters (ruff, shellcheck) in the test venv
├── requirements-dev.txt       # the packages of the test venv
├── pytest.ini                 # the settings of pytest (where the tests are)
└── ruff.toml                  # the settings of ruff (line length, rules)
```

Only the scripts, the templates, `run_details/example.yaml`, the documentation and the development tools (the
tests, `setup_test_venv.sh`, `run_checks.sh` and their three settings files) are version-controlled (`.gitignore`
ignores everything it does not list). The stage folders `quda-build/`, `quda-laph-build/` and `quda-laph-run/` hold only
what runs on the cluster. Running the build scripts creates
`source/`, `build/` and `install/` in each package directory, plus QUDA's `quda_resources/` autotuning cache and
the [build configuration logs](docs/Build-configuration-logs.md) `compile.log` and `compile_logs/`. Running the
job tools creates `jobs/`, `run_logs/`, `devel_data/`, `production_data.csv` and `most_recent_run_log.log` under `quda-laph-run/`, and the files of
every job where the yaml says, by default under its `paths.homefolder` (see
[Job files](docs/The-run_details-yaml.md#job-files)). `setup_test_venv.sh` creates `.venv/` at the root, and the
checks the caches `.pytest_cache/` and `.ruff_cache/`. All of these are generated and git-ignored.

## Requirements

- Access to **JURECA** with the `Stages/2026` module environment. The scripts load their own toolchain
  (`GCC/14.3.0`, `CMake`, `CUDA`, `OpenMPI`, `MPI-settings/CUDA`, `HDF5`, `FlexiBLAS`, and `Ruby` for QUDA), so
  nothing needs to be loaded by hand.
- **NVIDIA A100 GPUs** (`sm_80`). `quda-build/aux_scripts/setup_env.sh` is the place to change the architecture
  for another GPU generation.
- Network access to GitHub from the build node, or local copies of the sources (`--repo-path`).
- **Python ≥ 3.9** for the job tools, with [fyn](https://github.com/duriantaco/fyn) (recommended), uv, or a
  `python3` that has `pyyaml` and `jinja2`.
- For development only (the tests and checks, on your own machine): **Python ≥ 3.9** with its `venv` module, and
  access to PyPI the first time `setup_test_venv.sh` runs.

See [Getting started](docs/Getting-started.md#requirements) for details.

## Tests

The tests and checks are for development machines (a laptop, a workstation), not for the cluster. From the root of
the repository:

```bash
./setup_test_venv.sh       # once per machine: the test venv .venv/ (run_checks.sh also does it when needed)
./run_checks.sh            # every test (pytest), and the linters ruff and shellcheck
```

The tests are plain `unittest`, so `python3 -m unittest discover tests` also runs them, with any `python3` that has
`pyyaml` and `jinja2`. [Testing](docs/Testing.md) explains what they check, and how to update the golden files after
an intended change of a template.

## Upstream projects

This repository contains only build and job scripts. [QUDA](https://github.com/lattice/quda) and
[quda_laph](https://github.com/cosmon-collaboration/quda_laph) are developed by their own authors, and are fetched
from their repositories at build time: they are not part of this repository and are distributed under their own
licenses. Please cite and acknowledge them as their authors ask when you publish results obtained with them.

## License

Distributed under the GNU General Public License v3.0: see [LICENSE](LICENSE).

## Acknowledgments

Development of these build scripts was accelerated with the assistance of
[Anthropic's Claude](https://www.anthropic.com/claude), used as a coding aid for drafting, debugging, and
refining the automation in this repository.

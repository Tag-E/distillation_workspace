# distillation_workspace

![License: GPL v3](https://img.shields.io/badge/license-GPLv3-blue.svg)
![Platform: JURECA](https://img.shields.io/badge/platform-JURECA%20(JSC)-76B900.svg)
![GPU: NVIDIA A100](https://img.shields.io/badge/GPU-NVIDIA%20A100-76B900.svg)

Self-contained, reproducible build scripts for [QUDA](https://github.com/lattice/quda) and
[quda_laph](https://github.com/cosmon-collaboration/quda_laph) on **JURECA**, the GPU cluster
of the Jülich Supercomputing Centre (JSC). The goal is a clean checkout-to-installed-binary
workflow with a single command per package, no manual `cmake` invocations required.

## TL;DR

To build quda and quda_laph on JSC's machine, run:

```bash
git clone git@github.com:Tag-E/distillation_workspace.git
cd distillation_workspace
./quda-build/build-quda.sh
./quda-laph-build/build-quda-laph.sh
```

Once quda_laph is built, to generate and submit jobs (see
[Running quda_laph jobs](#running-quda_laph-jobs) for how to write `run_details/my_run.yaml`):

```bash
cd quda-laph-run
python3 -m pip install --user fyn      # one-time setup - see "Running quda_laph jobs"
export PATH="$HOME/.local/bin:$PATH"   # where pip --user puts fyn; add this line to ~/.bashrc
fyn run generate_jobs.py --yaml run_details/my_run.yaml
fyn run run_jobs.py --yaml run_details/my_run.yaml
```

## Contents

- [Repository layout](#repository-layout)
- [Requirements](#requirements)
- [Getting started](#getting-started)
  - [1. Clone the repository](#1-clone-the-repository)
  - [2. Make sure the scripts are executable](#2-make-sure-the-scripts-are-executable)
  - [3. Build QUDA](#3-build-quda)
  - [4. Build quda_laph](#4-build-quda_laph)
- [Running quda_laph jobs](#running-quda_laph-jobs)
  - [1. Write a run_details yaml](#1-write-a-run_details-yaml)
    - [gen_perams jobs](#gen_perams-jobs)
  - [2. Generate the jobs](#2-generate-the-jobs)
    - [Templates](#templates)
  - [3. Submit the jobs](#3-submit-the-jobs)
- [Cleaning up](#cleaning-up)
- [Build configuration logs](#build-configuration-logs)
- [Run logs](#run-logs)
- [Choosing a branch, commit, or fork](#choosing-a-branch-commit-or-fork)
  - [Building from a local directory instead of cloning](#building-from-a-local-directory-instead-of-cloning)
  - [Building a private branch that adds tasks](#building-a-private-branch-that-adds-tasks)
- [Configuration](#configuration)
- [Adding a new external library](#adding-a-new-external-library)
- [Notes and caveats](#notes-and-caveats)
- [License](#license)
- [Acknowledgments](#acknowledgments)

## Repository layout

Each package is built independently, under its own directory, with an identical internal
structure:

```
distillation_workspace/
├── common/
│   └── lib.sh                 # shared clone/copy/build-guard helpers, used by every package below
│
├── quda-build/
│   ├── build-quda.sh          # clone or copy, configure, build, install QUDA
│   ├── clean-quda.sh          # wipe QUDA's source/build/install/tuning-cache
│   └── aux_scripts/
│       ├── config.sh          # directory layout, sourced by the scripts above
│       ├── setup_env.sh       # modules, compilers, cmake flags for JURECA
│       └── versions.sh        # allow-listed remotes/branches/known-good commits
│
├── quda-laph-build/
│   ├── build-quda-laph.sh     # clone or copy, configure, build, install quda_laph
│   ├── clean-quda-laph.sh     # wipe quda_laph's source/build/install
│   └── aux_scripts/
│       ├── config.sh          # directory layout, sourced by the scripts above
│       ├── setup_env.sh       # modules, compilers, cmake flags for JURECA
│       └── versions.sh        # allow-listed remotes/branches/known-good commits
│
└── quda-laph-run/
    ├── generate_jobs.py       # reads a run_details yaml, writes jobs/<name>/{xml,sh,submit_job.sh}
    ├── run_jobs.py            # submits every job generated for a given run_details yaml
    ├── scripts/               # yaml validation (schema.py), template rendering (render.py),
    │                          # quda_laph build detection, run-log helpers
    ├── jinja_templates/       # the layout of every generated file - see "Templates" below
    │   ├── input_file.xml.jinja
    │   ├── input_file_xml_imports/   # the XML's building blocks: shared blocks + one file per task
    │   ├── slurm_job.sh.jinja
    │   ├── submit_job.sh.jinja
    │   └── run_log_header.log.jinja
    ├── tests/                 # regression tests: fixture yamls + golden outputs of every template
    ├── run_details/
    │   ├── example.yaml       # documented template - copy this, don't edit it in place
    │   └── *.yaml             # your own run configs - git-ignored (account names, paths, ...)
    ├── jobs/                  # generated per-job folders - entirely git-ignored
    └── run_logs/              # per-job submission/status logs - see "Run logs", git-ignored
```

Only these scripts (and, under `quda-laph-run/`, `scripts/*.py`, `scripts/*.sh`,
`jinja_templates/`, `tests/`, and `run_details/example.yaml`) are version-controlled. Running the
build scripts creates `source/`, `build/`, and `install/` subdirectories (plus QUDA's
`quda_resources/` autotuning cache, and `compile.log`/`compile_logs/` — see
[Build configuration logs](#build-configuration-logs)) in each package directory; running the job
scripts creates `jobs/` and `run_logs/` under `quda-laph-run/` (see [Run logs](#run-logs)). All of
these are generated artifacts and are git-ignored.

## Requirements

- Access to **JURECA** with the `Stages/2026` module environment.
- An allocation with **NVIDIA A100 GPUs** (`sm_80`); `setup_env.sh` in `quda-build` hardcodes
  this architecture and is the place to change it for a different GPU generation.
- The scripts load their own toolchain via `module` (`GCC/14.3.0`, `CMake`, `CUDA`, `OpenMPI`,
  `MPI-settings/CUDA`, `HDF5`, `FlexiBLAS`) — nothing needs to be pre-loaded by hand.

## Getting started

### 1. Clone the repository

```bash
git clone git@github.com:Tag-E/distillation_workspace.git
cd distillation_workspace
```

(use `git clone https://github.com/Tag-E/distillation_workspace.git` if you prefer HTTPS)

### 2. Make sure the scripts are executable

Git records the executable bit for every `build-*.sh`/`clean-*.sh` script in this
repository, so a normal `git clone` on Linux/macOS already leaves them ready to run —
**no `chmod` step is required**. If you obtained the files some other way (a downloaded
`.zip`, a plain file copy, a restrictive `umask`, ...) and a script refuses to run, restore
the bit with:

```bash
chmod +x quda-build/*.sh quda-laph-build/*.sh
```

### 3. Build QUDA

```bash
cd quda-build
./build-quda.sh
```

This clones QUDA's `develop` branch at its known-good ("stable") pinned commit — the
allow-listed default; see
[Choosing a branch, commit, or fork](#choosing-a-branch-commit-or-fork) to build a different
branch or the branch tip instead — configures it for JURECA's A100s (`QUDA_MPI=ON`,
`QUDA_INTERFACE_QDP=ON`, `QUDA_DIRAC_WILSON/CLOVER/LAPLACE=ON`, ...), builds it, and installs
it to `quda-build/install/quda`. If a previous build is found, the script offers to clean it
first rather than building on top of it.

By default it builds with `-DQUDA_CLOVER_DYNAMIC=OFF` and `-DQUDA_CLOVER_RECONSTRUCT=OFF`, the
combination quda_laph's exponential clover term needs. Pass `--clover-dynamic` to have QUDA
invert the clover term on the fly instead of storing its inverse, or
`--clover-dynamic --clover-reconstruct` to also turn QUDA's compressed clover storage back on.
`--clover-reconstruct` on its own is rejected, because QUDA's CMake only allows it together with
dynamic clover. Either flag makes the script print a warning before and after the build, and
record it in the [build configuration log](#build-configuration-logs), that exponential-clover
runs are not reliable with that build. See [Notes and caveats](#notes-and-caveats) for why both
are off by default.

### 4. Build quda_laph

```bash
cd ../quda-laph-build
./build-quda-laph.sh
```

This clones quda_laph's `develop` branch at its known-good ("stable") pinned commit — the same
allow-listed default as QUDA above — and links it against the QUDA install produced in step 3.
If that install isn't found, the script offers to build QUDA for you on the spot (equivalent
to step 3) before continuing — so steps 3 and 4 can also be run as a single uninterrupted pass
from a clean checkout.

## Running quda_laph jobs

`quda-laph-run/` generates the SLURM submission script and quda_laph XML input for a job from a
yaml file, then submits it — so account names, ensemble names, and data paths (which shouldn't
be committed to GitHub) live in one git-ignored yaml instead of hand-edited XML/shell scripts.
It requires quda_laph to already be built (step 4 above); `generate_jobs.py`/`run_jobs.py` check
for this themselves and tell you to run `build-quda-laph.sh` first if it isn't.

Both scripts are plain Python but depend on `pyyaml` (to read the yaml) and `jinja2` (to fill
in the [templates](#templates) of the generated files); rather than requiring a manual venv, they
carry inline [PEP 723](https://peps.python.org/pep-0723/) dependency metadata that
[`fyn`](https://github.com/duriantaco/fyn) (a community fork of [`uv`](https://docs.astral.sh/uv/))
reads automatically, so `fyn run <script>.py` just works with no setup step: fyn installs
`pyyaml` and `jinja2` into a cached, isolated environment and runs the script in it.

JURECA has no `fyn` module, so install it once on the login node with
`python3 -m pip install --user fyn` (`ml Python` first if `python3 -m pip` isn't available).
PyPI ships it as a prebuilt binary, so nothing is compiled. pip puts the `fyn` executable in
`~/.local/bin` (strictly, `$(python3 -m site --user-base)/bin`), which isn't necessarily on your
`PATH` on JURECA: if `fyn` then fails with `fyn: command not found`, add that directory to your
`PATH` once, in `~/.bashrc`, so that every new shell finds it:

```bash
echo 'export PATH="$HOME/.local/bin:$PATH"' >> ~/.bashrc
source ~/.bashrc
```

Alternatively, `python3 -m fyn run <script>.py` finds the binary without any `PATH` change, as
long as `python3` is the same interpreter you installed fyn with (same `ml Python` state). Upgrade
later with `python3 -m pip install --user --upgrade fyn`. fyn honours the same `UV_*` environment
variables as uv (e.g. `UV_CACHE_DIR`), but keeps its own cache in `~/.cache/fyn` by default.

**Using fyn is strongly advised.** If you can't use it, uv works too: the metadata block is the
PEP 723 standard rather than anything fyn-specific, so `uv run <script>.py` behaves the same way.
As a last resort, `./generate_jobs.py`/`./run_jobs.py` also work directly with a plain `python3`
that already has `pyyaml` and `jinja2` importable (any `jinja2` from 2.11 on; the templates are
tested with both 2.11 and 3.x).

### 1. Write a `run_details` yaml

```bash
cd quda-laph-run
cp run_details/example.yaml run_details/my_run.yaml
```

Edit `run_details/my_run.yaml` — everything under `run_details/` except `example.yaml` itself is
git-ignored, so real account names/paths never need to touch GitHub. The file has four sections:

- **`cluster`**: SLURM account/partition/wall-time defaults and the `QUDA_ENABLE_*`/thread-count
  environment variables the generated job script exports. `account` is the budget the core
  hours are billed to, written to the job script as `#SBATCH --account=<account>` (Slurm's
  `-A`/`--account`). It is required: `generate_jobs.py` and `run_jobs.py` both refuse a yaml
  whose `account` is missing, empty, not a string, or still `example.yaml`'s `CHANGE_ME`
  placeholder. The name may only use letters, digits, `_`, `.` and `-`.
- **`paths`**: `gauge_config_file` (the real `.lime` gauge configuration path, with a `{cfg}`
  placeholder for the config number), `output_dir` (a scratch-space base directory — see
  [3. Submit the jobs](#3-submit-the-jobs) for why this is kept separate from `jobs/`), and
  exactly one of `cfg` (a single config number) or `cfg_range: {min, max, step}` (Python
  `range()` semantics — `max` is **exclusive**). Either can be overridden on the command line
  with `--cfg N` or `--cfg-range MIN MAX STEP` without editing the yaml (a warning is printed
  when this happens; passing both is an error, as is the yaml having both or neither).
- **`ensemble`**: the physics — lattice extents, action, smearing, eigensolver parameters —
  shared by every job for this ensemble. Every key shown in `example.yaml` is required, except
  `exponential_clover` and the `eigensolver` block: that one is needed only when the yaml has a
  `perams` or `gen_perams` job, whose `SMEAR_QUARK_FIELD` task computes the LapH eigenvectors
  with it. `generate_jobs.py` and `run_jobs.py` report any missing key before generating or
  submitting anything. `action` accepts an optional `exponential_clover: true`
  (default `false`) to use the exponentiated Sheikholeslami-Wohlert clover term instead of the
  linear one — it needs a QUDA built with the default clover options (no `--clover-dynamic` /
  `--clover-reconstruct`); see [Notes and caveats](#notes-and-caveats).
- **`jobs`**: a list of job *templates* (`type: perams`, `type: checks`, `type: merge`, or
  `type: gen_perams`, plus their own `slurm:` resources and task parameters), each applied to
  every resolved config
  number. Stub filenames the job reads/writes (`smeared_gauge_file_name`,
  `smeared_quark_file_stub`, `file_list.file_name_stub`, `perambulator_file_list.file_name_stub`,
  `log_file_stub`, `output_file_list.file_name_stub`, `input_file_lists[].file_name_stub`)
  accept the same `{cfg}` placeholder as `gauge_config_file`. Each job's `slurm:` block also
  accepts an optional `gpu_monitor: true` (default `false`) to log GPU utilization for that job's
  allocation — see [Run logs](#run-logs).

`example.yaml`'s `jobs` exercise every field the generator understands — useful as a concrete
worked example, including the `checks` job's two-way `SourceLaphEigvecIndices`/`IndexMin`+
`IndexMax` variants, the `perams` job's optional `MGPreconditioner`, and a complete `gen_perams`
job (see [below](#gen_perams-jobs)).

**`checks` jobs need quda_laph's `develop` branch**: `LAPH_CHECK_PERAMBULATORS` isn't registered
on `ccmake_compat`. `generate_jobs.py`/`run_jobs.py` detect which branch is actually built (by
probing the installed binary, not the source checkout, which can be stale relative to it) and
refuse to generate/run a `checks` job — before touching anything else in the same batch — with a
message telling you to rebuild from `develop` if the installed binary doesn't support it.

The probe searches the binary for the first 16 bytes of each name (`LAPH_CHECK_PERAM`,
`PrintCoefficient`), not the whole name. An optimized (`RELEASE`) GCC build often stores a
literal longer than 16 bytes as one 16-byte chunk plus a few separately-stored bytes, so the full
`PrintCoefficients` never appears in one piece. Searching for the whole name made such `develop`
builds come out as `unknown`. The first 16 bytes stay together (checked with `strings` on the
GCC 14 build these scripts produce), and neither prefix appears anywhere in `ccmake_compat`'s
source.

**If auto-detection can't tell**, e.g. a private fork whose binary matches neither known
signature exactly (local patches can touch one of the two probed tag names — `LAPH_CHECK_PERAMBULATORS`
present, `PrintCoefficients` absent, or vice versa — without changing which tasks are actually
registered), `generate_jobs.py` falls back to `unknown` and conservatively refuses `checks`/`merge`
jobs even if the build layout really is `develop`. Pass `--variant develop` (or `--variant
ccmake_compat`) to assert the variant yourself and skip the byte-probe entirely; this bypasses the
safety check the probe exists to provide, so it's on you to confirm your build's actual task
registration and XML tag placement matches the variant you assert. (`gen_perams` jobs are the
exception: their task is always probed for, with or without `--variant` — see below.)

**`merge` jobs consolidate partial perambulator output, and also need `develop`**: perambulator
computations for all source LapH eigenvector indices often can't fit in a single run, so
different index subsets get computed by separate `perams` jobs, each writing to its own output
file-list stub; a `merge` job later combines those stubs into one final file list for subsequent
correlator computation. A `merge` job's yaml is:

```yaml
- type: merge
  slurm: {nodes: 1, gpus_per_node: 1, npartitions: [1, 1, 1, 1]}
  merge_tasks:
    - output_file_list: {file_name_stub, min_file_number, max_file_number}
      input_file_lists:
        - {file_name_stub, min_file_number, max_file_number}
        - {file_name_stub, min_file_number, max_file_number}
        # ...one or more
```

`output_file_list` and each `input_file_lists` entry are `FileListInfo`-shaped stubs, the same
shape as `perams`/`checks`' own `file_list`. Like `checks`, `LAPH_MERGE_PERAMBULATORS` is only
registered on `develop`, so it's gated by the same build-variant check. Only submit a `merge`
job's `submit_job.sh` after every `perams` job that writes one of its `input_file_lists` stubs
has finished — the underlying merge just consolidates whatever is already on disk when it runs,
with no ordering enforced by this tooling. Size `merge` jobs as `nodes: 1, gpus_per_node: 1,
npartitions: [1, 1, 1, 1]` (as `example.yaml` does): merging is pure I/O copying done identically
by every rank rather than work split across them, so more than one GPU buys nothing — but a GPU
allocation is still required, since quda_laph's `main()` unconditionally initializes QUDA/comms
for every task type, merge included.

#### `gen_perams` jobs

`gen_perams` jobs compute **generalized perambulators**
`J_Γ(t_f, t, t_i) = V†(t_f) M⁻¹(t_f, t) Γ M⁻¹(t, t_i) V(t_i)`: a local, zero-momentum Dirac
matrix Γ inserted on time slice `t` between the source time `t_i` and the sink time `t_f`. Each
one runs quda_laph's `LAPH_GENER_PERAMBULATORS` task.

The same task also writes the **ordinary perambulators** `τ(t', t₀) = V†(t') M⁻¹(t', t₀) V(t₀)`.
It projects the solutions it already has onto the LapH eigenvectors, with no extra inversion:

- `t₀ = source_time`, for the requested source eigenvectors (the source-leg solutions);
- `t₀ = sink_time`, for all eigenvectors (the sink-leg solutions). These are written only when
  the run actually inverts the sink leg. If all the generalized records of a computation are
  already on file, the sink leg is skipped, and missing `τ(·, sink_time)` records are not filled in.

They go to the separate `perambulator_file_list`, in the same file format as a `perams` job, so
`checks` and `merge` jobs can read them. A source is inverted if either its generalized or its
ordinary records are missing, and only the missing kind is written. Records already on file are
kept.

**That task exists only on quda_laph branches that add it** (it is not on upstream
`develop` or `ccmake_compat`); see
[Building a private branch that adds tasks](#building-a-private-branch-that-adds-tasks) for how to
build one. `generate_jobs.py` always checks the installed binary for the task, even when
`--variant` is given, and refuses `gen_perams` jobs with a rebuild hint if the task isn't there.
`--variant` only says which XML layout the build uses, not which tasks it has. The check looks
for `LAPH_GENER_PERAM`, the first 16 bytes of the task name (see the probe description above).
The task name is stored the same way as the `LAPH_CHECK_PERAMBULATORS` name that the variant
probe finds, so a refusal means the task really is missing.

The generated XML has the layout of quda_laph commit `beacecc` and later, where the task also
writes the ordinary perambulators. An earlier build of the task (commit `49eb768`) aborts on that
XML, because of the second `<FileListInfo>`. So `generate_jobs.py` also checks for
`PerambulatorFile`, the first 16 bytes of the `PerambulatorFileListInfo` tag, which only the newer
version contains. If that check fails, it refuses with a hint to update the checkout and rebuild.

The job has the same shape as `perams`. It needs `smeared_gauge_file_name`,
`smeared_quark_file_stub`, and an optional `smear_quark_field:`. Its input XML runs
`SMEAR_GAUGE_FIELD` and `SMEAR_QUARK_FIELD` first, then one `LAPH_GENER_PERAMBULATORS` task per
`gen_perambulator_tasks` entry:

```yaml
- type: gen_perams
  slurm: {nodes, gpus_per_node, time, npartitions}
  smeared_gauge_file_name: ...
  smeared_quark_file_stub: ...
  gen_perambulator_tasks:
    - file_list: {file_name_stub, min_file_number, max_file_number}               # generalized
      perambulator_file_list: {file_name_stub, min_file_number, max_file_number}  # ordinary
      inverter: {name, ...}            # same as perams, incl. the optional mg_preconditioner
      extra_solution_checks: false     # optional
      verbosity: low                   # optional; print_coefficients, report_gflops likewise
      computation_set:
        use_multi_src_inverter: true   # optional, default true
        num_sinks_before_project: 8    # 1 .. 4*number_laph_eigvecs
        num_sinks_in_project_batch: 8  # 1 .. num_sinks_before_project
        num_eigs_in_project_batch: 8   # 1 .. number_laph_eigvecs
        insertion_gammas: ["gamma4", "gamma3 gamma5", "1"]
        computations:
          - {source_time, sink_time, insertion_times: [...], indices: [...]}
          - {source_time, sink_time, insertion_time_min, insertion_time_max, index_min, index_max}
```

- **`insertion_gammas`** lists the matrices Γ, one `<Gamma>` each. Each entry is a product of
  factors read left to right, taken from `1 gamma1 gamma2 gamma3 gamma4 gamma5 gammax gammay
  gammaz gammat gamma0` (`gamma0` = `gammat` = `gamma4`; Dirac-Pauli basis). The list order sets
  the gamma index in the output files. The same matrix may not appear twice, counting aliases:
  `gamma4` and `gamma0` together are rejected.
- **`computations`**: `source_time`, `sink_time` and every insertion time must lie in
  [0, T−1], where T = `lattice_extents[3]`. The insertion times are either a list
  (`insertion_times`) or an inclusive range (`insertion_time_min`/`insertion_time_max`). The
  source eigenvectors are given as for `perams` (`indices`, or `index_min`+`index_max`). Unlike
  `perams`, they can also be left out entirely, in which case all `number_laph_eigvecs` are
  used. Consecutive computations with the same `sink_time` (and insertion times contained in the
  first one's) reuse the sink-side inversions.
- **`use_multi_src_inverter`** must be a yaml boolean. It is written as `yes`/`no`, never as
  `true`/`false`: quda_laph treats any text other than yes/y as "no".
- **`num_sinks_in_project_batch`/`num_eigs_in_project_batch`** are required. They are the tile
  sizes for projecting the ordinary perambulators onto the LapH eigenvectors, with the same
  meaning as in a `perams` job: solutions per tile (at most `num_sinks_before_project`) and
  eigenvectors per tile (at most `number_laph_eigvecs`).
- **`file_list.file_name_stub`** (generalized perambulators) must differ from every ordinary
  perambulator stub in the same yaml, including the task's own `perambulator_file_list`. Ordinary
  stubs are the ones used by `perams`/`checks`/`merge` jobs and by every `gen_perams`
  `perambulator_file_list`. Generalized and ordinary perambulator files have different headers,
  and `generate_jobs.py` refuses a shared stub. Output is one file per (source time, sink time,
  source spin). There is no check or merge task for these files yet.
- **`perambulator_file_list.file_name_stub`** (ordinary perambulators, required) may be shared with
  `perams`/`checks`/`merge` stubs, e.g. so that a `checks` job reads it, or so that all ordinary
  perambulators of a config end up in one file list. Output is one file per (source time, source
  spin), as for `perams`. If a `perams` job and a `gen_perams` job write the **same** stub, never
  run them for the same config at the same time, because both would write to the same files.

All of these rules, except when to run the jobs, are checked when the jobs are generated. They are
the same errors quda_laph itself would raise, but only after the job had waited in the queue and
done the smearing.

`SMEAR_GAUGE_FIELD` and `SMEAR_QUARK_FIELD` both skip their work when their output files already
exist. So giving a `gen_perams` job the same `smeared_gauge_file_name`/`smeared_quark_file_stub`
as a `perams` job for the same config (as `example.yaml` does) reuses that job's LapH
eigenvectors instead of recomputing them. They share the run directory `output_dir/cfg<NNNN>/`.
If neither job has run yet for a config, don't run them at the same time: one could start reading
the smeared files while the other is still writing them.

### 2. Generate the jobs

```bash
fyn run generate_jobs.py --yaml run_details/my_run.yaml
```

For every (resolved config number) × (job template) pair, this writes exactly 3 files to
`jobs/<name>/` (`<name>` is `<type>_cfg<NNNN>` — zero-padded to 4 digits so `1`, `10`, `100`,
`2000` sort together; `paths.gauge_config_file`'s `{cfg}` and the XML's `<ConfigNumber>` stay
unpadded, matching the real `.lime` filenames):

- `in_params_<type>_cfg<NNNN>.xml` — the quda_laph input.
- `in_job_<name>.sh` — the SLURM script (account/partition/resources from `cluster`/`slurm:`,
  `EXEC` pointed at this repo's own `quda-laph-build/install/quda_laph/bin/quda_laph`, modules
  loaded via `quda-laph-build/aux_scripts/config.sh`). The `in_` prefix keeps both generated
  inputs grouped and easy to spot next to the real physics output in the run directory.
- `submit_job.sh` — see below.

Re-running against an existing `jobs/<name>/` prompts before overwriting; pass `--overwrite` to
skip the prompt (e.g. when regenerating a whole batch). `--dry-run` validates and reports what
would be generated without writing anything.

Every float in a `run_details` yaml is written into the generated XML rounded to 12
significant digits (e.g. `clover_coeff: 2.0951078761080555` becomes `<clovCoeff>2.09510787611</clovCoeff>`)
— this is not a loss of precision quda_laph cares about, it's *matching* one: quda_laph's own
header serialization (`numerical_to_string<double>` in `xml_handler.h`) writes floats at the same
12-significant-digit precision whenever it saves a data file's header, but its header-consistency
check (`QuarkActionInfo::operator==` and friends) compares with a fixed `1e-12` *absolute*
tolerance. A value given with more precision than that — like a `clover_coeff` computed to full
`double` precision — round-trips through a stored header with a rounding error that can exceed
that tolerance, so a later `checks`/`merge` job (or a second `perams` job appending to an existing
file-list stub) reading that file would abort with `"header ... does not match info in current
Handler"`, even though the physics parameters are actually identical. Rounding to 12 significant
digits before it ever reaches quda_laph avoids this class of failure entirely, at every task type.
(The rounding is done by `xml_text()` in `scripts/render.py`, for every value the XML templates
write.)

#### Templates

Every generated file is a [Jinja](https://jinja.palletsprojects.com/) template in
`quda-laph-run/jinja_templates/`, filled in from the yaml by `scripts/render.py` — so to see (or
change) what a generated file looks like, open its template:

| Generated file | Template |
| --- | --- |
| `jobs/<name>/in_params_<type>_cfg<NNNN>.xml` | `input_file.xml.jinja`, which imports the blocks in `input_file_xml_imports/` |
| `jobs/<name>/in_job_<name>.sh` | `slurm_job.sh.jinja` |
| `jobs/<name>/submit_job.sh` | `submit_job.sh.jinja` |
| `run_logs/time_<ts>_jobid_<id>.log` (submission-time header) | `run_log_header.log.jinja` |

The XML is split into small pieces: `input_file.xml.jinja` is only the `<QudaLaph>` skeleton
that picks the tasks of the job's type, and `input_file_xml_imports/` holds one file per
quda_laph task (`task_smear_gauge_field.xml.jinja`, `task_laph_quark_perambulators.xml.jinja`,
...) plus three libraries of the blocks those tasks share (`info_blocks.xml.jinja`,
`inverter_info.xml.jinja`, `computation_sets.xml.jinja`). Each piece is a Jinja *macro* (a
template function with explicit arguments), so every file states what it needs. The places where
the XML depends on the quda_laph build (`develop` vs. `ccmake_compat`, see
[Run logs](#run-logs)) are visible as `{% if variant == "develop" %}` blocks.

A few conventions, also explained in each template's header comment:

- `mapping.key` reads a **required** yaml key, `mapping.get("key", default)` an **optional** one.
  A template that reads a missing key (e.g. a typo) stops generation with an error naming it,
  rather than writing an empty value.
- In the XML templates every `{{ value }}` is formatted and escaped automatically (booleans as
  `true`/`false`, floats rounded as described above, `&`/`<`/`>` escaped). The rendered XML is
  then parsed and re-indented (two spaces per level) before it is written. So the indentation
  inside the templates doesn't matter, and a template edit that breaks the XML stops generation
  instead of writing a broken input file.
- The shell templates are written out exactly as they look: their lines that hold only a
  `{% ... %}` tag or a `{# ... #}` comment vanish from the output, everything else is copied
  verbatim.

After editing a template (or `scripts/schema.py`), run the tests:

```bash
cd quda-laph-run
python3 -m unittest discover tests    # with fyn: fyn run tests/test_render.py, fyn run tests/test_schema.py
```

- `tests/test_render.py` renders every file for two fixture yamls (`tests/fixtures/`), for both
  quda_laph variants, and compares the result byte for byte with `tests/golden/`. A failure
  prints the diff. If the change was intentional, refresh the golden files with
  `python3 tests/test_render.py --update` and review the change with `git diff` before
  committing it.
- `tests/test_schema.py` checks that the yaml validation covers everything the templates need:
  it deletes each key of the fixture yamls in turn, and every yaml that `scripts/schema.py`
  still accepts must render. So if a template starts reading a new yaml key, this test fails
  until the key is either required in `schema.py` or read with a default (`.get("key", default)`)
  in the template.

### 3. Submit the jobs

Real quda_laph output (smeared fields, perambulator files, logs) doesn't belong in `jobs/` — it
belongs on scratch storage, sized for actual physics data. So each `submit_job.sh` makes
`paths.output_dir`'s per-config subfolder (`output_dir/cfg<NNNN>/` — **shared** across job types
for the same config, since a `checks` job reads the perambulator files a `perams` job wrote for
that same config), copies its own `.xml`/`.sh` into it, and submits *that copy* — so the run
directory stays self-contained even if `jobs/` is later regenerated, while `jobs/<name>/` itself
stays down to just the 3 small files above.

Submit one job directly:

```bash
bash jobs/<name>/submit_job.sh
```

or submit everything `generate_jobs.py` just produced in one command (pass the same
`--cfg`/`--cfg-range` if you used an override when generating):

```bash
fyn run run_jobs.py --yaml run_details/my_run.yaml
```

`run_jobs.py` checks that every job's `submit_job.sh` exists before submitting any of
them — if some haven't been generated yet, it lists all of them and aborts rather than
submitting a partial batch.

## Cleaning up

```bash
./quda-build/clean-quda.sh             # removes QUDA's source, build, install, tuning cache
./quda-laph-build/clean-quda-laph.sh   # removes quda_laph's source, build, install
```

Both scripts ask for confirmation before deleting anything, list exactly what will be
removed, and are safe to re-run (missing paths are simply skipped). The `--yes` flag they
accept is used internally by the build scripts when you agree to rebuild over an existing
checkout; you generally won't need to pass it yourself.

## Build configuration logs

Every `build-quda.sh` / `build-quda-laph.sh` run writes a plain-text, metadata-only log of that
build attempt to two places in the package directory (`quda-build/` or `quda-laph-build/`):

- **`compile.log`** — overwritten on every run; always reflects the most recent build attempt.
- **`compile_logs/compile_<timestamp>_<pid>.log`** — one new file per run, never overwritten or
  pruned; the full history of every build attempt ever made in this checkout.

Both files are always identical to each other, and both are git-ignored generated artifacts,
exactly like `source/`, `build/`, and `install/` — and, unlike those, they're deliberately placed
outside `build/`/`source/`/`install/` themselves, so `clean-quda.sh`/`clean-quda-laph.sh` never
delete them: a clean is not supposed to erase the historical record of what was ever built.

The log is metadata only: timestamp and duration, which package was built, the repository
URL/branch/commit selector/resolved git ref/resolved commit SHA actually checked out, the exact
script invocation, host/user, the loaded environment modules (`module list`), the relevant
environment variables for that package (compiler, GPU architecture, cmake flags, directory paths,
and — for quda_laph — its BLAS/CUDA-toolkit variables and the QUDA install it links against), and
the exact `cmake` configure/build/install commands actually run, including every `-D` flag. It
deliberately never includes the compiler's or linker's own stdout/stderr, which can run into the
hundreds of MB per build; if you need that, redirect the script's own output yourself, e.g.
`./build-quda.sh 2>&1 | tee full-output.log`.

Because `build-*.sh` runs under `set -euo pipefail`, a build that fails partway through cmake
configure/build/install still leaves behind both a `compile.log` and a `compile_logs/` entry
recording exactly what was attempted and that it failed, with its exit code — logging is
installed via an `EXIT` trap set up right after the branch/commit/repository are resolved, so it
covers everything from there through the end of the build, including any failure in it.

## Run logs

Every SLURM job submitted from `quda-laph-run/` gets its own plain-text log in
`quda-laph-run/run_logs/`, named `time_<timestamp>_jobid_<jobid>.log` so files sort in submission
order and are easy to find by job id. Unlike `compile.log`, there's no single "latest" file to
overwrite — each submission gets its own job id, so each gets its own file, and (like
`compile_logs/`) nothing is ever pruned.

Each log is written in up to three stages, mirroring [Build configuration
logs](#build-configuration-logs)'s `EXIT`-trap approach but split across the two machines a SLURM
job actually runs on:

1. **At submission** (login node): `run_jobs.py` calls `sbatch --parsable` via `submit_job.sh`,
   parses the returned job id, and writes the header — job id, submission timestamp, the
   submitting host and user, the `run_details` yaml used, the config number and job type, cluster
   account/partition, the run directory, and the paths to the job's input XML, SLURM script,
   `.out` (SLURM's own output), and `.log` (the quda_laph program's stdout+stderr) files.
2. **At job start** (compute node): the generated SLURM script sources `scripts/run_log.sh`,
   which finds that same file (by globbing on the job id) and appends a runtime block — the
   allocated node(s), the user as seen on the compute node (which can differ from the
   submission-time login node), and the quda_laph schema variant (`develop`/`ccmake_compat`)
   that `generate_jobs.py` detected the installed binary as when it built this job's input XML
   (see [2. Generate the jobs](#2-generate-the-jobs) — `perams` jobs' XML shape genuinely
   depends on this, via the `variant` checks in the [XML templates](#templates), as does the
   `SMEAR_QUARK_FIELD` task of `perams`/`gen_perams` jobs). If a job is submitted directly
   with `bash jobs/<name>/submit_job.sh` (see [3. Submit the jobs](#3-submit-the-jobs)) instead
   of through `run_jobs.py`, there is no header to find yet — `run_log.sh` builds one from
   scratch instead, using metadata `generate_jobs.py` already baked into the script, so both
   submission paths end up with an equally complete log.
3. **At job end** (compute node): an `EXIT` trap installed by `run_log.sh` appends a result
   section — end time, self-measured duration, and success/failure derived from the script's own
   exit code — followed by the output of
   ```
   sacct -j <jobid> --format=JobID,JobName,Partition,State,Elapsed,TimeLimit,NNodes,NCPUS,CPUTime,TotalCPU,MaxRSS,ReqMem,ExitCode,AllocTRES%40
   ```
   A `TERM` trap converts SLURM's walltime warning signal into a normal exit first, so the `EXIT`
   trap still fires (and the result section still gets written) for a job that runs out of time —
   best-effort only, same class of limitation as the build log's documented gap for an
   uncatchable `SIGKILL` (e.g. from the OOM killer, or too short a grace window before SLURM's own
   follow-up kill).

A few things worth knowing when reading a log's `sacct` section: `sacct` returns one row per job
*step* (the job itself, `.batch`, `.extern`, ...), not a single summary line, and the top-level
job id's own `State` column can still read `RUNNING`/`COMPLETING` at the moment this section is
generated, since SLURM only finalizes accounting once the whole batch script has exited — the
`Status`/`Duration` lines directly above the `sacct` output are the authoritative, self-measured
ones for that reason.

Setting `gpu_monitor: true` on a job's `slurm:` block (default `false`) backgrounds
`nvidia-smi --query-gpu=timestamp,utilization.gpu,utilization.memory,memory.used,power.draw
--format=csv -l 5` around that job's `srun` call, writing a CSV to
`<run_dir>/gpu_usage_<jobid>.csv` — next to that job's `.log`/`.out`, on scratch storage, not
under `run_logs/`.

## Choosing a branch, commit, or fork

By default, both `build-*.sh` scripts build the allow-listed default branch (`develop`) at its
known-good ("stable") pinned commit — exactly the behavior described above, with no flags
needed. To build something else, pass options:

```bash
./build-quda.sh --list                                # show allow-listed remotes/branches/commits
./build-quda.sh --branch develop --commit known-good   # explicit form of the default
./build-quda.sh --branch develop --commit latest       # the branch tip instead of the pin
./build-quda-laph.sh --branch ccmake_compat            # build a different allow-listed branch
./build-quda.sh --interactive                          # pick a build option from a single menu
```

`--commit` also accepts a literal commit SHA directly (e.g. `--commit abc1234...`) as an escape
hatch for pinning something not yet registered as a known-good commit.

`--interactive` asks exactly one question, with one option per allow-listed branch × {stable,
latest} plus two trailing entries, "private fork" and "local copy" — e.g. for `quda-laph-build`
that's `develop (stable)`, `develop (latest)`, `ccmake_compat (stable)`, `ccmake_compat
(latest)`, `private fork` and `local copy`, in that order. "local copy" builds from a directory
on disk instead of cloning (see [Building from a local directory instead of
cloning](#building-from-a-local-directory-instead-of-cloning)). "stable" means the known-good
pinned commit registered for that branch in `aux_scripts/versions.sh`; a branch with no
known-good commit registered only shows "latest". `develop (stable)` is always listed first and
is what running with no flags/menu at all builds.

To build against a personal fork (e.g. while actively patching QUDA or quda_laph), either add a
named entry to `aux_scripts/versions.sh`'s `*_REMOTES` map, or pass `--repo-url` directly:

```bash
./build-quda.sh --repo-url https://github.com/<you>/quda.git --branch my-feature-branch
```

`--repo-url` bypasses the branch allow-list (since it's your own repository), but `--commit
known-good`/`latest`/`<sha>` still work the same way on top of it. Neither the fork nor any
branch you build this way is ever committed to this repository — see
[Adding a new external library](#adding-a-new-external-library) for why `git clone`/`git fetch`
was chosen over vendoring approaches like `git subtree`/`git submodule`.

### Building from a local directory instead of cloning

If the machine you're building on has no (or firewalled) outbound network access, or a private
fork needs SSH auth that the login/compute node's firewall blocks outright, pass `--repo-path
<path>` instead of `--repo-url`:

```bash
./build-quda.sh --repo-path /path/to/your/local/quda-checkout
./build-quda-laph.sh --repo-path /path/to/your/local/quda_laph-checkout --branch ccmake_compat
```

`--repo-path` copies the given directory into `source/<pkg>/` (via `cp -a`, never a symlink —
some branches patch the checked-out tree in place during configure, e.g. quda_laph's
`CMAKE_CXX_STANDARD` bump described in [Notes and caveats](#notes-and-caveats), and a symlink
would let that mutate your original working tree) instead of fetching over the network. It is
mutually exclusive with `--repo-url`. If the local directory happens to be a git checkout itself
(has a `.git/`), the copied `.git` is preserved and its `HEAD` commit is still recorded in the
build log exactly as for a real clone; otherwise the log just records that no `.git` was found.

For `build-quda.sh`, `--branch`/`--commit` never applied to anything but the git checkout (see
above), so they're simply ignored when `--repo-path` is used.

For `build-quda-laph.sh`, `--branch` still matters with `--repo-path`: the two allow-listed
branches map to genuinely different CMake projects (see [Notes and
caveats](#notes-and-caveats)), so `--branch` is repurposed from "git ref to check out" into
"which of those two build layouts my local copy matches" — it must still be `develop` or
`ccmake_compat` (default: `develop`), it just no longer selects what gets fetched. `--commit` is
ignored with `--repo-path` on quda_laph too.

`-i`/`--interactive` also gains a trailing "local copy" menu entry alongside the existing
"private fork" one, prompting for the local path (and, for quda_laph, the build layout).

### Building a private branch that adds tasks

Some quda_laph branches add tasks to `develop` but keep its build system. One example is a
branch that adds `LAPH_GENER_PERAMBULATORS`, which [`gen_perams` jobs](#gen_perams-jobs) need.
Such a branch builds with `build-quda-laph.sh` as it is. Check the branch out in a local clone
and pass that clone with `--repo-path`, keeping the default build layout `develop`:

```bash
git -C /path/to/your/quda_laph-checkout fetch origin
git -C /path/to/your/quda_laph-checkout checkout <your-branch>
./quda-laph-build/build-quda-laph.sh --repo-path /path/to/your/quda_laph-checkout   # layout: develop
```

The script finds the existing install and asks before cleaning it, as for any rebuild. The
[build log](#build-configuration-logs) records the clone's `HEAD` commit. Once the build is
installed, `generate_jobs.py` probes the new binary on its next run.

`--repo-url <fork> --branch <your-branch>` does **not** work for this. For quda_laph, `--branch`
also selects the CMake setup in `build-quda-laph.sh`'s per-branch `case` block (see
[Notes and caveats](#notes-and-caveats)), and a name other than `develop`/`ccmake_compat` stops
with "No CMake configuration mapping known for branch". With `--repo-path`, `--branch` is only
the layout, so the branch can have any name.

This works as long as the branch keeps `develop`'s CMake layout and adds its code either to
`.cc` files that already exist or to the explicit `target_sources` list in
`source/CMakeLists.txt` (the list is not globbed). The generalized-perambulator branch does the
former. It changes no CMake file and puts its code in `perambulator_handler.cc` and
`task_quark_perambulators.cc`.

QUDA doesn't need rebuilding either. That branch calls the same QUDA functions the existing
perambulator code already uses. A branch that needs QUDA features the current QUDA build
leaves out would fail when quda_laph is linked; in that case, rebuild QUDA first.

## Configuration

- **`aux_scripts/setup_env.sh`** (per package) is the single place holding everything
  machine- or hardware-specific: modules to load, `CC`/`CXX`/`CMAKE`, GPU architecture, and
  any extra cmake flags. Edit this file to target a different cluster or GPU.
- **`aux_scripts/versions.sh`** (per package) is the allow-list: which remotes (`upstream`, and
  any fork you add), which branches, and which known-good commits `--commit known-good` resolves
  to. Edit this file to add a branch, pin a new known-good commit, or register a fork by name.
- **`aux_scripts/config.sh`** (per package) defines the on-disk layout (`source/`, `build/`,
  `install/`) relative to the package directory and wires in `setup_env.sh`, `versions.sh`, and
  the shared `common/lib.sh` helpers; it isn't meant to be edited for day-to-day use.
- **`common/lib.sh`** (shared, top-level) holds the clone-a-ref, copy-a-local-directory,
  existing-build-guard, and build-configuration-logging logic used by every package's
  `build-*.sh` (see [Build configuration logs](#build-configuration-logs)), so adding a new
  package doesn't mean copy-pasting any of that logic again.
- `quda-laph-build`'s `config.sh` additionally points at the sibling `quda-build/install/quda`
  tree and reuses its `QUDA_RESOURCE_PATH` autotuning cache, since that cache belongs to the
  QUDA library itself rather than to quda_laph.

## Adding a new external library

Each package (`quda-build/`, `quda-laph-build/`) follows the same layout:

```text
<pkg>-build/
├── build-<pkg>.sh          # clone/copy (via common/lib.sh's clone_ref/copy_local_repo),
│                           # configure, build, install
├── clean-<pkg>.sh          # wipe source/build/install
└── aux_scripts/
    ├── config.sh           # directory layout; sources setup_env.sh, versions.sh, common/lib.sh
    ├── setup_env.sh        # modules, compilers, cmake flags
    └── versions.sh         # allow-listed remotes/branches/known-good commits
```

To add a build script for another external library, copy this layout, point `versions.sh` at
the new repository's remote(s)/branches, and reuse `guard_existing_build`/`clone_ref`/
`copy_local_repo` from `common/lib.sh` rather than reimplementing the clone/copy/
existing-checkout logic. Likewise, call
`init_compile_log`/`run_logged` (also in `common/lib.sh` — see
[Build configuration logs](#build-configuration-logs)) around the new script's cmake
configure/build/install commands, so every package's build gets the same log for free instead of
reimplementing it per package. `git clone`
(shallow, pointed at an exact branch or commit) was kept as the sourcing mechanism rather than
`git subtree` or `git submodule`: this repository intentionally version-controls only the build
scripts themselves — `source/`, `build/`, and `install/` are generated, git-ignored, and
recreated on demand (see [Repository layout](#repository-layout)). `git subtree` would embed the
external library's entire upstream history into this repo permanently; `git submodule` would
move version pinning into committed git plumbing instead of a plain, greppable config file. A
parameterized shallow `git fetch` gets the same reproducibility (exact branch, exact pinned
commit, or a personal fork) without either tradeoff.

## Notes and caveats

- quda_laph's `develop` and `ccmake_compat` branches are not just different commits of the same
  build — they're different CMake projects (different project root directory, and different
  names/shapes for several cache variables such as `ARCH` vs. `PARALLEL_BUILD`). `build-quda-laph.sh`
  has a `case "$branch" in ...` block that maps each allow-listed branch to its correct CMake
  invocation; an unrecognized branch (e.g. an unmapped fork branch) fails fast with a clear
  message instead of guessing. Adding a new branch to `versions.sh`'s allow-list is therefore
  not sufficient by itself if that branch's build system differs — it also needs a case added
  there.
- Relatedly: `develop`'s `source/CMakeLists.txt` hardcodes `CMAKE_CXX_STANDARD 17`, but the
  installed QUDA headers it includes now rely on C++20 concepts. `build-quda-laph.sh` patches
  this to C++20 automatically right after cloning, checked/re-applied on every fresh build.
  Other branches that already target C++20 (or don't hardcode a standard at all) are left
  alone; only a branch hardcoding some other, unrecognized standard causes an error.
- Both `build-*.sh` scripts run under `set -euo pipefail` and refuse to build over an
  existing checkout without explicit confirmation, to avoid silently corrupting a working
  install.
- `--repo-path` (see [Building from a local directory instead of
  cloning](#building-from-a-local-directory-instead-of-cloning)) copies the given directory
  verbatim via `cp -a`, including any existing `.git` history and any in-tree `build/`/`install/`
  artifacts already present in that checkout — point it at a clean working tree to avoid an
  unnecessarily large/slow copy.
- The QUDA install must have `QUDA_MPI=ON` and `QUDA_INTERFACE_QDP=ON` for quda_laph to link
  against it; this is already the default in `build-quda.sh`.
- `build-quda.sh` builds with `-DQUDA_CLOVER_DYNAMIC=OFF` and `-DQUDA_CLOVER_RECONSTRUCT=OFF`
  by default, because quda_laph's exponentiated clover term (`exponential_clover: true` in a
  `run_details` yaml, which becomes `clover_exponential` on quda_laph's `QudaInvertParam`)
  needs both off. `--clover-dynamic` and `--clover-dynamic --clover-reconstruct` turn them back
  on; `--clover-reconstruct` alone is rejected up front, because QUDA's own CMake refuses
  `QUDA_CLOVER_RECONSTRUCT=ON` without `QUDA_CLOVER_DYNAMIC=ON`. Whenever either option is on,
  the script prints (and logs) a warning that exponential-clover runs are not reliable with that
  build. Neither problem below raises any error or warning at run time:
  - **Reconstruct** (QUDA's compressed clover storage) rebuilds half of each clover matrix from
    the other half using an identity (`A(i,i) + A(i+3,i+3)` equal to a fixed constant, and the
    two chirality sub-blocks' off-diagonals being exact negatives of each other). That identity
    holds exactly for the standard linear clover term but not for the exponentiated one beyond
    leading order in the clover coefficient, so with the exponential term it silently produces a
    wrong clover matrix.
  - **Dynamic without reconstruct** gives a wrong clover term for the linear action too.
    quda_laph has QUDA compute the clover term on the GPU (`loadCloverQuda(NULL, NULL, ...)`
    → `createCloverQuda`), which ends with `cloverInvert(clover, Reconstruct())`. With
    reconstruct off, that call stores the full inverse. With dynamic clover there is no separate
    inverse field, so the inverse goes into the clover term's own storage, and the dslash then
    inverts it again on the fly. As a result, `A` and `A⁻¹` are used in each other's places.
    Upstream QUDA `develop` has the same code. This was found by reading the source, not
    reproduced in a run.

  Only pass `--clover-dynamic --clover-reconstruct` (QUDA's own upstream defaults) for builds
  that will exclusively run the linear clover term.
- `ccmake_compat` is a rougher, less mature branch than `develop`, and its own
  `CMakeLists.txt` has several real bugs that switching to interactive `ccmake` wouldn't fix
  either (`ccmake` only edits the same cache variables `build-quda-laph.sh` already passes
  with `-D`). `build-quda-laph.sh`'s `ccmake_compat` case works around all of them without
  touching the cloned source, so they survive a fresh `clone_ref` on every run:
  - Neither `tests/CMakeLists.txt`'s targets nor the `QudaLaph` static library link
    `OpenMP::OpenMP_CXX` (only the main `quda_laph` executable does) — undefined reference to
    `omp_get_max_threads` at link time. Worked around with global `-fopenmp` compile/link
    cache flags.
  - `source/CMakeLists.txt` pulls in its `Field/`, `Quarks/`, etc. source subdirectories
    *before* it sets `USE_OPENBLAS` and the BLAS include path later in that same file; CMake
    directory properties only propagate to subdirectories added *after* the property is set,
    so the library's own sources never see either — undeclared `cblas_*` errors independent of
    which BLAS library is configured. Worked around with global `-DUSE_OPENBLAS -I<blas_inc>`
    compile flags.
  - `BLAS_INC`/`BLAS_LIB` point at FlexiBLAS, not a raw OpenBLAS module: the only OpenBLAS
    module on JURECA turned out to be an ILP64 build exposing `64_`-suffixed symbol names
    that quda_laph's plain, unsuffixed calls can't match. FlexiBLAS presents a stable,
    standard (unsuffixed) API regardless of its backend, so it's the correct choice here.
  - 11 of the 17 test executables are skipped via an explicit `cmake --build --target` list
    (configure still registers all 17; only the working 6 plus the main `quda_laph` executable
    are ever compiled) rather than patched, because each is broken for a different, genuine
    reason rather than a build-configuration mistake: 8 call one of `colorCrossQudaV()`,
    `colorContractQudaV()`, or `innerProductQudaV()`, none of which exist in mainline
    `lattice/quda` — only some LapH-specific QUDA fork this workspace doesn't have access to;
    `TestBatchGEMM` passes a `QudaBLASParam` by value to `blasGEMMQuda()`, which wants a
    pointer — an isolated signature-mismatch bug in that one test file; `TestMesonContract`
    and `TestBaryonContract` call `cblas_zdotu`, a non-standard, function-return-style OpenBLAS
    extension (not the standard `cblas_zdotu_sub`) that FlexiBLAS's real header doesn't
    declare.
  - It has zero `install()` rules anywhere, and `CMAKE_INSTALL_PREFIX` is hardcoded to `"."`
    via a plain `set()` — `cmake --install` is a silent no-op on this branch.
    `build-quda-laph.sh` copies the known build outputs into `install/quda_laph/{bin,lib}`
    itself instead.

  A future branch hitting the same class of issues should extend the `laph_build_targets`/
  `laph_install_mode` variables in `build-quda-laph.sh`'s case statement, not just the
  `-D` flags in `laph_cmake_args`.

## License

Distributed under the GNU General Public License v3.0 — see [LICENSE](LICENSE).

## Acknowledgments

Development of these build scripts was accelerated with the assistance of
[Anthropic's Claude](https://www.anthropic.com/claude), used as a coding aid for drafting,
debugging, and refining the automation in this repository.

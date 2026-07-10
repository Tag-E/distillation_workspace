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

## Contents

- [Repository layout](#repository-layout)
- [Requirements](#requirements)
- [Getting started](#getting-started)
  - [1. Clone the repository](#1-clone-the-repository)
  - [2. Make sure the scripts are executable](#2-make-sure-the-scripts-are-executable)
  - [3. Build QUDA](#3-build-quda)
  - [4. Build quda_laph](#4-build-quda_laph)
- [Cleaning up](#cleaning-up)
- [Configuration](#configuration)
- [Notes and caveats](#notes-and-caveats)
- [License](#license)
- [Acknowledgments](#acknowledgments)

## Repository layout

Each package is built independently, under its own directory, with an identical internal
structure:

```
distillation_workspace/
├── quda-build/
│   ├── build-quda.sh          # clone, configure, build, install QUDA
│   ├── clean-quda.sh          # wipe QUDA's source/build/install/tuning-cache
│   └── aux_scripts/
│       ├── config.sh          # directory layout, sourced by the scripts above
│       └── setup_env.sh       # modules, compilers, cmake flags for JURECA
│
└── quda-laph-build/
    ├── build-quda-laph.sh     # clone, configure, build, install quda_laph
    ├── clean-quda-laph.sh     # wipe quda_laph's source/build/install
    └── aux_scripts/
        ├── config.sh          # directory layout, sourced by the scripts above
        └── setup_env.sh       # modules, compilers, cmake flags for JURECA
```

Only these scripts are version-controlled. Running them creates `source/`, `build/`, and
`install/` subdirectories (plus QUDA's `quda_resources/` autotuning cache) in each package
directory; those are generated artifacts and are git-ignored.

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

This clones QUDA's `develop` branch, configures it for JURECA's A100s
(`QUDA_MPI=ON`, `QUDA_INTERFACE_QDP=ON`, `QUDA_DIRAC_WILSON/CLOVER/LAPLACE=ON`, ...),
builds it, and installs it to `quda-build/install/quda`. If a previous build is found,
the script offers to clean it first rather than building on top of it.

### 4. Build quda_laph

```bash
cd ../quda-laph-build
./build-quda-laph.sh
```

This clones quda_laph's `develop` branch and links it against the QUDA install produced in
step 3. If that install isn't found, the script offers to build QUDA for you on the spot
(equivalent to step 3) before continuing — so steps 3 and 4 can also be run as a single
uninterrupted pass from a clean checkout.

## Cleaning up

```bash
./quda-build/clean-quda.sh             # removes QUDA's source, build, install, tuning cache
./quda-laph-build/clean-quda-laph.sh   # removes quda_laph's source, build, install
```

Both scripts ask for confirmation before deleting anything, list exactly what will be
removed, and are safe to re-run (missing paths are simply skipped). The `--yes` flag they
accept is used internally by the build scripts when you agree to rebuild over an existing
checkout; you generally won't need to pass it yourself.

## Configuration

- **`aux_scripts/setup_env.sh`** (per package) is the single place holding everything
  machine- or hardware-specific: modules to load, `CC`/`CXX`/`CMAKE`, GPU architecture, and
  any extra cmake flags. Edit this file to target a different cluster or GPU.
- **`aux_scripts/config.sh`** (per package) defines the on-disk layout (`source/`, `build/`,
  `install/`) relative to the package directory and wires in `setup_env.sh`; it isn't meant
  to be edited for day-to-day use.
- `quda-laph-build`'s `config.sh` additionally points at the sibling `quda-build/install/quda`
  tree and reuses its `QUDA_RESOURCE_PATH` autotuning cache, since that cache belongs to the
  QUDA library itself rather than to quda_laph.

## Notes and caveats

- quda_laph's upstream `source/CMakeLists.txt` hardcodes `CMAKE_CXX_STANDARD 17`, but the
  QUDA `develop` headers it includes now rely on C++20 concepts. `build-quda-laph.sh`
  patches this to C++20 automatically right after cloning, so no manual intervention is
  needed — this is checked/re-applied on every fresh build.
- Both `build-*.sh` scripts run under `set -euo pipefail` and refuse to build over an
  existing checkout without explicit confirmation, to avoid silently corrupting a working
  install.
- The QUDA install must have `QUDA_MPI=ON` and `QUDA_INTERFACE_QDP=ON` for quda_laph to link
  against it; this is already the default in `build-quda.sh`.

## License

Distributed under the GNU General Public License v3.0 — see [LICENSE](LICENSE).

## Acknowledgments

Development of these build scripts was accelerated with the assistance of
[Anthropic's Claude](https://www.anthropic.com/claude), used as a coding aid for drafting,
debugging, and refining the automation in this repository.

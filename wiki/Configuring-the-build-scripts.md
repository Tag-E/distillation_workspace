Everything specific to the machine, the hardware or the versions is kept in a few small files, so that
the build scripts themselves never need editing for day-to-day use.

| File (per package, under `quda-build/` and `quda-laph-build/`) | Holds | Edit it to… |
| --- | --- | --- |
| `aux_scripts/setup_env.sh` | modules, compilers, GPU architecture, extra CMake flags, runtime variables | target another cluster or GPU, add CMake flags |
| `aux_scripts/versions.sh` | allow-listed remotes, branches and known-good commits | add a branch, pin a new commit, register a fork |
| `aux_scripts/config.sh` | the directory layout; sources the two files above and `common/lib.sh` | (not meant to be edited) |
| `common/lib.sh` (shared, top level) | fetching, copying, the build guard and the build log | (see [Adding a new external library](https://github.com/Tag-E/distillation_workspace/wiki/Adding-a-new-external-library)) |

## `setup_env.sh`: modules, compilers and flags

Both packages start from a clean module state, `module --force purge`, then load `Stages/2026 GCC/14.3.0`,
`CMake`, `CUDA`, `OpenMPI`, `MPI-settings/CUDA`, `HDF5` and `FlexiBLAS` (and `Ruby/3.4.7` for QUDA), and print
`module list`. Then they export:

| Variable | QUDA | quda_laph | Meaning |
| --- | --- | --- | --- |
| `CC`, `CXX` | `mpicc`, `mpicxx` | `mpicc`, `mpicxx` | compilers (the MPI wrappers) |
| `CMAKE` | `cmake` | `cmake` | the CMake executable |
| `CMAKE_EXTRA_FLAGS` | `-DCMAKE_EXPORT_COMPILE_COMMANDS=1` | `-DCMAKE_EXPORT_COMPILE_COMMANDS=1` | appended to the configure command, after the script's own flags |
| `CMAKE_MAKE_FLAGS` | `--parallel $(nproc)` | `--parallel $(nproc)` | appended to `cmake --build` |
| `GPU_ARCH` | `sm_80` | | QUDA's GPU architecture (A100) |
| `ARCH` | | `PARALLEL` | quda_laph with MPI (`SERIAL` without) |
| `HOSTCBLAS` | | `OPENBLAS` | the CBLAS interface quda_laph uses; FlexiBLAS provides it |
| `GENPERAMB_CONTRACT` | | `CUBLAS` | where the generalized perambulators are contracted, `HOST` (CPU) or `CUBLAS` (GPU); the default of `--genperamb-contract`, passed only to a source that has the option (see [Building quda_laph](https://github.com/Tag-E/distillation_workspace/wiki/Building-quda_laph#the-contraction-of-the-generalized-perambulators)) |
| `GPUTOOLKIT_DIR` | | from `CUDA_HOME`, `CUDA_ROOT` or `EBROOTCUDA` | CUDA toolkit root; the script stops if none is set |
| `CBLAS_LIB`, `CBLAS_INC` | | `<FlexiBLAS root>/lib/libflexiblas.so`, `<FlexiBLAS root>/include` | the BLAS library, from `EBROOTFLEXIBLAS`; the script stops if it is not set |
| `QUDA_RESOURCE_PATH` | `quda-build/quda_resources` | `quda-build/quda_resources` | QUDA's autotuning cache, shared by both |
| `QUDA_TUNE_VERSION_CHECK` | `0` | `0` | let QUDA use a cache written by another QUDA version |

These variables are **set unconditionally**: a value exported in your own shell is overwritten. To change one,
edit the file. `CMAKE_EXTRA_FLAGS` and `CMAKE_MAKE_FLAGS` are split at spaces, so their values cannot contain
spaces.

FlexiBLAS is used on purpose rather than the OpenBLAS module: on JURECA, the only OpenBLAS module is an ILP64
build whose symbols carry a `64_` suffix, which quda_laph's plain `cblas_*` calls cannot match. FlexiBLAS offers
the standard, unsuffixed interface whatever its backend.

### Adding CMake flags

QUDA's `-D` flags are written out in `build-quda.sh` (see
[Building QUDA](https://github.com/Tag-E/distillation_workspace/wiki/Building-QUDA#cmake-configuration)), quda_laph's in `build-quda-laph.sh` (common flags, plus
one set per branch). To add or override a flag without touching the scripts, append it to `CMAKE_EXTRA_FLAGS`: it
comes after the script's own flags, and for a variable given twice CMake keeps the last value. The
[build log](https://github.com/Tag-E/distillation_workspace/wiki/Build-configuration-logs) shows the final command.

### Targeting another GPU

Set `GPU_ARCH` in `quda-build/aux_scripts/setup_env.sh` (e.g. `sm_90` for H100), check that the module stage
offers a suitable CUDA, then rebuild QUDA and quda_laph. On another cluster, the module names in both
`setup_env.sh` files are the place to start.

### The environment of running jobs

The generated SLURM scripts source `quda-laph-build/aux_scripts/config.sh` when the job **starts**, and with it
`quda-laph-build/aux_scripts/setup_env.sh`. Jobs therefore run with the same modules and `QUDA_RESOURCE_PATH` as
the build. An edit of that `setup_env.sh` also changes the environment of jobs that are already queued but have
not started yet.

## `versions.sh`: remotes, branches and known-good commits

| Variable (QUDA / quda_laph) | Content |
| --- | --- |
| `QUDA_REMOTES` / `QUDA_LAPH_REMOTES` | named repository URLs; `upstream` is the official repository |
| `QUDA_BRANCHES` / `QUDA_LAPH_BRANCHES` | the allow-listed branches: QUDA `develop`; quda_laph `develop`, `ccmake_compat` |
| `QUDA_BRANCH_ORDER` / `QUDA_LAPH_BRANCH_ORDER` | the order of the branches in the `--interactive` menu |
| `QUDA_KNOWN_GOOD` / `QUDA_LAPH_KNOWN_GOOD` | the pinned commit of each branch, used by `--commit known-good` and shown as "(stable)" in the menu |
| `*_DEFAULT_REMOTE`, `*_DEFAULT_BRANCH`, `*_DEFAULT_COMMIT` | what a build without options uses: `upstream`, `develop`, `known-good` |

`--list` prints the remotes, branches and pins.

### Pinning a new known-good commit

Build the commit with `--commit <full SHA>` (or `--commit latest`, then read the commit from the build log), test
it, then put its full SHA into `*_KNOWN_GOOD` for the branch. From then on, a build without options uses it.

### Adding a branch

Add it to `*_BRANCHES` and `*_BRANCH_ORDER`, and optionally a pin to `*_KNOWN_GOOD`.

For quda_laph this is not enough: **every** branch name also needs an entry in the per-branch `case` block of
`build-quda-laph.sh`, which selects the CMake project root, flags, targets and install mode. A name without an
entry stops with `No CMake configuration mapping known for branch '…'`, even if its build system is identical to
`develop`'s. See [quda_laph branches](https://github.com/Tag-E/distillation_workspace/wiki/quda_laph-branches#adding-a-branch).

### Registering a fork

Add the URL to `*_REMOTES` under a name of your choice. No option selects a remote by name: the scripts always
fetch from `*_DEFAULT_REMOTE`. So either set that variable to the fork's name, or skip the registration and pass
the URL with `--repo-url` (see [Choosing a branch, commit, or fork](https://github.com/Tag-E/distillation_workspace/wiki/Choosing-a-branch-commit-or-fork#a-fork)).

## `config.sh`: the directory layout

`config.sh` defines `BASE_DIR` (the package directory, found from the location of the file, so the checkout can be
moved anywhere), `SOURCE_DIR`, `BUILD_DIR` and `INSTALL_DIR` (and, for QUDA, `RESOURCE_DIR`), creates them,
and sources `setup_env.sh`, `versions.sh` and `common/lib.sh`. quda_laph's `config.sh` also defines
`QUDA_BASE_DIR`, `QUDA_INSTALL_DIR` and `QUDA_RESOURCE_DIR`, which point into `quda-build/`: the autotuning cache
belongs to the QUDA library, not to quda_laph, so it is shared rather than duplicated.

Sourcing `config.sh` has side effects: the module commands and the directory creation. They happen for every
script, including `--help`, `--list` and the clean scripts, so these too only work where the `module` command
exists.

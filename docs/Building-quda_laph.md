# Building quda_laph

`quda-laph-build/build-quda-laph.sh` fetches, configures, builds and installs
[quda_laph](https://github.com/cosmon-collaboration/quda_laph), linked against the QUDA install of
`quda-build/` (see [Building QUDA](Building-QUDA.md)). It can be run from any directory:

```bash
./quda-laph-build/build-quda-laph.sh                          # develop at its known-good commit: the default
./quda-laph-build/build-quda-laph.sh --branch ccmake_compat   # the other allow-listed branch
```

The `quda-laph-run/` job tools use the executable it installs,
`quda-laph-build/install/quda_laph/bin/quda_laph`.

## What the script does

1. **Sets up the environment.** It sources `quda-laph-build/aux_scripts/config.sh`, which defines the directory
   layout, points at the QUDA install (`quda-build/install/quda`) and at QUDA's autotuning cache
   (`quda-build/quda_resources/`, created if missing), and sources
   - `aux_scripts/setup_env.sh`: `module --force purge`, the same modules as for QUDA except `Ruby`, the
     compilers, `ARCH=PARALLEL` (an MPI build), `HOSTCBLAS=OPENBLAS`, the CUDA toolkit root (`GPUTOOLKIT_DIR`, from
     `CUDA_HOME`, `CUDA_ROOT` or `EBROOTCUDA`) and the BLAS library (`CBLAS_LIB`, `CBLAS_INC`, from the FlexiBLAS
     module);
   - `aux_scripts/versions.sh` and `common/lib.sh`, as for QUDA.
2. **Reads and checks the options** (table below). The branch must be `develop` or `ccmake_compat`, also with
   `--repo-path`, where it names the build layout of the local copy.
3. **Checks that QUDA is installed.** If `quda-build/install/quda` does not exist, it asks
   `Build QUDA now via …/build-quda.sh? [y/N]`. Answering `y` runs `build-quda.sh` with its default options and
   continues with quda_laph afterwards; any other answer stops the script. Only the existence of the directory is
   checked, not that the QUDA build in it succeeded.
4. **Starts the build configuration log**, `quda-laph-build/compile.log` (see
   [Build configuration logs](Build-configuration-logs.md)).
5. **Guards an existing build.** If `source/quda_laph`, `build/quda_laph` or `install/quda_laph` exists, it asks
   before running `clean-quda-laph.sh --yes`, which removes `source/`, `build/` and `install/` of
   `quda-laph-build/`. QUDA is not touched.
6. **Fetches the source** into `quda-laph-build/source/quda_laph` (a shallow fetch of one ref), or copies
   `--repo-path`.
7. **Selects the CMake configuration of the branch** (below). An unknown branch name stops the script here, with
   `No CMake configuration mapping known for branch '…'`.
8. **Patches the C++ standard** if needed: `develop`'s `CMakeLists.txt` hardcodes C++17, but the QUDA headers it
   includes need C++20 (see [quda_laph branches](quda_laph-branches.md#the-c20-patch)).
9. **Configures, builds and installs.**

## Options

| Option | Argument | Default | Effect |
| --- | --- | --- | --- |
| `--branch` | `develop` or `ccmake_compat` | `develop` | The branch to build, and the CMake configuration to use. With `--repo-path`, only the build layout of the local copy. |
| `--commit` | `known-good`, `latest` or a commit SHA | `known-good` | As for QUDA. Ignored with `--repo-path`. |
| `--repo-url` | URL | the `upstream` remote | Fetch from this repository (a fork) instead. Skips the branch allow-list, but the branch must still be one of the two above (step 7). |
| `--repo-path` | directory | none | Copy this local directory instead of fetching. Cannot be combined with `--repo-url`. |
| `-i`, `--interactive` | none | off | Choose what to build from a menu. |
| `--list` | none | | Print the allow-listed remotes, branches and known-good commits, and exit. |
| `-h`, `--help` | none | | Print the usage, and exit. |

See [Choosing a branch, commit, or fork](Choosing-a-branch-commit-or-fork.md) for examples, and for
[private branches that add tasks](Choosing-a-branch-commit-or-fork.md#building-a-private-branch-that-adds-tasks).

## The two build layouts

quda_laph's `develop` and `ccmake_compat` branches are different CMake projects, so `build-quda-laph.sh` has one
`case` entry for each. [quda_laph branches](quda_laph-branches.md) explains the differences in detail.

| | `develop` | `ccmake_compat` |
| --- | --- | --- |
| CMake project root | `source/quda_laph/source` | `source/quda_laph` |
| Branch-specific flags | `ARCH=PARALLEL`, `CBLAS_LIB=<path of libflexiblas.so>`, `CBLAS_INC` | `PARALLEL_BUILD=ON`, `BLAS_LIB=<directory of libflexiblas.so>`, `BLAS_INC`, plus `-fopenmp -DUSE_OPENBLAS -I<blas include>` in `CMAKE_CXX_FLAGS`/`CMAKE_C_FLAGS` and `-fopenmp` in `CMAKE_EXE_LINKER_FLAGS` |
| What is built | everything (the default `all` target) | `quda_laph` and 6 of the 17 test programs |
| How it is installed | `cmake --install .` | copied by the script: `bin/quda_laph`, `bin/tests/<test>`, `lib/libQudaLaph.a` |
| quda_laph tasks for the job tools | `perams`, `checks`, `merge` jobs | `perams` jobs only |

The flags common to both are `CMAKE_C_COMPILER`/`CMAKE_CXX_COMPILER` (the MPI wrappers),
`CMAKE_INSTALL_PREFIX=install/quda_laph`, `CMAKE_CXX_STANDARD=20`, `HOSTCBLAS=OPENBLAS`,
`QUDA_DIR=quda-build/install/quda`, `GPUTOOLKIT_DIR` and `CMAKE_BUILD_TYPE=RELEASE`, followed by
`$CMAKE_EXTRA_FLAGS`. The build log records the full commands.

**Which branch to build.** `develop` (the default) is needed for `checks` and `merge` jobs, and the job tools
write a slightly richer input for it. `gen_perams` jobs need a private branch based on `develop` (see
[Generalized perambulators](Generalized-perambulators.md#which-quda_laph-builds-can-run-them)). The job tools
find out which layout is installed by probing the binary, see
[Build variant detection](Build-variant-detection.md).

## Directory layout

| Path (under `quda-laph-build/`) | Content |
| --- | --- |
| `source/quda_laph` | the fetched (or copied) source; the C++20 patch is applied here |
| `build/quda_laph` | the CMake build tree |
| `install/quda_laph/bin/quda_laph` | the executable the job tools use |
| `compile.log`, `compile_logs/` | the [build configuration logs](Build-configuration-logs.md) |

The SLURM scripts of the jobs source `quda-laph-build/aux_scripts/config.sh` when they start, so they run with
the same modules and environment as the build (see
[Configuring the build scripts](Configuring-the-build-scripts.md#the-environment-of-running-jobs)).

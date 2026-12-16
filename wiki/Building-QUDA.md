`quda-build/build-quda.sh` fetches, configures, builds and installs [QUDA](https://github.com/lattice/quda) for
JURECA's A100 GPUs, with the options quda_laph needs. It can be run from any directory:

```bash
./quda-build/build-quda.sh                 # develop at its known-good commit: the default
./quda-build/build-quda.sh --help          # usage
```

## What the script does

1. **Sets up the environment.** It sources `quda-build/aux_scripts/config.sh`, which defines the directory layout
   (below), creates its directories, and sources
   - `aux_scripts/setup_env.sh`: `module --force purge`, then the toolchain modules, the compilers
     (`CC=mpicc`, `CXX=mpicxx`), the GPU architecture (`GPU_ARCH=sm_80`) and the CMake flags;
   - `aux_scripts/versions.sh`: the allow-listed remotes, branches and known-good commits;
   - `common/lib.sh`: the helpers shared by all packages (fetching, the build guard, the build log).
2. **Reads and checks the options** (table below). Every check runs before anything is deleted or downloaded:
   an unknown branch, a bad `--commit` value, `--repo-path` together with `--repo-url`, or `--clover-reconstruct`
   without `--clover-dynamic` stop the script at once.
3. **Warns about the clover options** if `--clover-dynamic` or `--clover-reconstruct` was given (see
   [Clover term build options](https://github.com/Tag-E/distillation_workspace/wiki/Clover-term-build-options)).
4. **Starts the build configuration log**, `quda-build/compile.log` (see
   [Build configuration logs](https://github.com/Tag-E/distillation_workspace/wiki/Build-configuration-logs)).
5. **Guards an existing build.** If `source/quda`, `build/quda` or `install/quda` exists, the script lists them
   and asks `Run clean-quda.sh to remove it and continue? [y/N]`. Answering `y` runs `clean-quda.sh --yes`,
   which removes `source/`, `build/`, `install/` **and the autotuning cache `quda_resources/`** (see
   [Cleaning up](https://github.com/Tag-E/distillation_workspace/wiki/Cleaning-up)). Any other answer stops the script, so it never builds on top of an old tree.
6. **Fetches the source** into `quda-build/source/quda`: a shallow fetch (`--depth 1`) of exactly one ref,
   checked out as a detached `HEAD`, or a copy of a local directory with `--repo-path`. The resolved commit goes
   into the log.
7. **Configures, builds and installs** with CMake (flags below): `cmake --build . --parallel $(nproc)`, then
   `cmake --install .` into `quda-build/install/quda`.
8. **Repeats the clover warning**, if there was one: by then it has scrolled out of view behind the compiler
   output.

The script runs under `set -euo pipefail`: any failing command stops it, and the build log records the failure
and its exit code.

## Options

| Option | Argument | Default | Effect |
| --- | --- | --- | --- |
| `--branch` | branch name | `develop` | The branch to build. It must be allow-listed in `versions.sh` (only `develop` for QUDA), unless `--repo-url` is given. Ignored with `--repo-path`. |
| `--commit` | `known-good`, `latest` or a commit SHA | `known-good` | `known-good`: the commit pinned for the branch in `versions.sh`. `latest`: the tip of the branch. A full 40-character SHA: that commit (an abbreviated SHA is refused). Ignored with `--repo-path`. |
| `--repo-url` | URL | the `upstream` remote | Fetch from this repository (a fork) instead. Skips the branch allow-list. |
| `--repo-path` | directory | none | Copy this local directory instead of fetching. Cannot be combined with `--repo-url`. |
| `-i`, `--interactive` | none | off | Choose what to build from a menu. |
| `--clover-dynamic` | none | off | Build with `QUDA_CLOVER_DYNAMIC=ON`. |
| `--clover-reconstruct` | none | off | Build with `QUDA_CLOVER_RECONSTRUCT=ON`; only together with `--clover-dynamic`. |
| `--list` | none | | Print the allow-listed remotes, branches and known-good commits, and exit. |
| `-h`, `--help` | none | | Print the usage, and exit. |

The options are read in order, and `--list` and `--help` exit as soon as they are read. An option that needs an
argument but has none (e.g. a trailing `--branch`) stops the script with `$2: unbound variable`.
[Choosing a branch, commit, or fork](https://github.com/Tag-E/distillation_workspace/wiki/Choosing-a-branch-commit-or-fork) explains `--branch`, `--commit`,
`--interactive`, `--repo-url` and `--repo-path` with examples.

## CMake configuration

The flags are written out in `build-quda.sh` (the `cmake_args` array), followed by `$CMAKE_EXTRA_FLAGS` from
`setup_env.sh` (`-DCMAKE_EXPORT_COMPILE_COMMANDS=1` by default). The build log records the full command.

| Group | Flags | Why |
| --- | --- | --- |
| Toolchain | `CMAKE_C_COMPILER=mpicc`, `CMAKE_CXX_COMPILER=mpicxx`, `CMAKE_CXX_STANDARD=20`, `CMAKE_CXX_EXTENSIONS=OFF`, `QUDA_GPU_ARCH=sm_80` | MPI compiler wrappers of the loaded OpenMPI, C++20 (quda_laph is built as C++20 too), the A100 architecture |
| Dirac operators | `QUDA_DIRAC_DEFAULT_OFF=ON`, then `QUDA_DIRAC_WILSON=ON`, `QUDA_DIRAC_CLOVER=ON`, `QUDA_DIRAC_LAPLACE=ON`; `CLOVER_HASENBUSCH`, `DOMAIN_WALL`, `STAGGERED`, `TWISTED_MASS`, `TWISTED_CLOVER` all `OFF`; `QUDA_MDW_FUSED_LS_LIST="8,12,16,20"` | Only the operators quda_laph uses are compiled: Wilson-clover quarks and the Laplace operator. This keeps the build time down. |
| Clover storage | `QUDA_CLOVER_DYNAMIC=OFF`, `QUDA_CLOVER_RECONSTRUCT=OFF` (or `ON` with the two options above) | Needed for the exponential clover term, which also needs a QUDA that implements it (not upstream QUDA): see [Clover term build options](https://github.com/Tag-E/distillation_workspace/wiki/Clover-term-build-options) |
| Interfaces | `QUDA_INTERFACE_QDP=ON`; `QDPJIT`, `INTERFACE_QDPJIT`, `INTERFACE_MILC`, `INTERFACE_CPS`, `INTERFACE_TIFR` all `OFF` | quda_laph cannot link against a QUDA built without `QUDA_INTERFACE_QDP=ON` |
| Parallelism | `QUDA_MPI=ON`, `QUDA_QMP=OFF`, `QUDA_OPENMP=ON`, `QUDA_NVSHMEM=OFF` | quda_laph runs one MPI rank per GPU, and cannot link against a QUDA built without `QUDA_MPI=ON` |
| Solvers | `QUDA_MULTIGRID=ON`, `QUDA_MAX_MULTI_BLAS_N=9` | Multigrid, for the `GCR_MULTIGRID` inverter of the perambulator tasks |
| External libraries | `QUDA_DOWNLOAD_EIGEN=ON`, `QUDA_EIGEN_VERSION=3.4.0`, `QUDA_DOWNLOAD_USQCD=OFF`, `QUDA_QIO=OFF` | Eigen is downloaded during the configuration |
| Build | `CMAKE_BUILD_TYPE=RELEASE`, `BUILD_SHARED_LIBS=ON`, `QUDA_BUILD_SHAREDLIB=ON`, `QUDA_BUILD_ALL_TESTS=ON`, `QUDA_CTEST_DISABLE_BENCHMARKS=OFF`, `QUDA_BACKWARDS=ON` | An optimized, shared library, with QUDA's own tests |

To change a flag, edit `cmake_args` in `build-quda.sh`, or add `-D…` to `CMAKE_EXTRA_FLAGS` in
`setup_env.sh`: those come after the script's own flags, and for a variable given twice CMake keeps the last
value. See [Configuring the build scripts](https://github.com/Tag-E/distillation_workspace/wiki/Configuring-the-build-scripts).

## Directory layout

| Path (under `quda-build/`) | Content |
| --- | --- |
| `source/quda` | the fetched (or copied) QUDA source |
| `build/quda` | the CMake build tree |
| `install/quda` | the installed library and headers, which quda_laph links against |
| `quda_resources/` | QUDA's autotuning cache (`QUDA_RESOURCE_PATH`) |
| `compile.log`, `compile_logs/` | the [build configuration logs](https://github.com/Tag-E/distillation_workspace/wiki/Build-configuration-logs) |

All of these are generated and git-ignored.

**The autotuning cache.** QUDA tunes the launch parameters of its GPU kernels the first time it runs them and
stores the results in `quda_resources/`. Both the QUDA build and every quda_laph job point `QUDA_RESOURCE_PATH`
at this one directory, so later jobs start with tuned kernels. `QUDA_TUNE_VERSION_CHECK=0` lets QUDA use a cache
that a different QUDA version wrote. Rebuilding QUDA through the clean-up prompt deletes the cache, and the next
jobs tune again (they run slower until they have).

## Rebuilding

Run the script again: it finds the previous build and asks before removing it. After rebuilding QUDA, rebuild
quda_laph too. quda_laph is linked against the shared library in `install/quda`, so the two should come from the
same QUDA build. Until QUDA is rebuilt after a [clean](https://github.com/Tag-E/distillation_workspace/wiki/Cleaning-up), the installed quda_laph cannot run.

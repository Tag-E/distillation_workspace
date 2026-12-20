`quda-laph-build/build-quda-laph.sh` fetches, configures, builds and installs quda_laph, linked against the QUDA
install of `quda-build/` (see [Building QUDA](https://github.com/Tag-E/distillation_workspace/wiki/Building-QUDA)).
The workspace supports one quda_laph: the fork [Tag-E/quda_laph](https://github.com/Tag-E/quda_laph), branch
`gen-peramb` (generalized perambulators, all output in HDF5). The script can be run from any directory:

```bash
./quda-laph-build/build-quda-laph.sh                                   # the known-good commit: the default
./quda-laph-build/build-quda-laph.sh --commit latest                   # the newest commit of gen-peramb
./quda-laph-build/build-quda-laph.sh --repo-path /path/to/quda_laph    # a local checkout of the fork
```

The `quda-laph-run/` job tools use the executable it installs,
`quda-laph-build/install/quda_laph/bin/quda_laph`.

## What the script does

1. **Sets up the environment.** It sources `quda-laph-build/aux_scripts/config.sh`, which defines the directory
   layout, points at the QUDA install (`quda-build/install/quda`) and at QUDA's autotuning cache
   (`quda-build/quda_resources/`, created if missing), and sources
   - `aux_scripts/setup_env.sh`: `module --force purge`, the same modules as for QUDA, the
     compilers, `ARCH=PARALLEL` (an MPI build), `HOSTCBLAS=OPENBLAS`, `GENPERAMB_CONTRACT=CUBLAS` (see
     [below](#the-contraction-of-the-generalized-perambulators)), the CUDA toolkit root (`GPUTOOLKIT_DIR`, from
     `CUDA_HOME`, `CUDA_ROOT` or `EBROOTCUDA`) and the BLAS library (`CBLAS_LIB`, `CBLAS_INC`, from the FlexiBLAS
     module);
   - `aux_scripts/versions.sh` and `common/lib.sh`, as for QUDA.
2. **Reads and checks the options** (table below). The contraction (`--genperamb-contract`, or
   `GENPERAMB_CONTRACT` of `setup_env.sh` without it) must be exactly `HOST` or `CUBLAS`, and a `--commit` SHA must
   have all 40 characters.
3. **Checks that QUDA is installed.** If `quda-build/install/quda` does not exist, it asks
   `Build QUDA now via …/build-quda.sh? [y/N]`. Answering `y` runs `build-quda.sh` with its default options and
   continues with quda_laph afterwards; any other answer stops the script. Only the existence of the directory is
   checked, not that the QUDA build in it succeeded.
4. **Starts the build configuration log**, `quda-laph-build/compile.log` (see
   [Build configuration logs](https://github.com/Tag-E/distillation_workspace/wiki/Build-configuration-logs)).
5. **Guards an existing build.** If `source/quda_laph`, `build/quda_laph` or `install/quda_laph` exists, it asks
   before running `clean-quda-laph.sh --yes`, which removes `source/`, `build/` and `install/` of
   `quda-laph-build/`. QUDA is not touched.
6. **Fetches the source** into `quda-laph-build/source/quda_laph` (a shallow fetch of one commit of
   `https://github.com/Tag-E/quda_laph.git`), or copies `--repo-path`.
7. **Checks the version of the source.** Every source must be quda_laph commit `5deb7e3` or later: the script looks
   for the literal `default_ins_times`, which that commit introduced, in `source/`. An older source stops the script
   here, before CMake runs; the job tools would refuse its binary anyway (see
   [the minimum version](https://github.com/Tag-E/distillation_workspace/wiki/Build-variant-detection#the-minimum-version)).
8. **Checks the CMake project**, `source/quda_laph/source/CMakeLists.txt`: it must set `CMAKE_CXX_STANDARD 20`, which
   the installed QUDA headers need (the fork does since its commit `5abd064`), and have the option
   `GENPERAMB_CONTRACT` (since commit `305cc6c`). Either missing stops the script: the source changed in a way this
   script does not know.
9. **Configures, builds and installs**, with `-DGENPERAMB_CONTRACT=…` (see
   [below](#the-contraction-of-the-generalized-perambulators)). After the configuration, the build log records
   whether quda_laph can use the [exponentiated clover term](#the-exponentiated-clover-term). The fork's own configure
   step ends with a summary, `quda_laph configuration:`, of what it chose (QUDA, `ARCH`, the CBLAS library, the GPU
   toolkit, `GENPERAMB_CONTRACT`, the exponential clover term, OpenMP, the C++ standard, the build type); it is
   printed on the terminal only, not into the build log. The fork's
   [Building](https://github.com/Tag-E/quda_laph/wiki/Building) page documents its CMake options.

## Options

| Option | Argument | Default | Effect |
| --- | --- | --- | --- |
| `--commit` | `known-good`, `latest` or a full commit SHA | `known-good` | Which commit of `gen-peramb` to build: the tested commit of `versions.sh` (`QUDA_LAPH_KNOWN_GOOD`, "stable"), the newest commit of the branch, or a given commit of the fork. Ignored with `--repo-path`. |
| `--repo-path` | directory | none | Copy this local checkout of the fork instead of fetching. |
| `-i`, `--interactive` | none | off | Choose stable, latest or a local copy from a menu. |
| `--genperamb-contract` | `HOST` or `CUBLAS` | `GENPERAMB_CONTRACT` of `setup_env.sh`: `CUBLAS` | Where the generalized perambulators are contracted: on the CPU or on the GPU (see [below](#the-contraction-of-the-generalized-perambulators)). |
| `--list` | none | | Print the repository, the branch, the known-good commit and the oldest accepted commit, and exit. |
| `-h`, `--help` | none | | Print the usage, and exit. |

See [Choosing a branch, commit, or fork](https://github.com/Tag-E/distillation_workspace/wiki/Choosing-a-branch-commit-or-fork) for examples.

## The CMake configuration

The fork's CMake project is `source/quda_laph/source`. The script passes `CMAKE_C_COMPILER`/`CMAKE_CXX_COMPILER`
(the MPI wrappers), `CMAKE_INSTALL_PREFIX=install/quda_laph`, `CMAKE_CXX_STANDARD=20`, `HOSTCBLAS=OPENBLAS`,
`QUDA_DIR=quda-build/install/quda`, `GPUTOOLKIT_DIR`, `CMAKE_BUILD_TYPE=RELEASE`, `ARCH=PARALLEL`,
`CBLAS_LIB=<path of libflexiblas.so>`, `CBLAS_INC` and `GENPERAMB_CONTRACT`, followed by `$CMAKE_EXTRA_FLAGS`, then
builds everything (the default `all` target) and installs it with `cmake --install .`. The build log records the full
commands.

Upstream's branches `develop` and `ccmake_compat` were different CMake projects, with a layout each in this script,
until workspace commit `5f70b9d` (see [quda_laph branches](https://github.com/Tag-E/distillation_workspace/wiki/quda_laph-branches)).

## The contraction of the generalized perambulators

Commit `305cc6c` of the fork added the CMake option `GENPERAMB_CONTRACT`.
It says where the task `LAPH_GENER_PERAMBULATORS` (of [`gen_perams` jobs](https://github.com/Tag-E/distillation_workspace/wiki/Generalized-perambulators)) contracts
the sink leg with the source leg, the matrix products (zgemm) that are almost all of the task's floating-point work:

| Value | Where | What the build does |
| --- | --- | --- |
| `HOST` | on the CPU, with the host CBLAS (`cblas_zgemm` of FlexiBLAS) | no extra library: quda_laph's own default, the contraction of the earlier commits |
| `CUBLAS` | on the GPU, with cuBLAS | defines `USE_CUBLAS_CONTRACTION`, which compiles the GPU code in `gen_perambulator_gpu.cc`, and links `CUDA::cublas`, `CUDA::cudart_static` and `CUDA::cuda_driver` |

**The default of these scripts is `CUBLAS`**, set by `GENPERAMB_CONTRACT` in
`quda-laph-build/aux_scripts/setup_env.sh`: with the CPU contraction, JURECA's A100s sit idle for that part of the
task. `--genperamb-contract HOST` builds the CPU version instead, for one build:

```bash
./quda-laph-build/build-quda-laph.sh --repo-path /path/to/your/quda_laph-checkout --genperamb-contract HOST
```

- **Every accepted source has the option.** The script checks that the word `GENPERAMB_CONTRACT` is in the
  project's `CMakeLists.txt`, and stops otherwise, rather than pass an option that CMake would only warn about while
  the build log claimed a contraction that is not in the binary.
- **Nothing else is needed.** The `CUDA::` targets come from the CUDA toolkit that QUDA's CMake package already
  finds (`find_package(QUDA)` runs `find_dependency(CUDAToolkit)`), so neither another module, nor another flag,
  nor a rebuild of QUDA is needed. Only cuBLAS, the static CUDA runtime that QUDA uses too, and the CUDA driver are
  linked, never the shared CUDA runtime.
- **OpenMP is on from that commit, in both modes.** The commit also links `OpenMP::OpenMP_CXX`. Before, quda_laph
  was compiled here without `-fopenmp`: it links QUDA as a plain `-lquda`, so QUDA's OpenMP flags never reached it.
  So from now on `omp_threads` of the yaml (`OMP_NUM_THREADS` in the job) also sets the threads of quda_laph's own
  loops: the projection onto the Dirac matrices, in `HOST` builds the phase multiplication too, and the reordering
  of the gauge links from the order of the CLS (CERN) file into QDP's order when a configuration is read.
- **How to tell which one a build has.** The [build log](https://github.com/Tag-E/distillation_workspace/wiki/Build-configuration-logs) has a line
  `GENPERAMB_CONTRACT  : …`, and the flag in the CMake command; CMake itself prints `generalized perambulator
  contraction on the GPU with cuBLAS` (or `… on the host with CBLAS`); and the quda_laph log of a `gen_perams` job
  says `Generalized perambulator contraction on the GPU with cuBLAS (rank 0: device …)` or `… on the host CPU (host
  CBLAS zgemm)`, followed by a `Host threading:` line with the number of OpenMP threads.
- **The GPU results still have to be compared with the CPU ones.** The `CUBLAS` build runs on JURECA, and on
  8 December 2026 its contraction was much shorter, with a higher GPU usage, than with `HOST`. The fork's wiki page
  [gen_perambulator_gpu](https://github.com/Tag-E/quda_laph/wiki/gen_perambulator_gpu#origin) still lists the check
  of the numbers as not done: build with `HOST` and with
  `CUBLAS`, run the same small job in [testing mode](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml#testing-mode) with each, and compare the
  generalized perambulators. They should agree to about $`{10^{-12}}`$, not bit by bit, since the order of the sums
  differs. There is only one install directory, so keep the output of the first build's job before building the
  other.

## The exponentiated clover term

`exponential_clover: true` in the yaml (see
[The run_details yaml](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml#ensemble)) asks QUDA for the exponentiated clover term,
through the field `clover_exponential` of QUDA's `QudaInvertParam`. Only a QUDA that implements the term has that
field; upstream QUDA, which `build-quda.sh` builds by default, does not (see
[Clover term build options](https://github.com/Tag-E/distillation_workspace/wiki/Clover-term-build-options#which-quda)).

- **Since commit `94c6c4f` of `gen-peramb`, quda_laph builds against either QUDA.** Its configure step compiles a
  small test program against QUDA's `quda.h` and defines `HAVE_CLOVER_EXPONENTIAL` if the field is there. Without
  it, everything works with the usual, linear clover term, but a perambulator task (`perams`, `gen_perams`) whose
  action has `<ExponentialClover/>` stops when it sets up its solver. Before that commit (from `e97e4e8` on),
  `gen-peramb` only compiled against a QUDA with the field.
- **The build log says which one a build has**, in the line `Exponential clover  : …` of the section
  `Commands`: `yes (QUDA's QudaInvertParam has clover_exponential)` or `no (…)`. The script reads the answer of
  the test from the build folder's `CMakeCache.txt`.
- **`generate_jobs.py` refuses the jobs that would stop**: see
  [the exponential clover probe](https://github.com/Tag-E/distillation_workspace/wiki/Build-variant-detection#the-exponential-clover-probe).

## Directory layout

| Path (under `quda-laph-build/`) | Content |
| --- | --- |
| `source/quda_laph` | the fetched (or copied) source |
| `build/quda_laph` | the CMake build tree |
| `install/quda_laph/bin/quda_laph` | the executable the job tools use |
| `compile.log`, `compile_logs/` | the [build configuration logs](https://github.com/Tag-E/distillation_workspace/wiki/Build-configuration-logs) |

The SLURM scripts of the jobs source `quda-laph-build/aux_scripts/config.sh` when they start, so they run with
the same modules and environment as the build (see
[Configuring the build scripts](https://github.com/Tag-E/distillation_workspace/wiki/Configuring-the-build-scripts#the-environment-of-running-jobs)).

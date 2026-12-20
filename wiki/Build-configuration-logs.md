Every run of `build-quda.sh` or `build-quda-laph.sh` writes a plain-text log of what was built and how. Months
later, it answers "which commit, which modules, which CMake flags?" for any install.

## Where the logs are

Each run writes the same log to two files in the package directory (`quda-build/` or `quda-laph-build/`):

| File | Kept |
| --- | --- |
| `compile.log` | overwritten at every run: always the latest build attempt |
| `compile_logs/compile_<YYYYmmdd_HHMMSS>_<pid>.log` | one new file per run, never overwritten or pruned: the history of every build attempt in this checkout |

The two are written together (every line goes to both with one `tee`), so they never differ. Both are generated
and git-ignored, like `source/`, `build/` and `install/`. Unlike those, they sit outside them, so
[`clean-quda.sh` and `clean-quda-laph.sh`](https://github.com/Tag-E/distillation_workspace/wiki/Cleaning-up) never delete them: a clean is not supposed to erase the
record of what was built. Delete old files in `compile_logs/` by hand if you want to.

## What a log contains

The log holds metadata only. It never contains the compiler's or linker's own output, which can run into
hundreds of MB per build. If you need that too, redirect the script's output yourself:

```bash
./quda-build/build-quda.sh 2>&1 | tee full-output.log
```

The sections, in order:

| Section | Content |
| --- | --- |
| header | package, start time, host, user, and the exact command line (`$ ./build-quda.sh --branch …`) |
| `Repository` | repository URL, branch, commit selector (`known-good`, `latest` or a SHA) and the git ref it resolved to; with `--repo-path`, the local path instead |
| `Environment` | the output of `module list`, the relevant variables (below), and the commit actually checked out (`Resolved commit`, or `n/a` for a local copy without `.git`); for quda_laph also `Source check        : ok (5deb7e3 or later)`, or `too old (…)` for a source that is refused (see [Building quda_laph](https://github.com/Tag-E/distillation_workspace/wiki/Building-quda_laph#what-the-script-does)) |
| `Clover options` (QUDA) | `QUDA_CLOVER_DYNAMIC`, `QUDA_CLOVER_RECONSTRUCT`, and the warning if either is on (see [Clover term build options](https://github.com/Tag-E/distillation_workspace/wiki/Clover-term-build-options)) |
| `CMake configuration` (quda_laph) | CMake project root, the C++ standard the project sets (`20`), and the contraction of the generalized perambulators (`GENPERAMB_CONTRACT  : CUBLAS (from setup_env.sh)` or `… (from --genperamb-contract)`; see [Building quda_laph](https://github.com/Tag-E/distillation_workspace/wiki/Building-quda_laph#the-contraction-of-the-generalized-perambulators)). Logs of workspace commit `5f70b9d` and earlier call it `Per-branch CMake configuration`, with the install mode, the build targets and the C++20 patch |
| `Commands` | every command as it was run, shell-quoted: the CMake configuration with every `-D` flag, the build, the install; for quda_laph, between the configuration and the build, the line `Exponential clover  : yes (…)` or `no (…)`: whether the QUDA it is built against has the exponentiated clover term (see [Building quda_laph](https://github.com/Tag-E/distillation_workspace/wiki/Building-quda_laph#the-exponentiated-clover-term)) |
| `Installed to` | the install prefix |
| `Result` | end time, duration, and `success` or `failed (exit code N)` |

The variables in the `Environment` section are:

- for QUDA: `CC`, `CXX`, `CMAKE`, `GPU_ARCH`, `CMAKE_EXTRA_FLAGS`, `CMAKE_MAKE_FLAGS`, `BASE_DIR`, `SOURCE_DIR`,
  `BUILD_DIR`, `INSTALL_DIR`, `RESOURCE_DIR`;
- for quda_laph: `CC`, `CXX`, `CMAKE`, `CMAKE_EXTRA_FLAGS`, `CMAKE_MAKE_FLAGS`, `ARCH`, `HOSTCBLAS`, `CBLAS_LIB`,
  `CBLAS_INC`, `GPUTOOLKIT_DIR`, `GENPERAMB_CONTRACT` (the default of `setup_env.sh`; the value used is in the
  next section), `BASE_DIR`, `SOURCE_DIR`, `BUILD_DIR`, `INSTALL_DIR`, `QUDA_BASE_DIR`, `QUDA_INSTALL_DIR`,
  `QUDA_RESOURCE_DIR`.

## When logging starts

The log starts once the options have been read and checked and the branch, commit and repository are resolved.
For quda_laph, it also starts after the check for the QUDA install, so a QUDA build started from that prompt writes
its own log in `quda-build/`. Consequences:

- A command line that is rejected (unknown option, unknown branch, bad commit, …) writes no log.
- The clean-up prompt for an existing build comes after the start. Answering `N` there therefore also leaves a
  log, with `failed (exit code 1)`, and it replaces the previous `compile.log`. The earlier logs are still in
  `compile_logs/`.

## Failed and killed builds

The build scripts run under `set -euo pipefail`, so a failing CMake step stops them. Logging installs an `EXIT`
trap as it starts, so even then both files get a `Result` section with the failure and its exit code: the log
covers everything from its start to the end of the build.

A `SIGKILL` cannot be trapped. This happens, for example, when the out-of-memory killer ends the build, or when a
time limit kills the build and its shell. Every line is written to disk at once, so the log still holds
everything up to that moment, but it has no `Result` section.

## How it is implemented

The functions are in `common/lib.sh`: `init_compile_log` (opens both files and installs the trap),
`log_compile`, `log_compile_section`, `log_compile_vars`, `log_compile_modules`, `run_logged` (logs a command,
then runs it) and `finalize_compile_log` (the trap). A new package gets the same log by calling them (see
[Adding a new external library](https://github.com/Tag-E/distillation_workspace/wiki/Adding-a-new-external-library)). The run logs of the SLURM jobs follow the
same design (see [Run logs](https://github.com/Tag-E/distillation_workspace/wiki/Run-logs)).

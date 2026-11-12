# Cleaning up

Each build package has a clean script that removes everything its build script generated:

```bash
./quda-build/clean-quda.sh             # QUDA's source, build, install and autotuning cache
./quda-laph-build/clean-quda-laph.sh   # quda_laph's source, build and install
```

## What is removed

| Script | Removes | Keeps |
| --- | --- | --- |
| `clean-quda.sh` | `quda-build/source/`, `build/`, `install/` and `quda_resources/` (QUDA's autotuning cache) | `compile.log`, `compile_logs/` |
| `clean-quda-laph.sh` | `quda-laph-build/source/`, `build/` and `install/` | `compile.log`, `compile_logs/`, and everything in `quda-build/` |

Both scripts list exactly what they will remove and ask `Continue? [y/N]`. Only `y` or `Y` continues; any other
answer prints `Aborted.` and exits with status 1. They are safe to run again: paths that do not exist are
skipped.

`-y` or `--yes` as the **first** argument skips the question. The build scripts use it when you agree to
rebuild over an existing build, so you rarely need it yourself, except to clean without a terminal (in a batch
job, say). Other arguments are ignored, and there is no `--help`.

The clean scripts source the package's `config.sh` like the build scripts, so they also load the modules (and
need the `module` command of the cluster).

## Consequences to keep in mind

- **The autotuning cache is shared.** `quda-build/quda_resources/` is also used by every quda_laph job. After
  `clean-quda.sh`, the next jobs tune QUDA's kernels again and run slower until they have (see
  [Building QUDA](Building-QUDA.md#directory-layout)). The directory itself is recreated by the next build, and by
  every job, which sources `quda-laph-build/aux_scripts/config.sh`.
- **quda_laph needs QUDA.** quda_laph is linked against the shared QUDA library in `quda-build/install/quda`.
  After `clean-quda.sh`, the installed quda_laph cannot run until QUDA is rebuilt, and quda_laph should then be
  rebuilt as well.
- **The build logs stay.** Neither script deletes `compile.log` or `compile_logs/` (see
  [Build configuration logs](Build-configuration-logs.md)).

## Job files and outputs

No clean script touches what the job tools produce. Remove these by hand when you no longer need them:

| Path | Content |
| --- | --- |
| `quda-laph-run/jobs/` | the generated job folders (see [Generating jobs](Generating-jobs.md)) |
| `quda-laph-run/run_logs/` | the run logs of the submitted jobs (see [Run logs](Run-logs.md)) |
| `<paths.output_dir>/cfg<NNNN>/` | the run directories on scratch, with quda_laph's output files |
| the folders of the yaml's absolute paths, e.g. under `paths.homefolder` | the output files of absolute stubs, such as the eigenvectors and perambulators of [production runs](The-run_details-yaml.md#production-mode) |

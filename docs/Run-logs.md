# Run logs

Every SLURM job submitted from `quda-laph-run/` gets a plain-text log in `quda-laph-run/run_logs/`: who
submitted what, where it ran, how long it took, whether it succeeded, and SLURM's accounting of it. It is the
counterpart of the [build configuration logs](Build-configuration-logs.md) for jobs.

The run log is not the job's output. That is in the run directory (see
[Submitting jobs](Submitting-jobs.md#the-run-directory)): `<name>.out` is SLURM's output of the job script, and
`<name>.log` quda_laph's own output. The run log points to both.

## File names

Each log is named `time_<YYYYmmdd_HHMMSS>_jobid_<jobid>.log`, so the files sort by time and are easy to find by
job id. Unlike `compile.log`, there is no single "latest" file: every submission has its own job id, so every job
gets its own file, and (like `compile_logs/`) nothing is ever pruned. Delete old logs by hand.

On the compute node, the job finds its log by the job id. If several files carry the same job id (after SLURM's
job-id counter wrapped around, with old logs still there), it takes the newest.

## The three stages of a log

A log is written in up to three stages, split across the two machines a SLURM job involves.

### Stage 1: submission (login node)

`run_jobs.py` runs the job's `submit_job.sh`, reads the job id from its `JOBID=<id>` line, and writes the header
(from the template `jinja_templates/run_log_header.log.jinja`):

| Line | Content |
| --- | --- |
| `Run log:` | the job's name and job id |
| `Submitted` | the submission time |
| `Submitted from (login node)` | the host name |
| `User` | who submitted |
| `Yaml config` | the yaml the job was generated from |
| `Cfg`, `Job type` | the config number and the job type |
| `Cluster` | account and partition |
| `Run dir` | the run directory |
| `XML path`, `Script path` | the job's input XML and SLURM script in the run directory |
| `Out path (SBATCH --output)` | SLURM's output file, `<name>.out` |
| `Log path (program stdout+stderr)` | quda_laph's output file, `<name>.log` |
| `GPU monitor` | whether the [GPU monitor](#gpu-monitor) is on |
| `Submitted via` | the submit command |

If the job id cannot be read from sbatch's output, `run_jobs.py` warns and writes no header (the job is still
submitted).

### Stage 2: job start (compute node)

The SLURM script sources `scripts/run_log.sh` and calls `init_run_log`, which finds the log by the job id and
appends a runtime block:

| Line | Content |
| --- | --- |
| `Dispatched` | when the job started |
| `Node(s)` | the allocated nodes (`SLURM_JOB_NODELIST`) |
| `Running as` | the user on the compute node |
| `quda_laph build` | the build layout the job's input XML was written for: `develop`, `ccmake_compat` or `unknown`, as detected (or given with `--variant`) when the job was generated (see [Build variant detection](Build-variant-detection.md)) |

The module set-up of the job (`config.sh`) runs before this. If it fails, for instance because the CUDA or
FlexiBLAS module cannot be loaded, the job stops before the runtime block is written.

### Stage 3: job end (compute node)

An `EXIT` trap, installed by `init_run_log`, appends a result section when the script ends, however it ends:

| Line | Content |
| --- | --- |
| `Run ended` | the end time |
| `Duration` | measured by the script itself, independent of `sacct` |
| `Status` | `success` if the exit status is 0, otherwise `failed`, with the exit status |
| `Caveat` | a reminder about `sacct`'s `State` (below) |

followed by the output of

```bash
sacct -j <jobid> --format=JobID,JobName,Partition,State,Elapsed,TimeLimit,NNodes,NCPUS,CPUTime,TotalCPU,MaxRSS,ReqMem,ExitCode,AllocTRES%40
```

At the end, the path of the run log is also printed into the job's `.out` file.

## How the exit status is recorded

The SLURM script stores the exit status of `srun` and ends with `exit $SRUN_EXIT`. This must stay the last
statement of the script: the trap records whatever exit status the script ends with.

When a job reaches its time limit or is cancelled, SLURM sends it `SIGTERM`, and a `SIGKILL` some time later. A
`TERM` trap turns the `SIGTERM` into a normal exit with status 143, so the `EXIT` trap still runs and writes the
result section. This is best effort: if the time before the `SIGKILL` is too short for the `sacct` call, the result
section can be partial or missing. A `SIGKILL` alone (e.g. from the out-of-memory killer) cannot be trapped at all,
which is the same limitation as for the [build logs](Build-configuration-logs.md#failed-and-killed-builds).

## Reading the `sacct` section

- `sacct` returns one row per job **step** (the job itself, `.batch`, `.extern`, the `srun` step, …), not one
  summary line.
- The `State` of the top-level job id can still read `RUNNING` or `COMPLETING` when this section is written,
  since SLURM only finalizes the accounting once the whole batch script has exited. The `Status` and `Duration`
  lines above the `sacct` output, which the script measures itself, are the authoritative ones.

## Jobs submitted without `run_jobs.py`

A job submitted directly with `bash jobs/<name>/submit_job.sh` has no header from stage 1. `run_log.sh` then builds
one on the compute node from values that `generate_jobs.py` wrote into the SLURM script: job type, config number,
name, yaml, account and partition, run directory, file paths and the GPU monitor setting, with a `Note` that no
submission-time header was found. This header lacks the submission time, the login node, the user and the submit
command, and the file is named after the time the job **started**, not when it was submitted.

## GPU monitor

`gpu_monitor: true` in a job's `slurm` block (default `false`) starts

```bash
nvidia-smi --query-gpu=timestamp,utilization.gpu,utilization.memory,memory.used,power.draw --format=csv -l 5
```

in the background before `srun`, and stops it afterwards. It writes one line per GPU every 5 seconds to
`<run dir>/gpu_usage_<jobid>.csv`, next to the job's `.out` and `.log` on scratch, not under `run_logs/`. It runs
in the batch script, so it samples the GPUs of the **first node** of the allocation only; in a multi-node job, the
other nodes are not monitored.

Every SLURM job submitted from `quda-laph-run/` gets a plain-text run log: who submitted what, where every file of
the job is, where it ran, how long it took, whether it succeeded, and SLURM's accounting of it. It is the
counterpart of the [build configuration logs](https://github.com/Tag-E/distillation_workspace/wiki/Build-configuration-logs) for jobs.

The run log is not the job's output. That is SLURM's output of the job script (`paths.slurm_out_file`, the `.out`)
and quda_laph's own output (`paths.quda_laph_log_file`, the `.log`), see
[The run_details yaml](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml#job-files). The run log points to both, and to every other path of
the job.

## Where the run logs are

Each run log is **one file**, at the place the yaml's `paths.run_log_stub` gives, and two copies of it are kept in
`quda-laph-run/`, so that the newest logs are at hand there too:

| Path | What it is |
| --- | --- |
| `<run_log_stub>_time_<YYYYmmdd_HHMMSS>_jobid_<jobid>.log`, by default `{homefolder}/run_logs/{ensemble_name}/cfg{cfg}_time_…_jobid_….log` | the run log |
| `quda-laph-run/run_logs/time_<YYYYmmdd_HHMMSS>_jobid_<jobid>.log` | a copy of it, under the name run logs had before they moved under the home folder |
| `quda-laph-run/most_recent_run_log.log` | a copy of the run log created last, i.e. normally that of the job submitted last |

The copies are real files, not symbolic links: a link holds the path of the cluster it points to, and on a machine
that mounts the folder (with `sshfs`, say, to open it in an editor on a laptop) that path does not exist, so the
link shows nothing. A copy shows the run log anywhere.

A run log is written in three stages on two machines (below), so its copies are written again after each stage:
when the job is submitted, when it starts (after the runtime block) and when it ends (after the `sacct` footer). The
summaries of the HDF5 check and of the analysis reach the copies at the end, with the `Result` block; until then,
only the run log itself has them. `most_recent_run_log.log` is brought up to date only while it is still the copy
of the job's own run log: once a later job has been submitted, it is the copy of that job's run log, and an earlier
job that ends afterwards leaves it alone. A job killed with `SIGKILL`, which cannot be trapped (see
[How the exit status is recorded](#how-the-exit-status-is-recorded)), leaves its copies as they were at its start;
the run log itself is complete up to the kill.

A copy is written into a temporary file in the same folder first (`.run_log_copy.<random>`), which is then renamed
to the copy's name: a reader never sees half a copy, and a link of that name (see
[Links made before the copies](#links-made-before-the-copies)) is replaced by the copy, never written through. A
file that is not a copy of a run log (every run log, and so every copy of it, has a `This file` line, see below) is
never replaced: the script that would have written the copy prints a warning instead.

The copies can be deleted at any time: the run logs of the home folder stay with the other files of the production
layout, so a copy or archive of the home folder holds them. Deleting a run log leaves its copies as they are.

Jobs generated before the run logs had their own path (their SLURM script sets no `RUN_LOG_STUB`) still have their
run log as a plain file in `quda-laph-run/run_logs/`, as before, and no copies.

The tools that find a job by its job id read the copies in `quda-laph-run/run_logs/`, and through their `This file`
line the run log itself (`quda-laph-run/scripts/job_lookup.py`):
- `analyze_perambulators.py --jobid` reads the `Manifest   :` line of the HDF5 check
  ([Perambulator analysis](https://github.com/Tag-E/distillation_workspace/wiki/Perambulator-analysis#by-hand-later));
- `compare_jobs.py` also reads the first line (`Run log: <name>  (job id <id>)`), the `Input XML (input_xml_file)`
  line and the `Status    :` line of the Result block, and sorts the jobs by the submission time in the names of the
  copies ([Comparing jobs](https://github.com/Tag-E/distillation_workspace/wiki/Comparing-jobs#choosing-the-two-jobs)).

A change of these labels needs the same change in `scripts/job_lookup.py`.

### Links made before the copies

Before the copies, `quda-laph-run/run_logs/` and `most_recent_run_log.log` held symbolic links to the run logs. A job
that is still queued or running turns its own links into copies by itself, at its next stage. The links of jobs that
have ended stay links; to turn them into copies too, run once, in `quda-laph-run/`:

```bash
# For every link whose run log still exists (-L: a symbolic link; -f: it leads to a file), replace the link by a
# copy of that run log. readlink -f prints the path the link leads to; --remove-destination makes cp delete the
# link first, so that it writes a new file rather than into the run log.
for file in most_recent_run_log.log run_logs/*.log; do
    if [[ -L "$file" && -f "$file" ]]; then
        cp --remove-destination "$(readlink -f "$file")" "$file"
    fi
done
```

A link whose run log is gone (e.g. purged from scratch) points nowhere and is left as it is; `find run_logs -xtype l`
lists such links, and `find run_logs -xtype l -delete` deletes them.

## File names

Each log is named `<run_log_stub>_time_<YYYYmmdd_HHMMSS>_jobid_<jobid>.log`, e.g. `cfg2000_time_20261116_143005_jobid_1234567.log`,
so that the files of one config sort by time and are easy to find by job id. Unlike `compile.log`, there is no
single file that is overwritten: every submission has its own job id, so every job gets its own file, and (like
`compile_logs/`) nothing is ever pruned. Delete old logs by hand. The time is the submission time, or the start
time for a log that the job had to begin itself (see [Jobs without a submission header](#jobs-without-a-submission-header)).

On the compute node, the job finds its log by the stub and the job id. If several files carry the same job id
(after SLURM's job-id counter wrapped around, with old logs still there), it takes the newest.

## The three stages of a log

A log is written in up to three stages, split across the two machines a SLURM job involves.

### Stage 1: submission (login node)

The job's submit script (see [Submitting jobs](https://github.com/Tag-E/distillation_workspace/wiki/Submitting-jobs#what-the-submit-script-does)) submits the job,
and right after `sbatch` has accepted it, it writes the header. This happens the same way whether the submit script
is run by `run_jobs.py` or by hand. The first lines are only known at that moment:

| Line | Content |
| --- | --- |
| `Run log:` | the job's name and job id |
| `Submitted` | the submission time |
| `Submitted from (login node)` | the host name |
| `User` | who submitted |
| `Submitted via` | the submit script, as it was called (e.g. its link `jobs/<name>_timestamp<timestamp>/submit_job.sh`) |
| `This file` | the run log itself |
| `Local copy` | its copy in `quda-laph-run/run_logs/` |

The rest was rendered when `generate_jobs.py` wrote the job (from the template
`jinja_templates/run_log_info.log.jinja`), so it holds the paths exactly as they were filled in, `{date}` and
`{timestamp}` included:

| Line | Content |
| --- | --- |
| `Most recent` | the path of `most_recent_run_log.log` |
| `Yaml config` | the yaml the job was generated from |
| `Generated` | when, and the values of `{date}` and `{timestamp}` it gave |
| `Cfg`, `Job type` | the config number and the job type |
| `Cluster` | account and partition |
| `GPU monitor` | whether the [GPU monitor](#gpu-monitor) is on |
| `--- Files of this job ---` | the run directory, the input XML, the submit script, the SLURM job script, SLURM's output, quda_laph's log, the name pattern of the run logs, and the CSV file of the GPU monitor if it is on, each labelled with its yaml key |
| `--- Other paths of the yaml, filled in for this job ---` | every other path of the yaml for this job: `paths.homefolder`, `paths.gauge_config_file`, `paths.output_dir`, and the job's own files (smeared fields, eigenvectors, eigenvalues, perambulators, …), each labelled with its yaml key (e.g. `jobs[1].perambulator_tasks[0].file_list.file_name_stub`); relative ones shown inside the run directory |

The submit script then writes the two copies of the file (the run log just written is the newest one, so
`most_recent_run_log.log` becomes its copy) and prints `RUN_LOG=<path>`, which `run_jobs.py` shows.

Writing the header is best effort: the job is already submitted, so if the header or a copy cannot be written (a
folder without write permission, say), the submit script only prints a warning and still succeeds. A file that is not
a copy of a run log is never replaced by a copy (see [Where the run logs are](#where-the-run-logs-are)).

### Stage 2: job start (compute node)

The SLURM script sources `scripts/run_log.sh` and calls `init_run_log`, which finds the log by the stub and the job
id and appends a runtime block:

| Line | Content |
| --- | --- |
| `Dispatched` | when the job started |
| `Node(s)` | the allocated nodes (`SLURM_JOB_NODELIST`) |
| `Running as` | the user on the compute node |
| `quda_laph build` | only in the run logs of jobs generated by workspace commit `5f70b9d` or earlier: the upstream layout (`develop`, `ccmake_compat` or `unknown`) the job's input XML was written for. Newer jobs have one layout and no such line |

It then writes the copies of the run log in `quda-laph-run/` again, so that they show the runtime block too (see
[Where the run logs are](#where-the-run-logs-are)). A warning about a copy goes into SLURM's output file.

The module set-up of the job (`config.sh`) runs right after this, once the `EXIT` trap of stage 3 is in place. If
it fails, for instance because the CUDA or FlexiBLAS module cannot be loaded, the job stops there, and the run log
still gets its result section: `Status` `failed (exit code 1)`, with no `quda_laph` line, since quda_laph never
started. The reason is in SLURM's output file (`paths.slurm_out_file`). Jobs generated before this order still
run the set-up before the runtime block, and such a failure leaves their run log at the header.

### Stage 3: job end (compute node)

An `EXIT` trap, installed by `init_run_log`, appends a result section when the script ends, however it ends:

| Line | Content |
| --- | --- |
| `Run ended` | the end time |
| `Duration` | measured by the script itself, independent of `sacct`, from `Dispatched` on (so it includes the module set-up) |
| `quda_laph` | quda_laph's own time and `srun` exit status (jobs generated since these lines exist) |
| `H5 check` | every job: the time and outcome of the [check of their HDF5 files](https://github.com/Tag-E/distillation_workspace/wiki/HDF5-files#the-check-at-the-end-of-a-job) (`ok`, `FAILED`, `skipped`, `interrupted`); its detailed summary, with the `Manifest   :` line, the size of every file and of all of them (`Data       :`) and, for a `perams` or `gen_perams` job, the solves of its quda_laph log (`Solves     :`, a `WARNING` for solves above the requested tolerance, which does not change the outcome: see [Solves above the tolerance](https://github.com/Tag-E/distillation_workspace/wiki/HDF5-files#solves-above-the-tolerance)), is the `--- H5 check ---` block just before. Jobs generated by workspace commit `6816368` or earlier show `H5 conversion` instead, `not run` once the repository is updated (see [Files of the earlier conversion](https://github.com/Tag-E/distillation_workspace/wiki/HDF5-files#files-of-the-earlier-conversion)) |
| `Analysis` | jobs submitted with `run_jobs.py --analyze` only: the time and outcome of the [perambulator analysis](https://github.com/Tag-E/distillation_workspace/wiki/Perambulator-analysis#how-it-runs-inside-a-job) (`ok`, `PROBLEMS found`, `FAILED`, `skipped`, `interrupted`), which never changes the job's status; its summary is the `--- Perambulator analysis ---` block before |
| `Status` | `success` if the exit status is 0, otherwise `failed`, with the exit status |
| `Caveat` | a reminder about `sacct`'s `State` (below) |

followed by the output of

```bash
sacct -j <jobid> --format=JobID,JobName,Partition,State,Elapsed,TimeLimit,NNodes,NCPUS,CPUTime,TotalCPU,MaxRSS,ReqMem,ExitCode,AllocTRES%40
```

At the end, the copies of the run log in `quda-laph-run/` are written again, with everything appended since the job
started, and the path of the run log is printed into the job's `.out` file.

## How the exit status is recorded

The SLURM script stores the exit status of `srun`. Every job checks its HDF5 files, and ends with `exit $JOB_EXIT`:
quda_laph's exit status if it failed, else the check's (see [HDF5 files](https://github.com/Tag-E/distillation_workspace/wiki/HDF5-files#the-check-at-the-end-of-a-job)). This must stay the last statement of the script:
the trap records whatever exit status the script ends with.

When a job reaches its time limit or is cancelled, SLURM sends it `SIGTERM`, and a `SIGKILL` some time later. A
`TERM` trap turns the `SIGTERM` into a normal exit with status 143, so the `EXIT` trap still runs and writes the
result section. This is best effort: if the time before the `SIGKILL` is too short for the `sacct` call, the result
section can be partial or missing. A production job records its outcome in `production_runs.csv` first, before the
`sacct` call, so that the record does not depend on it. A `SIGKILL` alone (e.g. from the out-of-memory killer) cannot
be trapped at all, which is the same limitation as for the [build logs](https://github.com/Tag-E/distillation_workspace/wiki/Build-configuration-logs#failed-and-killed-builds).

## Reading the `sacct` section

- `sacct` returns one row per job **step** (the job itself, `.batch`, `.extern`, the `srun` step, …), not one
  summary line.
- The `State` of the top-level job id can still read `RUNNING` or `COMPLETING` when this section is written,
  since SLURM only finalizes the accounting once the whole batch script has exited. The `Status` and `Duration`
  lines above the `sacct` output, which the script measures itself, are the authoritative ones.

## Jobs without a submission header

A job whose log has no header from stage 1 - submitted with `sbatch` directly instead of through its submit script,
or whose submit script could not write the header - gets one on the compute node instead: `run_log.sh` builds it
from values that `generate_jobs.py` wrote into the SLURM script (job type, config number, name, yaml, account and
partition, the run directory and the job files, the GPU monitor setting), with a `Note` that no submission-time
header was found, and writes the two copies itself. This header lacks the submission time, the login node, the user,
the yaml paths of the job's data, and the file is named after the time the job **started**. Should the submit script
write its header after the job has already started this way, it appends to that same file rather than starting a
second one.

Jobs generated before the run log was written at submission get their header from `run_jobs.py` instead, as before
(`scripts/run_log.py`), in `quda-laph-run/run_logs/`; submitted by hand with their old `submit_job.sh`, they get the
header of the compute node, in the same folder.

## GPU monitor

`gpu_monitor: true` in a job's `slurm` block (default `false`) starts

```bash
nvidia-smi --query-gpu=timestamp,utilization.gpu,utilization.memory,memory.used,power.draw --format=csv -l 5
```

in the background before `srun`, and stops it afterwards. It writes one line per GPU every 5 seconds to
`<run dir>/gpu_usage_<jobid>.csv`, in the run directory on scratch, not next to the run logs; the run log names
it. It runs in the batch script, so it samples the GPUs of the **first node** of the allocation only; in a
multi-node job, the other nodes are not monitored.

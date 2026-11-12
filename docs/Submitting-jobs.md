# Submitting jobs

Generated jobs are submitted one by one with their `submit_job.sh`, or all at once with `run_jobs.py`. Either way,
the job runs in the run directory of its config, on scratch storage.

## The run directory

Real quda_laph output (smeared fields, perambulator files, logs) does not belong in `jobs/`: it belongs on
scratch storage, sized for physics data. Each job therefore runs in `<paths.output_dir>/cfg<NNNN>/`, the run
directory of its config, with the placeholders of `output_dir` filled in when the job was generated. It is
**shared** by all job types of that config, since e.g. a `checks` job reads the perambulator files that a `perams`
job wrote there. After a job, the run directory holds:

| File | Content |
| --- | --- |
| `in_params_<type>_cfg<NNNN>.xml` | the input XML, copied from `jobs/<name>/` |
| `in_job_<name>.sh` | the SLURM script, copied from `jobs/<name>/` |
| `<name>.out` | SLURM's output of the job script (start and end times, module list, …) |
| `<name>.log` | quda_laph's own stdout and stderr |
| `gpu_usage_<jobid>.csv` | the GPU monitor's samples, if `gpu_monitor: true` |
| quda_laph's output files | named by the relative stubs of the yaml, e.g. `quark_perambs_2000.0`, … |

The files of absolute stubs go where those point instead (see
[Absolute and relative paths](The-run_details-yaml.md#absolute-and-relative-paths)).

Since the inputs are copied, the run directory stays self-contained even if `jobs/` is regenerated or deleted
later, and `jobs/<name>/` stays down to three small files.

## What `submit_job.sh` does

```bash
bash jobs/<name>/submit_job.sh
```

1. creates the run directory, if it does not exist yet, and inside it the folders of the job's relative paths
   that have one, e.g. `eigvecs/2000/` for the stub `eigvecs/{cfg}/eigenvector` (quda_laph does not create
   folders);
2. copies `in_params_<type>_cfg<NNNN>.xml` and `in_job_<name>.sh` from `jobs/<name>/` into it;
3. submits **that copy** with `sbatch --parsable`, and prints `Submitted batch job <id>`, `JOBID=<id>` and
   `RUN_DIR=<run directory>`.

It runs under `set -euo pipefail` and uses absolute paths, so it works from any directory. The folders it creates
come from the yaml's stubs, so they are quoted for the shell: spaces or `&` in a stub do no harm.

## Submitting everything with `run_jobs.py`

```bash
fyn run run_jobs.py --yaml run_details/my_run.yaml
fyn run run_jobs.py --yaml run_details/my_run.yaml --dry-run    # list the submit_job.sh it would run
```

| Option | Effect |
| --- | --- |
| `--yaml FILE` | The yaml the jobs were generated from (same default as `generate_jobs.py`). |
| `--dry-run` | Do the checks below and list the `submit_job.sh` scripts it would run, without submitting. |
| `--cfg N`, `--cfg-range MIN MAX STEP` | As for `generate_jobs.py`: pass the same override you generated with. |

`run_jobs.py`:

1. loads and checks the yaml, and resolves the config numbers, exactly as `generate_jobs.py` does;
2. checks that **every** job has its `jobs/<name>/submit_job.sh`. If some are missing, it lists all of them and
   stops before submitting anything, rather than submitting a partial batch;
3. runs the `submit_job.sh` of every job, config by config, and within a config in the order of the yaml's
   `jobs`. It stops at the first one that fails; the jobs submitted before stay submitted;
4. writes the first part of the [run log](Run-logs.md) of each job, from the job id and the run directory that
   `submit_job.sh` printed (`JOBID=…`, `RUN_DIR=…`).

The run directory is read from `submit_job.sh` rather than worked out from the yaml again, because a `{date}` or
`{timestamp}` in `paths.output_dir` was filled in with the time of generation, which only the generated script
still knows. A `submit_job.sh` generated before it printed `RUN_DIR=` gets its run directory rebuilt from the
yaml instead; if `output_dir` uses `{date}` or `{timestamp}`, that is impossible, and `run_jobs.py` submits the
job but skips its run-log header, with a warning. Generate the jobs again to avoid this.

It does not look at the quda_laph build again, and it does not check whether the generated files are up to date:
after changing the yaml, run `generate_jobs.py` again first. Running `run_jobs.py` twice submits every job twice.

## Dependent jobs

`run_jobs.py` submits all jobs at once, **without SLURM dependencies between them**. SLURM may start them in any
order, at the same time. With `example.yaml` as it is, the `checks` job (first in the list) is submitted before the
`perams` job whose output it checks, and the `merge` and `gen_perams` jobs at the same time as the `perams` job.

Jobs that read what other jobs write must therefore be submitted in stages:

- **Submit by hand, in order.** `bash jobs/<name>/submit_job.sh` for the first stage (e.g. the `perams` jobs);
  once they have finished, the same for the next stage (e.g. the `merge` job).
- **Or add a dependency to a job that is still pending**, with SLURM itself:

  ```bash
  scontrol update JobId=<merge job id> Dependency=afterok:<perams job id>:<other perams job id>
  ```

- **Or split the stages into separate yaml files** and run `run_jobs.py` once per stage. If `paths.output_dir`
  uses `{date}` or `{timestamp}`, mind that each run of `generate_jobs.py` fills them in anew: stages generated at
  different times get different run directories (see
  [Placeholders in paths](The-run_details-yaml.md#placeholders-in-paths)).

The rules for each job type are on [Job types](Job-types.md#several-jobs-for-the-same-config). In particular,
two jobs of the same type and config must not wait in the queue at the same time, because they share the name of
their input XML in the run directory.

## Submitting a single job by hand

`bash jobs/<name>/submit_job.sh` gives the same job as `run_jobs.py`. Its [run log](Run-logs.md) is then started
on the compute node instead, with slightly less information (see
[Run logs](Run-logs.md#jobs-submitted-without-run_jobspy)).

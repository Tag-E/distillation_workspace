Generated jobs are submitted one by one with their submit script, or all at once with `run_jobs.py`. Either way,
the job runs in the run directory of its config, on scratch storage, and gets a [run log](https://github.com/Tag-E/distillation_workspace/wiki/Run-logs) with every
path of the job.

## The run directory

Real quda_laph output (smeared fields, perambulator files, logs) does not belong in `quda-laph-run/`: it belongs on
scratch storage, sized for physics data. Each job therefore runs in `<paths.output_dir>/cfg<NNNN>/`, the run
directory of its config (its working directory, `#SBATCH --chdir`), with the placeholders of `output_dir` filled in
when the job was generated. It is **shared** by all job types of that config, so that the relative paths of
different jobs (e.g. a smeared field that a `perams` and a `gen_perams` job share) name the same files. After a job,
the run directory holds:

| File | Content |
| --- | --- |
| quda_laph's output files | named by the relative stubs of the yaml, e.g. `quark_perambs_2000.0`, … |
| `gpu_usage_<jobid>.csv` | the GPU monitor's samples, if `gpu_monitor: true` |

The files of absolute stubs go where those point instead (see
[Absolute and relative paths](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml#absolute-and-relative-paths)). The files of the job itself -
its input XML, its scripts, SLURM's `.out`, quda_laph's `.log` and the run log - are not in the run directory but
where the yaml's [job files](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml#job-files) say, by default under the home folder:
`{homefolder}/input_xml/…`, `{homefolder}/slurm_out/…`, and so on. Nothing is copied: each of these files exists
once.

## What the submit script does

```bash
bash jobs/<name>_timestamp<timestamp>/submit_job.sh
```

`jobs/<name>_timestamp<timestamp>/submit_job.sh` is a link to the job's submit script, at
`paths.submit_script_file`; `<timestamp>` is the moment the job was generated (one folder per job and run of
`generate_jobs.py`, see [Generating jobs](https://github.com/Tag-E/distillation_workspace/wiki/Generating-jobs#names-of-the-generated-files)). The script:

1. creates the run directory, if it does not exist yet, and inside it the folders of the job's relative paths
   that have one, e.g. `eigvecs/2000/` for the stub `eigvecs/{cfg}/eigenvector` (quda_laph does not create
   folders); and the folders of SLURM's `.out`, quda_laph's `.log` and the run logs, in case they were removed
   since `generate_jobs.py` made them (SLURM cannot start a job whose output folder is missing);
2. submits the SLURM job script, at `paths.slurm_job_file`, with `sbatch --parsable`, and prints
   `Submitted batch job <id>`, `JOBID=<id>`, `RUN_DIR=<run directory>` and `RUN_LOG_STUB=<stub>`;
3. writes the header of the job's [run log](https://github.com/Tag-E/distillation_workspace/wiki/Run-logs#stage-1-submission-login-node), copies it to
   `quda-laph-run/run_logs/time_…_jobid_<id>.log` and `quda-laph-run/most_recent_run_log.log`, and prints
   `RUN_LOG=<run log>`. This step is best effort: if it fails, the script warns, and still succeeds, since the job
   is submitted.

It runs under `set -euo pipefail` up to the submission, and uses absolute paths, so it works from any directory.
Every path in it is quoted for the shell: spaces, `&`, quotes or `$` in a path of the yaml do no harm.

The job reads its input XML where `generate_jobs.py` wrote it, when it **starts**. With the default
[job files](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml#job-files), which carry the `{timestamp}` of their generation, generating the
job again writes a new input XML (and scripts, `.out` and `.log`) next to the old one, so a job waiting in the queue
keeps its input. With job files of the yaml without `{timestamp}`, do not regenerate a job (with `--overwrite`)
while it still waits in the queue, unless it should start with the new input. Submitting the same generation of a
job again overwrites its `.out` and `.log`; its earlier run logs stay.

## Submitting everything with `run_jobs.py`

```bash
fyn run run_jobs.py --yaml run_details/my_run.yaml
fyn run run_jobs.py --yaml run_details/my_run.yaml --dry-run    # list the submit_job.sh it would run
fyn run run_jobs.py --yaml run_details/my_run.yaml --analyze    # also plot the perambulators at the end of each job
fyn run run_jobs.py --yaml run_details/my_run.yaml --timestamp 20261203_101010   # the jobs of that generation
```

| Option | Effect |
| --- | --- |
| `--yaml FILE` | The yaml the jobs were generated from (same default as `generate_jobs.py`). |
| `--dry-run` | Do the checks below and list the `submit_job.sh` scripts it would run, without submitting. |
| `--cfg N`, `--cfg-range MIN MAX STEP` | As for `generate_jobs.py`: pass the same override you generated with. |
| `--timestamp YYYYMMDD_HHMMSS` | Submit the jobs of the run of `generate_jobs.py` with this `{timestamp}` (it prints it, and the whole `run_jobs.py` command). Without it, the newest generation of each job is submitted. See [Which generation is submitted](#which-generation-is-submitted). |
| `--analyze` | Every `perams` and `gen_perams` job ends, after the check of its HDF5 files, with the [perambulator analysis](https://github.com/Tag-E/distillation_workspace/wiki/Perambulator-analysis): one PDF per perambulator file in `quda-laph-run/run_analysis/`, with the pion correlator and checks of the data. See [Submitting with the analysis](#submitting-with-the-analysis). |

`run_jobs.py`:

1. loads and checks the yaml, and resolves the config numbers, exactly as `generate_jobs.py` does;
2. picks the generation of every job ([below](#which-generation-is-submitted)), and checks that **every** job has
   its `submit_job.sh` in that generation's folder, and that it still leads to a file. If some are missing, it lists
   all of them and stops before submitting anything, rather than submitting a partial batch; a link whose target is
   gone (deleted, or purged from scratch) is listed with that target;
3. runs the submit script of every job with `bash`, config by config, and within a config in the order of the
   yaml's `jobs`. It stops at the first one that fails; the jobs submitted before stay submitted;
4. prints the run directory and the run log of each job, from the lines the submit script printed (`RUN_DIR=…`,
   `RUN_LOG=…`).

The run directory is read from the submit script rather than worked out from the yaml again, because a `{date}` or
`{timestamp}` in `paths.output_dir` was filled in with the time of generation, which only the generated script
still knows.

Jobs generated before the submit script wrote the run log (their `submit_job.sh` copied the input XML and the SLURM
script into the run directory, and prints no `RUN_LOG_STUB=` line) can still be submitted: for them, `run_jobs.py`
writes the run-log header itself, into `quda-laph-run/run_logs/`, as it used to. A `submit_job.sh` older still,
which does not print `RUN_DIR=` either, gets its run directory rebuilt from the yaml instead; if `output_dir` uses
`{date}` or `{timestamp}`, that is impossible, and `run_jobs.py` submits the job but skips its run-log header, with
a warning. Generate the jobs again to avoid all this.

It does not look at the quda_laph build again, and it does not check whether the generated files are up to date:
after changing the yaml, run `generate_jobs.py` again first. Running `run_jobs.py` twice submits every job twice.

### Which generation is submitted

Every run of `generate_jobs.py` links its jobs from folders of their own, `jobs/<name>_timestamp<timestamp>/`, so
`jobs/` may hold several generations of a job: e.g. `perams_cfg2000_timestamp20261203_101010/` from a first
production run, and `perams_cfg2000_timestamp20261210_093000/` from a second one that adds source times. Which one
`run_jobs.py` submits:

| Case | Submitted |
| --- | --- |
| `--timestamp <timestamp>` | the generation of that run of `generate_jobs.py`. A job without such a folder stops the batch before anything is submitted, with the generations the job does have. |
| no `--timestamp` | the **newest** generation of each job, with a `Note:` naming the older ones, before anything is submitted. |
| no `--timestamp`, and no timestamped folder of the job | `jobs/<name>/`, the folder of a job generated before the folders got the timestamp (with a `Note:`), so that those jobs are submitted as before. |

`generate_jobs.py` ends by printing the `run_jobs.py` command with the `--timestamp` of its run: it submits exactly
that batch, even if the jobs are generated again before. Without `--timestamp`, mind that the newest generation of a
job is chosen by its name alone (`<name>` is the job's `name` or type, and the config number), whatever yaml it was
generated from: check the `Note:` lines, or use `--dry-run` first. A generation deleted with `clean_devel_data.py`
(see [Devel data](https://github.com/Tag-E/distillation_workspace/wiki/Devel-data)) is gone from `jobs/`: without `--timestamp`, the newest generation left is
submitted, which may be an older one.

### Submitting with the analysis

`run_jobs.py` only submits: it cannot wait for a job to end. So `--analyze` does not run anything itself; it makes
the jobs run the [perambulator analysis](https://github.com/Tag-E/distillation_workspace/wiki/Perambulator-analysis) at their own end. It sets the environment
variable `QUDA_LAPH_RUN_ANALYZE=1` for every submit script (`0` without the option), sbatch passes the environment
on to the job, and the SLURM job script of every `perams` and `gen_perams` job runs the analysis after its HDF5
conversion when the variable is 1. The analysis never changes the job's exit status, and the run log gets an
`Analysis` line in its Result block.

Before it submits anything, `run_jobs.py --analyze` reads the SLURM script of each job (its link
`in_job_<name>.sh` in the job's folder): it stops (with or without `--analyze`) if a job was generated for the
earlier HDF5 conversion, by workspace commit `6816368` or earlier (generate the jobs again), and notes the `checks`
and `merge` jobs of workspace commit `5f70b9d` and earlier, which have nothing to analyse. After
each submission it prints where the PDFs of the job will be.

## Dependent jobs

`run_jobs.py` submits all jobs at once, **without SLURM dependencies between them**. SLURM may start them in any
order, at the same time. With `example.yaml` as it is, the `perams` and the `gen_perams` job of a config are
submitted together, although they share the smeared field and the LapH eigenvectors, which the first of them computes,
and some ordinary perambulator files.

Jobs that read or write what other jobs write must therefore be submitted in stages:

- **Submit by hand, in order.** `bash jobs/<name>_timestamp<timestamp>/submit_job.sh` for the first stage (e.g.
  the `perams` jobs); once they have finished, the same for the next stage (e.g. the `gen_perams` jobs).
- **Or add a dependency to a job that is still pending**, with SLURM itself:

  ```bash
  scontrol update JobId=<gen_perams job id> Dependency=afterok:<perams job id>:<other perams job id>
  ```

- **Or split the stages into separate yaml files** and run `run_jobs.py` once per stage, as the
  [two jobs of production](https://github.com/Tag-E/distillation_workspace/wiki/Job-types#the-two-jobs-of-production) do
  (`example_compute_eigvec.yaml`, then `example_compute_genper.yaml` once its jobs have finished). If `paths.output_dir`
  uses `{date}` or `{timestamp}`, mind that each run of `generate_jobs.py` fills them in anew: stages generated at
  different times get different run directories (see
  [Placeholders in paths](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml#placeholders-in-paths)). And give the jobs of the different
  yamls different `name`s: the default [job files](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml#job-files) of different runs of
  `generate_jobs.py` never collide (they carry its `{timestamp}`), but the folders in `jobs/` are told apart by job
  name, config number and generation only, so without `--timestamp`, `run_jobs.py` would take the newest
  `perams_cfg2000` of either yaml (see [Which generation is submitted](#which-generation-is-submitted)).

The rules for each job type are on [Job types](https://github.com/Tag-E/distillation_workspace/wiki/Job-types#several-jobs-for-the-same-config).

## Submitting a single job by hand

`bash jobs/<name>_timestamp<timestamp>/submit_job.sh` gives the same job, and the same [run log](https://github.com/Tag-E/distillation_workspace/wiki/Run-logs), as
`run_jobs.py`: the
submit script writes the header either way. Only a job submitted with `sbatch` directly, bypassing its submit
script, gets a shorter header, written on the compute node when it starts (see
[Run logs](https://github.com/Tag-E/distillation_workspace/wiki/Run-logs#jobs-without-a-submission-header)); it also needs its run directory to exist already.

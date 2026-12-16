A `run_details` yaml file describes everything about a batch of quda_laph jobs: where to bill them, which gauge
configurations to use, the physics of the ensemble, and the jobs themselves. This page is the reference of its
keys. The job-specific keys are on [Job types](https://github.com/Tag-E/distillation_workspace/wiki/Job-types) and
[Generalized perambulators](https://github.com/Tag-E/distillation_workspace/wiki/Generalized-perambulators).

## Getting a yaml

```bash
cd quda-laph-run
cp run_details/example.yaml run_details/my_run.yaml
```

`run_details/example.yaml` is a documented example with all four job types; copy it rather than editing it in
place. Every other file in `run_details/` is git-ignored, so real account names and paths never reach GitHub. All
the paths it writes to follow the structured file system of the [production layout](#production-mode), also
without production mode (see [The same layout outside production](#the-same-layout-outside-production)).

Both `generate_jobs.py` and `run_jobs.py` take the file with `--yaml`. Without `--yaml`, they use the only
`*.yaml` file in `run_details/` other than `example.yaml`, and stop if there is none or more than one. Only the
extension `.yaml` counts, not `.yml`.

## The overall shape

```yaml
verbosity: none            # optional
testing_mode: false        # optional: true allows subsets of the perambulators, for test runs
h5_conversion: true        # optional (default true): convert the binary output to HDF5 at the end of each job

cluster:                   # where and how the jobs run
  account: my_budget
  userid: doe1
  partition: dc-gpu
  # ...

paths:                     # home folder, input gauge configurations, output directory, config numbers,
  homefolder: "/p/scratch/my_project/doe1/work"   # and (optional) where the files of each job go
  production: false
  gauge_config_file: "/path/to/cfgs/cfg_{cfg}.lime"
  output_dir: "{homefolder}/run_folders/{ensemble_name}"
  cfg: 2000
  # input_xml_file, submit_script_file, slurm_job_file, slurm_out_file, quda_laph_log_file, run_log_stub
  # h5_eigenvectors_file, h5_eigenvalues_file, h5_perambulators_file, h5_gen_perambulators_file

ensemble:                  # the physics, shared by every job
  name: ens-name
  lattice_extents: [32, 32, 32, 64]
  # ...

jobs:                      # one entry per job template, applied to every config number
  - type: perams
    slurm: {nodes: 4, gpus_per_node: 4, time: "04:00:00", npartitions: [2, 2, 2, 2]}
    # ...
```

Every entry of `jobs` is a *template*: it is applied to every config number of `paths`, and each (config number,
job) pair becomes one SLURM job.

## Pitfalls of yaml

The yaml is read with PyYAML, which follows yaml 1.1. A few values are not what they look like:

- **Quote times.** An unquoted `time: 4:00:00` is read as the integer 14400 (yaml 1.1 reads `a:b:c` as a
  base-60 number), which becomes `#SBATCH -t 14400`, i.e. 14400 *minutes*. An unquoted `04:00:00` happens to stay
  a string. Write `time: "04:00:00"`.
- **No leading zeros on numbers.** `cfg: 0042` is read as the octal number 34.
- **Quote names that look like numbers or booleans.** Unquoted `yes`, `no`, `true`, `false`, `on`, `off` are
  booleans and digits are integers. For `cluster.account` and `cluster.userid`, the check tells you to quote it.
  Conversely, `paths.production`, `testing_mode` and `h5_conversion` must be an unquoted `true` or `false`.
- **Typos are not reported.** Keys that the tools do not know are ignored, without a warning. A misspelled
  optional key (e.g. `gpu_monitr`) therefore silently keeps its default. Misspelled *required* keys are caught,
  because the correct key is then missing.

## Placeholders in paths

Every path of the yaml may contain placeholders in curly braces, which `generate_jobs.py` fills in. The paths are
the keys `homefolder`, `gauge_config_file` and `output_dir` of `paths`, the six [job files](#job-files) and the
four [HDF5 output files](#hdf5-output-files) of `paths`, and the file names and stubs of the jobs:
`smeared_gauge_file_name`, `smeared_quark_file_stub`, `laph_eigenvalues_file_name`, `file_list.file_name_stub`,
`perambulator_file_list.file_name_stub`, `log_file_stub`, `output_file_list.file_name_stub` and
`input_file_lists[].file_name_stub`.

| Placeholder | Replaced by |
| --- | --- |
| `{cfg}` | the config number of the job, **unpadded** (`2000`, `42`), like the names of the real `.lime` files |
| `{date}` | the day `generate_jobs.py` was started, `YYYYMMDD` (e.g. `20261112`) |
| `{timestamp}` | the moment `generate_jobs.py` was started, `YYYYMMDD_HHMMSS` (e.g. `20261112_143005`) |
| `{homefolder}` | `paths.homefolder`, with its own placeholders filled in and without a trailing `/` |
| `{account}` | `cluster.account` |
| `{userid}` | `cluster.userid` |
| `{ensemble_name}` | `ensemble.name` |
| `{flavor}` | `ensemble.action.flavor`, the quark flavor (e.g. `ud`). The (generalized) perambulators of the [production layout](#production-mode) carry it in their names: another flavor means other inversions. |
| `{job}` | the job's name: its `name`, or its `type` when it has none (e.g. `perams`). Only in the [job files](#job-files) and the [HDF5 output files](#hdf5-output-files). |
| `{tsrc}` | the source time of one HDF5 file of perambulators or generalized perambulators, unpadded. Only in the [HDF5 output files](#hdf5-output-files). |
| `{tsnk}` | the sink time of one HDF5 file of generalized perambulators, unpadded. Only in `paths.h5_gen_perambulators_file`. |

The job and directory names use the padded config number (`cfg0042`) instead, see
[Generating jobs](https://github.com/Tag-E/distillation_workspace/wiki/Generating-jobs#names-of-the-generated-files).

`{date}` and `{timestamp}` are taken **once**, when `generate_jobs.py` starts: every job of the batch gets the same
value, and the script prints it (`Generation time: …`). Running `generate_jobs.py` again gives new values. That
is what keeps the runs apart: the default [job files](#job-files) and the job folders in `jobs/` carry the
`{timestamp}`, so each run of `generate_jobs.py` gets its own. It also means that jobs that must find each other's
files through such a path, e.g. the jobs of one config that share the run directory when `output_dir` contains
`{date}`, have to be generated together.

Where they may be used:

- `{cfg}` is required in `paths.gauge_config_file`, written exactly so (the literal text `{cfg}`).
- `paths.homefolder` may use neither `{cfg}` (the home folder is the same for every config number) nor
  `{homefolder}`.
- The paths a job only **reads** may not use `{date}` or `{timestamp}`: their files were written by an earlier run,
  at another time. These are `paths.gauge_config_file`, the `file_list` of a `checks` task and the
  `input_file_lists` of a `merge` task.
- `{job}` may only be used in the six [job files](#job-files) of `paths`, which are filled in once per job, and in
  the four [HDF5 output files](#hdf5-output-files).
- `{tsrc}` and `{tsnk}` may only be used in the [HDF5 output files](#hdf5-output-files) that are written once per
  source time (`{tsrc}`) or per pair of source and sink time (`{tsrc}` and `{tsnk}`), and there they are required.
- `{account}`, `{userid}`, `{ensemble_name}`, `{flavor}` and `{job}` each stand for one folder name (or a part of
  a file name). When a path uses one of them, its value may only contain letters, digits, `_`, `.` and `-`. A value
  that no path uses is not restricted. Note that the default job files use `{ensemble_name}` and `{job}`, the
  default HDF5 output files `{ensemble_name}` and `{flavor}`, and the default
  [LapH eigenvalue file](https://github.com/Tag-E/distillation_workspace/wiki/Job-types#the-laph-eigenvalue-file) of `perams` and `gen_perams` jobs `{ensemble_name}`: the ensemble
  name, the flavor and the job names are only free if all of these are given without them (or, for the HDF5
  files, with `h5_conversion: false`).
- Everything else is accepted everywhere.

The paths are checked with the rest of the yaml, before anything is written. Curly braces may only enclose one of
the placeholders above, and only the integers `{cfg}`, `{tsrc}` and `{tsnk}` may carry a Python format spec, e.g.
`{cfg:04d}` for a zero-padded 4-digit number (but not in `gauge_config_file`, and not where
[production mode](#production-mode) fixes the path).
Anything else, such as an unknown name, `{}`, `{{` or a single brace, is refused with a message that names the key.
A file name or stub may not end in `/`, and no path may contain a newline or another control character.

## Absolute and relative paths

quda_laph never creates folders: a file it writes can only go into a folder that exists when the job runs. The
tools therefore create the folders, and check the inputs, as follows:

| Path | A relative path is relative to | Folder created by |
| --- | --- | --- |
| `paths.output_dir` | the folder you run `generate_jobs.py` from | `generate_jobs.py`. The run directories `cfg<NNNN>/` inside it are created by the submit script. |
| the six [job files](#job-files) | (must be absolute) | `generate_jobs.py`, for every config number and job: e.g. `{homefolder}/input_xml/A653/` for the default input XML. The submit script creates those of the `.out`, the `.log` and the run logs again, in case they were removed since. |
| an **absolute** path a job writes to | | `generate_jobs.py`, for every config number: the folder that holds the file or the stub's files, e.g. `/scratch/eigvecs/2000/` for `/scratch/eigvecs/{cfg}/eigenvector` |
| a **relative** path a job writes to | the run directory, `<output_dir>/cfg<NNNN>/` | the submit script, right after it creates the run directory, e.g. `eigvecs/2000/` for `eigvecs/{cfg}/eigenvector`. A bare file name such as `smeared_quark_field_{cfg}` needs no folder. |
| `paths.gauge_config_file` | the run directory | none: the file must exist. `generate_jobs.py` stops if an absolute one is missing for any config number (also with `--dry-run`). A relative one is not checked. |
| the paths a `checks` or `merge` job reads | the run directory | none: `generate_jobs.py` warns if the folder of an absolute one does not exist, unless a job of the same yaml writes there |
| `paths.homefolder` | (must be absolute) | none of its own: it is created as the parent of a folder above (with the default job files, it always is) |
| the four [HDF5 output files](#hdf5-output-files) | (must be absolute) | the conversion itself, when the job runs: one HDF5 path stands for many folders (one per source time, …) |

The paths jobs write to are `smeared_gauge_file_name`, `smeared_quark_file_stub`, `laph_eigenvalues_file_name`
(the LapH eigenvalue file, also when its key is left out and its default is used), the `file_list` and
`perambulator_file_list` of `perams` and `gen_perams` tasks, the `log_file_stub` of `checks` tasks and the
`output_file_list` of `merge` tasks.

`generate_jobs.py` creates its folders after every check and after rendering every file, just before it writes
the job files, and prints `Created folder …` for each. With `--dry-run` it only lists them (see
[Generating jobs](https://github.com/Tag-E/distillation_workspace/wiki/Generating-jobs#what-it-does-in-order)). Folders a job only reads are never created, since that
would hide a typo.

## Top level

| Key | Required | Default | Meaning |
| --- | --- | --- | --- |
| `verbosity` | no | `none` | quda_laph's default verbosity, written as the root `<Verbosity>` of the input XML. Tasks can override it with their own `verbosity`. |
| `testing_mode` | no | `false` | A boolean. `true` lets `perams` and `gen_perams` jobs compute subsets of the perambulators, for test runs; see [Testing mode](#testing-mode). Not allowed in [production mode](#production-mode). |
| `h5_conversion` | no | `true` | A boolean. `true` makes every `perams` and `gen_perams` job convert the binary files quda_laph wrote into [HDF5 files](#hdf5-output-files) right after quda_laph, in the same SLURM job; see [HDF5 conversion](https://github.com/Tag-E/distillation_workspace/wiki/H5-conversion). Must be `true` in [production mode](#production-mode). |
| `cluster` | yes | | below |
| `paths` | yes | | below |
| `ensemble` | yes | | below |
| `jobs` | yes | | below; a non-empty list |

## `cluster`

The SLURM settings shared by all jobs, and the environment variables the job script exports.

| Key | Required | Default | Meaning |
| --- | --- | --- | --- |
| `account` | yes | | The budget (compute project) the core hours are billed to, written as `#SBATCH --account=<account>` (Slurm's `-A`/`--account`). It must be a non-empty string of letters, digits, `_`, `.` and `-`, and not the `CHANGE_ME` placeholder of `example.yaml` (in any capitalization). It is also the `{account}` placeholder of the paths. |
| `userid` | yes | | Your login name on the cluster, e.g. `doe1`: the `{userid}` placeholder of the paths, and part of the [production](#production-mode) home folder. A non-empty string of letters, digits, `_`, `.` and `-`. `generate_jobs.py` warns if a path uses it and it is not the name of the user running the script. |
| `partition` | yes | | The SLURM partition, `#SBATCH --partition=…` (e.g. `dc-gpu`, or `dc-gpu-devel` for short tests). |
| `time` | no | `"00:10:00"` | The default wall-time limit of the jobs; a job's own `slurm.time` takes precedence. Quote it. |
| `mail_user` | no | none | If set, the job script gets `#SBATCH --mail-user=…` and `#SBATCH --mail-type=…`. Not checked: replace `example.yaml`'s `CHANGE_ME`, or delete the key. |
| `mail_type` | no | `ALL` | The SLURM mail type; only used together with `mail_user`. |
| `openblas_threads` | no | `16` | exported as `OPENBLAS_NUM_THREADS` |
| `omp_threads` | no | `16` | exported as `OMP_NUM_THREADS` |
| `quda_enable_p2p` | no | `0` | exported as `QUDA_ENABLE_P2P` |
| `quda_enable_gdr` | no | `1` | exported as `QUDA_ENABLE_GDR` |
| `quda_enable_dslash_policy` | no | `"0,1,6,7"` | exported as `QUDA_ENABLE_DSLASH_POLICY` |
| `h5_modules` | no | `[Python, SciPy-bundle, h5py]` | The environment modules the [HDF5 conversion](https://github.com/Tag-E/distillation_workspace/wiki/H5-conversion) loads after quda_laph, to get a `python3` with numpy and h5py on the compute nodes. A non-empty list of module names (letters, digits, `.`, `_`, `+`, `-`, `/`). |
| `h5_tasks_per_node` | no | `16` | Converter processes per node of the job, in the [HDF5 conversion](https://github.com/Tag-E/distillation_workspace/wiki/H5-conversion). A positive integer. |
| `analysis_modules` | no | `[matplotlib]` | The environment modules the [perambulator analysis](https://github.com/Tag-E/distillation_workspace/wiki/Perambulator-analysis) loads on top of `h5_modules`, so that `python3` can also import matplotlib. Only used by jobs submitted with `run_jobs.py --analyze`. A list of module names, which may be empty (`[]`) if `h5_modules` provide matplotlib already. |

The job script also sets `CUDA_VISIBLE_DEVICES=0,…,gpus_per_node-1`.

## `paths`

| Key | Required | Meaning |
| --- | --- | --- |
| `homefolder` | yes | An absolute folder that other paths build on through `{homefolder}`, e.g. `"/p/scratch/my_project/doe1/work"`. It may use `{account}`, `{userid}`, `{ensemble_name}`, `{flavor}`, `{date}` and `{timestamp}`. In [production mode](#production-mode) it must be `/p/scratch/{account}/{userid}/production`. It is created as the parent of the folders jobs write to: with the default [job files](#job-files), it holds the files of every job. |
| `production` | yes | `true` or `false` (unquoted). `true` switches on [production mode](#production-mode). With `false`, `generate_jobs.py` records what the run produces, so that `clean_devel_data.py` can delete it later (see [Devel data](https://github.com/Tag-E/distillation_workspace/wiki/Devel-data)). |
| `gauge_config_file` | yes | Path of the gauge configuration, with the `{cfg}` placeholder, e.g. `"/data/ens/cfg_{cfg}.lime"`. Written as `<FileName>` of `<GaugeConfigurationInfo>`. If absolute, the file must exist for every config number. |
| `output_dir` | yes | Base directory of the run directories, `<output_dir>/cfg<NNNN>/`, where the jobs run (their working directory) and the relative paths of the jobs point. Put it on scratch storage, e.g. `"{homefolder}/run_folders/{ensemble_name}"`, the value of the [production layout](#production-mode) (in production mode, the only one allowed). A relative path is taken relative to the directory you run `generate_jobs.py` from; prefer an absolute one. `generate_jobs.py` creates it. See [Submitting jobs](https://github.com/Tag-E/distillation_workspace/wiki/Submitting-jobs#the-run-directory). |
| `cfg` | one of the two | A single config number (an integer). |
| `cfg_range` | one of the two | A range of config numbers, `{min: …, max: …, step: …}` (integers, `step` not 0). |
| `input_xml_file`, `submit_script_file`, `slurm_job_file`, `slurm_out_file`, `quda_laph_log_file`, `run_log_stub` | no | Where the files of each job go: see [Job files](#job-files). |
| `h5_eigenvectors_file`, `h5_eigenvalues_file`, `h5_perambulators_file`, `h5_gen_perambulators_file` | no | Where the HDF5 conversion of the jobs' output goes: see [HDF5 output files](#hdf5-output-files). |

### Job files

Six optional keys of `paths` say where the files of each job go. Each is filled in once per config number and job,
and the file is written **once**, at that place: nothing is copied. Left out, a key gets its default, which is
also the only value allowed in [production mode](#production-mode). The defaults name each file after its config
number, its job **and the `{timestamp}` of the run of `generate_jobs.py` that wrote it** (all but the run-log stub):
generating the jobs of a config again later, e.g. to add source times to a perambulator, gives new files next to
the old ones, and never overwrites the input XML, scripts and logs of an earlier run. They stay as the record of
what each run computed, and when.

| Key | The file | Written by | Default |
| --- | --- | --- | --- |
| `input_xml_file` | quda_laph's input XML | `generate_jobs.py` | `{homefolder}/input_xml/{ensemble_name}/cfg{cfg}_{job}_timestamp{timestamp}_input_xml.xml` |
| `submit_script_file` | the submit script (see [Submitting jobs](https://github.com/Tag-E/distillation_workspace/wiki/Submitting-jobs#what-the-submit-script-does)) | `generate_jobs.py` | `{homefolder}/submit_script/{ensemble_name}/cfg{cfg}_{job}_timestamp{timestamp}_submit_script.sh` |
| `slurm_job_file` | the SLURM job script | `generate_jobs.py` | `{homefolder}/slurm_job/{ensemble_name}/cfg{cfg}_{job}_timestamp{timestamp}_slurm_job.sh` |
| `slurm_out_file` | SLURM's output of the job script (`#SBATCH --output`) | SLURM, when the job runs | `{homefolder}/slurm_out/{ensemble_name}/cfg{cfg}_{job}_timestamp{timestamp}_slurm_out.out` |
| `quda_laph_log_file` | quda_laph's own stdout and stderr | `srun`, when the job runs | `{homefolder}/quda_laph_log/{ensemble_name}/cfg{cfg}_{job}_timestamp{timestamp}_quda_laph_log.log` |
| `run_log_stub` | the stub of the [run logs](https://github.com/Tag-E/distillation_workspace/wiki/Run-logs): each one is `<stub>_time_<YYYYmmdd_HHMMSS>_jobid_<jobid>.log` | the submit script | `{homefolder}/run_logs/{ensemble_name}/cfg{cfg}` |

For example, the default input XML of the `perams` job of config 2000 of ensemble `A653`, generated on
16 November 2026 at 14:25:10, is `{homefolder}/input_xml/A653/cfg2000_perams_timestamp20261116_142510_input_xml.xml`,
and its run log `{homefolder}/run_logs/A653/cfg2000_time_20261116_143005_jobid_1234567.log`. `{cfg}` is not padded
here, as everywhere in the paths. The run logs need no `{timestamp}`: their names hold the time of submission and
the SLURM job id, so they are never overwritten, and each one records the `{timestamp}` of its generation (see
[Run logs](https://github.com/Tag-E/distillation_workspace/wiki/Run-logs)).

`generate_jobs.py` also links the first three from `jobs/<name>_timestamp<timestamp>/` (one folder per job and run
of `generate_jobs.py`), under the names they had in `jobs/<name>/` before: `in_params_<type>_cfg<NNNN>.xml`,
`in_job_<name>.sh` and `submit_job.sh` (see [Generating jobs](https://github.com/Tag-E/distillation_workspace/wiki/Generating-jobs#names-of-the-generated-files)).
The run logs are copied to `quda-laph-run/run_logs/` and `quda-laph-run/most_recent_run_log.log` (see
[Run logs](https://github.com/Tag-E/distillation_workspace/wiki/Run-logs#where-the-run-logs-are)).

The rules:

- **Absolute.** Each value must start with `/` or `{homefolder}`: `generate_jobs.py` writes the input XML and the
  scripts before the run directory exists, so they cannot be relative to it, as the other relative paths are.
- **One file per job.** Keep `{cfg}` and `{job}` in the five files (as the defaults do), or several jobs would
  write the same file. `generate_jobs.py` stops, before writing anything, if two jobs (or two keys of one job)
  give the same file. The jobs of a config may share `run_log_stub`, since the job id keeps their run logs apart.
- **One file per run of `generate_jobs.py`.** Keep `{timestamp}` in the five files too (as the defaults do, and
  as production requires): it is the same for every job of a batch, but differs from one run of `generate_jobs.py`
  to the next, so that a later run never overwrites the files of an earlier one. Without it, `generate_jobs.py`
  asks before it overwrites the files of an earlier run (or does so with `--overwrite`).
- **`slurm_out_file`** may not contain whitespace, `%` or `\`, also not through `{homefolder}`: it is written
  unquoted into the `#SBATCH --output=` line, where `%` starts one of SLURM's file-name patterns (`%j`, …). The
  other five may hold any character: the scripts quote them.
- **Submitting the same generation of a job again overwrites its `.out` and `.log`**, since their names stay the
  same (a new run of `generate_jobs.py` gives new names). Every submission keeps its own run log, though, named by
  its job id. And since the job reads its input XML where `generate_jobs.py` wrote it, regenerating a job into the
  same files (paths without `{timestamp}`) while it still waits in the queue changes the input it will start with
  (`generate_jobs.py` asks before it overwrites an existing file).

### HDF5 output files

With `h5_conversion` on (the default), every `perams` and `gen_perams` job converts the binary files it wrote into
HDF5 files at its end (see [HDF5 conversion](https://github.com/Tag-E/distillation_workspace/wiki/H5-conversion)). Four optional keys of `paths` say where they go.
Left out, a key gets its default, which is also the only value allowed in [production mode](#production-mode):

| Key | One HDF5 file per | Default |
| --- | --- | --- |
| `h5_eigenvectors_file` | config: the LapH eigenvectors | `{homefolder}/h5_data/{ensemble_name}/eigenvectors/cfg{cfg}/eigenvector_ens{ensemble_name}_cfg{cfg}.h5` |
| `h5_eigenvalues_file` | config: the LapH eigenvalues (only with a quda_laph build that saves them, see [Job types](https://github.com/Tag-E/distillation_workspace/wiki/Job-types#the-laph-eigenvalue-file)) | `{homefolder}/h5_data/{ensemble_name}/eigenvalues/cfg{cfg}/eigenvalue_ens{ensemble_name}_cfg{cfg}.h5` |
| `h5_perambulators_file` | config and source time `{tsrc}`: the perambulators | `{homefolder}/h5_data/{ensemble_name}/perambulators/cfg{cfg}/tsrc{tsrc}/perambulator_{flavor}_tsrc{tsrc}_ens{ensemble_name}_cfg{cfg}.h5` |
| `h5_gen_perambulators_file` | config, source time `{tsrc}` and sink time `{tsnk}`: the generalized perambulators | `{homefolder}/h5_data/{ensemble_name}/gen_perambulators/cfg{cfg}/tsrc{tsrc}/tsnk{tsnk}/gen_perambulator_{flavor}_tsrc{tsrc}_tsnk{tsnk}_ens{ensemble_name}_cfg{cfg}.h5` |

The rules:

- **Absolute, ending in `.h5`.** Each value must start with `/` or `{homefolder}`, and name an `.h5` file.
- **One file per config, source time and pair.** `{cfg}` is required in all four, `{tsrc}` in the last two and
  `{tsnk}` in the last one. `{job}` may be added, to give each job its own files.
- **No two sources for one file.** `generate_jobs.py` stops if two jobs (of any configs of the batch), or two tasks
  of one job, would convert *different* binary file sets into the same HDF5 file, e.g. the same source time
  computed into two different file lists. Two jobs that convert the same files (the eigenvectors and eigenvalues
  that the `perams` and the `gen_perams` job of a config share) are fine: the second one finds the HDF5 file up to
  date.
- **Used only while a job converts.** With `h5_conversion: false`, or without `perams` and `gen_perams` jobs, the
  four keys are ignored.

The folders are created by the conversion, when the job runs. See [HDF5 conversion](https://github.com/Tag-E/distillation_workspace/wiki/H5-conversion#the-hdf5-files)
for what the files hold.

### Choosing the config numbers

`cfg_range` follows Python's `range()`: **`max` is exclusive**, and a negative `step` counts down. For example,
`{min: 2000, max: 2104, step: 4}` gives 2000, 2004, …, 2100. An empty range is an error.

Both scripts accept an override on the command line, which replaces whatever the yaml says (with a warning):

```bash
fyn run generate_jobs.py --yaml run_details/my_run.yaml --cfg 2004
fyn run generate_jobs.py --yaml run_details/my_run.yaml --cfg-range 2000 2104 4
```

Without an override, the yaml must have exactly one of `cfg` and `cfg_range`. With an override, neither is needed.
`--cfg` and `--cfg-range` together are an error. Pass the same override to `run_jobs.py` as to
`generate_jobs.py`, so it looks for the same jobs.

## Production mode

With `paths.production: true`, everything a run writes must go to the fixed places of the production layout, so
that every production run is organized the same way. The layout is one structured file system under the home
folder, in which the data is found by its ensemble, then its kind, then its config number. **Every path is
fixed, except `paths.gauge_config_file`**: the gauge configuration is the input of the jobs, read where it already
is.

| Path | Must be |
| --- | --- |
| `paths.homefolder` | `/p/scratch/{account}/{userid}/production` |
| `paths.output_dir` (the run directories `<output_dir>/cfg<NNNN>/`) | `{homefolder}/run_folders/{ensemble_name}` |
| `smeared_gauge_file_name` (the smeared gauge field) | `{homefolder}/binary_data/{ensemble_name}/smeared_gauge_field/cfg{cfg}/smeared_gauge_field_ens{ensemble_name}_cfg{cfg}` |
| `smeared_quark_file_stub` (the LapH eigenvectors) | `{homefolder}/binary_data/{ensemble_name}/eigenvectors/cfg{cfg}/eigenvector_ens{ensemble_name}_cfg{cfg}` |
| `laph_eigenvalues_file_name` (the LapH eigenvalues, one file) | `{homefolder}/binary_data/{ensemble_name}/eigenvalues/cfg{cfg}/eigenvalue_ens{ensemble_name}_cfg{cfg}` |
| `file_list.file_name_stub` of a `perams` task, `perambulator_file_list.file_name_stub` of a `gen_perams` task (ordinary perambulators) | `{homefolder}/binary_data/{ensemble_name}/perambulators/cfg{cfg}/perambulator_{flavor}_ens{ensemble_name}_cfg{cfg}` |
| `file_list.file_name_stub` of a `gen_perams` task (generalized perambulators) | `{homefolder}/binary_data/{ensemble_name}/gen_perambulators/cfg{cfg}/gen_perambulator_{flavor}_ens{ensemble_name}_cfg{cfg}` |
| `paths.h5_eigenvectors_file` (the eigenvectors in HDF5) | `{homefolder}/h5_data/{ensemble_name}/eigenvectors/cfg{cfg}/eigenvector_ens{ensemble_name}_cfg{cfg}.h5` |
| `paths.h5_eigenvalues_file` (the eigenvalues in HDF5) | `{homefolder}/h5_data/{ensemble_name}/eigenvalues/cfg{cfg}/eigenvalue_ens{ensemble_name}_cfg{cfg}.h5` |
| `paths.h5_perambulators_file` (the perambulators in HDF5) | `{homefolder}/h5_data/{ensemble_name}/perambulators/cfg{cfg}/tsrc{tsrc}/perambulator_{flavor}_tsrc{tsrc}_ens{ensemble_name}_cfg{cfg}.h5` |
| `paths.h5_gen_perambulators_file` (the generalized perambulators in HDF5) | `{homefolder}/h5_data/{ensemble_name}/gen_perambulators/cfg{cfg}/tsrc{tsrc}/tsnk{tsnk}/gen_perambulator_{flavor}_tsrc{tsrc}_tsnk{tsnk}_ens{ensemble_name}_cfg{cfg}.h5` |
| `paths.input_xml_file` (the input XML) | `{homefolder}/input_xml/{ensemble_name}/cfg{cfg}_{job}_timestamp{timestamp}_input_xml.xml` |
| `paths.submit_script_file` (the submit script) | `{homefolder}/submit_script/{ensemble_name}/cfg{cfg}_{job}_timestamp{timestamp}_submit_script.sh` |
| `paths.slurm_job_file` (the SLURM job script) | `{homefolder}/slurm_job/{ensemble_name}/cfg{cfg}_{job}_timestamp{timestamp}_slurm_job.sh` |
| `paths.slurm_out_file` (SLURM's output) | `{homefolder}/slurm_out/{ensemble_name}/cfg{cfg}_{job}_timestamp{timestamp}_slurm_out.out` |
| `paths.quda_laph_log_file` (quda_laph's output) | `{homefolder}/quda_laph_log/{ensemble_name}/cfg{cfg}_{job}_timestamp{timestamp}_quda_laph_log.log` |
| `paths.run_log_stub` (the run logs) | `{homefolder}/run_logs/{ensemble_name}/cfg{cfg}` |

The four `h5_*` paths ([HDF5 output files](#hdf5-output-files)), the last six, the [job files](#job-files), and the
`laph_eigenvalues_file_name` of the jobs have these same paths as their defaults: leave them out of a production
yaml, and they are right. The other keys have no default, in production or not: write them out, as
`run_details/example.yaml` does. A production yaml that spells out the job files as they were before they got the
`{timestamp}` (`…/cfg{cfg}_{job}_input_xml.xml`) is refused, with the expected path in the message: add
`_timestamp{timestamp}` after `{job}`, as above, or delete those lines. The same table is the
comment at the top of `run_details/example.yaml`. Together, a production home folder looks like this (for ensemble
`A653`, the `perams` job of config 2000 with source time 12, and a `gen_perams` job with the pair 0 → 12):

```text
/p/scratch/<account>/<userid>/production/
├── binary_data/A653/                    quda_laph's binary data: <ensemble>/<kind>/cfg<cfg>/<name>_ens<ensemble>_cfg<cfg>
│   ├── smeared_gauge_field/cfg2000/smeared_gauge_field_ensA653_cfg2000
│   ├── eigenvectors/cfg2000/eigenvector_ensA653_cfg2000…
│   ├── eigenvalues/cfg2000/eigenvalue_ensA653_cfg2000
│   ├── perambulators/cfg2000/perambulator_ud_ensA653_cfg2000.<n>
│   └── gen_perambulators/cfg2000/gen_perambulator_ud_ensA653_cfg2000.<n>
├── h5_data/A653/                        the same data in HDF5 (wiki/H5-conversion.md)
│   ├── eigenvectors/cfg2000/eigenvector_ensA653_cfg2000.h5
│   ├── eigenvalues/cfg2000/eigenvalue_ensA653_cfg2000.h5
│   ├── perambulators/cfg2000/tsrc12/perambulator_ud_tsrc12_ensA653_cfg2000.h5
│   └── gen_perambulators/cfg2000/tsrc0/tsnk12/gen_perambulator_ud_tsrc0_tsnk12_ensA653_cfg2000.h5
├── run_folders/A653/cfg2000/            the run directory: the jobs' working directory
├── input_xml/A653/cfg2000_perams_timestamp<YYYYmmdd_HHMMSS>_input_xml.xml
├── submit_script/A653/cfg2000_perams_timestamp<YYYYmmdd_HHMMSS>_submit_script.sh
├── slurm_job/A653/cfg2000_perams_timestamp<YYYYmmdd_HHMMSS>_slurm_job.sh
├── slurm_out/A653/cfg2000_perams_timestamp<YYYYmmdd_HHMMSS>_slurm_out.out
├── quda_laph_log/A653/cfg2000_perams_timestamp<YYYYmmdd_HHMMSS>_quda_laph_log.log
└── run_logs/A653/cfg2000_time_<YYYYmmdd_HHMMSS>_jobid_<jobid>.log
```

The job files (input XML, scripts, `.out`, `.log`) come once per job and run of `generate_jobs.py`, named after its
`{timestamp}`: a second production run on config 2000 adds a second set next to the first. The run logs come once
per submission (the time of submission and the job id). The data has neither: it is found in the same place,
whichever run computed it.

Where the parameters go follows one rule: the **path** names every parameter that needs inversions of its own,
the **file** holds everything one such batch of inversions yields. The path has the ensemble, the config number,
the quark flavor (`{flavor}`, from `ensemble.action.flavor`: another flavor is another Dirac operator) and, for the
HDF5 files, the source time (and the sink time) as folders `tsrc<t>/` (`tsnk<t>/`). Inside a file are the sink or
insertion times, the eigenvector and spin indices and the Dirac matrices, and every (generalized) perambulator data
set ends in the axes (times, Nev, Nev, 4, 4): see [HDF5 conversion](https://github.com/Tag-E/distillation_workspace/wiki/H5-conversion#paths-and-axes). The smeared
gauge field and the LapH eigenvectors and eigenvalues do not depend on the quark action, so their names have no
flavor.

The data repeats the ensemble, the config number (and the flavor, source and sink time) in its file names, so that
a file still says what it holds once it is copied out of its folder. Note that the config folders of the data use
the config number as it is (`…/A653/eigenvectors/cfg42/`), like the job files, while the run directories always
have the zero-padded name of [Generating jobs](https://github.com/Tag-E/distillation_workspace/wiki/Generating-jobs#names-of-the-generated-files)
(`run_folders/A653/cfg0042/`).

Only `perams` and `gen_perams` jobs are allowed: `checks` and `merge` jobs are refused. (All production
perambulators of a config go to one file list, so there is nothing to merge.)

[`testing_mode`](#testing-mode) must be `false` (or left out): production runs compute the full set of
(generalized) perambulators. `testing_mode: true` together with `production: true` is refused.

`h5_conversion` must be `true` (or left out): every production data set is also converted to HDF5
([HDF5 conversion](https://github.com/Tag-E/distillation_workspace/wiki/H5-conversion)). `h5_conversion: false` together with `production: true` is refused.

Every HDF5 file a production job writes is recorded in `quda-laph-run/production_data.csv` when the job's
conversion succeeds: its name, shape, size, the time it was written, the job, and more (see
[The record of production files](https://github.com/Tag-E/distillation_workspace/wiki/H5-conversion#the-record-of-production-files)).

Production runs are not recorded for `clean_devel_data.py`, and it never deletes anything at, inside or above a
production home folder, of any account and user. Runs with `production: false` are recorded, so that their files
can be deleted when they are no longer needed (see [Devel data](https://github.com/Tag-E/distillation_workspace/wiki/Devel-data)). Keep their home folder apart from
the production one: with `production: false` and the production home folder, `generate_jobs.py` warns, and records
nothing there.

Every `gen_perams` task must give `computation_set.insertion_momentum_squared_max`, the
[momenta of the current](https://github.com/Tag-E/distillation_workspace/wiki/Generalized-perambulators#momenta-of-the-current) (0 for zero momentum only), so that
every production run states which momenta it computes; outside production the key may be left out (quda_laph then
uses 0). The momenta are an axis of the files, not a part of their paths. Since the generalized-perambulator stub is
fixed, all the `gen_perams` tasks of a production yaml must use the same value; and since the value is part of the
file headers, changing it for an ensemble whose files exist makes quda_laph abort: move those files away first. The
installed quda_laph must read the key (commit `5bec64d` or later, see
[the momentum probe](https://github.com/Tag-E/distillation_workspace/wiki/Build-variant-detection#the-momentum-probe)).

A path matches when it names the same file. It may be written with the placeholders, as in the table, or spelled
out (`/p/scratch/my_project/doe1/production/binary_data/A653/…`, `perambulator_ud_…`), and a doubled or trailing
`/` makes no difference.
`{cfg}` must be written exactly as in the table, though, not e.g. `{cfg:04d}`. Only `gauge_config_file` is free.
A path that does not match stops the scripts with a message that shows the expected path, spelled out for this
yaml:

```text
paths.production is true, so jobs[0].smeared_quark_file_stub must be '{homefolder}/binary_data/{ensemble_name}/eigenvectors/cfg{cfg}/eigenvector_ens{ensemble_name}_cfg{cfg}' (here '/p/scratch/my_project/doe1/production/binary_data/A653/eigenvectors/cfg{cfg}/eigenvector_ensA653_cfg{cfg}'), got 'eigvecs_{cfg}' - see wiki/The-run_details-yaml.md#production-mode
```

Production yamls written for an earlier layout are refused with this message: those with the data sorted by
kind first (`binary_data/<kind>/<ensemble>/<cfg>/`, `h5_data/<kind>/tsrc<t>/<ensemble>/<cfg>/`) and without the
flavor in the perambulators' names, and the even older ones (with the file names `eigenvector`, `perambulators` and
`gen_perambulators`, and a free `output_dir` and `smeared_gauge_file_name`). Since the data of a production run is
found through these paths, files already written under earlier paths are not reused: move them to the new paths
(the HDF5 files are converted again anyway, since the generalized perambulators changed their axis order), or
compute them again. Note that a `gen_perams` job reuses the smeared gauge field and the eigenvectors of a `perams`
job only when it finds them at its own paths. Eigenvectors computed before the eigenvalues were saved have no
eigenvalue file: quda_laph writes it only when it computes the eigenvectors (see
[Job types](https://github.com/Tag-E/distillation_workspace/wiki/Job-types#the-laph-eigenvalue-file)).

### The same layout outside production

Without production mode the layout is not enforced, and any path may be used. `run_details/example.yaml` follows
it all the same, for every path it writes, so a copy of it starts out with the structured file system. Its `checks`
and `merge` jobs, which production refuses, follow the same pattern:

| Path in `example.yaml` | Value |
| --- | --- |
| `log_file_stub` of a `checks` task (the check logs) | `{homefolder}/check_logs/{ensemble_name}/cfg{cfg}/check_log_ens{ensemble_name}_cfg{cfg}` |
| `file_list` of a `checks` task, `output_file_list` of a `merge` task | the ordinary perambulators of the layout |
| `input_file_lists` of a `merge` task (partial file lists) | the ordinary perambulators of the layout, with `_part1`, `_part2`, … appended |

So a copy of `example.yaml` becomes a production yaml by setting `production: true` and the production
`homefolder`, and deleting the `checks` and `merge` jobs; a test makes sure it stays that way (see
[Testing](https://github.com/Tag-E/distillation_workspace/wiki/Testing#test_path_policypy)).

The production home folder is built from `cluster.account`, the Slurm budget. This assumes that the budget has the
same name as the project folder on scratch, `/p/scratch/<project>`, as is usual on the JSC systems.

### Changing the production layout

The layout is defined in one place: the table `PRODUCTION_LAYOUT` at the top of
`quda-laph-run/scripts/path_policy.py`, with the allowed job types in `PRODUCTION_JOB_TYPES` next to it. The keys
of the table name what the files hold (`homefolder`, `run_dirs`, `smeared_gauge`, `eigenvectors`, `eigenvalues`,
`perambulators`, `gen_perambulators`, `h5_eigenvectors`, `h5_eigenvalues`, `h5_perambulators`,
`h5_gen_perambulators`, and
`input_xml`, `submit_script`, `slurm_job`, `slurm_out`, `quda_laph_log`, `run_log` for the job files); which yaml
key holds what is listed in `PATHS_FIELDS`, `H5_FIELDS`, `JOB_FILE_FIELDS` and `JOB_PATH_FIELDS`, in the same file.

- To move a kind of file, edit its string in `PRODUCTION_LAYOUT`. For a job file, an HDF5 output file or the LapH
  eigenvalue file, this also moves the files of every yaml that leaves its key out, production or not, since the
  table is also their default.
- A new path key that `perams` or `gen_perams` jobs write needs an entry for its content too: every path a
  production job writes is fixed, and a test fails as long as one is not.

Then update the table above, the comment at the top of `quda-laph-run/run_details/example.yaml`, the paths of its
jobs, and `tests/quda_laph_run/fixtures/production.yaml`, and run the tests (see
[Testing](https://github.com/Tag-E/distillation_workspace/wiki/Testing#the-tests-of-quda-laph-run)): they check that the table and the comment list every entry,
and that `example.yaml` still passes as a production yaml.

## Testing mode

Since quda_laph commit `5a27c74`, the perambulator tasks compute the **full set** unless their input selects
less. For each computation this is:

| Job type | Computed by default: the full set | Keys that select less |
| --- | --- | --- |
| `perams` | all `number_laph_eigvecs` source LapH eigenvectors of the source time | `indices`, or `index_min` and `index_max` |
| `gen_perams` | all source LapH eigenvectors, every insertion time from `min(source_time, sink_time)` to `max(source_time, sink_time)`, and all 16 Dirac matrices $`{\gamma_1^i \gamma_2^j \gamma_3^k \gamma_4^l}`$ | `indices`/`index_min`/`index_max`, `insertion_times`/`insertion_time_min`/`insertion_time_max`, and `insertion_gammas` |

The details of the keys are on [Job types](https://github.com/Tag-E/distillation_workspace/wiki/Job-types#computations) and
[Generalized perambulators](https://github.com/Tag-E/distillation_workspace/wiki/Generalized-perambulators#rules). Whether they may select less is decided by the
top-level key `testing_mode`, a yaml boolean:

- **`false`, the default.** Leave the selection keys out, and every computation is the full set. If they are given
  anyway, they must select exactly the full set, e.g. `index_min: 0, index_max: 31` with 32 eigenvectors, or the 16
  default matrices in their default order: quda_laph accepts these too. Anything else stops `generate_jobs.py` and
  `run_jobs.py` with a message naming the key, e.g.

  ```text
  jobs[1].perambulator_tasks[0].computation_set.computations[0]: selects 3 of the 32 source LapH eigenvectors - that is only allowed with the top-level 'testing_mode: true' (without these keys the full set is computed, the default); remove 'indices'/'index_min'/'index_max', or set testing_mode: true for a test run
  ```

- **`true`.** The keys may select subsets, e.g. for a short test run. Every `LAPH_QUARK_PERAMBULATORS` and
  `LAPH_GENER_PERAMBULATORS` task of the input XML then gets `<TestingMode>true</TestingMode>`, without which
  quda_laph refuses a subset; it prints a `TESTING MODE is ON` banner into the job's log. `generate_jobs.py` prints
  `Testing mode: on` and warns that the output files may not hold the full set.

More about it:

- It is refused in [production mode](#production-mode).
- The momenta of the current of a `gen_perams` task (`insertion_momentum_squared_max`) are not a selection: they are a
  physics choice, allowed in every mode, and required in production (see
  [Generalized perambulators](https://github.com/Tag-E/distillation_workspace/wiki/Generalized-perambulators#momenta-of-the-current)).
- `checks` jobs do not depend on it: `LAPH_CHECK_PERAMBULATORS` only reads files, so it may check any subset, and
  each of its checks still names its eigenvectors. `merge` jobs have no selection at all.
- quda_laph builds without testing mode (upstream `develop` and `ccmake_compat`) ignore the tag, and compute
  whatever is selected: `perams` jobs run on every build, with the same rules applied by `generate_jobs.py`.
  `gen_perams` jobs need a build from commit `5a27c74` on (see
  [Generalized perambulators](https://github.com/Tag-E/distillation_workspace/wiki/Generalized-perambulators#which-quda_laph-builds-can-run-them)).
- The switch only exists in the yaml: run the jobs of a test with a yaml of its own, with its own output stubs, so
  that their partial files never mix with production data.

## `ensemble`

The physics of the ensemble, shared by every job. All keys are required, except where noted. The table gives the
XML tag each key is written to.

| Key | XML tag | Meaning |
| --- | --- | --- |
| `name` | `<EnsembleName>` | Name of the ensemble, as quda_laph stores it in the headers of its files. |
| `lattice_extents` | `<XYZTExtents>` | The lattice size, a list of four positive integers X Y Z T. T bounds every source, sink and insertion time. |
| `file_format` | `<FileFormat>` | Format of the gauge configuration file, e.g. `SZINQIO`. |
| `config_type` | `<ConfigType>` | Type of the gauge configuration, e.g. `WilsonImproved`. |
| `cpu_precision` | `<CPUPrecision>` | e.g. `double` |
| `cuda_precision` | `<CUDAPrecision>` | e.g. `double` |
| `cuda_sloppy_precision` | `<CUDASloppyPrecision>` | e.g. `single` |
| `gluon_stout_smearing.link_iterations` | `<LinkIterations>` | Number of stout-smearing steps of the gauge links. |
| `gluon_stout_smearing.link_staple_weight` | `<LinkStapleWeight>` | Staple weight of the stout smearing. |
| `quark_laph_smearing.laph_sigma_cutoff` | `<LaphSigmaCutoff>` | Cutoff of the LapH quark smearing. |
| `quark_laph_smearing.number_laph_eigvecs` | `<NumberLaphEigvecs>` | Number of LapH eigenvectors, a positive integer. Bounds every explicit eigenvector index. |
| `action.name` | `<Name>` of `<QuarkActionInfo>` | e.g. `WILSON_CLOVER` |
| `action.flavor` | `<Flavor>` | e.g. `ud` |
| `action.kappa` | `<Kappa>` | The hopping parameter. |
| `action.clover_coeff` | `<clovCoeff>` | The clover coefficient (quda_laph's spelling of the tag). |
| `action.fermion_time_bc` | `<TimeBC>`, and `<FermionTimeBC>` in the perambulator tasks | e.g. `antiperiodic` |
| `action.exponential_clover` | `<ExponentialClover/>` | Optional, a boolean, default `false`. `true` selects the exponentiated Sheikholeslami-Wohlert clover term instead of the linear one. It needs a QUDA that implements the term (upstream QUDA does not), built with the default clover options, and a quda_laph built against it: see [Clover term build options](https://github.com/Tag-E/distillation_workspace/wiki/Clover-term-build-options#which-quda). `generate_jobs.py` refuses `perams` and `gen_perams` jobs with `true` for a quda_laph built against a QUDA without the term ([the exponential clover probe](https://github.com/Tag-E/distillation_workspace/wiki/Build-variant-detection#the-exponential-clover-probe)). |
| `eigensolver` | `<LaphEigenSolverInfo>` | Settings of the eigensolver that computes the LapH eigenvectors (below). Only required if the yaml has a `perams` or `gen_perams` job. |

Floats are written with 12 significant digits, to match quda_laph's own precision (see
[Generating jobs](https://github.com/Tag-E/distillation_workspace/wiki/Generating-jobs#floats-are-written-with-12-significant-digits)).

### `ensemble.eigensolver`

The `SMEAR_QUARK_FIELD` task of `perams` and `gen_perams` jobs computes the LapH eigenvectors with these
settings. A yaml with only `checks` and `merge` jobs, which read files already on disk, may leave the block out.
If it is needed, all six keys are required:

| Key | XML tag |
| --- | --- |
| `residual_tolerance` | `<ResidualTolerance>` |
| `max_iterations` | `<MaxIterations>` |
| `krylov_dimension` | `<KrylovDimension>` |
| `chebyshev_order` | `<ChebyshevOrder>` |
| `max_eigenvalue` | `<MaxEigenvalue>` |
| `cutoff_eigenvalue` | `<CutoffEigenvalue>` |

## `jobs`

A non-empty list of job templates. Each is applied to every config number.

### Keys of every job

| Key | Required | Meaning |
| --- | --- | --- |
| `type` | yes | `perams`, `checks`, `merge` or `gen_perams`: see [Job types](https://github.com/Tag-E/distillation_workspace/wiki/Job-types) and [Generalized perambulators](https://github.com/Tag-E/distillation_workspace/wiki/Generalized-perambulators). |
| `name` | no | Name of the job template; the default is the `type`. The job's folders `jobs/<name>_cfg<NNNN>_timestamp<timestamp>/` (one per run of `generate_jobs.py`) and its SLURM job name are named after it, and it is the `{job}` of the [job files](#job-files) (so it must be a plain folder name of letters, digits, `_`, `.` and `-` while a job file uses `{job}`, as the defaults do). Two templates with the same name (e.g. two `perams` jobs without `name`) are an error. |
| `slurm` | yes | The resources of the job (below). |
| type-specific keys | | the task blocks of each job type |

`config_number` is no longer a job key: a job that has one is refused with a hint to use `paths.cfg` or
`paths.cfg_range`.

### The `slurm` block

| Key | Required | Default | Meaning |
| --- | --- | --- | --- |
| `nodes` | yes | | Number of nodes, a positive integer: `#SBATCH -N`. |
| `gpus_per_node` | yes | | GPUs per node, a positive integer: `#SBATCH --gres=gpu:<n>`. The job runs one MPI rank per GPU, `srun -n nodes×gpus_per_node`. |
| `npartitions` | yes | | How the lattice is split over the ranks: four positive integers X Y Z T, passed as `-npartitions`. Each must divide the lattice extent of its direction, and their product must equal `nodes × gpus_per_node`. |
| `time` | no | `cluster.time`, else `"00:10:00"` | Wall-time limit of this job, `#SBATCH -t`. Quote it. |
| `job_name` | no | the job's name, `<name>_cfg<NNNN>` | `#SBATCH -J` |
| `gpu_monitor` | no | `false` | A boolean. `true` logs GPU utilization with `nvidia-smi` while the job runs; see [Run logs](https://github.com/Tag-E/distillation_workspace/wiki/Run-logs#gpu-monitor). |

For example, a 32³×64 lattice on 4 nodes with 4 GPUs each can use `npartitions: [2, 2, 2, 2]` (16 ranks, every
extent divisible by 2).

## How the yaml is checked

`generate_jobs.py` and `run_jobs.py` check the whole yaml before they write or submit anything. The checks
reproduce the input errors that quda_laph itself would raise, but only after the job had waited in the queue and
done its smearing. A problem stops the script with one line, `<yaml path>: <message>`, and exit status 1, so
fix it and run again: the next problem, if any, is reported then.

The checks cover:

- the `cluster.account` rules, `cluster.partition`, `cluster.userid`, `paths.homefolder`, `paths.production`,
  `paths.gauge_config_file` (with `{cfg}`) and `paths.output_dir`;
- `testing_mode`: a boolean, not `true` in production mode, and the only way for a `perams` or `gen_perams` job to
  select less than the full set (see [Testing mode](#testing-mode));
- every path: its [placeholders](#placeholders-in-paths) and where they are used, the rules of the
  [job files](#job-files), and in [production mode](#production-mode) the production layout and job types;
- every required `ensemble` key, the lattice extents, the number of eigenvectors, `exponential_clover`, and the
  eigensolver block when a job needs it;
- for every job: its type, its `slurm` block, and its task blocks (see [Job types](https://github.com/Tag-E/distillation_workspace/wiki/Job-types#perams-jobs));
- that generalized perambulator stubs differ from ordinary ones, that `insertion_momentum_squared_max` is given in
  production mode, an integer ≥ 0 without aliasing on the lattice, and the same for all the tasks that write one
  generalized-perambulator stub (see [Generalized perambulators](https://github.com/Tag-E/distillation_workspace/wiki/Generalized-perambulators#rules));
- that the LapH eigenvalue file of each `perams` and `gen_perams` job is neither its smeared gauge file nor one of
  its eigenvector files, and is shared by the jobs that share the eigenvector stub (see
  [Job types](https://github.com/Tag-E/distillation_workspace/wiki/Job-types#the-laph-eigenvalue-file));
- that job names are unique;
- the config numbers, `cfg`/`cfg_range` or the command-line override.

They are designed so that a yaml which passes always renders: every key that a template reads without a default
is checked, and so is every placeholder. [Testing](https://github.com/Tag-E/distillation_workspace/wiki/Testing#test_schemapy) describes the test that enforces this.

These checks only read the yaml. Looking at the disk is left to `generate_jobs.py`, after them: it checks that the
gauge configurations exist and that no two jobs share a job file, and creates the folders the jobs write into (see
[Absolute and relative paths](#absolute-and-relative-paths)).

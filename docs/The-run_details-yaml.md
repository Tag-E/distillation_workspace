# The `run_details` yaml

A `run_details` yaml file describes everything about a batch of quda_laph jobs: where to bill them, which gauge
configurations to use, the physics of the ensemble, and the jobs themselves. This page is the reference of its
keys. The job-specific keys are on [Job types](Job-types.md) and
[Generalized perambulators](Generalized-perambulators.md).

## Getting a yaml

```bash
cd quda-laph-run
cp run_details/example.yaml run_details/my_run.yaml
```

`run_details/example.yaml` is a documented example with all four job types; copy it rather than editing it in
place. Every other file in `run_details/` is git-ignored, so real account names and paths never reach GitHub.

Both `generate_jobs.py` and `run_jobs.py` take the file with `--yaml`. Without `--yaml`, they use the only
`*.yaml` file in `run_details/` other than `example.yaml`, and stop if there is none or more than one. Only the
extension `.yaml` counts, not `.yml`.

## The overall shape

```yaml
verbosity: none            # optional
testing_mode: false        # optional: true allows subsets of the perambulators, for test runs

cluster:                   # where and how the jobs run
  account: my_budget
  userid: doe1
  partition: dc-gpu
  # ...

paths:                     # home folder, input gauge configurations, output directory, config numbers
  homefolder: "/p/scratch/my_project/doe1/work"
  production: false
  gauge_config_file: "/path/to/cfgs/cfg_{cfg}.lime"
  output_dir: "{homefolder}/runs"
  cfg: 2000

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
  Conversely, `paths.production` and `testing_mode` must be an unquoted `true` or `false`.
- **Typos are not reported.** Keys that the tools do not know are ignored, without a warning. A misspelled
  optional key (e.g. `gpu_monitr`) therefore silently keeps its default. Misspelled *required* keys are caught,
  because the correct key is then missing.

## Placeholders in paths

Every path of the yaml may contain placeholders in curly braces, which `generate_jobs.py` fills in. The paths are
the keys `homefolder`, `gauge_config_file` and `output_dir` of `paths`, and the file names and stubs of the jobs:
`smeared_gauge_file_name`, `smeared_quark_file_stub`, `file_list.file_name_stub`,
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

The job and directory names use the padded config number (`cfg0042`) instead, see
[Generating jobs](Generating-jobs.md#names-of-the-generated-files).

`{date}` and `{timestamp}` are taken **once**, when `generate_jobs.py` starts: every job of the batch gets the same
value, and the script prints it (`Generation time: …`). Running `generate_jobs.py` again, e.g. with `--overwrite`,
gives new values. So jobs that must find each other's files through such a path, e.g. the jobs of one config that
share the run directory when `output_dir` contains `{date}`, have to be generated together.

Where they may be used:

- `{cfg}` is required in `paths.gauge_config_file`, written exactly so (the literal text `{cfg}`).
- `paths.homefolder` may use neither `{cfg}` (the home folder is the same for every config number) nor
  `{homefolder}`.
- The paths a job only **reads** may not use `{date}` or `{timestamp}`: their files were written by an earlier run,
  at another time. These are `paths.gauge_config_file`, the `file_list` of a `checks` task and the
  `input_file_lists` of a `merge` task.
- `{account}`, `{userid}` and `{ensemble_name}` each stand for one folder name. When a path uses one of them, its
  value may only contain letters, digits, `_`, `.` and `-`. An ensemble name that no path uses is not restricted.
- Everything else is accepted everywhere.

The paths are checked with the rest of the yaml, before anything is written. Curly braces may only enclose one of
the placeholders above, and `{cfg}` alone may carry a Python format spec, e.g. `{cfg:04d}` for a zero-padded
4-digit number (but not in `gauge_config_file`, and not where [production mode](#production-mode) fixes the path).
Anything else, such as an unknown name, `{}`, `{{` or a single brace, is refused with a message that names the key.
A file name or stub may not end in `/`.

## Absolute and relative paths

quda_laph never creates folders: a file it writes can only go into a folder that exists when the job runs. The
tools therefore create the folders, and check the inputs, as follows:

| Path | A relative path is relative to | Folder created by |
| --- | --- | --- |
| `paths.output_dir` | the folder you run `generate_jobs.py` from | `generate_jobs.py`. The run directories `cfg<NNNN>/` inside it are created by `submit_job.sh`. |
| an **absolute** path a job writes to | | `generate_jobs.py`, for every config number: the folder that holds the file or the stub's files, e.g. `/scratch/eigvecs/2000/` for `/scratch/eigvecs/{cfg}/eigenvector` |
| a **relative** path a job writes to | the run directory, `<output_dir>/cfg<NNNN>/` | `submit_job.sh`, right after it creates the run directory, e.g. `eigvecs/2000/` for `eigvecs/{cfg}/eigenvector`. A bare file name such as `smeared_quark_field_{cfg}` needs no folder. |
| `paths.gauge_config_file` | the run directory | none: the file must exist. `generate_jobs.py` stops if an absolute one is missing for any config number (also with `--dry-run`). A relative one is not checked. |
| the paths a `checks` or `merge` job reads | the run directory | none: `generate_jobs.py` warns if the folder of an absolute one does not exist, unless a job of the same yaml writes there |
| `paths.homefolder` | (must be absolute) | none of its own: it is created only as the parent of a folder above |

The paths jobs write to are `smeared_gauge_file_name`, `smeared_quark_file_stub`, the `file_list` and
`perambulator_file_list` of `perams` and `gen_perams` tasks, the `log_file_stub` of `checks` tasks and the
`output_file_list` of `merge` tasks.

`generate_jobs.py` creates its folders after every check and after rendering every file, just before it writes
`jobs/`, and prints `Created folder …` for each. With `--dry-run` it only lists them (see
[Generating jobs](Generating-jobs.md#what-it-does-in-order)). Folders a job only reads are never created, since that
would hide a typo.

## Top level

| Key | Required | Default | Meaning |
| --- | --- | --- | --- |
| `verbosity` | no | `none` | quda_laph's default verbosity, written as the root `<Verbosity>` of the input XML. Tasks can override it with their own `verbosity`. |
| `testing_mode` | no | `false` | A boolean. `true` lets `perams` and `gen_perams` jobs compute subsets of the perambulators, for test runs; see [Testing mode](#testing-mode). Not allowed in [production mode](#production-mode). |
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

The job script also sets `CUDA_VISIBLE_DEVICES=0,…,gpus_per_node-1`.

## `paths`

| Key | Required | Meaning |
| --- | --- | --- |
| `homefolder` | yes | An absolute folder that other paths build on through `{homefolder}`, e.g. `"/p/scratch/my_project/doe1/work"`. It may use `{account}`, `{userid}`, `{ensemble_name}`, `{date}` and `{timestamp}`. In [production mode](#production-mode) it must be `/p/scratch/{account}/{userid}/production`. It is created only as the parent of a folder a job writes to. |
| `production` | yes | `true` or `false` (unquoted). `true` switches on [production mode](#production-mode). |
| `gauge_config_file` | yes | Path of the gauge configuration, with the `{cfg}` placeholder, e.g. `"/data/ens/cfg_{cfg}.lime"`. Written as `<FileName>` of `<GaugeConfigurationInfo>`. If absolute, the file must exist for every config number. |
| `output_dir` | yes | Base directory of the run directories, `<output_dir>/cfg<NNNN>/`, where quda_laph writes its output (and relative paths of the jobs point). Put it on scratch storage, e.g. `"{homefolder}/runs"`. A relative path is taken relative to the directory you run `generate_jobs.py` from; prefer an absolute one. `generate_jobs.py` creates it. See [Submitting jobs](Submitting-jobs.md#the-run-directory). |
| `cfg` | one of the two | A single config number (an integer). |
| `cfg_range` | one of the two | A range of config numbers, `{min: …, max: …, step: …}` (integers, `step` not 0). |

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

With `paths.production: true`, the data of a run must go to the fixed places of the production layout, so that
every production run is organized the same way:

| Path | Must be |
| --- | --- |
| `paths.homefolder` | `/p/scratch/{account}/{userid}/production` |
| `smeared_quark_file_stub` (the LapH eigenvectors) | `{homefolder}/binary_data/eigenvectors/{ensemble_name}/{cfg}/eigenvector` |
| `file_list.file_name_stub` of a `perams` task, `perambulator_file_list.file_name_stub` of a `gen_perams` task (ordinary perambulators) | `{homefolder}/binary_data/perambulators/{ensemble_name}/{cfg}/perambulators` |
| `file_list.file_name_stub` of a `gen_perams` task (generalized perambulators) | `{homefolder}/binary_data/gen_perambulators/{ensemble_name}/{cfg}/gen_perambulators` |

Only `perams` and `gen_perams` jobs are allowed: `checks` and `merge` jobs are refused. (All production
perambulators of a config go to one file list, so there is nothing to merge.)

[`testing_mode`](#testing-mode) must be `false` (or left out): production runs compute the full set of
(generalized) perambulators. `testing_mode: true` together with `production: true` is refused.

A path matches when it names the same file. It may be written with the placeholders, as in the table, or spelled
out (`/p/scratch/my_project/doe1/production/binary_data/…`), and a doubled or trailing `/` makes no difference.
`{cfg}` must be written exactly as in the table, though, not e.g. `{cfg:04d}`. The other paths
(`gauge_config_file`, `output_dir`, `smeared_gauge_file_name`) are free. A path that does not match stops the
scripts with a message that shows the expected path, spelled out for this yaml:

```text
paths.production is true, so jobs[0].smeared_quark_file_stub must be '{homefolder}/binary_data/eigenvectors/{ensemble_name}/{cfg}/eigenvector' (here '/p/scratch/my_project/doe1/production/binary_data/eigenvectors/A653/{cfg}/eigenvector'), got 'eigvecs_{cfg}' - see docs/The-run_details-yaml.md#production-mode
```

The production home folder is built from `cluster.account`, the Slurm budget. This assumes that the budget has the
same name as the project folder on scratch, `/p/scratch/<project>`, as is usual on the JSC systems.

### Changing the production layout

The layout is defined in one place: the table `PRODUCTION_LAYOUT` at the top of
`quda-laph-run/scripts/path_policy.py`, with the allowed job types in `PRODUCTION_JOB_TYPES` next to it. The keys
of the table name what the files hold (`homefolder`, `eigenvectors`, `perambulators`, `gen_perambulators`); which
yaml key holds what is listed in `JOB_PATH_FIELDS`, in the same file.

- To move a kind of file, edit its string in `PRODUCTION_LAYOUT`.
- To fix the place of one more kind of file, e.g. the smeared gauge field, add an entry for its content
  (`smeared_gauge`).

Then update the table above and `quda-laph-run/tests/fixtures/production.yaml`, and run the tests (see
[Testing](Testing.md#the-tests-of-quda-laph-run)).

## Testing mode

Since quda_laph commit `5a27c74`, the perambulator tasks compute the **full set** unless their input selects
less. For each computation this is:

| Job type | Computed by default: the full set | Keys that select less |
| --- | --- | --- |
| `perams` | all `number_laph_eigvecs` source LapH eigenvectors of the source time | `indices`, or `index_min` and `index_max` |
| `gen_perams` | all source LapH eigenvectors, every insertion time from `min(source_time, sink_time)` to `max(source_time, sink_time)`, and all 16 Dirac matrices $`{\gamma_1^i \gamma_2^j \gamma_3^k \gamma_4^l}`$ | `indices`/`index_min`/`index_max`, `insertion_times`/`insertion_time_min`/`insertion_time_max`, and `insertion_gammas` |

The details of the keys are on [Job types](Job-types.md#computations) and
[Generalized perambulators](Generalized-perambulators.md#rules). Whether they may select less is decided by the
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
- `checks` jobs do not depend on it: `LAPH_CHECK_PERAMBULATORS` only reads files, so it may check any subset, and
  each of its checks still names its eigenvectors. `merge` jobs have no selection at all.
- quda_laph builds without testing mode (upstream `develop` and `ccmake_compat`) ignore the tag, and compute
  whatever is selected: `perams` jobs run on every build, with the same rules applied by `generate_jobs.py`.
  `gen_perams` jobs need a build from commit `5a27c74` on (see
  [Generalized perambulators](Generalized-perambulators.md#which-quda_laph-builds-can-run-them)).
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
| `action.exponential_clover` | `<ExponentialClover/>` | Optional, a boolean, default `false`. `true` selects the exponentiated Sheikholeslami-Wohlert clover term instead of the linear one. It needs a QUDA built with the default clover options, see [Clover term build options](Clover-term-build-options.md). |
| `eigensolver` | `<LaphEigenSolverInfo>` | Settings of the eigensolver that computes the LapH eigenvectors (below). Only required if the yaml has a `perams` or `gen_perams` job. |

Floats are written with 12 significant digits, to match quda_laph's own precision (see
[Generating jobs](Generating-jobs.md#floats-are-written-with-12-significant-digits)).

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
| `type` | yes | `perams`, `checks`, `merge` or `gen_perams`: see [Job types](Job-types.md) and [Generalized perambulators](Generalized-perambulators.md). |
| `name` | no | Name of the job template; the default is the `type`. The job's folder, script and output files are named `<name>_cfg<NNNN>`. Two templates with the same name (e.g. two `perams` jobs without `name`) are an error. |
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
| `gpu_monitor` | no | `false` | A boolean. `true` logs GPU utilization with `nvidia-smi` while the job runs; see [Run logs](Run-logs.md#gpu-monitor). |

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
- every path: its [placeholders](#placeholders-in-paths) and where they are used, and in
  [production mode](#production-mode) the production layout and job types;
- every required `ensemble` key, the lattice extents, the number of eigenvectors, `exponential_clover`, and the
  eigensolver block when a job needs it;
- for every job: its type, its `slurm` block, and its task blocks (see [Job types](Job-types.md#perams-jobs));
- that generalized perambulator stubs differ from ordinary ones (see
  [Generalized perambulators](Generalized-perambulators.md#rules));
- that job names are unique;
- the config numbers, `cfg`/`cfg_range` or the command-line override.

They are designed so that a yaml which passes always renders: every key that a template reads without a default
is checked, and so is every placeholder. [Testing](Testing.md#test_schemapy) describes the test that enforces this.

These checks only read the yaml. Looking at the disk is left to `generate_jobs.py`, after them: it checks that the
gauge configurations exist and creates the folders the jobs write into (see
[Absolute and relative paths](#absolute-and-relative-paths)).

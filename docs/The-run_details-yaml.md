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

cluster:                   # where and how the jobs run
  account: my_budget
  partition: dc-gpu
  # ...

paths:                     # input gauge configurations, output directory, config numbers
  gauge_config_file: "/path/to/cfgs/cfg_{cfg}.lime"
  output_dir: "/path/on/scratch/output"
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
  booleans and digits are integers. For `cluster.account`, the check tells you to quote it.
- **Typos are not reported.** Keys that the tools do not know are ignored, without a warning. A misspelled
  optional key (e.g. `gpu_monitr`) therefore silently keeps its default. Misspelled *required* keys are caught,
  because the correct key is then missing.

## The `{cfg}` placeholder

File names that depend on the gauge configuration contain `{cfg}`, which is replaced by the config number of each
job, **unpadded** (`2000`, `42`), like the names of the real `.lime` files. The job and directory names use the
padded form (`cfg0042`) instead, see [Generating jobs](Generating-jobs.md#names-of-the-generated-files).

`{cfg}` is required in `paths.gauge_config_file`, and accepted in every stub file name of the jobs:
`smeared_gauge_file_name`, `smeared_quark_file_stub`, `file_list.file_name_stub`,
`perambulator_file_list.file_name_stub`, `log_file_stub`, `output_file_list.file_name_stub` and
`input_file_lists[].file_name_stub`.

The replacement uses Python's `str.format(cfg=…)`. Other curly braces in these names therefore break generation
(with a Python error), and a format such as `{cfg:04d}` is not accepted in `gauge_config_file`, which must
contain the literal text `{cfg}`.

## Top level

| Key | Required | Default | Meaning |
| --- | --- | --- | --- |
| `verbosity` | no | `none` | quda_laph's default verbosity, written as the root `<Verbosity>` of the input XML. Tasks can override it with their own `verbosity`. |
| `cluster` | yes | | below |
| `paths` | yes | | below |
| `ensemble` | yes | | below |
| `jobs` | yes | | below; a non-empty list |

## `cluster`

The SLURM settings shared by all jobs, and the environment variables the job script exports.

| Key | Required | Default | Meaning |
| --- | --- | --- | --- |
| `account` | yes | | The budget (compute project) the core hours are billed to, written as `#SBATCH --account=<account>` (Slurm's `-A`/`--account`). It must be a non-empty string of letters, digits, `_`, `.` and `-`, and not the `CHANGE_ME` placeholder of `example.yaml` (in any capitalization). |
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
| `gauge_config_file` | yes | Path of the gauge configuration, with the `{cfg}` placeholder, e.g. `"/data/ens/cfg_{cfg}.lime"`. Written as `<FileName>` of `<GaugeConfigurationInfo>`. |
| `output_dir` | yes | Base directory of the run directories, `<output_dir>/cfg<NNNN>/`, where quda_laph writes its output. Put it on scratch storage. A relative path is taken relative to the directory you run `generate_jobs.py` from; prefer an absolute one. See [Submitting jobs](Submitting-jobs.md#the-run-directory). |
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

- the `cluster.account` rules, `cluster.partition`, `paths.gauge_config_file` (with `{cfg}`) and
  `paths.output_dir`;
- every required `ensemble` key, the lattice extents, the number of eigenvectors, `exponential_clover`, and the
  eigensolver block when a job needs it;
- for every job: its type, its `slurm` block, and its task blocks (see [Job types](Job-types.md#perams-jobs));
- that generalized perambulator stubs differ from ordinary ones (see
  [Generalized perambulators](Generalized-perambulators.md#rules));
- that job names are unique;
- the config numbers, `cfg`/`cfg_range` or the command-line override.

They are designed so that a yaml which passes always renders: every key that a template reads without a default
is checked. [Testing](Testing.md#test_schemapy) describes the test that enforces this.

# Generalized perambulators

A `gen_perams` job computes **generalized perambulators**: a local, zero-momentum Dirac matrix
$`{\Gamma}`$ inserted on a time slice $`{t}`$ between the source time $`{t_i}`$ and the sink time $`{t_f}`$,

```math
J_\Gamma(t_f, t, t_i) = V^\dagger(t_f)\, M^{-1}(t_f, t)\, \Gamma\, M^{-1}(t, t_i)\, V(t_i) ,
```

where $`{M}`$ is the Dirac matrix and $`{V(t)}`$ holds the LapH eigenvectors on time slice $`{t}`$. Each job runs
quda_laph's `LAPH_GENER_PERAMBULATORS` task, once per entry of `gen_perambulator_tasks`, after the same two
smearing tasks as a [`perams` job](Job-types.md#perams-jobs).

## The ordinary perambulators come for free

The same task also writes the **ordinary perambulators**

```math
\tau(t', t_0) = V^\dagger(t')\, M^{-1}(t', t_0)\, V(t_0) .
```

It projects the solutions it already has onto the LapH eigenvectors, with no extra inversion:

- for $`{t_0 = t_i}`$ (`source_time`): for the requested source eigenvectors (the source-leg solutions);
- for $`{t_0 = t_f}`$ (`sink_time`): for all eigenvectors (the sink-leg solutions). These are written only when the
  run actually inverts the sink leg. If all the generalized records of a computation are already on file, the sink
  leg is skipped, and missing $`{\tau(\cdot, t_f)}`$ records are not filled in.

They go to a separate file list, `perambulator_file_list`, in the same file format as a `perams` job, so `checks`
and `merge` jobs can read them. A source is inverted if either its generalized or its ordinary records are
missing, and only the missing kind is written. Records already on file are kept.

## Which quda_laph builds can run them

**The task exists only on quda_laph branches that add it**: it is not on upstream `develop` or `ccmake_compat`.
[Building a private branch that adds tasks](Choosing-a-branch-commit-or-fork.md#building-a-private-branch-that-adds-tasks)
shows how to build one.

`generate_jobs.py` always checks the installed binary for the task, even when `--variant` is given (which only
says which XML layout the build uses, not which tasks it has), and refuses `gen_perams` jobs with a rebuild hint
if the task is not there. It looks for `LAPH_GENER_PERAM`, the first 16 bytes of the task name (see
[Build variant detection](Build-variant-detection.md#why-only-16-bytes)). The task name is stored in the same way
as the `LAPH_CHECK_PERAMBULATORS` name that the variant probe finds, so a refusal means the task really is
missing.

The generated XML has the layout of quda_laph commit `beacecc` and later, where the task also writes the ordinary
perambulators. An earlier build of the task (commit `49eb768`) aborts on that XML, because of the second
`<FileListInfo>`. So `generate_jobs.py` also checks for `PerambulatorFile`, the first 16 bytes of the
`PerambulatorFileListInfo` tag, which only the newer version contains. If that check fails, it refuses with a
hint to update the checkout and rebuild.

## The yaml

The job has the same shape as a `perams` job: `smeared_gauge_file_name`, `smeared_quark_file_stub` and an
optional `smear_quark_field` (see [Job types](Job-types.md#keys-of-a-perams-job)), then the tasks:

```yaml
- type: gen_perams
  slurm: {nodes: 4, gpus_per_node: 4, time: "04:00:00", npartitions: [2, 2, 2, 2]}
  smeared_gauge_file_name: smeared_gauge_field_{cfg}
  smeared_quark_file_stub: smeared_quark_field_{cfg}
  gen_perambulator_tasks:
    - file_list:                       # generalized perambulators
        {file_name_stub: quark_gen_perambs_{cfg}, min_file_number: 0, max_file_number: 1000}
      perambulator_file_list:          # ordinary perambulators
        {file_name_stub: quark_perambs_from_gen_{cfg}, min_file_number: 0, max_file_number: 1000}
      inverter: {name: GCR_MULTIGRID}  # same as perams, including the optional mg_preconditioner
      extra_solution_checks: false     # optional
      verbosity: low                   # optional
      print_coefficients: false        # optional
      report_gflops: false             # optional
      computation_set:
        use_multi_src_inverter: true   # optional, default true
        num_sinks_before_project: 8    # 1 .. 4*number_laph_eigvecs
        num_sinks_in_project_batch: 8  # 1 .. num_sinks_before_project
        num_eigs_in_project_batch: 8   # 1 .. number_laph_eigvecs
        insertion_gammas: ["gamma4", "gamma3 gamma5", "1"]
        computations:
          - {source_time: 0, sink_time: 12, insertion_time_min: 2, insertion_time_max: 10, index_min: 0, index_max: 15}
          - {source_time: 0, sink_time: 12, insertion_times: [2, 4, 6, 8, 10], index_min: 16, index_max: 31}
```

### Keys of a generalized perambulator task

| Key | Required | XML | Meaning |
| --- | --- | --- | --- |
| `file_list` | yes | `<FileListInfo>` | The generalized perambulator files. Its stub is fixed in [production mode](The-run_details-yaml.md#production-mode). |
| `perambulator_file_list` | yes | `<PerambulatorFileListInfo>` | The ordinary perambulator files written alongside. Its stub is fixed in [production mode](The-run_details-yaml.md#production-mode), to the same file list as the `perams` jobs'. |
| `inverter` | yes | `<InverterInfo>` | As for `perams`: see [The inverter](Job-types.md#the-inverter). |
| `extra_solution_checks` | no | `<ExtraSolutionChecks/>` | Extra checks of the solutions. |
| `verbosity` | no | `<Verbosity>` | Overrides the root `verbosity`. |
| `print_coefficients` | no | `<PrintCoefficients/>` | Also prints the coefficients of the ordinary perambulators. |
| `report_gflops` | no | `<ReportGflops/>` | Report the performance. |
| `computation_set.use_multi_src_inverter` | no | `<UseMultiSrcInverter>` | A yaml boolean, default `true`. |
| `computation_set.num_sinks_before_project` | yes | `<NumSinksBeforeProject>` | Number of sources inverted together before the solutions are contracted and projected: 1 to 4 × `number_laph_eigvecs`. |
| `computation_set.num_sinks_in_project_batch` | yes | `<NumSinksInProjectBatch>` | Solutions per tile of the LapH projection of the ordinary perambulators: 1 to `num_sinks_before_project`. |
| `computation_set.num_eigs_in_project_batch` | yes | `<NumEigsInProjectBatch>` | Eigenvectors per tile of that projection: 1 to `number_laph_eigvecs`. |
| `computation_set.insertion_gammas` | yes | `<InsertionGammas>`, one `<Gamma>` each | The inserted matrices $`{\Gamma}`$ (below). |
| `computation_set.computations` | yes | one `<Computation>` each | Source, sink and insertion times, and source eigenvectors (below). |

The options are the same for every build, since the task exists only on branches based on `develop`.

## Rules

All of these, except when to run the jobs, are checked when the jobs are generated. They are the errors quda_laph
itself would raise, but only after the job had waited in the queue and done the smearing.

- **`insertion_gammas`** lists the matrices $`{\Gamma}`$, one `<Gamma>` each. Each entry is a product of factors
  read left to right, taken from `1`, `identity`, `gamma1`, `gamma2`, `gamma3`, `gamma4`, `gamma5`, `gammax`,
  `gammay`, `gammaz`, `gammat`, `gamma0`. Here `gammax`, `gammay`, `gammaz`, `gammat` are `gamma1` to `gamma4`,
  `gamma0` is `gamma4`, `1` and `identity` are the unit matrix, the basis is Dirac-Pauli, and
  `gamma5 = gamma4 gamma1 gamma2 gamma3`. An unquoted `1` is fine. The list order sets the gamma index in the
  output files. The same product may not appear twice: aliases are resolved and unit factors dropped first, so
  `gamma4` and `gamma0` together are rejected, as are `gamma5` and `1 gamma5`.
- **`computations`**: `source_time`, `sink_time` and every insertion time must lie in [0, T−1], where T is
  `lattice_extents[3]`.
  - The insertion times are either a non-empty list (`insertion_times`) or an inclusive range
    (`insertion_time_min`/`insertion_time_max`, with min ≤ max).
  - The source eigenvectors are given as for `perams` (`indices`, or `index_min` and `index_max`). Unlike
    `perams`, they can also be left out entirely, and then all `number_laph_eigvecs` are used.
  - Consecutive computations with the same `sink_time` (and insertion times contained in the first one's) reuse
    the sink-side inversions.
- **`use_multi_src_inverter`** must be a yaml boolean. It is written as `yes`/`no`, never as `true`/`false`:
  quda_laph treats any text other than yes/y as "no". When the key is absent, the tag is left out and quda_laph's
  default, yes, applies.
- **The batch sizes** are checked in quda_laph's order: `num_sinks_before_project`, then
  `num_eigs_in_project_batch`, then `num_sinks_in_project_batch`, with the ranges in the table above.
- **`file_list.file_name_stub`** (generalized perambulators) must differ from every ordinary perambulator stub in
  the same yaml, including the task's own `perambulator_file_list`. Ordinary stubs are the ones used by
  `perams`/`checks`/`merge` jobs and by every `gen_perams` `perambulator_file_list`. Generalized and ordinary
  perambulator files have different headers, and `generate_jobs.py` refuses a shared stub. The stubs are compared
  as paths, with `{homefolder}`, `{account}`, `{userid}` and `{ensemble_name}` filled in but `{cfg}`, `{date}`
  and `{timestamp}` as written, so `{homefolder}/p_{cfg}` and the same path spelled out are one stub. The output
  is one file per (source time, sink time, source spin). There is no check or merge task for these files yet.
- **`perambulator_file_list.file_name_stub`** (ordinary perambulators) may be shared with `perams`/`checks`/`merge`
  stubs, e.g. so that a `checks` job reads it, or so that all ordinary perambulators of a config end up in one file
  list. The output is one file per (source time, source spin), as for `perams`. If a `perams` job and a
  `gen_perams` job write the **same** stub, never run them for the same config at the same time, because both
  would write to the same files.

## Reusing the smearing of a `perams` job

`SMEAR_GAUGE_FIELD` and `SMEAR_QUARK_FIELD` both skip their work when their output files already exist. Giving a
`gen_perams` job the same `smeared_gauge_file_name`/`smeared_quark_file_stub` as a `perams` job of the same config
(as `example.yaml` does) therefore reuses that job's LapH eigenvectors instead of recomputing them. The two jobs
share the run directory `<output_dir>/cfg<NNNN>/`. If neither job has run yet for a config, don't run them at the
same time: one could start reading the smeared files while the other is still writing them.

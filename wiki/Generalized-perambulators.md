A `gen_perams` job computes **generalized perambulators**: a local Dirac matrix $`{\Gamma}`$ inserted at the site
$`{(\vec x, t)}`$, on a time slice $`{t}`$ between the source time $`{t_i}`$ and the sink time $`{t_f}`$, and
projected onto a three-momentum $`{\vec q}`$ of the inserted current,

```math
J_\Gamma(t_f, t, t_i; \vec q) = \sum_{\vec x} e^{-i \vec q \cdot \vec x}\,
  V^\dagger(t_f)\, M^{-1}(t_f; \vec x, t)\, \Gamma\, M^{-1}(\vec x, t; t_i)\, V(t_i) ,
```

where $`{M}`$ is the Dirac matrix and $`{V(t)}`$ holds the LapH eigenvectors on time slice $`{t}`$. At
$`{\vec q = 0}`$ this is the zero-momentum generalized perambulator of Peardon et al. (Eq. 22); the momenta are
described [below](#momenta-of-the-current). Each job runs
quda_laph's `LAPH_GENER_PERAMBULATORS` task, once per entry of `gen_perambulator_tasks`, after the same two
smearing tasks as a [`perams` job](https://github.com/Tag-E/distillation_workspace/wiki/Job-types#perams-jobs).

## The ordinary perambulators come for free

The same task also writes the **ordinary perambulators**

```math
\tau(t', t_0) = V^\dagger(t')\, M^{-1}(t', t_0)\, V(t_0) .
```

It projects the solutions it already has onto the LapH eigenvectors, with no extra inversion:

- for $`{t_0 = t_i}`$ (`source_time`): for the computed source eigenvectors, i.e. all of them unless
  [testing mode](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml#testing-mode) selects fewer (the source-leg solutions);
- for $`{t_0 = t_f}`$ (`sink_time`): for all eigenvectors (the sink-leg solutions). These are written only when the
  run actually inverts the sink leg. If all the generalized records of a computation are already on file, the sink
  leg is skipped, and missing $`{\tau(\cdot, t_f)}`$ records are not filled in.

They go to a separate file list, `perambulator_file_list`, in the same file format as a `perams` job, so `checks`
and `merge` jobs can read them. A source is inverted if either its generalized or its ordinary records are
missing, and only the missing kind is written. Records already on file are kept.

## The full set by default

Since quda_laph commit `5a27c74`, each computation, i.e. each pair of a source time $`{t_i}`$ and a sink time
$`{t_f}`$, covers everything its inversions give, at no extra inversion cost:

- all `number_laph_eigvecs` source LapH eigenvectors (the sink side always has all of them);
- every insertion time $`{t}`$ from $`{\min(t_i, t_f)}`$ to $`{\max(t_i, t_f)}`$, both included and without
  wrap-around through the time boundary, also when $`{t_f < t_i}`$;
- all 16 Dirac matrices $`{\Gamma_g}`$ below.

```math
\Gamma_g = \gamma_1^i \, \gamma_2^j \, \gamma_3^k \, \gamma_4^l , \qquad i, j, k, l = 0, 1 , \qquad g = i + 2j + 4k + 8l
```

The gamma index $`{g}`$ is the one stored in the record keys of the output files: $`{g = 0}`$ is the unit matrix,
$`{g = 3}`$ is $`{\gamma_1 \gamma_2}`$, $`{g = 15}`$ is $`{\gamma_1 \gamma_2 \gamma_3 \gamma_4}`$, in the
Dirac-Pauli basis; every file header holds the list with the 4×4 matrices. These 16 products are a basis of the
4×4 matrices, so every local Dirac structure ($`{\gamma_5}`$, $`{\gamma_\mu \gamma_5}`$, $`{\sigma_{\mu\nu}}`$, …)
is ±1 or ±i times one of them. A computation thus writes

```math
16 \times N_q \times (\lvert t_f - t_i \rvert + 1) \times N_\mathrm{ev} \times N_\mathrm{ev} \times 4 \times 4
```

complex numbers of generalized perambulators, with $`{N_\mathrm{ev}}`$ = `number_laph_eigvecs` and $`{N_q}`$ the
number of [momenta of the current](#momenta-of-the-current) (1 at zero momentum). The inversions do not depend on
the number of times, matrices and momenta, but the host memory of the sink leg grows with the number of insertion
times; quda_laph prints it in the log.

**Selecting less is for tests only.** The keys `insertion_gammas`, `insertion_times` (or `insertion_time_min`/
`insertion_time_max`) and `indices` (or `index_min`/`index_max`) select a subset, which quda_laph honours only in
testing mode, so they need the top-level [`testing_mode: true`](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml#testing-mode). Without it,
they are accepted only when they select exactly the default set (see [Rules](#rules)), and a real run simply leaves
them out.

## Momenta of the current

Since quda_laph commit `5bec64d`, the inserted current carries a three-momentum. The task's
`computation_set.insertion_momentum_squared_max`, $`{q^2_\mathrm{max}}`$ (written as
`<InsertionMomentumSquaredMax>`), selects every integer vector $`{\vec n = (n_x, n_y, n_z)}`$ with
$`{\vec n^2 \le q^2_\mathrm{max}}`$, the momentum being

```math
\vec q = 2\pi \left( \frac{n_x}{L_x}, \frac{n_y}{L_y}, \frac{n_z}{L_z} \right), \qquad
e^{-i \vec q \cdot \vec x} = e^{-2\pi i \, (n_x x / L_x + n_y y / L_y + n_z z / L_z)} ,
```

with $`{\vec x}`$ the global coordinates of the insertion site (origin at site 0). The number of momenta
$`{N_q}`$ is:

| $`{q^2_\mathrm{max}}`$ | 0 | 1 | 2 | 3 | 4 | 5 | 6 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| $`{N_q}`$ | 1 | 7 | 19 | 27 | 33 | 57 | 81 |

- **All momenta in one file.** The momenta cost no inversion of their own: quda_laph applies the phase in the
  contraction, after the inversions. So they are not part of the path of the output files: every HDF5 file has them
  as an axis,
  `genperamb[g, i_q, i_t, n, k, a, b]` (see [HDF5 files](https://github.com/Tag-E/distillation_workspace/wiki/HDF5-files#the-files)), with the list in its
  data set `momenta`. This is the rule of the [production layout](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml#production-mode): the
  path names what needs inversions of its own, the file holds what one batch of inversions yields.
- **The order.** By $`{\vec n^2}`$, then lexicographically by $`{(n_x, n_y, n_z)}`$, signed: index 0 is always
  `(0, 0, 0)`, and $`{q^2_\mathrm{max} = 1}`$ gives `(0,0,0) (-1,0,0) (0,-1,0) (0,0,-1) (0,0,1) (0,1,0) (1,0,0)`.
  The list is closed under $`{\vec q \to -\vec q}`$.
- **Momentum conservation.** With sink interpolators
  $`{O(\vec p) = \sum_{\vec x} e^{-i \vec p \cdot \vec x} O(\vec x)}`$ and their conjugates at the source,
  $`{\vec p_f = \vec p_i - \vec q}`$; for $`{\vec p_f = \vec p_i + \vec q}`$ use the entry of $`{-\vec q}`$.
- **Cost.** The inversions do not change. The contraction time and the size of the files (binary and HDF5) grow by
  $`{N_q}`$, and generate_jobs.py prints $`{N_q}`$ and the total size of the HDF5 files of the batch.
- **No aliasing.** The components run up to $`{n_\mathrm{max} = \lfloor \sqrt{q^2_\mathrm{max}} \rfloor}`$, and
  $`{n}`$ and $`{n - L}`$ give the same phase, so quda_laph requires $`{2 n_\mathrm{max} < L}`$ in every spatial
  direction (e.g. $`{q^2_\mathrm{max} \le 143}`$ on a $`{24^3}`$ lattice).
- **A physics choice, not a subset.** The key is allowed in every mode, with or without
  [testing mode](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml#testing-mode). It is **required in
  [production mode](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml#production-mode)**, so that every production run states its momenta.
  Elsewhere it may be left out, and quda_laph's default, 0 (zero momentum only), applies.
- **One value per file stub.** $`{q^2_\mathrm{max}}`$ and the list of momenta are part of the header of every
  generalized-perambulator file, and quda_laph aborts when an existing file of the stub has other momenta
  (`InsertionMomenta mismatch`). Files written before commit `5bec64d` count as $`{q^2_\mathrm{max} = 0}`$. See the
  [rules](#rules).

## Which quda_laph builds can run them

**The task exists only on quda_laph branches that add it**: it is not on upstream `develop` or `ccmake_compat`. It
is on the branch `gen-peramb` of the fork [Tag-E/quda_laph](https://github.com/Tag-E/quda_laph).
[Building a private branch that adds tasks](https://github.com/Tag-E/distillation_workspace/wiki/Choosing-a-branch-commit-or-fork#building-a-private-branch-that-adds-tasks)
shows how to build it.

`generate_jobs.py` always checks the installed binary for the task, even when `--variant` is given (which only
says which XML layout the build uses, not which tasks it has), and refuses `gen_perams` jobs with a rebuild hint
if the task is not there. It looks for `LAPH_GENER_PERAM`, the first 16 bytes of the task name (see
[Build variant detection](https://github.com/Tag-E/distillation_workspace/wiki/Build-variant-detection#why-only-16-bytes)). The task name is stored in the same way
as the `LAPH_CHECK_PERAMBULATORS` name that the variant probe finds, so a refusal means the task really is
missing.

The generated XML has the layout of quda_laph commit `beacecc` and later, where the task also writes the ordinary
perambulators. An earlier build of the task (commit `49eb768`) aborts on that XML, because of the second
`<FileListInfo>`. So `generate_jobs.py` also checks for `PerambulatorFile`, the first 16 bytes of the
`PerambulatorFileListInfo` tag, which only the newer version contains. If that check fails, it refuses with a
hint to update the checkout and rebuild.

The [momenta of the current](#momenta-of-the-current) need commit `5bec64d` or later. Earlier builds of the task
ignore `<InsertionMomentumSquaredMax>` and compute zero momentum only, so `generate_jobs.py` also checks for
`InsertionMomentu`, the first 16 bytes of the tag. Without it, it refuses a task that asks for
`insertion_momentum_squared_max` > 0, and every `gen_perams` job in production; otherwise it warns and generates the
jobs (see [the momentum probe](https://github.com/Tag-E/distillation_workspace/wiki/Build-variant-detection#the-momentum-probe)).

The generated XML also relies on the defaults of commit `5a27c74` (the [full set](#the-full-set-by-default)): it
has no `<InsertionGammas>` and no insertion times unless the yaml selects them, which earlier builds of the task
reject. So `generate_jobs.py` checks for `TestingMode` as well, the tag that commit introduced, and refuses a build
without it in the same way. A build that fails this check has the earlier form of the task, which needs explicit
lists: rebuild it from the current checkout of the branch.

Since commit `305cc6c`, a build of the task contracts the sink and source legs either on the CPU or on the GPU
(with cuBLAS), as chosen when quda_laph is built: on the GPU by default here, see
[the contraction of the generalized perambulators](https://github.com/Tag-E/distillation_workspace/wiki/Building-quda_laph#the-contraction-of-the-generalized-perambulators).
The input XML, the output files and the physics are the same for both, so the job tools neither need to know nor
check which one the binary has. The quda_laph log of each job says it, in the line `Generalized perambulator
contraction on …`, and the timing report at the end of the task splits the contraction into its parts.

## The yaml

The job has the same shape as a `perams` job: `smeared_gauge_file_name`, `smeared_quark_file_stub`, the optional
`laph_eigenvalues_file_name` and `smear_quark_field` (see [Job types](https://github.com/Tag-E/distillation_workspace/wiki/Job-types#keys-of-a-perams-job)), then
the tasks:

```yaml
- type: gen_perams
  slurm: {nodes: 4, gpus_per_node: 4, time: "04:00:00", npartitions: [2, 2, 2, 2]}
  smeared_gauge_file_name: smeared_gauge_field_{cfg}
  smeared_quark_file_stub: smeared_quark_field_{cfg}
  gen_perambulator_tasks:
    - file_list:                       # generalized perambulators
        {file_name_stub: quark_gen_perambs_{cfg}}
      perambulator_file_list:          # ordinary perambulators
        {file_name_stub: quark_perambs_from_gen_{cfg}}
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
        insertion_momentum_squared_max: 6  # momenta n^2 <= 6 (81); required in production, default 0
        computations:                  # the full set: 16 matrices, times 0..12, all eigenvectors
          - {source_time: 0, sink_time: 12}
```

With [`testing_mode: true`](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml#testing-mode), the same task may select subsets instead:

```yaml
      computation_set:
        # ... the batch sizes as above
        insertion_gammas: ["gamma4", "gamma3 gamma5", "1"]
        computations:
          - {source_time: 0, sink_time: 12, insertion_time_min: 2, insertion_time_max: 10, index_min: 0, index_max: 15}
          - {source_time: 0, sink_time: 12, insertion_times: [2, 4, 6, 8, 10], index_min: 16, index_max: 31}
```

### Keys of a generalized perambulator task

| Key | Required | XML | Meaning |
| --- | --- | --- | --- |
| `file_list` | yes | `<FileListInfo>` | The generalized perambulator files. Its stub is fixed in [production mode](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml#production-mode). |
| `perambulator_file_list` | yes | `<PerambulatorFileListInfo>` | The ordinary perambulator files written alongside. Its stub is fixed in [production mode](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml#production-mode), to the same file list as the `perams` jobs'. |
| `inverter` | yes | `<InverterInfo>` | As for `perams`: see [The inverter](https://github.com/Tag-E/distillation_workspace/wiki/Job-types#the-inverter). |
| `extra_solution_checks` | no | `<ExtraSolutionChecks/>` | Extra checks of the solutions. |
| `verbosity` | no | `<Verbosity>` | Overrides the root `verbosity`. |
| `print_coefficients` | no | `<PrintCoefficients/>` | Also prints the coefficients of the ordinary perambulators. |
| `report_gflops` | no | `<ReportGflops/>` | Report the performance. |
| `computation_set.use_multi_src_inverter` | no | `<UseMultiSrcInverter>` | A yaml boolean, default `true`. |
| `computation_set.num_sinks_before_project` | yes | `<NumSinksBeforeProject>` | Number of sources inverted together before the solutions are contracted and projected: 1 to 4 × `number_laph_eigvecs`. |
| `computation_set.num_sinks_in_project_batch` | yes | `<NumSinksInProjectBatch>` | Solutions per tile of the LapH projection of the ordinary perambulators: 1 to `num_sinks_before_project`. |
| `computation_set.num_eigs_in_project_batch` | yes | `<NumEigsInProjectBatch>` | Eigenvectors per tile of that projection: 1 to `number_laph_eigvecs`. |
| `computation_set.insertion_momentum_squared_max` | in [production mode](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml#production-mode) | `<InsertionMomentumSquaredMax>` | $`{q^2_\mathrm{max}}`$: the [momenta of the current](#momenta-of-the-current), all integer $`{\vec n}`$ with $`{\vec n^2 \le q^2_\mathrm{max}}`$. An integer ≥ 0, allowed in every mode. Left out (only outside production), no tag is written and quda_laph uses 0: zero momentum only. |
| `computation_set.insertion_gammas` | no | `<InsertionGammas>`, one `<Gamma>` each | The inserted matrices $`{\Gamma}`$ (below). Left out (the default), the 16 matrices of [the full set](#the-full-set-by-default) are used and no tag is written. Other lists need [testing mode](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml#testing-mode). |
| `computation_set.computations` | yes | one `<Computation>` each | Source and sink times, and optionally insertion times and source eigenvectors (below). |

The options are the same for every build, since the task exists only on branches based on `develop`.

## Rules

All of these, except when to run the jobs, are checked when the jobs are generated. They are the errors quda_laph
itself would raise, but only after the job had waited in the queue and done the smearing.

- **`insertion_gammas`** (optional) lists the matrices $`{\Gamma}`$, one `<Gamma>` each. Each entry is a product
  of factors read left to right, taken from `1`, `identity`, `gamma1`, `gamma2`, `gamma3`, `gamma4`, `gamma5`,
  `gammax`, `gammay`, `gammaz`, `gammat`, `gamma0`. Here `gammax`, `gammay`, `gammaz`, `gammat` are `gamma1` to
  `gamma4`, `gamma0` is `gamma4`, `1` and `identity` are the unit matrix, the basis is Dirac-Pauli, and
  `gamma5 = gamma4 gamma1 gamma2 gamma3`. An unquoted `1` is fine. The list order sets the gamma index in the
  output files. The same product may not appear twice: aliases are resolved and unit factors dropped first, so
  `gamma4` and `gamma0` together are rejected, as are `gamma5` and `1 gamma5`. Without
  [testing mode](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml#testing-mode), a list is accepted only if it is the default one, after
  resolving aliases, in the default order: `1`, `gamma1`, `gamma2`, `gamma1 gamma2`, `gamma3`, …,
  `gamma1 gamma2 gamma3 gamma4` (gamma index $`{g = i + 2j + 4k + 8l}`$, see
  [the full set](#the-full-set-by-default)). Note that `gamma5` is not in that list as such: the default has
  `gamma1 gamma2 gamma3 gamma4` at $`{g = 15}`$, the same matrix up to a sign.
- **`computations`**: `source_time` and `sink_time` are required; they and every insertion time must lie in
  [0, T−1], where T is `lattice_extents[3]`.
  - The insertion times are optional: left out, every time from `min(source_time, sink_time)` to
    `max(source_time, sink_time)` is used. Given, they are either a non-empty list (`insertion_times`) or an
    inclusive range (`insertion_time_min`/`insertion_time_max`, with min ≤ max). Without testing mode they must be
    exactly those default times (in any order); in testing mode any times in [0, T−1] are allowed, also outside
    source and sink.
  - The source eigenvectors are optional and given as for `perams` (`indices`, or `index_min` and `index_max`, see
    [Computations](https://github.com/Tag-E/distillation_workspace/wiki/Job-types#computations)): left out, all `number_laph_eigvecs` are used, and without testing
    mode a selection must cover all of them.
  - quda_laph sorts the computations by `sink_time` and inverts the sink leg once per sink time, keeping in memory
    the union of the insertion times of all the computations with that sink time. Computations in separate tasks
    do not share it, which is the way to trade inversions for memory.
- **`use_multi_src_inverter`** must be a yaml boolean. It is written as `yes`/`no`, never as `true`/`false`:
  quda_laph treats any text other than yes/y as "no". When the key is absent, the tag is left out and quda_laph's
  default, yes, applies.
- **The batch sizes** are checked in quda_laph's order: `num_sinks_before_project`, then
  `num_eigs_in_project_batch`, then `num_sinks_in_project_batch`, with the ranges in the table above.
- **`insertion_momentum_squared_max`** is an integer ≥ 0 (a yaml `true` is refused, although Python counts it as
  1), required in production mode, and must not alias: $`{2 \lfloor \sqrt{q^2_\mathrm{max}} \rfloor < L}`$ for each
  of the spatial `lattice_extents`. All the tasks that write one generalized-perambulator stub (`file_list`) must
  use the same value, a left-out key counting as 0, since the momenta are part of the files. In production
  the stub is fixed, so this means one value for all the `gen_perams` tasks of the yaml.
- **`file_list.file_name_stub`** (generalized perambulators) must differ from every ordinary perambulator stub in
  the same yaml, including the task's own `perambulator_file_list`. Ordinary stubs are the ones used by
  `perams`/`checks`/`merge` jobs and by every `gen_perams` `perambulator_file_list`. Generalized and ordinary
  perambulator files have different layouts, and `generate_jobs.py` refuses a shared stub. The stubs are compared
  as paths, with `{homefolder}`, `{account}`, `{userid}` and `{ensemble_name}` filled in but `{cfg}`, `{date}`
  and `{timestamp}` as written, so `{homefolder}/p_{cfg}` and the same path spelled out are one stub. The output
  is one HDF5 file per (source time, sink time): quda_laph replaces `{tsrc}` and `{tsnk}` in the stub, or appends
  `_tsrc<t>_tsnk<t>` (see [File names](https://github.com/Tag-E/distillation_workspace/wiki/HDF5-files#file-names)). There is no check or merge task for these
  files yet. The file of a pair holds its list of Dirac matrices, its insertion times and its momenta: every
  computation of a pair must select the same insertion times and Dirac matrices (`generate_jobs.py` refuses a yaml
  that does not), and files written with another list, e.g. by a test run with `insertion_gammas`, make quda_laph
  abort when it opens them. Give the new computation a new stub. The same holds for the momenta of the current:
  files written with another `insertion_momentum_squared_max` make quda_laph abort. `generate_jobs.py` cannot see the files already on disk: when you change the value for an ensemble
  whose files exist, move the old files away first (in production, where the stub is fixed), or give the new run a
  new stub.
- **`perambulator_file_list.file_name_stub`** (ordinary perambulators) may be shared with `perams`/`checks`/`merge`
  stubs, e.g. so that a `checks` job reads it, or so that all ordinary perambulators of a config end up in one file
  list. The output is one HDF5 file per source time, as for `perams`. In
  [production mode](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml#production-mode) it must be the stub of the `perams` jobs, and
  `run_details/example.yaml` does the same. If a `perams` job and a `gen_perams` job write the **same** file (a
  source time of the one is a source or sink time of the other), don't run them for the same config at the same
  time: quda_laph holds the file in memory and writes it whole, so the last write wins (`generate_jobs.py` warns,
  see [Jobs that write the same file](https://github.com/Tag-E/distillation_workspace/wiki/HDF5-files#jobs-that-write-the-same-file)).
- **Memory.** quda_laph holds up to two perambulator files and one generalized-perambulator file in host memory,
  split over the ranks: size the job (nodes, ranks per node) for it, see
  [Memory](https://github.com/Tag-E/distillation_workspace/wiki/HDF5-files#memory).
- **Restarts.** The files are written after each source spin; a job that was killed is completed by running it again
  with the same input (see [Restarts and killed jobs](https://github.com/Tag-E/distillation_workspace/wiki/HDF5-files#restarts-and-killed-jobs)).

## Reusing the smearing of a `perams` job

`SMEAR_GAUGE_FIELD` and `SMEAR_QUARK_FIELD` both skip their work when their output files already exist. Giving a
`gen_perams` job the same `smeared_gauge_file_name`/`smeared_quark_file_stub` as a `perams` job of the same config
(as `example.yaml` does) therefore reuses that job's LapH eigenvectors instead of recomputing them; the two jobs
must then share the [LapH eigenvalue file](https://github.com/Tag-E/distillation_workspace/wiki/Job-types#the-laph-eigenvalue-file) too. The two jobs
share the run directory `<output_dir>/cfg<NNNN>/`. If neither job has run yet for a config, don't run them at the
same time: one could start reading the smeared files while the other is still writing them.

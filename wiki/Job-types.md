Each entry of the yaml's `jobs` list has a `type`, which decides which quda_laph tasks its input XML runs. This
page describes `eigvecs` and `perams`, and the two jobs per config of production; `gen_perams` has its own page,
[Generalized perambulators](https://github.com/Tag-E/distillation_workspace/wiki/Generalized-perambulators). The keys every job has (`type`, `name`, `slurm`) are
on [The run_details yaml](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml#jobs).

## Overview

| `type` | quda_laph tasks, in order | Reads | Writes |
| --- | --- | --- | --- |
| `eigvecs` | `SMEAR_GAUGE_FIELD`, `SMEAR_QUARK_FIELD` | the gauge configuration | LapH eigenvectors and [eigenvalues](#the-laph-eigenvalue-file) (and the smeared gauge field, if named) |
| `perams` | `SMEAR_GAUGE_FIELD`, `SMEAR_QUARK_FIELD` (unless `run_smearing: false`), one `LAPH_QUARK_PERAMBULATORS` per `perambulator_tasks` entry | the gauge configuration (and, without the smearing, the eigenvector file) | LapH eigenvectors and eigenvalues (with the smearing), perambulators |
| `gen_perams` | `SMEAR_GAUGE_FIELD`, `SMEAR_QUARK_FIELD` (unless `run_smearing: false`), one `LAPH_GENER_PERAMBULATORS` per entry | the same | generalized and ordinary perambulators ([details](https://github.com/Tag-E/distillation_workspace/wiki/Generalized-perambulators)) |

All tasks of one job run one after the other in a single quda_laph run. `generate_jobs.py` checks that the
installed quda_laph is commit `5deb7e3` or later of the fork before it writes anything (see
[the minimum version](https://github.com/Tag-E/distillation_workspace/wiki/Build-variant-detection#the-minimum-version)).
Every job checks its HDF5 files at its end (see
[HDF5 files](https://github.com/Tag-E/distillation_workspace/wiki/HDF5-files#the-check-at-the-end-of-a-job)). The
`checks` and `merge` jobs of earlier versions are gone ([below](#removed-job-types)).

**Paths.** Every file name and stub below may contain the [placeholders](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml#placeholders-in-paths)
`{cfg}`, `{date}`, `{timestamp}`, `{homefolder}`, … A relative one is relative to the run directory of the config,
an absolute one can point anywhere; the folders a job writes into are created for it (see
[Absolute and relative paths](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml#absolute-and-relative-paths)). The short relative names in
the snippets of this page keep them readable. `run_details/example.yaml` puts every file into the structured file
system of the [production layout](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml#production-mode) instead, e.g.
`{homefolder}/h5_data/{ensemble_name}/perambulators/cfg{cfg}/tsrc{tsrc}/perambulator_{flavor}_tsrc{tsrc}_ens{ensemble_name}_cfg{cfg}.h5`,
and production mode requires it.

**File lists.** quda_laph writes perambulators in HDF5 files, one per source time (generalized perambulators: one
per pair of source and sink time), all named after one stub. A `file_list` (or `perambulator_file_list`) names
such a set by its `file_name_stub`, the only key it needs:

```yaml
file_list:
  file_name_stub: quark_perambs_{cfg}   # {cfg} is replaced by the config number -> quark_perambs_2000_tsrc8.h5, ...
```

quda_laph replaces `{tsrc}` (and, in a generalized-perambulator stub, `{tsnk}`) by the times of each file, or
appends `_tsrc<t>` (`_tsrc<t>_tsnk<t>`), and appends `.h5` unless the name ends in `.h5` or `.hdf5`: see
[File names](https://github.com/Tag-E/distillation_workspace/wiki/HDF5-files#file-names). The keys `min_file_number` and `max_file_number` numbered the earlier
binary files `<stub>.<n>`: they are ignored, with a warning, and no longer written into the XML.

**Flags.** Optional on/off keys such as `extra_solution_checks` or `print_coefficients` are switched on by any
value that is not false or empty: a quoted `"no"` counts as on. Write unquoted `true` and `false`.

## `perams` jobs

A `perams` job computes ordinary quark perambulators. It first smears the gauge field (`SMEAR_GAUGE_FIELD`) and
computes the LapH eigenvectors (`SMEAR_QUARK_FIELD`, with the settings of
[`ensemble.eigensolver`](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml#ensembleeigensolver)), saving their eigenvalues too
([below](#the-laph-eigenvalue-file)); `SMEAR_QUARK_FIELD` skips the eigensolve when the eigenvector file exists
already. Then it runs one `LAPH_QUARK_PERAMBULATORS` task per entry of `perambulator_tasks`. With
`run_smearing: false` it runs no smearing task, and reads the eigenvectors of an earlier job instead
([below](#the-two-jobs-of-production)).

```yaml
- type: perams
  slurm: {nodes: 4, gpus_per_node: 4, time: "04:00:00", npartitions: [2, 2, 2, 2]}
  smeared_quark_file_stub: smeared_quark_field_{cfg}
  laph_eigenvalues_file_name: laph_eigenvalues_{cfg}   # optional (default: the production layout)
  smear_quark_field:                 # optional
    verbosity: low
    print_eigenvalues: true
  perambulator_tasks:
    - file_list: {file_name_stub: quark_perambs_{cfg}}
      inverter:
        name: GCR_MULTIGRID
      extra_solution_checks: false   # optional
      verbosity: low                 # optional
      print_coefficients: true       # optional
      computation_set:
        num_sinks_before_project: 4
        num_sinks_in_project_batch: 4
        num_eigs_in_project_batch: 4
        computations:                # all source eigenvectors of each source time (the default)
          - {source_time: 8}
          - {source_time: 12}
```

### Keys of a `perams` job

| Key | Required | XML | Meaning |
| --- | --- | --- | --- |
| `run_smearing` | no | | `true` (the default): the job runs `SMEAR_GAUGE_FIELD` and `SMEAR_QUARK_FIELD` first. `false`: it runs neither, and its perambulator tasks read the eigenvector file of `smeared_quark_file_stub`, which an earlier job wrote; the four keys below marked *smearing* are then refused (see [The two jobs of production](#the-two-jobs-of-production)). A boolean. |
| `smeared_quark_file_stub` | yes | `<SmearedQuarkFileStub>` | The ONE HDF5 file of the LapH eigenvectors and their eigenvalues (with `{cfg}`; quda_laph calls it a stub, but only appends `.h5` if missing), e.g. `smeared_quark_field_{cfg}` in the run directory, or the absolute path of the production layout, `{homefolder}/h5_data/{ensemble_name}/eigenvectors/cfg{cfg}/eigenvector_ens{ensemble_name}_cfg{cfg}.h5` (as in `run_details/example.yaml`). Written by a job with the smearing, read by one without. Fixed in [production mode](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml#production-mode), also where it is only read. |
| `smeared_gauge_file_name` | no (*smearing*) | `<SmearedGaugeFileName>` | HDF5 file of the smeared gauge field (with `{cfg}`; `.h5` is appended if missing). **Left out (the default), no file is written**: `SMEAR_QUARK_FIELD` takes the field from memory, no job reads the file, and it costs disk space (about 1 GB per config at 32³ × 64, 6 GB at 48³ × 96). Given, e.g. `smeared_gauge_field_{cfg}` in the run directory, the file is written, and a rerun reads it instead of smearing again. In [production mode](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml#production-mode) it must be the layout's path, `{homefolder}/h5_data/{ensemble_name}/smeared_gauge_field/cfg{cfg}/smeared_gauge_field_ens{ensemble_name}_cfg{cfg}.h5`. |
| `laph_eigenvalues_file_name` | no (*smearing*) | `<LaphEigenvaluesFileName>` | The HDF5 file of the LapH eigenvalues (with `{cfg}`), e.g. `laph_eigenvalues_{cfg}` in the run directory. Left out, it is the path of the production layout, `{homefolder}/h5_data/{ensemble_name}/eigenvalues/cfg{cfg}/eigenvalue_ens{ensemble_name}_cfg{cfg}.h5`. Fixed in [production mode](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml#production-mode). See [The LapH eigenvalue file](#the-laph-eigenvalue-file). |
| `smear_quark_field.verbosity` | no (*smearing*) | `<Verbosity>` of `SMEAR_QUARK_FIELD` | The verbosity of the eigensolve. |
| `smear_quark_field.print_eigenvalues` | no (*smearing*) | `<PrintEigenvalues/>` | Prints the eigenvalues into the quda_laph log (the eigenvector file holds them anyway). |
| `smear_gauge_field.remove_unsmeared_gauge_field` | no (*smearing*) | `<RemoveUnsmearedGaugeField/>` | `true` frees the unsmeared gauge field on the GPU and the host after the smearing, to save memory; later tasks that need it read it again from the configuration. A boolean, default `false`. |
| `perambulator_tasks` | yes | | A non-empty list of tasks (below). |

### The LapH eigenvalue file

Since quda_laph commit `54bb727` (branch `gen-peramb` of the fork
[Tag-E/quda_laph](https://github.com/Tag-E/quda_laph)), `SMEAR_QUARK_FIELD` can save the eigenvalues
of the LapH eigenvectors: the eigenvalues $`{\lambda_k(t)}`$ of minus the stout-smeared 3D Laplacian, in lattice
units, one spectrum per time slice, so `number_laph_eigvecs` × T numbers, ascending in $`{k}`$ on each time slice.
They go into the eigenvector file (its data set `/eigenvalues[t, n]`), and into a small HDF5 file of their own,
`laph_eigenvalues_file_name` (`<LaphEigenvaluesFileName>`) of every job that runs the smearing, with the same
data set (see [HDF5 files](https://github.com/Tag-E/distillation_workspace/wiki/HDF5-files#eigenvalues)).

- **The path.** One file (quda_laph appends `.h5` if missing). The key is optional: left out, it is the path of the
  [production layout](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml#production-mode), the eigenvector path with eigenvector(s) →
  eigenvalue(s): `…/eigenvalues/cfg{cfg}/eigenvalue_ens{ensemble_name}_cfg{cfg}.h5`. Like the eigenvector file, a
  relative path is relative to the run directory.
- **Written only when the eigenvectors are computed.** quda_laph writes the file after the eigensolve, before the
  eigenvector file. When the eigenvector file exists already, it skips the eigensolve, and so writes no eigenvalue
  file (its log says so in a `WARNING`). That is why jobs that share the eigenvector file must also share the
  eigenvalue file: only the first one runs the eigensolve. `generate_jobs.py` refuses two different eigenvalue files
  for one eigenvector file.
- **Never overwritten.** An existing eigenvalue file that matches the job (same configuration and smearing) is
  left as it is, with a warning. An unusable one (incomplete, of another configuration, smearing or number of
  eigenvectors, or not an eigenvalue file) makes quda_laph stop **before** the eigensolve, when it is about to
  compute the eigenvectors; when it finds the eigenvector file on disk instead, it only warns. Either way: remove
  the eigenvalue file, and run the job again (the eigenvector file stays: see *Eigenvectors computed before*).
- **Not the same file as another output.** It must differ from `smeared_gauge_file_name` (if given) and from the eigenvector
  file (compared with `.h5` appended where quda_laph appends it); quda_laph aborts otherwise, and `generate_jobs.py`
  refuses such a yaml.
- **Eigenvectors computed before.** A config whose eigenvector file was written by an earlier job without this file
  gets none: its HDF5 check lists the eigenvalues as *absent*, and the job still succeeds. Nothing is lost: the
  eigenvector file holds the same eigenvalues (data set `/eigenvalues`), and the merge takes them from there for a
  config without an eigenvalue file (see [Merging production data](https://github.com/Tag-E/distillation_workspace/wiki/Merging-production-data#the-data-sets)).
  Removing the eigenvector file to get the small file too (the eigensolve then runs again and writes both) is safe
  only before any perambulator job of that config has run, and before its merge. After that, keep the eigenvector
  file: the perambulators belong to its eigenvectors, and a new eigensolve need not reproduce them. quda_laph fixes
  the phase of each eigenvector, but recomputed ones agree only up to rounding and the tolerance of the eigensolver,
  and nearly degenerate levels may come out in another basis of the same space; they would also conflict with the
  eigenvectors already merged.
- **Which builds.** Every quda_laph build that the workspace accepts (commit `5deb7e3` or later, see
  [the minimum version](https://github.com/Tag-E/distillation_workspace/wiki/Build-variant-detection#the-minimum-version))
  reads the tag (since commit `54bb727`), so it is always written.

`smear_quark_field.print_eigenvalues` still works as before: it prints the same numbers into the quda_laph log.

### Keys of a perambulator task

| Key | Required | XML | Meaning |
| --- | --- | --- | --- |
| `file_list` | yes | `<FileListInfo>` | The perambulator files this task writes, one per source time. Its stub is fixed in [production mode](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml#production-mode). |
| `inverter` | yes | `<InverterInfo>` | The solver (below). |
| `extra_solution_checks` | no | `<ExtraSolutionChecks/>` | Extra checks of the solutions. |
| `verbosity` | no | `<Verbosity>` | Overrides the root `verbosity` for this task (a child of `<Task>`, next to `<ComputationSet>`). |
| `print_coefficients` | no | `<PrintCoefficients/>` | Print the perambulator coefficients. |
| `computation_set.num_sinks_before_project` | yes | `<NumSinksBeforeProject>` | Number of sources inverted together before their solutions are projected onto the LapH eigenvectors. |
| `computation_set.num_sinks_in_project_batch` | yes | `<NumSinksInProjectBatch>` | Tile size of that projection: solutions per tile. |
| `computation_set.num_eigs_in_project_batch` | yes | `<NumEigsInProjectBatch>` | Tile size of that projection: eigenvectors per tile. |
| `computation_set.computations` | yes | one `<Computation>` each | A non-empty list of sources (below). |

The three batch sizes are only checked for being present; quda_laph checks their values. A `report_gflops` key
has no effect in a `perams` task (only `gen_perams` tasks write `<ReportGflops/>`).

### Computations

Each entry of `computations` is one source time, and by default the **full perambulator** of that source time:
all `number_laph_eigvecs` source LapH eigenvectors (and, as always, all sink eigenvectors, sink times and spins).

- `source_time`: required, an integer in [0, T−1], where T is `ensemble.lattice_extents[3]`.
- The source eigenvectors: optional. Left out, all of them are computed, which is what a real run needs. A
  selection has one of two forms:
  - `indices`: a non-empty list of integers, each in [0, `number_laph_eigvecs`−1], written as
    `<SourceLaphEigvecIndices>`;
  - `index_min` and `index_max`: an inclusive range, written as `<SourceLaphEigvecIndexMin>`/`…Max>`. quda_laph
    clamps it to the eigenvectors that exist, so `index_max: 32` with 32 eigenvectors is fine (and a negative
    `index_min` counts as 0). `index_min` itself must be a valid index, below `number_laph_eigvecs`.

  **A selection of fewer than all eigenvectors needs the top-level [`testing_mode: true`](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml#testing-mode)**,
  as quda_laph only honours it in testing mode. Without testing mode, a selection is accepted only if it covers
  every eigenvector, e.g. `index_min: 0, index_max: 31` with 32 eigenvectors.

quda_laph would reject a source time or an index out of range, or a subset outside testing mode, but only after the
job waited in the queue and did its smearing, so `generate_jobs.py` checks all of this first.

A run that stops early, e.g. at the time limit, can be submitted again unchanged: quda_laph does not recompute the
records already on file.

### The inverter

| Key | Required | XML |
| --- | --- | --- |
| `name` | yes | `<Name>`, e.g. `GCR_MULTIGRID` |
| `tolerance` | no | `<Tolerance>` |
| `max_iterations` | no | `<MaxIterations>` |
| `nkrylov` | no | `<NKrylov>` |
| `mg_preconditioner` | no | `<MGPreconditioner>`, QUDA's multigrid preconditioner (below) |

A key left out leaves its tag out, and quda_laph uses its own default.

`mg_preconditioner` is a mapping that needs `num_levels` (`<NumLevels>`, a positive integer) and a `levels` list,
with at most `num_levels` entries, each a mapping: levels without an entry use quda_laph's defaults. Each entry of
`levels` (`<Level0>`, `<Level1>`, …) and the block itself take optional keys:

| Where | Keys (XML tag in CamelCase, e.g. `null_space_dim` → `<NullSpaceDim>`) |
| --- | --- |
| each level | `xyzt_block_extents` (a list, e.g. `[4, 4, 4, 4]`), `null_space_dim`, `null_space_solve_steps`, `coarse_solver_tolerance`, `coarse_solver_max_iterations`, `num_pre_smooth`, `num_post_smooth`, `trlm_deflation` |
| `trlm_deflation` of a level (`<TRLMDeflation>`, thick-restarted Lanczos deflation of the coarse solve) | `num_vectors`, `tolerance`, `max_iterations`, `chebyshev_order`, `cutoff_eigenvalue` |
| the block | `load_null_vectors`, `generate_all_levels`, `pre_ortho_null_vectors`, `post_ortho_null_vectors`, `run_verify`, `verbosity` |

These values are written as given, without further checks. The test fixture
`tests/quda_laph_run/fixtures/edge.yaml` uses all of them.

## `eigvecs` jobs

An `eigvecs` job computes the LapH eigenvectors of a config and nothing else: `SMEAR_GAUGE_FIELD`, then
`SMEAR_QUARK_FIELD`, with the settings of
[`ensemble.eigensolver`](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml#ensembleeigensolver). It writes the eigenvector file and
the [eigenvalue file](#the-laph-eigenvalue-file), and checks both at its end; it has no perambulator task, so the
[perambulator analysis](https://github.com/Tag-E/distillation_workspace/wiki/Perambulator-analysis) does not run for
it. Its keys are those of the smearing of a `perams` job ([above](#keys-of-a-perams-job)), without `run_smearing`
(the smearing is all it does) and without `perambulator_tasks`:

```yaml
- type: eigvecs
  slurm: {nodes: 1, gpus_per_node: 4, time: "01:00:00", npartitions: [1, 1, 2, 2]}
  smeared_quark_file_stub: eigenvector_{cfg}   # required: the file it writes
  laph_eigenvalues_file_name: eigenvalue_{cfg} # optional (default: the production layout)
  # smeared_gauge_file_name: smeared_gauge_field_{cfg}   # optional: left out, no file is written
  smear_quark_field: {verbosity: low, print_eigenvalues: true}   # optional
```

`SMEAR_QUARK_FIELD` needs the smeared field of `SMEAR_GAUGE_FIELD`, in memory (or from its file): quda_laph stops it
otherwise (`Unable to get the smeared gauge field`), which is why the job always runs both. When the eigenvector file
exists already, it skips the eigensolve, and the job only smears again (cheaply).

## The two jobs of production

Production computes each configuration in two jobs, as quda_laph's own wiki recommends
([Tasks and input XML](https://github.com/Tag-E/quda_laph/wiki/Tasks-and-input-XML#production-two-jobs-per-configuration)):

1. **An `eigvecs` job**: the eigenvectors and eigenvalues of the config, written to their files.
2. **A `gen_perams` job with `run_smearing: false`** (or a `perams` job, as a cross-check, see below): no smearing
   task; its perambulator tasks read the eigenvector file of job 1, and the unsmeared gauge field from the gauge
   configuration. It still writes `<GluonStoutSmearingInfo>` and `<QuarkLaphSmearingInfo>` into its tasks: quda_laph
   compares them with the header of the eigenvector file, and writes them into the headers of the perambulator files.

`run_details/example_compute_eigvec.yaml` and `run_details/example_compute_genper.yaml` are the two jobs, as two
production yamls. They must agree on `paths.homefolder`, the `ensemble` block (but for `eigensolver`, which job 2 does
not need) and the config numbers. Generate and submit job 1 for the configs, and job 2 once those have finished:

```bash
fyn run generate_jobs.py --yaml run_details/<ensemble>_eigvec.yaml
fyn run run_jobs.py --yaml run_details/<ensemble>_eigvec.yaml --timestamp <as printed>
# ... once the eigvecs jobs have finished:
fyn run generate_jobs.py --yaml run_details/<ensemble>_genper.yaml
fyn run run_jobs.py --yaml run_details/<ensemble>_genper.yaml --timestamp <as printed>
```

- **A missing eigenvector file.** `generate_jobs.py` warns, `Warning: … eigenvector file(s) that jobs without smearing
  read do not exist yet`, for each absolute eigenvector file of a job without the smearing that is not on disk; the
  jobs are generated all the same, since the eigvecs job may still wait in the queue. A job 2 that starts before its
  file exists stops at once (`Could not load the LapH eigenvectors--computation cannot continue` in its `.log`).
- **The file of the right configuration.** The production layout puts the config number into the eigenvector path.
  quda_laph (commit `2dee0d7` or later) also compares the ensemble name, the config number and the Markov chain number
  of the file with those of the task that reads it, and stops on a mismatch, printing both.
- **What each job checks.** Job 1's HDF5 check covers its eigenvector and eigenvalue files, job 2's its (generalized)
  perambulators; the eigenvector file that job 2 reads is not a file of its manifest.
- **A `perams` cross-check.** `LAPH_GENER_PERAMBULATORS` writes the ordinary perambulators of its source and sink times
  itself. A `perams` job with `run_smearing: false` computes them through `LAPH_QUARK_PERAMBULATORS`, another code path:
  in production it writes the same files, so never run it at the same time as job 2 (see
  [below](#several-jobs-for-the-same-config)).
- **In one job instead.** A `perams` or `gen_perams` job with the smearing (the default) does both in one job, as
  `run_details/example.yaml` does: simpler for a test, but a time limit or a failure of the perambulators then also
  costs the queue wait of the eigensolve.

## Several jobs for the same config

All jobs of one config share its run directory, `<output_dir>/cfg<NNNN>/` (see
[Submitting jobs](https://github.com/Tag-E/distillation_workspace/wiki/Submitting-jobs#the-run-directory)), and with the
[production layout](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml#production-mode) also one folder per kind of data, e.g.
`{homefolder}/h5_data/{ensemble_name}/perambulators/cfg{cfg}/`. This is what lets jobs build on each other, e.g. a
`gen_perams` job that writes its ordinary perambulators into the file list of a `perams` job of the same config.

- **Sharing the eigenvectors.** `SMEAR_QUARK_FIELD` skips the eigensolve when the eigenvector file exists already.
  Jobs that use the same `smeared_quark_file_stub` (as the `perams` and `gen_perams` jobs of `example.yaml` do)
  therefore compute the LapH eigenvectors only once, and must then also share the
  [eigenvalue file](#the-laph-eigenvalue-file), which only the first of them writes. If none of them has run yet for a
  config, do not run them at the same time: one could start reading the eigenvector file while another is still
  writing it. The [two jobs of production](#the-two-jobs-of-production) make this order explicit.
- **The same perambulator file.** quda_laph holds a (generalized) perambulator file in memory and writes it whole at
  each checkpoint: two jobs that compute the same file at the same time each overwrite the other's copy, and the
  last write wins. `generate_jobs.py` warns about such files; submit those jobs one after the other (see
  [Jobs that write the same file](https://github.com/Tag-E/distillation_workspace/wiki/HDF5-files#jobs-that-write-the-same-file)).
- **Order.** Jobs that read what other jobs write must start after those have finished. `run_jobs.py` submits all
  jobs at once, without dependencies; see [Submitting jobs](https://github.com/Tag-E/distillation_workspace/wiki/Submitting-jobs#dependent-jobs).
- **Two jobs of the same type.** Give them different `name`s (job names must be unique). Each job has files of its
  own: the default [job files](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml#job-files) (input XML, scripts, `.out`, `.log`) contain the
  job's name, `{job}`, so e.g. two `perams` jobs named `part1` and `part2` get
  `cfg2000_part1_input_xml.xml` and `cfg2000_part2_input_xml.xml`, and may wait in the queue at the same time.
  If you set the job files yourself, keep `{job}` in them: `generate_jobs.py` stops if two jobs would share one.

## Removed job types

`checks` and `merge` jobs ran quda_laph's `LAPH_CHECK_PERAMBULATORS` and `LAPH_MERGE_PERAMBULATORS`. The fork removed
both tasks after its commit `73138ba` (quda_laph commit `f07ce80`), and workspace commit `5f70b9d` is the last one
that generated such jobs. A yaml that still has one is refused, with a message that says so.

- **Checking** the files is the workspace's job: every job checks its HDF5 files at its end, that each exists, has
  the expected layout and is complete (see
  [HDF5 files](https://github.com/Tag-E/distillation_workspace/wiki/HDF5-files#the-check-at-the-end-of-a-job)), and
  `check_h5_files.py` checks them again by hand.
- **Merging** files of different jobs is not needed in the usual workflow: jobs that write the same perambulator
  file are run one after the other, and a run that stopped early completes its files when it is submitted again.
  Jobs that run at the same time must not write the same file (see
  [Jobs that write the same file](https://github.com/Tag-E/distillation_workspace/wiki/HDF5-files#jobs-that-write-the-same-file)).

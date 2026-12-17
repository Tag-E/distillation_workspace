Each entry of the yaml's `jobs` list has a `type`, which decides which quda_laph tasks its input XML runs. This
page describes `perams`, `checks` and `merge`; `gen_perams` has its own page,
[Generalized perambulators](https://github.com/Tag-E/distillation_workspace/wiki/Generalized-perambulators). The keys every job has (`type`, `name`, `slurm`) are
on [The run_details yaml](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml#jobs).

## Overview

| `type` | quda_laph tasks, in order | Needs | Reads | Writes |
| --- | --- | --- | --- | --- |
| `perams` | `SMEAR_GAUGE_FIELD`, `SMEAR_QUARK_FIELD`, one `LAPH_QUARK_PERAMBULATORS` per `perambulator_tasks` entry | any build | the gauge configuration | smeared gauge field, LapH eigenvectors and eigenvalues ([with a build that saves them](#the-laph-eigenvalue-file)), perambulators |
| `checks` | one `LAPH_CHECK_PERAMBULATORS` per `check_tasks` entry | `develop` | perambulators | check logs |
| `merge` | one `LAPH_MERGE_PERAMBULATORS` per `merge_tasks` entry | `develop` | perambulator file lists | one merged file list |
| `gen_perams` | `SMEAR_GAUGE_FIELD`, `SMEAR_QUARK_FIELD`, one `LAPH_GENER_PERAMBULATORS` per entry | a branch that adds the task | the gauge configuration | generalized and ordinary perambulators ([details](https://github.com/Tag-E/distillation_workspace/wiki/Generalized-perambulators)) |

All tasks of one job run one after the other in a single quda_laph run. `generate_jobs.py` checks that the
installed quda_laph has the tasks of every job type in the yaml before it writes anything (see
[Build variant detection](https://github.com/Tag-E/distillation_workspace/wiki/Build-variant-detection)). In [production mode](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml#production-mode)
only `perams` and `gen_perams` jobs are allowed.

**Paths.** Every file name and stub below may contain the [placeholders](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml#placeholders-in-paths)
`{cfg}`, `{date}`, `{timestamp}`, `{homefolder}`, … A relative one is relative to the run directory of the config,
an absolute one can point anywhere; the folders a job writes into are created for it (see
[Absolute and relative paths](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml#absolute-and-relative-paths)). The short relative names in
the snippets of this page keep them readable. `run_details/example.yaml` puts every file into the structured file
system of the [production layout](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml#production-mode) instead, e.g.
`{homefolder}/h5_data/{ensemble_name}/perambulators/cfg{cfg}/tsrc{tsrc}/perambulator_{flavor}_tsrc{tsrc}_ens{ensemble_name}_cfg{cfg}.h5`,
and production mode requires it.

**File lists.** quda_laph writes perambulators in HDF5 files, one per source time (generalized perambulators: one
per pair of source and sink time), all named after one stub. A `file_list` (or `output_file_list`,
`input_file_lists[]`, `perambulator_file_list`) names such a set by its `file_name_stub`, the only key it needs:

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
([below](#the-laph-eigenvalue-file)). Both skip their work when their output files already exist. Then it runs one
`LAPH_QUARK_PERAMBULATORS` task per entry of `perambulator_tasks`.

```yaml
- type: perams
  slurm: {nodes: 4, gpus_per_node: 4, time: "04:00:00", npartitions: [2, 2, 2, 2]}
  smeared_gauge_file_name: smeared_gauge_field_{cfg}
  smeared_quark_file_stub: smeared_quark_field_{cfg}
  laph_eigenvalues_file_name: laph_eigenvalues_{cfg}   # optional (default: the production layout)
  smear_quark_field:                 # optional, develop builds only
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
| `smeared_gauge_file_name` | yes | `<SmearedGaugeFileName>` | HDF5 file of the smeared gauge field (with `{cfg}`; `.h5` is appended if missing), e.g. `smeared_gauge_field_{cfg}` in the run directory, or the absolute path of the production layout, `{homefolder}/h5_data/{ensemble_name}/smeared_gauge_field/cfg{cfg}/smeared_gauge_field_ens{ensemble_name}_cfg{cfg}.h5` (as in `run_details/example.yaml`). Fixed in [production mode](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml#production-mode). |
| `smeared_quark_file_stub` | yes | `<SmearedQuarkFileStub>` | The ONE HDF5 file of the LapH eigenvectors and their eigenvalues (with `{cfg}`; quda_laph calls it a stub, but only appends `.h5` if missing), e.g. `smeared_quark_field_{cfg}` in the run directory, or the absolute path of the production layout, `{homefolder}/h5_data/{ensemble_name}/eigenvectors/cfg{cfg}/eigenvector_ens{ensemble_name}_cfg{cfg}.h5` (as in `run_details/example.yaml`). Fixed in [production mode](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml#production-mode). |
| `laph_eigenvalues_file_name` | no | `<LaphEigenvaluesFileName>` | The HDF5 file of the LapH eigenvalues (with `{cfg}`), e.g. `laph_eigenvalues_{cfg}` in the run directory. Left out, it is the path of the production layout, `{homefolder}/h5_data/{ensemble_name}/eigenvalues/cfg{cfg}/eigenvalue_ens{ensemble_name}_cfg{cfg}.h5`. Only written into the XML for a quda_laph build that saves the eigenvalues. Fixed in [production mode](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml#production-mode). See [The LapH eigenvalue file](#the-laph-eigenvalue-file). |
| `smear_quark_field.verbosity` | no | `<Verbosity>` of `SMEAR_QUARK_FIELD` | `develop` builds only; ignored, with a warning, on others. |
| `smear_quark_field.print_eigenvalues` | no | `<PrintEigenvalues/>` | Prints the eigenvalues into the quda_laph log (the eigenvector file holds them anyway). `develop` builds only; ignored, with a warning, on others. |
| `smear_gauge_field.remove_unsmeared_gauge_field` | no | `<RemoveUnsmearedGaugeField/>` | `true` frees the unsmeared gauge field on the GPU and the host after the smearing, to save memory; later tasks that need it read it again from the configuration. A boolean, default `false`. |
| `perambulator_tasks` | yes | | A non-empty list of tasks (below). |

### The LapH eigenvalue file

Since quda_laph commit `54bb727` (branch `gen-peramb` of the fork
[Tag-E/quda_laph](https://github.com/Tag-E/quda_laph)), `SMEAR_QUARK_FIELD` can save the eigenvalues
of the LapH eigenvectors: the eigenvalues $`{\lambda_k(t)}`$ of minus the stout-smeared 3D Laplacian, in lattice
units, one spectrum per time slice, so `number_laph_eigvecs` × T numbers, ascending in $`{k}`$ on each time slice.
They go into the eigenvector file (its data set `/eigenvalues[t, n]`), and into a small HDF5 file of their own,
`laph_eigenvalues_file_name` (`<LaphEigenvaluesFileName>`), of both `perams` and `gen_perams` jobs, with the same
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
  it, and run the job again.
- **Not the same file as another output.** It must differ from `smeared_gauge_file_name` and from the eigenvector
  file (compared with `.h5` appended where quda_laph appends it); quda_laph aborts otherwise, and `generate_jobs.py`
  refuses such a yaml.
- **Eigenvectors computed before.** A config whose eigenvector file was written by an earlier job without this file
  gets none: its HDF5 check lists the eigenvalues as *absent*, and the job still succeeds (the eigenvector file holds
  them). To get the small file too, remove the eigenvector file of that config and run the job again.
- **Which builds.** Every quda_laph build that the workspace accepts (commit `3710ed8` or later) reads the tag. The
  probe of the installed binary
  ([Build variant detection](https://github.com/Tag-E/distillation_workspace/wiki/Build-variant-detection#the-eigenvalue-probe)) is still made: for an older build
  `generate_jobs.py` would leave the tag out with a warning, and refuse it in
  [production mode](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml#production-mode).

`smear_quark_field.print_eigenvalues` still works as before: it prints the same numbers into the quda_laph log.

### Keys of a perambulator task

| Key | Required | XML | Meaning |
| --- | --- | --- | --- |
| `file_list` | yes | `<FileListInfo>` | The perambulator files this task writes, one per source time. Its stub is fixed in [production mode](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml#production-mode). |
| `inverter` | yes | `<InverterInfo>` | The solver (below). |
| `extra_solution_checks` | no | `<ExtraSolutionChecks/>` | Extra checks of the solutions. |
| `verbosity` | no | `<Verbosity>` | Overrides the root `verbosity` for this task. Its place in the XML depends on the build (below). |
| `print_coefficients` | no | `<PrintCoefficients/>` | Print the perambulator coefficients. `develop` builds only (below). |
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

### Differences between the quda_laph builds

The installed build decides the layout of some tags (see [Build variant detection](https://github.com/Tag-E/distillation_workspace/wiki/Build-variant-detection)):

| Setting | `develop` | `ccmake_compat` (and unknown builds) |
| --- | --- | --- |
| task `verbosity` | `<Verbosity>` next to `<ComputationSet>` | `<Verbosity>` inside `<QuarkPerambulatorInfo>` |
| `print_coefficients` | `<PrintCoefficients/>` | no such tag: the coefficients are printed only at verbosity `full`, and `generate_jobs.py` warns if `print_coefficients` is set without it |
| `smear_quark_field.*` | written | left out, with a warning |

## `checks` jobs

A `checks` job re-checks perambulators already stored in a file list, with quda_laph's
`LAPH_CHECK_PERAMBULATORS` task, one per entry of `check_tasks`. It runs no smearing and no inversion. It is not
allowed in [production mode](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml#production-mode).

```yaml
- type: checks
  slurm: {nodes: 1, gpus_per_node: 4, time: "00:10:00", npartitions: [1, 1, 2, 2]}
  check_tasks:
    - file_list: {file_name_stub: quark_perambs_{cfg}}
      log_file_stub: cfg{cfg}_logfile
      checks:
        - {source_time: 8, indices: [12, 17, 23, 24, 25]}
        - {source_time: 12, index_min: 24, index_max: 32}
```

| Key of a check task | Required | XML | Meaning |
| --- | --- | --- | --- |
| `file_list` | yes | `<FileListInfo>` | The perambulator files to check. |
| `log_file_stub` | yes | `<LogFileStub>` | Stub of the log files the results are written to (with `{cfg}`). |
| `checks` | yes | `<CheckSet>`, one `<Check>` each | A non-empty list of sources: a `source_time` and its eigenvectors, as in the [computations](#computations) of `perams`, except that the eigenvectors are required here, and that any subset may be checked without [testing mode](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml#testing-mode) (the task only reads files). |

**`checks` jobs need quda_laph's `develop` branch**: `LAPH_CHECK_PERAMBULATORS` is not registered on
`ccmake_compat`. `generate_jobs.py` finds out which branch is installed by probing the binary, and refuses a
`checks` job, before it writes anything, with a message telling you to rebuild from `develop`. See
[Build variant detection](https://github.com/Tag-E/distillation_workspace/wiki/Build-variant-detection).

## `merge` jobs

Perambulators computed by separate jobs that each wrote to their own file list, e.g. different source times, or,
in [testing mode](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml#testing-mode), different subsets of the eigenvectors, can be combined
into one final file list, for the correlator computation that follows. A `merge` job does that: it runs quda_laph's
`LAPH_MERGE_PERAMBULATORS` task, one per entry of `merge_tasks`, source time by source time. Records that are equal in
two inputs are fine; different values stop the run (quda_laph's overwrite mode, `<FileMode>`, is not written by the
workspace). (A run
that stopped early needs no merge: submitted again, it completes its files.) It is not allowed in
[production mode](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml#production-mode), where all perambulators go to a single file list.

```yaml
- type: merge
  slurm: {nodes: 1, gpus_per_node: 1, time: "00:10:00", npartitions: [1, 1, 1, 1]}
  merge_tasks:
    - output_file_list: {file_name_stub: quark_perambs_{cfg}}
      input_file_lists:
        - {file_name_stub: quark_perambs_{cfg}_part1}
        - {file_name_stub: quark_perambs_{cfg}_part2}
```

| Key of a merge task | Required | XML | Meaning |
| --- | --- | --- | --- |
| `output_file_list` | yes | `<FileListInfo>` | The merged file list to write. |
| `input_file_lists` | yes | `<InputFileListInfos>`, one `<FileListInfo>` each | A non-empty list of the file lists to merge. |

- **`merge` jobs also need `develop`**: `LAPH_MERGE_PERAMBULATORS` is only registered there, so the same check
  as for `checks` applies.
- **Submit a `merge` job only after every job that writes one of its inputs has finished.** The merge combines
  whatever is on disk when it runs, and the tools do not order jobs for you (see
  [Submitting jobs](https://github.com/Tag-E/distillation_workspace/wiki/Submitting-jobs#dependent-jobs)).
- **Use one GPU**: `nodes: 1, gpus_per_node: 1, npartitions: [1, 1, 1, 1]`, as in `example.yaml`. Merging is
  pure copying of data, done identically by every rank rather than split across them, so more GPUs buy nothing.
  A GPU is still needed, because quda_laph initializes QUDA and its communication for every task type, merge
  included.

## Several jobs for the same config

All jobs of one config share its run directory, `<output_dir>/cfg<NNNN>/` (see
[Submitting jobs](https://github.com/Tag-E/distillation_workspace/wiki/Submitting-jobs#the-run-directory)), and with the
[production layout](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml#production-mode) also one folder per kind of data, e.g.
`{homefolder}/h5_data/{ensemble_name}/perambulators/cfg{cfg}/`. This is what lets jobs build on each other: a
`checks` job reads the perambulators that a `perams` job of the same config wrote, and a `merge` job reads the
parts.

- **Sharing the smearing.** `SMEAR_GAUGE_FIELD` and `SMEAR_QUARK_FIELD` skip their work when their output
  already exists. Jobs that use the same `smeared_gauge_file_name` and `smeared_quark_file_stub` (as the `perams`
  and `gen_perams` jobs of `example.yaml` do) therefore compute the smeared field and the LapH eigenvectors only
  once, and must then also share the [eigenvalue file](#the-laph-eigenvalue-file), which only the first of them
  writes. If none of them has run yet for a config, do not run them at the same time: one could start reading the
  smeared files while another is still writing them.
- **The same perambulator file.** quda_laph holds a (generalized) perambulator file in memory and writes it whole at
  each checkpoint: two jobs that compute the same file at the same time each overwrite the other's copy, and the
  last write wins. `generate_jobs.py` warns about such files; submit those jobs one after the other (see
  [Jobs that write the same file](https://github.com/Tag-E/distillation_workspace/wiki/HDF5-files#jobs-that-write-the-same-file)).
- **Order.** Jobs that read what other jobs write must start after those have finished. `run_jobs.py` submits all
  jobs at once, without dependencies; see [Submitting jobs](https://github.com/Tag-E/distillation_workspace/wiki/Submitting-jobs#dependent-jobs).
- **Two jobs of the same type.** Give them different `name`s (job names must be unique). Each job has files of its
  own: the default [job files](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml#job-files) (input XML, scripts, `.out`, `.log`) contain the
  job's name, `{job}`, so e.g. two `perams` jobs named `part1` and `part2` (the parts of a later merge) get
  `cfg2000_part1_input_xml.xml` and `cfg2000_part2_input_xml.xml`, and may wait in the queue at the same time.
  If you set the job files yourself, keep `{job}` in them: `generate_jobs.py` stops if two jobs would share one.

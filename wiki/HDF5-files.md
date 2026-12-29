quda_laph writes all its output in HDF5: the smeared gauge field, the LapH eigenvectors and eigenvalues, the
perambulators and the generalized perambulators. These files are what the data analysis reads: one file per physics
object, with the axes in a fixed order, the conventions written into the file, and no quda_laph format to decode.
Every job then **checks** its files at its end, in the same SLURM job: that each one
exists, is the file the job was to write, and is complete. You do nothing for it: generate and submit the jobs as
usual ([Generating jobs](https://github.com/Tag-E/distillation_workspace/wiki/Generating-jobs), [Submitting jobs](https://github.com/Tag-E/distillation_workspace/wiki/Submitting-jobs)).

This needs the fork's branch `gen-peramb` at quda_laph commit `5deb7e3` or later (`73138ba` adds the
synchronisation of the MPI ranks between the steps of a parallel write; the known-good commit is newer still).
`generate_jobs.py` refuses any other build (see
[the minimum version](https://github.com/Tag-E/distillation_workspace/wiki/Build-variant-detection#the-minimum-version)).
Earlier quda_laph builds, and upstream's `develop` and `ccmake_compat`, wrote binary files that the workspace converted
to HDF5 afterwards; see [Files of the earlier conversion](#files-of-the-earlier-conversion).

For a quick look at the perambulators a job wrote, the pion correlator of each file with checks of the data, see
[Perambulator analysis](https://github.com/Tag-E/distillation_workspace/wiki/Perambulator-analysis) (`run_jobs.py --analyze`, or by hand afterwards).

## Which files a job writes

| File | yaml key | Default (the production layout) | One per |
| --- | --- | --- | --- |
| smeared gauge field (optional) | `smeared_gauge_file_name` | `{homefolder}/h5_data/{ensemble_name}/smeared_gauge_field/cfg{cfg}/smeared_gauge_field_ens{ensemble_name}_cfg{cfg}.h5` | config |
| LapH eigenvectors (with their eigenvalues) | `smeared_quark_file_stub` | `{homefolder}/h5_data/{ensemble_name}/eigenvectors/cfg{cfg}/eigenvector_ens{ensemble_name}_cfg{cfg}.h5` | config |
| LapH eigenvalues | `laph_eigenvalues_file_name` | `{homefolder}/h5_data/{ensemble_name}/eigenvalues/cfg{cfg}/eigenvalue_ens{ensemble_name}_cfg{cfg}.h5` | config |
| perambulators | `file_name_stub` of a perambulator file list | `{homefolder}/h5_data/{ensemble_name}/perambulators/cfg{cfg}/tsrc{tsrc}/perambulator_{flavor}_tsrc{tsrc}_ens{ensemble_name}_cfg{cfg}.h5` | config and source time |
| generalized perambulators | `file_name_stub` of a `gen_perams` task's `file_list` | `{homefolder}/h5_data/{ensemble_name}/gen_perambulators/cfg{cfg}/tsrc{tsrc}/tsnk{tsnk}/gen_perambulator_{flavor}_tsrc{tsrc}_tsnk{tsnk}_ens{ensemble_name}_cfg{cfg}.h5` | config and (source, sink) pair |

`laph_eigenvalues_file_name` has a default when it is left out, and `smeared_gauge_file_name` may be left out, so that
no smeared gauge field is written; the other keys are required (with `paths.production: true`, every path given must
be the one shown, see
[Production mode](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml#production-mode)).
What each job writes - its *manifest*, which the check reads - is decided by `generate_jobs.py`, from the job's own
computations:

- every job that runs the smearing (an `eigvecs` job, and a `perams` or `gen_perams` job unless its `run_smearing`
  is false): the eigenvectors of its config, the eigenvalue file, and the smeared gauge field if the job names it.
  quda_laph writes the eigenvalue file only when it computes the eigenvectors, so a job that found the eigenvectors
  on disk has none: it is reported as *absent*, not as an error (the eigenvector file holds the same eigenvalues). A
  job without the smearing only reads the eigenvector file, which is not part of its manifest;
- a `perams` job: the perambulators of every `source_time` of its computations;
- a `gen_perams` job: the generalized perambulators of every (`source_time`, `sink_time`) pair, and the ordinary
  perambulators it writes alongside: those of `source_time`, and those of `sink_time`, which quda_laph writes only
  when it inverts the sink leg (see [Generalized perambulators](https://github.com/Tag-E/distillation_workspace/wiki/Generalized-perambulators)). A sink time without a file
  is reported as *absent*, not as an error.

`generate_jobs.py` prints
`HDF5 files: <n> file(s) of about <size> GB in total for this batch`.

## File names

quda_laph forms the name of each file from the yaml's value, by one rule (`LaphH5Layout::fileName` in quda_laph's
`tier3_io/laph_h5_layout.cc`, mirrored by `h5_file_name()` of `scripts/path_policy.py`):

- `.h5` is appended unless the name ends in `.h5` or `.hdf5`. So `smeared_quark_file_stub`, which quda_laph calls a
  stub, names one file: `eigvecs/{cfg}/eigenvector` gives `eigvecs/2000/eigenvector.h5`.
- In the stub of a (generalized) perambulator file list, `{tsrc}` (and, for generalized perambulators only,
  `{tsnk}`) is replaced by the source (and sink) time of each file, wherever it stands, in a folder or in the file
  name. A time without its placeholder is appended as `_tsrc<t>` (`_tsnk<t>`), before the extension:

| `file_name_stub` | file of source time 3 (sink time 7) |
| --- | --- |
| `perambs/p_{cfg}` | `perambs/p_2000_tsrc3.h5` |
| `perambs/tsrc{tsrc}/p_tsrc{tsrc}.h5` | `perambs/tsrc3/p_tsrc3.h5` |
| `gen/p_{cfg}.hdf5` (generalized) | `gen/p_2000_tsrc3_tsnk7.hdf5` |
| `gen/{tsrc}-{tsnk}/p` (generalized) | `gen/3-7/p.h5` |

`{tsrc}` and `{tsnk}` are written exactly like that, without a format spec (quda_laph stops the run at any other
`{…}` in a stub), and only in the stubs of the (generalized) perambulators; `generate_jobs.py` fills in every other
placeholder and leaves these two for quda_laph. quda_laph creates the folders of its files itself (one per time, in
the production layout); `generate_jobs.py` creates the folders up to the first one named after a time.

## Paths and axes

Where each parameter goes, in the path of a file or inside it, follows one rule:

- **The path names what costs inversions.** Every parameter that needs inversions of its own is part of the path:
  the ensemble, the config number, the quark flavor (`{flavor}`, from `ensemble.action.flavor`: another flavor is
  another Dirac operator), the source time (folder `tsrc<t>/`) and, for generalized perambulators, the sink time
  (folder `tsnk<t>/`). So one HDF5 file holds one batch of inversions: those of one source time (4·Nev of them, one
  per source eigenvector and source spin) or, for a generalized perambulator, those of one source and one sink time.
- **The file holds what is cheap.** Everything that a batch yields at no extra inversion cost is an axis inside the
  file: the sink times, the insertion times, the Dirac matrices, the momenta of the current (quda_laph applies their
  phase in the contraction, after the inversions), the eigenvector indices and the spins. (The source
  eigenvectors and spins cost one inversion each too, but a job always computes all of them for its source times,
  and production allows nothing else, so they belong to the batch.)

Every (generalized) perambulator data set therefore ends in the same axes, (times, Nev, Nev, 4, 4), that is
`[t, n_snk, k_src, s_snk, s_src]`:

| Data set | Shape | Its times |
| --- | --- | --- |
| `/peram` | (T, Nev, Nev, 4, 4) | the sink times 0 … T-1 |
| `/genperamb` | (n_gamma, N_q, n_t, Nev, Nev, 4, 4) | the n_t insertion times of `/ins_times` |

The Dirac matrix and the momentum of the current of a generalized perambulator come first, so `genperamb[g, i_q]`
has the shape of a perambulator, with the insertion times in place of the sink times. With the 16 default matrices
and the default insertion times that is (16, N_q, |t_snk − t_src| + 1, Nev, Nev, 4, 4). All N_q momenta of a
(source, sink) pair are in its one file: they are not part of the path.

**Merged files.** `merge_production.py` merges the files of one config into one file per kind on project
storage, with the source (and sink) times in the data set path, `/perambulators/tsrc<t>/perambulator_<flavour>`
and `/generalizedPerambulators/tsrc<ti>/tsnk<tf>/perambulator_<flavour>`, each data set with the axes above
(see [Merging production data](https://github.com/Tag-E/distillation_workspace/wiki/Merging-production-data)).

## The files

All main data sets are stored contiguously and uncompressed, in C order (the last index runs fastest), so slicing
them is fast and they can also be memory-mapped (see [Reading the files](#reading-the-files)). Spins are 0-based
(0, 1, 2, 3), in the Dirac-Pauli basis of quda_laph. Times are absolute time slices 0 … T-1. quda_laph's own page on
them is [Output files](https://github.com/Tag-E/quda_laph/wiki/Output-files).

### Smeared gauge field

| Data set | Shape | Content |
| --- | --- | --- |
| `/gauge` | (4, T, Lz, Ly, Lx, 3, 3) | `gauge[mu, t, z, y, x, row, col]`: the stout-smeared link $`{U_\mu(x)}`$ in direction `mu` = 0, 1, 2, 3 = x, y, z, t. Only the spatial links are smeared; the time links are those of the configuration, without the antiperiodic sign of the quarks. complex128, or complex64 in single precision (the host precision of the run). |

### Eigenvectors

| Data set | Shape | Content |
| --- | --- | --- |
| `/eigvecs` | (T, Nev, Lz, Ly, Lx, 3) | `eigvecs[t, n, z, y, x, c]`: colour component `c` of LapH eigenvector `n` on time slice `t`, at site (x, y, z). complex128, or complex64 if `ensemble.cpu_precision` is `single`. quda_laph fixes the phase of every eigenvector on every time slice so that colour 0 at site (0, 0, 0) is real and positive. |
| `/eigenvalues` | (T, Nev) | the eigenvalues of $`{-\nabla^2}`$ of these eigenvectors, in full double precision: always there (attribute `eigenvalues_available` true). The same numbers as in the [eigenvalue file](#eigenvalues). |

### Eigenvalues

The small file of `laph_eigenvalues_file_name` (see [Job types](https://github.com/Tag-E/distillation_workspace/wiki/Job-types#the-laph-eigenvalue-file)):

| Data set | Shape | Content |
| --- | --- | --- |
| `/eigenvalues` | (T, Nev) | `eigenvalues[t, n]`: the eigenvalue $`{\lambda_n(t)}`$ of $`{-\nabla^2}`$ (the 3D Laplacian of the stout-smeared links) of LapH eigenvector `n` on time slice `t`, in lattice units: the eigenvalue of `eigvecs[t, n]` of the eigenvector file. float64, whatever `ensemble.cpu_precision` says. Ascending in `n` on every time slice, as QUDA sorts them. |

The data set has the two leading axes of `/eigvecs`, and the name and shape of the `/eigenvalues` data set of the
eigenvector file, so both are read the same way. The attributes `precision`, `extents_xyzt` and `ordering` complete
it.

### Perambulators

| Data set | Shape | Content |
| --- | --- | --- |
| `/peram` | (T, Nev, Nev, 4, 4) | `peram[t, n, k, a, b]` = $`{\tau(t, t_0)^{nk}_{ab}}`$, with $`{t_0}`$ the file's source time (attribute `src_time`): sink time `t`, sink eigenvector `n`, source eigenvector `k`, sink spin `a`, source spin `b` |

```math
\tau(t, t_0)^{nk}_{ab} = \sum_{\vec x, \vec y} v_n(\vec x, t)^\dagger \, \left[M^{-1}(\vec x, t; \vec y, t_0)\right]_{ab} \, v_k(\vec y, t_0)
```

### Generalized perambulators

| Data set | Shape | Content |
| --- | --- | --- |
| `/genperamb` | (n_gamma, N_q, n_t, Nev, Nev, 4, 4) | `genperamb[g, q, i, n, k, a, b]` = $`{J_{\Gamma_g}(t_f, t, t_i; \vec q)^{nk}_{ab}}`$ at the insertion time `t = ins_times[i]` and the momentum $`{\vec q = 2\pi\, \vec n / L}`$ with $`{\vec n}`$ = `momenta[q]`, with $`{t_i}`$ = `src_time` and $`{t_f}`$ = `snk_time`: Dirac matrix `g`, momentum `q`, insertion time `i`, then the axes of a perambulator |
| `/ins_times` | (n_t,) | the insertion times, sorted |
| `/gamma_names` | (n_gamma,) | the inserted Dirac matrices, e.g. `gamma1 gamma2` |
| `/gamma_matrices` | (n_gamma, 4, 4) | their matrices (row: sink-side spin) |
| `/momenta` | (N_q, 3) | the momenta of the current, integers $`{(n_x, n_y, n_z)}`$, in quda_laph's order: by $`{\vec n^2}`$, then lexicographically; `momenta[0]` is always (0, 0, 0) |

```math
J_\Gamma(t_f, t, t_i; \vec q)^{nk}_{ab} = \sum_{\vec x} e^{-i \vec q \cdot \vec x} \left[ V^\dagger(t_f)\, M^{-1}(t_f; \vec x, t)\, \Gamma\, M^{-1}(\vec x, t; t_i)\, V(t_i) \right]^{nk}_{ab} ,
\qquad \vec q = 2\pi \left( \frac{n_x}{L_x}, \frac{n_y}{L_y}, \frac{n_z}{L_z} \right)
```

with $`{\vec x}`$ the global coordinates of the insertion site. The momenta are all integer $`{\vec n}`$ with
$`{\vec n^2 \le q^2_\mathrm{max}}`$, the task's `insertion_momentum_squared_max` (attributes
`max_momentum_squared` and `n_momenta`; N_q = 1, 7, 19, 27, 33, 57, 81 for 0 … 6; see
[Generalized perambulators](https://github.com/Tag-E/distillation_workspace/wiki/Generalized-perambulators#momenta-of-the-current)).
With sink interpolators $`{O(\vec p) = \sum_{\vec x} e^{-i \vec p \cdot \vec x} O(\vec x)}`$, momentum
conservation reads $`{\vec p_f = \vec p_i - \vec q}`$ (attribute `momentum_phase_convention`).

By default (and always in production) the insertion times are every time from $`{\min(t_i, t_f)}`$ to
$`{\max(t_i, t_f)}`$, both included, so $`{n_t = |t_f - t_i| + 1}`$; for a backward pair ($`{t_f < t_i}`$) that is
$`{t_i - t_f + 1}`$ times, from $`{t_f}`$ up. The default Dirac matrices are the 16 products
$`{\Gamma_g = \gamma_1^i \gamma_2^j \gamma_3^k \gamma_4^l}`$ with $`{g = i + 2j + 4k + 8l}`$, a basis of all 4x4
matrices: e.g. $`{\gamma_5 = \gamma_4\gamma_1\gamma_2\gamma_3 = -\Gamma_{15}}`$. In
[testing mode](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml#testing-mode) a job may select fewer times and matrices; the file then holds
exactly those (attributes `default_ins_times` and `default_gammas` are false). The file of a pair holds ONE set of
insertion times and Dirac matrices: every computation of that pair, in any task or job, must select the same ones
(`generate_jobs.py` refuses a yaml that does not; quda_laph would refuse to open the file).

### gamma_4 and missing records

quda_laph computes every (generalized) perambulator with a trailing $`{\gamma_4}`$ on the source side,
$`{[\tau\,\gamma_4]_{ab}}`$ and $`{[J_\Gamma\,\gamma_4]_{ab}}`$. **The files hold $`{\tau}`$ and $`{J_\Gamma}`$
themselves**: since $`{\gamma_4 = \mathrm{diag}(1, 1, -1, -1)}`$ in the Dirac-Pauli basis, quda_laph negates source
spins `b` = 2 and 3 when it stores a record. The attribute `gamma4_removed` is true.

A record that is not computed (yet) - testing mode, or a job killed before the end - is NaN + NaN i; the attribute
`n_missing_records` counts them (a record is the Nev numbers of one sink time, source eigenvector, sink spin and
source spin), and `complete` is true when there are none.

### Attributes

Every file has these attributes, besides those named above:

| Attribute | Meaning |
| --- | --- |
| `format` | the text `quda_laph HDF5 output (…)` |
| `ensemble`, `cfg`, `lattice_extents`, `nt`, `nev` | what the data is (`nev` not in the gauge field file) |
| `axes` | the axes of the main data set, e.g. `t_snk, n_snk, k_src, s_snk, s_src` (`t, n` for the eigenvalues) |
| `stored_quantity` | the formula of the stored numbers |
| `gamma_basis`, `spin_indexing`, `gamma4_removed`, `nspin` | the conventions (perambulators) |
| `src_time`, `snk_time`, `n_gamma` | source and sink time, number of Dirac matrices |
| `n_momenta`, `max_momentum_squared`, `momentum_phase_convention` | the momenta of the current (generalized perambulators) |
| `complete`, `n_missing_records`, `n_expected_records`, `missing_value` | missing records |
| `header_xml` | quda_laph's XML header of the file: gauge configuration, smearing, action; its `<FileKey>` holds the source (and sink) time |
| `layout_version`, `written_at` | the layout version of the file's kind (see [Versions](#versions)), and when quda_laph last wrote the file |
| `job_name`, `slurm_job_id` | the SLURM job that wrote it (`SLURM_JOB_NAME` and `SLURM_JOB_ID`; empty outside SLURM) |

The data set and attribute names are those of the files of the earlier conversion, and of the stand-alone
converters of the `quda_laph_conversion` repository before it (`--h5-dir` output), so analysis code written for
those files keeps working.

### Versions

The attribute `layout_version` is the version in which the layout of the file's kind last changed
(`LaphH5Layout::layoutVersion` in quda_laph, `EXPECTED_LAYOUT_VERSION` of `scripts/h5_check.py`). It continues the
numbers of the earlier conversion's attribute `converter_version`:

| Version | Change | Kinds at this version |
| --- | --- | --- |
| 1 | the first version: `/genperamb` (n_t, n_gamma, Nev, Nev, 4, 4); the smeared gauge field, which had no converted form | smeared gauge field |
| 2 | `/genperamb` (n_gamma, n_t, Nev, Nev, 4, 4): the Dirac matrix first; later, the eigenvalue files | eigenvectors, eigenvalues, perambulators |
| 3 | `/genperamb` (n_gamma, N_q, n_t, Nev, Nev, 4, 4): the momenta of the current (quda_laph commit `5bec64d`), and the data set `/momenta` | generalized perambulators |

A change of a layout in quda_laph raises the number of its kind there, and needs the same change in
`scripts/h5_check.py` (the check refuses a file of another version).

### Reading the files

```python
import h5py
import numpy as np

with h5py.File("perambulator_ud_tsrc12_ensA653_cfg2000.h5", "r") as f:
    tau = f["peram"][...]            # (T, Nev, Nev, 4, 4), all of it
    tau_t5 = f["peram"][5]           # one sink time: reads only that part of the file
    print(f.attrs["src_time"], f.attrs["complete"])

with h5py.File("gen_perambulator_ud_tsrc0_tsnk12_ensA653_cfg2000.h5", "r") as f:
    momenta = f["momenta"][()]       # (N_q, 3): the integer momenta n of the current, q = 2 pi n / L
    q = int(np.flatnonzero((momenta == [0, 0, 1]).all(axis=1))[0])  # the index of n = (0, 0, 1)
    J_g3 = f["genperamb"][3, q]      # one Dirac matrix and momentum: (n_t, Nev, Nev, 4, 4), like a perambulator
    times = f["ins_times"][()]       # the insertion time of each J_g3[i]

with h5py.File("eigenvalue_ensA653_cfg2000.h5", "r") as f:
    lam = f["eigenvalues"][...]     # (T, Nev): lam[t, n] belongs to eigvecs[t, n]
    print(lam[:, -1].max())          # the largest kept eigenvalue over all time slices

# A contiguous data set can also be memory-mapped: numpy then reads only what is used.
with h5py.File("eigenvector_ensA653_cfg2000.h5", "r") as f:
    data = f["eigvecs"]
    offset, shape, dtype = data.id.get_offset(), data.shape, data.dtype
eigvecs = np.memmap("eigenvector_ensA653_cfg2000.h5", mode="r", dtype=dtype, offset=offset, shape=shape)
```

## The check at the end of a job

After quda_laph succeeded, the job script runs `quda-laph-run/check_h5_files.py` on the job's manifest
(`scripts/h5_check.sh`, as a one-task srun step; the code is `scripts/h5_check.py`). For every file of the manifest:

| Checked | A failure says |
| --- | --- |
| the file exists (an optional one may be *absent*) | `the file does not exist` |
| its `layout_version` is the one of its kind | `layout_version is …, a … file has …` |
| its main data set has the expected name and shape (from the lattice, Nev, the times, Dirac matrices and momenta) | `it has no data set …`, `… has the shape …, expected …` |
| its `ensemble`, `cfg`, `src_time`, `snk_time` and `max_momentum_squared` are the job's | `its attribute … is …, expected …` |
| a generalized perambulator's `/ins_times` and `/gamma_names` are the job's | `its insertion times …`, `its Dirac matrices …` |
| it is complete (`complete` true) | `… records missing (NaN in the file) - rerun the job to complete it` |

In [testing mode](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml#testing-mode), where a job may compute a subset, an incomplete file is
reported (`incomplete`) but is not a failure. The check only reads the files; it never changes them. Its summary is
printed into SLURM's output and appended to the [run log](https://github.com/Tag-E/distillation_workspace/wiki/Run-logs):

```text
--- H5 check (wiki/HDF5-files.md) ---
Manifest   : /p/scratch/myproj/doe1/production/run_folders/A653/cfg2000/h5_check/perams_cfg2000_timestamp20261217_101010/manifest.json
Files      : 5 ok, 1 absent
  ok         smeared_gauge_field                382.22 MB  /p/scratch/…/smeared_gauge_field_ensA653_cfg2000.h5
  ok         eigenvectors                         3.19 GB  /p/scratch/…/eigenvector_ensA653_cfg2000.h5
  absent     eigenvalues (optional)                        /p/scratch/…/eigenvalue_ensA653_cfg2000.h5 - quda_laph writes the eigenvalue file only when it computes the eigenvectors, …
  ok         perambulators tsrc 0               122.89 MB  /p/scratch/…/tsrc0/perambulator_ud_tsrc0_ensA653_cfg2000.h5
  …
Data       : 3.94 GB in 5 file(s) (smeared_gauge_field 382.22 MB, eigenvectors 3.19 GB, perambulators 368.67 MB)
Solves     : 1536, all within the requested tolerance 1e-11 (largest residual 9.98e-12)
Status     : ok
```

Each file line gives the file's size on disk (blank for a file that does not exist), and the `Data       :` line the
total of the files on disk and the total per kind. The units are decimal: 1 GB = $`{10^9}`$ bytes, as
`generate_jobs.py` prints its estimate. quda_laph allocates the data sets of a file in full when it creates it, so an
incomplete file already has its final size: the size does not tell whether a file is complete (its attribute
`complete` does).

The `Manifest   :` line is where `analyze_perambulators.py --jobid` finds the job's files. The manifest itself is
in the job's work directory `<run dir>/h5_check/<job folder>/`, one per job and generation.

For a `perams` or a `gen_perams` job, the `Solves     :` line counts the solves in the job's quda_laph log, and warns
about those that ended above the requested tolerance, which the check of the files cannot see (see
[Solves above the tolerance](#solves-above-the-tolerance)). It never changes the outcome of the check.

| quda_laph | Check | Job exit status | `H5 check      :` in the run log's Result block |
| --- | --- | --- | --- |
| success | every file in order | 0 | `<n>s (ok)` |
| success | some file missing, incomplete or not the expected one; or the check could not run | non-zero (1: some file, 2: the check could not run, 3: no usable Python) | `<n>s (FAILED, exit code <code> …)` |
| failed | skipped | quda_laph's | `skipped (quda_laph failed)` |
| success | killed by the walltime | 143 | `interrupted after <n>s` |

The check needs a `python3` with numpy and h5py on the compute node: the modules of `cluster.h5_modules` (default
`[Python, SciPy-bundle, h5py]`, the JSC names), loaded after quda_laph. It reads attributes and the shapes of the
data sets only, so it takes seconds. To check again by hand (e.g. after a rerun completed the files):

```bash
module load Python SciPy-bundle h5py      # cluster.h5_modules, or any Python with numpy and h5py
python3 quda-laph-run/check_h5_files.py run --manifest <run dir>/h5_check/<job folder>/manifest.json
```

`--run-log <file>` appends the summary to a run log as well.

### Solves above the tolerance

A perambulator task inverts the Dirac matrix on many sources, each solve to the relative residual
`inverter.tolerance` of the task (see [The inverter](https://github.com/Tag-E/distillation_workspace/wiki/Job-types#the-inverter); quda_laph's default is `1e-10`,
and `1e-11` for `GCR_MULTIGRID`). quda_laph prints the final residual of every solve into its log, but whether it
**saves** a solution depends on the number of iterations, not on the residual:

- **Multi-source solver** (`use_multi_src_inverter`, the default): one line ` Residual for src <i> = <r>` per solve.
  Every solution of a batch is saved when the batch took fewer than `max_iterations` iterations, whatever its
  residual, and quda_laph prints no warning. Only a batch that reached `max_iterations` drops its solutions above the
  tolerance: their records are then missing, and the check fails the file as incomplete.
- **Single-source solver**: one line ` Residual = <r>` per solve, then `Inverter failed to reach required tolerance`
  when the residual is above the tolerance. The solution is saved all the same when the solve took fewer than
  `max_iterations` iterations.

QUDA's GCR solver can end that way: it stops before `max_iterations` when the true residual has grown at too many of
its reliable updates (QUDA's warnings `GCR: new reliable residual norm … is greater than previous …` and
`GCR: solver exiting due to too many true residual norm increases`, where its verbosity shows them). Such a record is
in the file and the file is complete, so the checks above cannot see it. A solve of the sink leg of a generalized
perambulator enters every generalized perambulator of that sink time.

For every `perams` and `gen_perams` job the check therefore also reads the job's quda_laph log
(`quda_laph_log_file`), and compares every residual line with the tolerance of the inverter that quda_laph printed
before it: the `Inverter Info:` block of the task, with quda_laph's defaults filled in. (The `<Tolerance>` of a
multigrid level's deflation is another one, and is not taken.) A residual that is not a number counts as above the
tolerance. The result is the `Solves     :` line of the summary, for example:

```text
Solves     : 1536, all within the requested tolerance 1e-11 (largest residual 9.98e-12)
Solves     : WARNING - 2 of 1536 ended above the requested tolerance 1e-11 (largest residual 4.1e-09, first at line 18734 of the quda_laph log) - see wiki/HDF5-files.md#solves-above-the-tolerance
Solves     : none in the quda_laph log
Solves     : not checked - cannot read the quda_laph log /p/scratch/…/quda_laph.log: No such file or directory
```

A warning is also printed into SLURM's output (`Warning: … solves … ended above the requested tolerance`). It changes
neither the job's exit status, nor the `Status     :` line, nor the
[record of production files](#the-record-of-production-files): the check judges the files, and whether the data is
good enough is your decision. A solve of `GCR`, `GCR_MULTIGRID` or `BICGSTAB` normally ends at or below the
tolerance (the solver decides on the same residual that it reports), so a warning means a solve that did not
converge, or a tolerance too tight for the precision of the solver. `CGNE` decides on its running estimate of the
residual instead, so with it a residual slightly above the tolerance can come from a normal solve. The log around the
line named shows how far each solve got: the residuals, the iteration counts and QUDA's warnings. To compute a file
again, move it aside before it is merged and run the job again: quda_laph computes a file that is not on disk from
scratch (see [Restarts and killed jobs](#restarts-and-killed-jobs)).

**Logs that exist already**, e.g. before a merge (only the standard library is needed, so any `python3` runs it):

```bash
python3 quda-laph-run/check_h5_files.py solves --production-runs   # production runs that succeeded or are merged
python3 quda-laph-run/check_h5_files.py solves --log <quda_laph log> --manifest <manifest>   # any logs
```

It prints each log with its `Solves     :` line, then the counts. Exit status: 0 when no solve is above the
tolerance, 1 when some are, 2 when a log or manifest could not be read or there was no log to read.

What the scan cannot see:

- Only the logs that still exist are read. A production run that failed and was run again kept the records of the
  failed run, whose quda_laph log is gone: a rerun of the same generation overwrites it, and
  [the cleanup of failed runs](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml#the-record-of-production-runs)
  deletes it, keeping only its last lines in the copy of the run log.
- It reads quda_laph's own residual lines and the `Inverter Info:` block, which quda_laph prints whatever QUDA's
  verbosity. A log without the block gives the residuals as *not compared*.
- [Comparing two runs](https://github.com/Tag-E/distillation_workspace/wiki/Comparing-jobs) compares their residuals
  with each other, not with the tolerance.

## Jobs that write the same file

quda_laph holds a (generalized) perambulator file in memory while it computes it, and writes it whole at every
checkpoint. Jobs that run **one after another** with the same stubs therefore complete each other's files: records
already on file are not computed again. Two jobs that compute the same file **at the same time** each write their own
copy over the other's, and the last write wins: in the full computation both copies end up complete (the work is
only done twice), but in testing mode the records of the other job can be lost (a rerun computes them again).

`generate_jobs.py` warns about the (generalized) perambulator files that two jobs of a batch write, e.g. the
perambulators of a source time that a `perams` job computes and a `gen_perams` job writes as the sink leg of a pair:

```text
Warning: 1 (generalized) perambulator file(s) would be written by more than one job:
  - /p/scratch/…/tsrc12/perambulator_ud_tsrc12_ensA653_cfg2000.h5, written by: perams_cfg2000, gen_perams_cfg2000
```

Submit such jobs one after the other (e.g. with `sbatch --dependency`), or give them their own stubs (not possible in
production, where the stubs are fixed). It refuses, before anything is written, files that two jobs would write with
contents that cannot share one file (another kind of file, or a generalized pair with other Dirac matrices, momenta
or insertion times): quda_laph would stop the second job. The smeared gauge field, the eigenvectors and the
eigenvalues of a config are meant to be shared: the first job computes them, the others find them and skip the work.

## Restarts and killed jobs

quda_laph writes a (generalized) perambulator file after each source spin, under a temporary name
(`.<name>.tmp-<job id>`, next to it), and then renames it: the final name never shows a half-written file. A job that
is killed (walltime, a node failure) leaves the file of its last checkpoint, with the missing records NaN and counted
in `n_missing_records`, and possibly a stray temporary file, which can be removed. **Running the job again with the
same input completes the file**: quda_laph reads it, and computes only the missing records. The restart granularity
is one source spin. The other files (gauge field, eigenvectors, eigenvalues) are written once, at their end, also
under a temporary name.

The cleanup of failed production runs never deletes an HDF5 file, for this reason (see
[The record of production runs](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml#the-record-of-production-runs)).

## Memory

quda_laph holds every (generalized) perambulator file it writes in host memory, split over the MPI ranks of the job:

- a perambulator file: $`{16 \cdot 16 \cdot T \cdot N_\mathrm{ev}^2}`$ bytes (complex128, 4 × 4 spins), e.g. 3.2 GB
  for T = 192 and Nev = 256;
- a `gen_perams` task: up to two perambulator files (source and sink leg) and one generalized-perambulator file of
  $`{16 \cdot 16 \cdot n_\gamma \cdot N_q \cdot n_t \cdot N_\mathrm{ev}^2}`$ bytes, e.g. 89 GB for the 16 Dirac
  matrices, $`{q^2_\mathrm{max} = 4}`$ (33 momenta), 10 insertion times and Nev = 256.

quda_laph prints the amount per rank in its log (`GB in memory per rank`), and stops early if the ranks of a node
would need more than the node's available memory. Size the jobs accordingly: more nodes (and ranks) split the files
over more memory.

## The record of production files

Every HDF5 file of a production job (`paths.production: true`) is recorded in `quda-laph-run/production_data.csv`,
one row per file, so that the production data of all runs is listed in one place. The check appends the rows itself,
at its end, **when every file of the job is in order** (or optional and absent). Recording never changes the job's
exit status.

The file is plain CSV: a comment block (lines starting with `#`) that explains the columns, a line `# format: 2`,
the header row, and the rows:

```text
file_name,shape,size_bytes,written_at,status,kind,dataset,dtype,complete,n_missing_records,ensemble,cfg,tsrc,tsnk,slurm_job_id,job_name,layout_version,recorded_at,path
perambulator_ud_tsrc12_ensA653_cfg2000.h5,64x32x32x4x4,16791552,2026-12-17T10:41:07,new,perambulators,peram,complex128,true,0,A653,2000,12,,1234567,perams_cfg2000,2,2026-12-17T10:41:08,/p/scratch/myproj/doe1/production/h5_data/A653/perambulators/cfg2000/tsrc12/perambulator_ud_tsrc12_ensA653_cfg2000.h5
```

| Column | Content |
| --- | --- |
| `file_name` | the name of the HDF5 file (the production names hold the ensemble, config, flavor, source and sink time) |
| `shape` | the shape of its main data set, the axes joined by `x` (see [The files](#the-files)) |
| `size_bytes` | its size on disk |
| `written_at` | when quda_laph last wrote it (its attribute `written_at`) |
| `status` | `new`, `replaced` or `existing` (below) |
| `kind`, `dataset`, `dtype` | smeared_gauge_field, eigenvectors, eigenvalues, perambulators or gen_perambulators; the main data set (`gauge`, `eigvecs`, `eigenvalues`, `peram`, `genperamb`) and its numbers (`complex128`, `complex64` for single-precision lattice fields, `float64`) |
| `complete`, `n_missing_records` | whether records were missing (production data is always complete) |
| `ensemble`, `cfg`, `tsrc`, `tsnk` | what the data is (`tsrc` and `tsnk` empty where they do not apply) |
| `slurm_job_id`, `job_name` | the job that wrote it: its [run log](https://github.com/Tag-E/distillation_workspace/wiki/Run-logs) has the details |
| `layout_version` | its attribute `layout_version` (see [Versions](#versions)) |
| `recorded_at` | when the row was written |
| `path` | its full path |

Every value is read from the HDF5 file itself, so a row describes what is on disk. A file of the earlier conversion
(see below) is recorded with its `converted_at` and `converter_version` in these columns.

**One row per write, the last row of a path is the file now.** Each file is compared with the last row of its path:
the same write (same `written_at` and `slurm_job_id`) adds no row. That is how runs that overlap are handled:

| Situation | Row |
| --- | --- |
| the first production write of a file, by this job | `new` |
| the `perams` and the `gen_perams` job of a config share the gauge field, the eigenvectors and the eigenvalues | none for the second job: already recorded |
| a later run adds source times to a config | `new` for the new files only |
| quda_laph completes or rewrites a file (a rerun after a killed job) | `replaced` |
| a file in order but not recorded yet (written by a job whose check failed, or before the record existed) | `existing` |
| some file of the job failed the check | none (see below) |

So the file is a history: a file written three times has three rows. To get the production files as they are now,
keep the last row of every path:

```python
import pandas as pd

files = pd.read_csv("quda-laph-run/production_data.csv", comment="#").drop_duplicates("path", keep="last")
print(files.groupby("kind").size_bytes.sum() / 1e9)  # GB per kind
```

(`comment="#"` also cuts a line at a `#` inside a field; the production paths have none.)

**Recording by hand.** A check with a failed file records nothing, and its summary says so. Once the files are
complete (a rerun of the job), the next check records them; `check_h5_files.py record` records the files of a
manifest that are in order, on request:

```bash
module load Python SciPy-bundle h5py      # cluster.h5_modules: h5py is needed to read the files
python3 quda-laph-run/check_h5_files.py record --manifest <run dir>/h5_check/<job folder>/manifest.json
python3 quda-laph-run/check_h5_files.py record --manifest <manifest> --production-log quda-laph-run/production_data.csv
```

**Format 1.** The log of the earlier conversion (`# format: 1`, with the columns `converted_at` and `signature`) is
never appended to: the check then says `NOT recorded … it is of format 1, this code writes format 2: move it aside`.
Rename it (e.g. to `production_data_format1.csv`); the next production job starts a new log.

**How it works.** `generate_jobs.py` writes the path of the log into the manifest of every production job
(`production_log`, see `scripts/h5_manifest.py`); other jobs' manifests have none, and record nothing. A file counts
as written by this job when its attribute `slurm_job_id` is the job's. The jobs of a batch may finish at the same
time on different nodes: the log is locked while a job reads and appends to it (`fcntl.lockf`, which the GPFS file
systems of JSC honour across nodes). A job waits at most 60 s for the lock, and then gives up with a
`Production : NOT recorded …` line. A log of another format, or one whose header row is damaged, is never appended
to. A line cut short (a full disk) is skipped when the log is read. The code is `scripts/production_data.py`.

The log is in the repository, git-ignored like the run logs: `git clean -x` deletes it, and each clone of the
repository keeps its own. Keep a copy with the data. The rows can always be written again from the manifests, with
`record`.

## Files of the earlier conversion

Until workspace commit `6816368`, quda_laph wrote binary files (the eigenvectors as `<stub>_level.<n>`, the
perambulators as numbered files `<stub>.<n>` with the yaml's `min_file_number` and `max_file_number`), and every job
converted them to HDF5 at its end, with `convert_to_h5.py`, into the files of four keys of `paths`. All of that is
gone:

- **Binary data on disk** is converted with a checkout of workspace commit `6816368`, whose converter reads it
  (`convert_to_h5.py run --manifest <manifest>` of that checkout, with the job's manifest of that time, in
  `<run dir>/h5_conversion/<job folder>/`).
- **The HDF5 files of the conversion** have the same layout as quda_laph's files, and sit where the production layout
  now puts quda_laph's files (`h5_data/…`). quda_laph reads and completes them; the check accepts them (their
  `converter_version` counts as their `layout_version`), and so does the record.
- **yaml keys.** `generate_jobs.py` refuses `h5_conversion` and `paths.h5_eigenvectors_file`,
  `paths.h5_eigenvalues_file`, `paths.h5_perambulators_file` and `paths.h5_gen_perambulators_file` (move such a path
  into the job's key, see [Which files a job writes](#which-files-a-job-writes)). It warns about and ignores the
  file lists' `min_file_number` and `max_file_number` (quda_laph ignores them too) and `cluster.h5_tasks_per_node`.
- **Jobs generated before** are refused by `run_jobs.py`: generate them again. A job of that time that is already in
  the queue when the repository is updated calls the conversion at its end, which now only writes into its run log
  that the conversion was removed (`H5 conversion : not run …`), with the command for binary files; its exit status
  stays quda_laph's (`scripts/h5_conversion.sh`). If quda_laph was rebuilt before such a job ran, its quda_laph wrote
  HDF5 files named after the stubs of its old input (no folders per time).

## Troubleshooting

| Message | Cause and fix |
| --- | --- |
| `This quda_laph build is older than commit 5deb7e3 …` (from `generate_jobs.py`) | The installed quda_laph is upstream's, or the fork's from before `5deb7e3` (whose generalized perambulators, or all files, were binary). Rebuild from the fork, see [the minimum version](https://github.com/Tag-E/distillation_workspace/wiki/Build-variant-detection#the-minimum-version). |
| `paths.h5_… is no longer a key`, `h5_conversion is no longer a key` | A yaml of the time of the conversion: see [Files of the earlier conversion](#files-of-the-earlier-conversion). |
| `H5 check FAILED: could not load the modules '…'` | A module of `cluster.h5_modules` does not exist in the job's environment (Stage, toolchain). Check with `module spider h5py`, then set `cluster.h5_modules` in the yaml, generate the jobs again, and check the finished jobs by hand. |
| `python3 (…) cannot import numpy and h5py` | The modules load but provide no h5py: fix `cluster.h5_modules`. |
| `FAILED … records missing (NaN in the file) - rerun the job to complete it` | quda_laph ended without computing every record (killed between checkpoints, or another job wrote the file at the same time). Run the job again: it computes only the missing records. |
| `FAILED … the file does not exist` | quda_laph did not write a file the job was to write: look into its log (`quda_laph_log_file`). |
| `FAILED … layout_version is …` | The file was written by a quda_laph with another layout of that kind: rebuild quda_laph, or update the workspace (both sides change together). |
| `FAILED … its insertion times …`, `… its Dirac matrices …`, `… max_momentum_squared …` | The file holds another computation (an earlier testing-mode job with the same stub). Move it away, or use another stub. |
| `absent  eigenvalues (optional)` | Not an error: quda_laph found the eigenvector file on disk and skipped the eigensolve, so it wrote no eigenvalue file. The eigenvector file holds the same eigenvalues (data set `/eigenvalues`), and the merge takes them from there. Do not remove the eigenvector file to get the small file once perambulators were computed from it: they belong to its eigenvectors, which a new eigensolve need not reproduce. See [Job types](https://github.com/Tag-E/distillation_workspace/wiki/Job-types#the-laph-eigenvalue-file). |
| `Solves     : WARNING - … ended above the requested tolerance …` | Not a failure of the check: quda_laph saved solutions whose residual is above the tolerance of their inverter, in complete files. Look at the log at the line named, and decide whether to compute the files again. See [Solves above the tolerance](#solves-above-the-tolerance). |
| `Solves     : not checked - cannot read the quda_laph log …` | The job's quda_laph log (`quda_laph_log_file`) is gone or unreadable; the files are checked as usual. |
| `Warning: … (generalized) perambulator file(s) would be written by more than one job` | See [Jobs that write the same file](#jobs-that-write-the-same-file). |
| the Result block says `interrupted after …` | The walltime ended during the check: check again by hand. |

The check and quda_laph's HDF5 output have been tested on the host (quda_laph's own tests compare its files with the
converter's, bit for bit), but not yet on JURECA: the first jobs there should be checked for the module names, the
parallel HDF5 of the build, and the memory per rank.

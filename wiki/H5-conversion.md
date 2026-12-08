Every `perams` and `gen_perams` job converts the binary files quda_laph wrote into HDF5 files, at its end, in the
same SLURM job, on all nodes of its allocation. You do nothing for it: generate and submit the jobs as usual
([Generating jobs](https://github.com/Tag-E/distillation_workspace/wiki/Generating-jobs), [Submitting jobs](https://github.com/Tag-E/distillation_workspace/wiki/Submitting-jobs)). The HDF5 files are what the data
analysis reads: one file per physics object, with the axes in a fixed order, the conventions written into the
file, and no quda_laph format to decode.

For a quick look at the perambulators a job wrote, the pion correlator of each file with checks of the data, see
[Perambulator analysis](https://github.com/Tag-E/distillation_workspace/wiki/Perambulator-analysis) (`run_jobs.py --analyze`, or by hand afterwards).

The conversion is switched on by the top-level yaml key `h5_conversion` (default `true`; always on in
[production mode](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml#production-mode)). The binary files are always kept: quda_laph reads
them again (a `gen_perams` job reuses a `perams` job's eigenvectors, `checks` and `merge` jobs read perambulators),
and quda_laph never overwrites an eigenvalue file.

## What is converted, and when

| quda_laph's binary files | HDF5 file (default path, see [HDF5 output files](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml#hdf5-output-files)) | One per |
| --- | --- | --- |
| eigenvectors, `<smeared_quark_file_stub>_level.<n>` | `{homefolder}/h5_data/{ensemble_name}/eigenvectors/cfg{cfg}/eigenvector_ens{ensemble_name}_cfg{cfg}.h5` | config |
| eigenvalues, `<laph_eigenvalues_file_name>` (one file) | `{homefolder}/h5_data/{ensemble_name}/eigenvalues/cfg{cfg}/eigenvalue_ens{ensemble_name}_cfg{cfg}.h5` | config |
| perambulators, `<stub>.<n>` (one file per source time and source spin) | `{homefolder}/h5_data/{ensemble_name}/perambulators/cfg{cfg}/tsrc{tsrc}/perambulator_{flavor}_tsrc{tsrc}_ens{ensemble_name}_cfg{cfg}.h5` | config and source time |
| generalized perambulators, `<stub>.<n>` (one per source time, sink time and source spin) | `{homefolder}/h5_data/{ensemble_name}/gen_perambulators/cfg{cfg}/tsrc{tsrc}/tsnk{tsnk}/gen_perambulator_{flavor}_tsrc{tsrc}_tsnk{tsnk}_ens{ensemble_name}_cfg{cfg}.h5` | config and (source, sink) pair |

What each job converts is decided by `generate_jobs.py`, from the job's own computations (its *manifest*, see
[How it works](#how-it-works)):

- every `perams` and `gen_perams` job: the eigenvectors of its config (`smeared_quark_file_stub`), and their
  eigenvalues (`laph_eigenvalues_file_name`, see [Job types](https://github.com/Tag-E/distillation_workspace/wiki/Job-types#the-laph-eigenvalue-file)) when the
  installed quda_laph saves them. quda_laph writes the eigenvalue file only when it computes the eigenvectors, so
  a job that found the eigenvectors on disk (computed before the eigenvalues were saved) may have none: it is then
  reported as *absent*, not as an error;
- a `perams` job: the perambulators of every `source_time` of its computations;
- a `gen_perams` job: the generalized perambulators of every (`source_time`, `sink_time`) pair, and the ordinary
  perambulators it writes alongside: those of `source_time`, and those of `sink_time`, which quda_laph writes only
  when it inverts the sink leg (see [Generalized perambulators](https://github.com/Tag-E/distillation_workspace/wiki/Generalized-perambulators)). A sink time without
  files is reported as *absent*, not as an error.

The conversion runs only after quda_laph succeeded: a file that quda_laph did not close (a failed or killed run)
cannot be read. `checks` and `merge` jobs convert nothing.

An HDF5 file that is already up to date is skipped: same binary files (path, size and modification time), same
layout version of its kind (the attribute `converter_version`, see [Versions](#versions)). So the eigenvectors (and eigenvalues) that the `perams` and the `gen_perams` job of a config
share are converted by whichever job ends first, and the other job only reports them "up to date". When quda_laph adds records to a file
set (a later job computes more source eigenvectors into it), its HDF5 file is converted again.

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

**Planned: merged files.** The files of one config are kept in the folders `tsrc<t>/` (and `tsnk<t>/`) right next
to the place of a future file that merges them, which will have the source (and sink) times as further leading
axes, in front of the same (times, Nev, Nev, 4, 4):

```text
h5_data/A653/perambulators/cfg2000/perambulator_ud_ensA653_cfg2000.h5                           (planned)
h5_data/A653/perambulators/cfg2000/tsrc12/perambulator_ud_tsrc12_ensA653_cfg2000.h5
h5_data/A653/gen_perambulators/cfg2000/gen_perambulator_ud_ensA653_cfg2000.h5                   (planned)
h5_data/A653/gen_perambulators/cfg2000/tsrc0/tsnk12/gen_perambulator_ud_tsrc0_tsnk12_ensA653_cfg2000.h5
```

The merged files are not written yet. For the generalized perambulators, note that the number of insertion times
differs from pair to pair ($`{n_t = |t_f - t_i| + 1}`$ by default), so their merged data cannot be one plain array
over all pairs: it needs e.g. the insertion times padded to all T time slices (NaN outside each pair's range), or
one data set per pair.

## The HDF5 files

All main data sets are stored contiguously and uncompressed, in C order (the last index runs fastest), so slicing
them is fast and they can also be memory-mapped (see [Reading the files](#reading-the-files)). Spins are 0-based
(0, 1, 2, 3), in the Dirac-Pauli basis of quda_laph. Times are absolute time slices 0 … T-1.

### Eigenvectors

| Data set | Shape | Content |
| --- | --- | --- |
| `/eigvecs` | (T, Nev, Lz, Ly, Lx, 3) | `eigvecs[t, n, z, y, x, c]`: colour component `c` of LapH eigenvector `n` on time slice `t`, at site (x, y, z). complex128, or complex64 if `ensemble.cpu_precision` is `single`. quda_laph fixes the phase of every eigenvector on every time slice so that colour 0 at site (0, 0, 0) is real and positive. |
| `/eigenvalues` | (T, Nev) | the eigenvalues of $`{-\nabla^2}`$, as quda_laph prints them under `Eigenvalues of -Laplacian:` in its log. Only present when the job had `smear_quark_field.print_eigenvalues: true` and computed the eigenvectors itself (the eigenvector files do not hold them). The attribute `eigenvalues_available` says whether they are there. The same eigenvalues, in full double precision (the log prints 15 decimals), are in the [eigenvalue file](#eigenvalues), from quda_laph's own binary file. |

The spatial axes come in the order quda_laph stores them (x runs fastest), so the conversion is a plain copy.

### Eigenvalues

From quda_laph's binary eigenvalue file (`laph_eigenvalues_file_name`, quda_laph commit `54bb727` or later; see
[Job types](https://github.com/Tag-E/distillation_workspace/wiki/Job-types#the-laph-eigenvalue-file)):

| Data set | Shape | Content |
| --- | --- | --- |
| `/eigenvalues` | (T, Nev) | `eigenvalues[t, n]`: the eigenvalue $`{\lambda_n(t)}`$ of $`{-\nabla^2}`$ (the 3D Laplacian of the stout-smeared links) of LapH eigenvector `n` on time slice `t`, in lattice units: the eigenvalue of `eigvecs[t, n]` of the eigenvector file. float64, whatever `ensemble.cpu_precision` says (quda_laph writes doubles), copied bit for bit. Ascending in `n` on every time slice, as QUDA sorts them. |

The data set has the two leading axes of `/eigvecs`, and the name and shape of the `/eigenvalues` data set of an
eigenvector file, so both are read the same way. quda_laph's file stores the transpose (one record per level `n`,
holding every `t`): the conversion transposes it, and finalize compares the whole table with the binary file. The
attributes `precision`, `extents_xyzt` and `ordering` complete it; `n_expected_records` counts the levels.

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
| `/gamma_matrices` | (n_gamma, 4, 4) | their matrices, as quda_laph wrote them into the file headers (row: sink-side spin) |
| `/momenta` | (N_q, 3) | the momenta of the current, integers $`{(n_x, n_y, n_z)}`$, in quda_laph's order: by $`{\vec n^2}`$, then lexicographically; `momenta[0]` is always (0, 0, 0) |

```math
J_\Gamma(t_f, t, t_i; \vec q)^{nk}_{ab} = \sum_{\vec x} e^{-i \vec q \cdot \vec x} \left[ V^\dagger(t_f)\, M^{-1}(t_f; \vec x, t)\, \Gamma\, M^{-1}(\vec x, t; t_i)\, V(t_i) \right]^{nk}_{ab} ,
\qquad \vec q = 2\pi \left( \frac{n_x}{L_x}, \frac{n_y}{L_y}, \frac{n_z}{L_z} \right)
```

with $`{\vec x}`$ the global coordinates of the insertion site. The momenta are all integer $`{\vec n}`$ with
$`{\vec n^2 \le q^2_\mathrm{max}}`$, the task's `insertion_momentum_squared_max` (attributes
`max_momentum_squared` and `n_momenta`; N_q = 1, 7, 19, 27, 33, 57, 81 for 0 … 6; see
[Generalized perambulators](https://github.com/Tag-E/distillation_workspace/wiki/Generalized-perambulators#momenta-of-the-current)). quda_laph keeps all of them in
each record (entry $`{i_q N_\mathrm{ev} + n}`$), which the conversion lays out on the second axis. Files written
before quda_laph commit `5bec64d` hold zero momentum only: their HDF5 file has N_q = 1 and `momenta = [[0, 0, 0]]`.
With sink interpolators $`{O(\vec p) = \sum_{\vec x} e^{-i \vec p \cdot \vec x} O(\vec x)}`$, momentum
conservation reads $`{\vec p_f = \vec p_i - \vec q}`$ (attribute `momentum_phase_convention`).

By default (and always in production) the insertion times are every time from $`{\min(t_i, t_f)}`$ to
$`{\max(t_i, t_f)}`$, both included, so $`{n_t = |t_f - t_i| + 1}`$; for a backward pair ($`{t_f < t_i}`$) that is
$`{t_i - t_f + 1}`$ times, from $`{t_f}`$ up. The default Dirac matrices are the 16 products
$`{\Gamma_g = \gamma_1^i \gamma_2^j \gamma_3^k \gamma_4^l}`$ with $`{g = i + 2j + 4k + 8l}`$, a basis of all 4x4
matrices: e.g. $`{\gamma_5 = \gamma_4\gamma_1\gamma_2\gamma_3 = -\Gamma_{15}}`$. In
[testing mode](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml#testing-mode) a job may select fewer times and matrices; the file then holds
exactly those (attributes `default_ins_times` and `default_gammas` are false).

### gamma_4 and missing records

quda_laph stores every (generalized) perambulator with a trailing $`{\gamma_4}`$ on the source side,
$`{[\tau\,\gamma_4]_{ab}}`$ and $`{[J_\Gamma\,\gamma_4]_{ab}}`$. **The HDF5 files hold $`{\tau}`$ and $`{J_\Gamma}`$
themselves**: since $`{\gamma_4 = \mathrm{diag}(1, 1, -1, -1)}`$ in the Dirac-Pauli basis, the conversion negates
source spins `b` = 2 and 3. The attribute `gamma4_removed` is true.

A record that is not on file (testing mode, an earlier job that computed fewer source eigenvectors) is NaN in the
HDF5 file; the attribute `n_missing_records` counts them, and `complete` is true when there are none. Records on
file that the job did not ask for (e.g. insertion times of another job's selection) are left out.

### Attributes

Every file has these attributes, besides those named above:

| Attribute | Meaning |
| --- | --- |
| `ensemble`, `cfg`, `lattice_extents`, `nt`, `nev` | what the data is |
| `axes` | the axes of the main data set, e.g. `t_snk, n_snk, k_src, s_snk, s_src` (`t, n` for the eigenvalues) |
| `stored_quantity` | the formula of the stored numbers |
| `gamma_basis`, `spin_indexing`, `gamma4_removed` | the conventions (perambulators) |
| `src_time`, `snk_time`, `n_gamma` | source and sink time, number of Dirac matrices |
| `n_momenta`, `max_momentum_squared`, `momentum_phase_convention` | the momenta of the current (generalized perambulators) |
| `complete`, `n_missing_records`, `n_expected_records`, `missing_value` | missing records |
| `header_xml` | the XML header of one of the binary files: smearing, action, gauge configuration |
| `source_stub`, `source_files`, `source_signature` | the binary files it was made from (for the eigenvalues, `source_stub` is the eigenvalue file itself), and their fingerprint (for the up-to-date check) |
| `converter_version`, `converted_at`, `job_name`, `slurm_job_id`, `spot_checked_records` | how and when it was made (`converter_version`: the layout version of the file's kind, see [Versions](#versions)) |

The data set and attribute names are those of the earlier stand-alone converters of the `quda_laph_conversion`
repository (`--h5-dir` output), so analysis code written for those files keeps working (but `/eigvecs` is now
time-first, `/genperamb` has the Dirac matrix first and the momentum of the current second, and the gamma_4 is
removed).

### Versions

The attribute `converter_version` is the version in which the layout of the file's kind last changed. It is part of
the fingerprint `source_signature`, so a file whose kind changed its layout counts as out of date, and the next job
that lists it converts it again, into the new layout:

| Version | Change | Kinds at this version |
| --- | --- | --- |
| 1 | the first version: `/genperamb` (n_t, n_gamma, Nev, Nev, 4, 4) | none any more |
| 2 | `/genperamb` (n_gamma, n_t, Nev, Nev, 4, 4): the Dirac matrix first; later, the new eigenvalue files | eigenvectors, eigenvalues, perambulators |
| 3 | `/genperamb` (n_gamma, N_q, n_t, Nev, Nev, 4, 4): the momenta of the current (quda_laph commit `5bec64d`), and the data set `/momenta` | generalized perambulators |

Only the generalized perambulators changed in version 3, so only their existing HDF5 files are converted again (each
by the next job that lists it, or by hand, see [Converting again by hand](#converting-again-by-hand)); the
eigenvector, eigenvalue and perambulator files keep version 2 and stay up to date.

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

## The yaml keys

| Key | Default | Meaning |
| --- | --- | --- |
| `h5_conversion` (top level) | `true` | the switch; must be `true` in production |
| `paths.h5_eigenvectors_file`, `paths.h5_eigenvalues_file`, `paths.h5_perambulators_file`, `paths.h5_gen_perambulators_file` | the paths above | where the files go: see [HDF5 output files](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml#hdf5-output-files) for the rules (`{tsrc}`, `{tsnk}`, `.h5`, collisions) |
| `cluster.h5_modules` | `[Python, SciPy-bundle, h5py]` | the modules that give the compute nodes a `python3` with numpy and h5py |
| `cluster.h5_tasks_per_node` | `16` | converter processes per node |

`generate_jobs.py` prints `H5 conversion: on - <n> HDF5 file(s) of about <size> GB in total for this batch`, and
stops before writing anything if two different binary file sets would be converted into the same HDF5 file.

## How it works

At the end of the SLURM job script (`jinja_templates/slurm_job.sh.jinja`), after quda_laph's `srun`:

1. The script writes the job's manifest into its work directory, `<run dir>/h5_conversion/<job folder>/manifest.json`,
   where `<job folder>` is the name of the job's folder in `jobs/`, `<name>_timestamp<timestamp>`: one work directory
   per job and run of `generate_jobs.py`, so that the record of a conversion (manifest, tasks, reports, timings,
   summary) is kept when the job is generated and run again, e.g. with more source times. The HDF5 files themselves
   go to the yaml's `h5_*` paths, which have no timestamp.
   The manifest is JSON, written into the script by `generate_jobs.py` (`scripts/h5_manifest.py`): the binary file
   sets of the job, and the HDF5 file each one goes to. Its version is 3 since the generalized perambulators record
   their `max_momentum_squared` (2 added the eigenvalue files); the converter still reads versions 1 and 2, whose
   generalized perambulators count as zero momentum only, so jobs generated before still convert.
2. If quda_laph succeeded, it calls `run_h5_conversion` (`scripts/h5_conversion.sh`): `module load` of
   `cluster.h5_modules` (only now, so that they cannot change quda_laph's environment), a check that `python3` can
   import numpy and h5py, then `convert_to_h5.py run`. If quda_laph failed, the conversion is skipped.
3. `convert_to_h5.py run` (`scripts/h5_convert.py`) runs three phases, each as an srun step inside the job's
   allocation:
   1. **plan** (one process): find the binary files of every HDF5 file (by the `<FileKey>` in their headers: the
      numbers `<stub>.<n>` say nothing about the content), read their record maps, count the missing records, skip
      the files that are up to date, and create each other HDF5 file under a temporary name next to its final
      place, with all its metadata and its big data set allocated but not yet written. The header of every
      generalized-perambulator file must list the momenta the job asked for (`<InsertionMomenta>`; none means zero
      momentum only), or that HDF5 file fails. Then cut the work into tasks: each task fills one range of the time
      axis of one data set (a range of sink times, of insertion times for every Dirac matrix and momentum, of (time
      slice, eigenvector) pairs, or of the time slices of the eigenvalues).
   2. **fill** (`h5_tasks_per_node` processes on every node): each process takes its share of the tasks, reads the
      records it needs with large positioned reads, reorders them in memory (numpy), and writes its slice with
      positioned writes at the slice's place in the HDF5 file: one write, or one per (Dirac matrix, momentum) for a
      generalized perambulator (they are the first two axes of its data set, so the task's insertion times are one
      block per pair). A task takes every Dirac matrix of its insertion times because quda_laph writes the records in
      that order (per source eigenvector: insertion time, then Dirac matrix), so the reads stay long and
      contiguous; each record holds every momentum. Tasks that failed are tried once more.
   3. **finalize** (one process): for every HDF5 file whose tasks all succeeded, compare a few random records with
      the binary files (through h5py; every value, for the small eigenvalue files), add the eigenvalues of the
      quda_laph log to the eigenvector file, flush the file to disk and give it its final name. In a production
      job whose files all succeeded, it then records them in `quda-laph-run/production_data.csv` (see
      [The record of production files](#the-record-of-production-files)).
4. The script's exit status is quda_laph's if quda_laph failed, else the conversion's (see
   [Exit status](#exit-status)).

Why it is built this way:

- **Python, not C++.** The work is reading, reordering and writing large arrays: the time goes into the file
  system and memory bandwidth, not into the language. numpy does the reordering at memory speed, h5py writes the
  metadata, and the format knowledge stays in one readable place, next to the analysis tools that read the files.
- **Parallel over all nodes, without MPI.** The data set of an HDF5 file is created *contiguous* (one block of the
  file, at a known offset) and *allocated early*, so every process can write its slice with a plain positioned
  write (`os.pwrite`), at the same time as the others, on any node. h5py alone allows only one writer per file;
  parallel HDF5 would need mpi4py and an MPI-enabled h5py. The processes do not communicate: each computes the
  same task schedule from the task list (largest tasks first, each to the least loaded process) and takes its
  share.
- **Atomic.** A file appears under its final name only once it is complete and checked. A conversion that fails or
  is killed leaves no half-written file behind, and an existing older file stays as it was until the new one
  replaces it.
- **Memory bound.** A task holds at most `--max-task-bytes` (1 GiB) of output in memory, plus about as much while
  reading, so 16 processes per node use at most about 32 GB. A task holds at least one time slice, which for a
  generalized perambulator is 16 × N_q × Nev² × 4 × 4 × 16 bytes (1.4 GB for N_q = 81 and Nev = 64): when that is more
  than the bound, the tasks of that file also split the Dirac matrices (one insertion time, a few matrices, all
  momenta each). Only one matrix of one insertion time cannot be split, so the bound holds up to N_q × Nev² × 256
  bytes ≤ 1 GiB, i.e. Nev ≈ 227 at N_q = 81.

The work directory keeps `manifest.json`, `tasks.json` (the plan), `phases.json` (the timings), `reports/` (one line
per task: worker, node, bytes, seconds, error) and `summary.txt`.

## Timings in the run log

The conversion appends its summary to the job's [run log](https://github.com/Tag-E/distillation_workspace/wiki/Run-logs) (and prints it into the `.out` file):

```text
--- H5 conversion (wiki/H5-conversion.md) ---
Started    : 2026-11-17 10:25:20
Manifest   : /p/scratch/.../run_folders/A653/cfg2000/h5_conversion/gen_perams_cfg2000_timestamp20261117_091500/manifest.json
Launcher   : srun - 4 node(s) x 16 worker(s) = 64 fill worker(s)
Timings    : plan 2.1s, fill 40.3s, finalize 1.2s, total 43.6s
Data       : 12.34 GB read, 12.30 GB written, 0.31 GB/s
  kind               converted up to date absent failed    written worker time
  eigenvectors               0          1      0      0     0.0 MB        0.0s
  eigenvalues                0          1      0      0     0.0 MB        0.0s
  perambulators              2          0      1      0    1.27 GB       12.1s
  gen_perambulators          1          0      0      0    11.0 GB      221.0s
Files      :
  up to date /p/scratch/.../h5_data/A653/eigenvectors/cfg2000/eigenvector_ensA653_cfg2000.h5  (same inputs as when it was converted)
  up to date /p/scratch/.../h5_data/A653/eigenvalues/cfg2000/eigenvalue_ensA653_cfg2000.h5  (same inputs as when it was converted)
  converted  /p/scratch/.../h5_data/A653/perambulators/cfg2000/tsrc0/perambulator_ud_tsrc0_ensA653_cfg2000.h5  (636.5 MB, complete)
  ...
Production : recorded in /…/quda-laph-run/production_data.csv: 3 new, 0 replaced, 0 existing (2 already recorded)
Status     : ok
```

The `Production :` line comes only in production jobs (see
[The record of production files](#the-record-of-production-files)).

"worker time" is the time the workers spent on each kind, added up over all workers. The Result block at the end
of the run log then splits the job's duration:

```text
--- Result ---
Duration  : 3712s (self-measured, epoch-diff; independent of sacct)
  quda_laph     : 3664s (srun exit code 0)
  H5 conversion : 46s (ok)
Status    : success (exit code 0)
```

## The record of production files

Every HDF5 file a production job (`paths.production: true`) writes is recorded in `quda-laph-run/production_data.csv`,
one row per file, so that the production data of all runs is listed in one place. The conversion appends the rows
itself, at its end, **when every file of the job was converted, up to date, or (optional and) absent**: what a
successful production run produced. Recording never changes the job's exit status.

The file is plain CSV: a comment block (lines starting with `#`) that explains the columns, a line `# format: 1`,
the header row, and the rows:

```text
file_name,shape,size_bytes,converted_at,status,kind,dataset,dtype,complete,n_missing_records,ensemble,cfg,tsrc,tsnk,slurm_job_id,job_name,layout_version,signature,recorded_at,path
perambulator_ud_tsrc12_ensA653_cfg2000.h5,64x32x32x4x4,16791552,2026-12-05T10:41:07,new,perambulators,peram,complex128,true,0,A653,2000,12,,1234567,perams_cfg2000,2,3f6a91c2d4e5b708,2026-12-05T10:41:08,/p/scratch/myproj/doe1/production/h5_data/A653/perambulators/cfg2000/tsrc12/perambulator_ud_tsrc12_ensA653_cfg2000.h5
```

| Column | Content |
| --- | --- |
| `file_name` | the name of the HDF5 file (the production names hold the ensemble, config, flavor, source and sink time) |
| `shape` | the shape of its main data set, the axes joined by `x` (see [The HDF5 files](#the-hdf5-files)) |
| `size_bytes` | its size on disk |
| `converted_at` | when the conversion wrote it (its attribute `converted_at`) |
| `status` | `new`, `replaced` or `existing` (below) |
| `kind`, `dataset`, `dtype` | eigenvectors, eigenvalues, perambulators or gen_perambulators; the main data set (`eigvecs`, `eigenvalues`, `peram`, `genperamb`) and its numbers (`complex128`, `complex64` for single-precision eigenvectors, `float64`) |
| `complete`, `n_missing_records` | whether records were missing (production data is always complete) |
| `ensemble`, `cfg`, `tsrc`, `tsnk` | what the data is (`tsrc` and `tsnk` empty where they do not apply) |
| `slurm_job_id`, `job_name` | the job that wrote it: its [run log](https://github.com/Tag-E/distillation_workspace/wiki/Run-logs) has the details |
| `layout_version` | its attribute `converter_version` (see [Versions](#versions)) |
| `signature` | the first 16 hex digits of its `source_signature`: the fingerprint of the binary files it was made from |
| `recorded_at` | when the row was written |
| `path` | its full path |

Every value is read from the HDF5 file itself, after it got its final name, so a row describes what is on disk.

**One row per write, the last row of a path is the file now.** Each file is compared with the last row of its path:
the same write (same `converted_at` and signature) adds no row. That is how runs that overlap are handled:

| Situation | Conversion | Row |
| --- | --- | --- |
| the first production write of a file | converted | `new` |
| the `perams` and the `gen_perams` job of a config share the eigenvectors (and eigenvalues) | the second job finds them up to date | none: already recorded |
| a later run adds source times to a config | the new files are converted, the shared ones are up to date | `new` for the new files only |
| quda_laph adds records, the binary data is computed again, the layout version changes, or `--force` | converted again, the old file replaced | `replaced` |
| a file up to date but not recorded yet (converted by a job whose conversion failed, or before the record existed) | up to date | `existing` |
| some files of the job failed | | none (see below) |

So the file is a history: a file written three times has three rows. To get the production files as they are now,
keep the last row of every path:

```python
import pandas as pd

files = pd.read_csv("quda-laph-run/production_data.csv", comment="#").drop_duplicates("path", keep="last")
print(files.groupby("kind").size_bytes.sum() / 1e9)  # GB per kind
```

(`comment="#"` also cuts a line at a `#` inside a field; the production paths have none.)

**Recording by hand.** A conversion with a failed file records nothing, and its summary says so, with the command
that records the good files:

```text
Production : not recorded in /…/production_data.csv - some files failed (convert again, or record the good ones by hand: python3 …/convert_to_h5.py record --manifest …/manifest.json)
```

Converting again ([Converting again by hand](#converting-again-by-hand)) records every file once the conversion
succeeds, the earlier good ones as `existing`. `convert_to_h5.py record` records the files of a manifest that exist
on request, without converting or checking anything, so use it for files known to be good:

```bash
module load Python SciPy-bundle h5py      # cluster.h5_modules: h5py is needed to read the files
python3 quda-laph-run/convert_to_h5.py record --manifest <run dir>/h5_conversion/<job folder>/manifest.json
```

The manifests of jobs generated before the record existed name no log. Their files are recorded as `existing` by
the next production job that finds them up to date, or by hand, with `--production-log`:

```bash
for manifest in /p/scratch/<project>/<user>/production/run_folders/*/cfg*/h5_conversion/*/manifest.json; do
    python3 quda-laph-run/convert_to_h5.py record --manifest "$manifest" \
        --production-log quda-laph-run/production_data.csv
done
```

**How it works.** `generate_jobs.py` writes the path of the log into the manifest of every production job
(`production_log`, see `scripts/h5_manifest.py`); other jobs' manifests have none, and record nothing. The jobs of a
batch may finish at the same time on different nodes: the log is locked while a job reads and appends to it
(`fcntl.lockf`, which the GPFS file systems of JSC honour across nodes). A job waits at most 60 s for the lock, and
then gives up with a `Production : NOT recorded …` line that names the `record` command. A log of another format,
or one whose header row is damaged, is never appended to. A line cut short (a full disk) is skipped when the log is
read. The code is `scripts/production_data.py`.

The log is in the repository, git-ignored like the run logs: `git clean -x` deletes it, and each clone of the
repository keeps its own. Keep a copy with the data. The rows can always be written again from the manifests, with
`record`.

## Exit status

| quda_laph | Conversion | Job exit status | `H5 conversion :` in the run log |
| --- | --- | --- | --- |
| success | every file written, up to date, or (optional) absent | 0 | `<n>s (ok)` |
| success | some files failed, or the conversion could not run | non-zero (1: some files failed, 2: the conversion could not run, 3: no usable Python) | `<n>s (FAILED, exit code <code> …)` |
| failed | skipped | quda_laph's | `skipped (quda_laph failed)` |
| success | killed by the walltime | 143 | `interrupted after <n>s` |

A failed conversion fails the job, so that it cannot go unnoticed (`sacct`, e-mails, the run log); the binary files
are untouched either way, and the HDF5 files that did succeed are kept.

## Converting again by hand

The summary ends with the command that converts again, e.g. after the walltime cut the conversion short:

```bash
module load Python SciPy-bundle h5py      # cluster.h5_modules, or any Python with numpy and h5py
python3 quda-laph-run/convert_to_h5.py run --manifest <run dir>/h5_conversion/<job folder>/manifest.json
```

- Inside an allocation (`salloc`, or a batch job), the phases run as srun steps on its nodes, like in the job.
- Elsewhere they run as local processes; `--workers N` sets how many (default: the number of CPUs, at most 8). Keep
  large conversions off the login nodes.
- Files that are up to date are skipped; `--force` converts them again (and also overwrites a file converted from
  another stub, which is otherwise refused).
- The manifest of a production job records the files in `quda-laph-run/production_data.csv` once the conversion
  succeeds, as at the end of the job (see [The record of production files](#the-record-of-production-files)).
- `--run-log <file>` appends the summary to a run log; `--tasks-per-node` and `--max-task-bytes` tune the parallel
  run; `--launcher srun|local` overrides the choice.

## Walltime, disk space and performance

- **Walltime.** The conversion runs inside the job's walltime: allow for it in `slurm.time`. It reads every binary
  file once and writes about as much; compared with the inversions that produced the data, this is short. If the
  walltime ends during the conversion, nothing is broken: convert again by hand.
- **Disk space.** The HDF5 files hold the same numbers as the binary files (complex128; the eigenvectors in their
  own precision; the eigenvalues, about 1 MB per config, in float64), so the conversion about doubles the space of
  the data. The generalized perambulators grow with the number of momenta of the current: 16 × N_q × n_t × Nev² × 16
  complex numbers per (source, sink) pair, e.g. 4.4 GB for N_q = 81, n_t = 13 and Nev = 32;
  `generate_jobs.py` prints the total of the batch. The temporary files of a conversion that
  was killed are removed by the next conversion of the same file.
- **Measured** on a workstation (local disk, data in the page cache, so this shows the converter's own speed,
  not a parallel file system's): 3.2 GB of eigenvectors (32³×64, Nev 32) in 2.5 s with 1 process and 1.5 s with
  16; 0.7 GB of perambulators and generalized perambulators (Nev 64, T 64, 4 source times and 2 pairs) in 1.6 s
  with 1 process and 0.9 s with 8. That is the speed of the stand-alone reference converters on one process. On the
  cluster, the gain comes from running on every node of the job at once, each with its own share of the
  file-system bandwidth.

## Troubleshooting

| Message | Cause and fix |
| --- | --- |
| `H5 conversion FAILED: could not load the modules '…'` | A module of `cluster.h5_modules` does not exist in the job's environment (Stage, toolchain). Check with `module spider h5py`, then set `cluster.h5_modules` in the yaml, generate the jobs again, and convert the finished jobs by hand. |
| `python3 (…) cannot import numpy and h5py` | The modules load but provide no h5py: fix `cluster.h5_modules`. |
| `… the record map is missing (map start 0)` | A binary file was not closed: quda_laph was killed while writing it. Run the job again (quda_laph keeps the records already on file). |
| `… exists and was converted from another stub …; it is not overwritten` | Another binary file set was converted to the same HDF5 file earlier (e.g. by a yaml with other stubs). Move the old file away, or convert by hand with `--force`. |
| `… the file's Dirac matrices … differ from the job's` | The generalized perambulator files hold another list of Dirac matrices than the job asked for (an earlier testing-mode job). Use another file list. |
| `… the file holds the momenta of q^2max … but the job asks for insertion_momentum_squared_max …` | The generalized perambulator files were written with other momenta of the current than the job asked for: another `insertion_momentum_squared_max`, or (`q^2max 0 (1 momenta)`) by a quda_laph build from before commit `5bec64d`, which ignores the key. Rebuild quda_laph (see [the momentum probe](https://github.com/Tag-E/distillation_workspace/wiki/Build-variant-detection#the-momentum-probe)), or use another file list. |
| `… a record does not hold … complex numbers (size/count field mismatch)` | A record of a binary file has another length than NumberLaphEigvecs (times the number of momenta, for generalized perambulators) says: the file is damaged, or its header does not describe its records. |
| `absent  eigenvalues (optional)  (no eigenvalue file: …)` | Not an error: quda_laph found the eigenvector files of the config on disk and skipped the eigensolve, so it wrote no eigenvalue file (they were computed before the eigenvalues were saved). To get them, remove the eigenvector files and run the job again. See [Job types](https://github.com/Tag-E/distillation_workspace/wiki/Job-types#the-laph-eigenvalue-file). |
| `… the eigenvalues of config …, but the job is for config …`, `… NumberLaphEigvecs is …`, `… the eigenvalues of other eigenvectors than …` | The eigenvalue file at `laph_eigenvalues_file_name` belongs to another config, number of eigenvectors, ensemble or smearing than the job's eigenvector files (a path without `{cfg}`?). quda_laph never overwrites it: move it away, fix the path, and run the job again. |
| `… HDF5 file(s) would be written from different binary files` (from `generate_jobs.py`) | Two jobs (or two tasks) compute the same source time (or pair) into different file lists, and the HDF5 path cannot tell them apart. Use one file list, or put `{job}` into the HDF5 path. |
| the Result block says `interrupted after …` | The walltime ended during the conversion: convert again by hand, and give the next jobs more time. |

The conversion has been tested on synthetic files and on real quda_laph output (see [Testing](https://github.com/Tag-E/distillation_workspace/wiki/Testing)), but
not yet on JURECA itself: the first jobs there should be checked for the module names, and for the srun steps of
the conversion in jobs of one and of several nodes.

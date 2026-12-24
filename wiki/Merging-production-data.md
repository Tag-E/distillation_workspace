quda_laph writes one HDF5 file per source time (perambulators) and per (source, sink) pair (generalized
perambulators), on scratch, in the [production layout](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml#production-mode).
For data analysis, `merge_production.py` merges them into **one file per kind and gauge configuration, on project
storage**, with metadata and provenance. `cleanup_production.py` deletes the scratch copies afterwards, on request.

## The workflow

1. Production jobs run, and record themselves in `production_runs.csv` and their HDF5 files in `production_data.csv`
   (see [The record of production runs](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml#the-record-of-production-runs)).
2. When a batch has finished, merge, on a login node:

   ```bash
   cd quda-laph-run
   fyn run merge_production.py --dry-run      # what would be merged, refused, and left out (and why)
   fyn run merge_production.py                # merge everything not merged yet
   ```

   Safe to run again at any time: what is merged already is skipped. `--ensemble` and `--cfg` restrict it,
   `--no-eigenvectors` leaves the large eigenvector files out (see [Size](#size)).
   A data set that conflicts with the data on project (see [Conflicts](#conflicts)) is reported as `REFUSED`; the
   others are merged all the same, and the exit status is 1.
3. Once the data is on project, delete the scratch copies (see [Cleaning up scratch](#cleaning-up-scratch)):

   ```bash
   fyn run cleanup_production.py --dry-run
   fyn run cleanup_production.py                          # the eigenvector files stay on scratch
   fyn run cleanup_production.py --delete-eigenvectors    # once every job of their configs has run
   ```

What is merged: every HDF5 file whose last row in `production_data.csv` says it is checked and **complete**, written
by a run that `production_runs.csv` records as a **success**, or checked by a later successful run. The second case is
a restart: quda_laph rewrites a file only if it changed, so a file that a killed run completed keeps that run's job
id after the successful rerun; the input XML and log of the successful run then describe it. Incomplete files (a
killed job: rerun it, and quda_laph completes them) and files no successful run checked are left out; `--dry-run`
lists them with the reason.

The record alone is not trusted: before a file is copied, its own attributes `written_at` and `slurm_job_id` must
still be those of its row, and its attribute `complete` true. quda_laph writes every file anew, with these
attributes, and allocates its data sets in full, so a file written again after its record (e.g. by a job of the config
that is still running) has the same size but may hold missing records (NaN). Such a file is refused (see
[Conflicts](#conflicts)); `--dry-run` reads the attributes too, and lists it as `would refuse`.

A run is marked `merged` only once every HDF5 file of it is recorded and merged. A successful run whose files are on
scratch without a row in `production_data.csv` (the check at its end could not write the record, e.g. the file stayed
locked) is listed as `NOT MARKED MERGED`, with the command that records them; the exit status is then 1:

```bash
fyn run check_h5_files.py record --manifest <manifest>   # the h5_manifest of the run in production_runs.csv
fyn run merge_production.py
```

## Where the merged data goes

The project home folder is the production home folder with `/p/scratch/` replaced by `/p/project1/` (the project
folders of the JSC systems), e.g. `/p/scratch/myproj/doe1/production_A653` → `/p/project1/myproj/doe1/production_A653`.
`--project-home` gives another one. Below it:

```text
<project home>/
├── h5_data/<ens>/eigenvectors/cfg<cfg>/eigenvector_ens<ens>_cfg<cfg>.h5
├── h5_data/<ens>/eigenvalues/cfg<cfg>/eigenvalue_ens<ens>_cfg<cfg>.h5
├── h5_data/<ens>/perambulators/cfg<cfg>/perambulator_ens<ens>_cfg<cfg>.h5
├── h5_data/<ens>/gen_perambulators/cfg<cfg>/gen_perambulator_ens<ens>_cfg<cfg>.h5
├── input_xml/<ens>/cfg<cfg>/        the input XML of every merged run, as on scratch
├── submit_script/<ens>/cfg<cfg>/    and likewise slurm_job/, slurm_out/, quda_laph_log/, run_log/,
└── h5_manifest/<ens>/cfg<cfg>/      <job folder>_manifest.json
```

The job files are copied as plain files, so that they stay readable with `less` and `grep`; the input XML is also
stored in the `/metaData` of every merged file it produced. The job files of a run are copied once all its results
are merged; the run is then marked `merged` in `production_runs.csv`.

## The data sets

One merged file per kind and config. The flavour is in the data set path, so one file holds every flavour:

| Kind | Data set | Shape |
| --- | --- | --- |
| eigenvectors | `/eigenvectors` | (T, Nev, Lz, Ly, Lx, 3) |
| eigenvalues | `/eigenvalues` | (T, Nev) |
| perambulators | `/perambulators/tsrc<t>/perambulator_<flavour>` | (T, Nev, Nev, 4, 4) |
| generalized perambulators | `/generalizedPerambulators/tsrc<ti>/tsnk<tf>/perambulator_<flavour>` | (16, N_q, N_t, Nev, Nev, 4, 4) |

The numbers are copied as they are: the axes, the conventions (spins in the Dirac-Pauli basis, $`{\gamma_4}`$
removed) and the precision are those of quda_laph's files, described in
[HDF5 files](https://github.com/Tag-E/distillation_workspace/wiki/HDF5-files#the-files). Each data set keeps the
attributes of its scratch file (`axes`, `src_time`, `snk_time`, …) and gets:

| Attribute | Meaning |
| --- | --- |
| `content_hash` | `sha256:<hex>` of its numbers: the bytes of the array in C order, as stored |
| `merge_complete` | true once the copy and its attributes are complete; a data set left false by an interrupted merge is copied again |
| `flavour`, `inputHash`, `sourcePath`, `sourceWrittenAt`, `slurmJobId` | where it came from |
| `layoutFingerprint` | (generalized) perambulators: a hash of its axes, shape and dtype |
| `insertionTimes`, `momenta`, `gammaNames`, `gammaMatrices` | generalized perambulators: the insertion times (N_t of them, which differ from pair to pair), the momenta of the current (N_q, 3), and the Dirac matrices, from the data sets of the scratch file |

A config without an eigenvalue file gets its eigenvalues from the data set `/eigenvalues` of its eigenvector file.

## Metadata and provenance

Every merged file has the groups `/metaData` and `/provenance` below, the structure agreed for the distillation
project's result files. They are filled from the input XML of the run, the attributes of the scratch file and the quda_laph log. **A field that is
not available yet is left out**, and is planned for later productions. Leaves are attributes of their group; nested
entries are sub-groups.

| Field | Files | Source, or status |
| --- | --- | --- |
| `ensembleName`, `configNumber`, `latticeSize`, `nV` | all | input XML |
| `gaugeSmearing/{type, rho, steps}` | all | input XML (stout smearing) |
| `fermionTimeBC` | all | input XML |
| `gitRevision` | all | the workspace's git revision at the merge |
| `inputHash`, `user/inputXml_<hash>` | all | the SHA-256 of the input XML, and the XML verbatim (one data set per distinct input) |
| `eigensolver/{type, nV, nKr, tolerance, maxRestarts, polynomialAcceleration, polynomialDegree, spectrumWindowMin, spectrumWindowMax, excludedDirection, phaseConvention}` | eigenvectors | `LaphEigenSolverInfo` of the input XML; type TRLM, excludedDirection `t` |
| `eigenvectorFileHash` | all but eigenvectors | the `content_hash` of the merged `/eigenvectors` of the config (absent when the eigenvectors are not merged) |
| `flavours/<flavour>/{kappa, fermionAction}` | perambulators | `QuarkActionInfo`, per flavour |
| `flavours/<flavour>/diracParameters/{name, mass, cSW, tolerance, maxIterations, inverterXml}` | perambulators | `InverterInfo` (its own `Tolerance` and `MaxIterations`, not those of a multigrid level) and `QuarkActionInfo`; mass is the bare mass $`{m_0 = 1/(2\kappa) - 4}`$; inverterXml the inverter block verbatim (multigrid levels) |
| `kappa`, `fermionAction`, `diracParameters/…` | perambulators | the same, at the top of `/metaData`, while the file holds a single flavour (removed when a second flavour is merged: they would be ambiguous) |
| `momentumConvention` | generalized perambulators | the attribute `momentum_phase_convention` of the scratch file |
| `layoutFingerprint` | perambulators | as the attribute of the data sets |
| `completedSourceTimes/<flavour>` | perambulators | the source times (generalized: the (tsrc, tsnk) pairs) in the file |
| `codeVersion` (quda_laph commit), `mrhs`, `multigrid/level<i>` as fields | | later |

`/provenance`:

| Field | Content |
| --- | --- |
| `kind` (attribute) | the kind of the file |
| `identityJson`, `identityHash` | what the data IS: the gauge block (configNumber, ensembleName, latticeSize, fermionTimeBC, gaugeSmearing), nV, kind, and for perambulators perambulatorType, the eigenvectors' contentRoot, momentumConvention, and per flavour (`flavours/<flavour>`) kappa, mass, cSW, fermionAction. A merge into a file of another identity is refused; another flavour of the same config is no conflict. |
| `contentRoot` (attribute) | SHA-256 over the sorted `<data set> <content_hash>` lines of the file |
| `gaugePlaquette` (attribute) | the mean plaquette of the gauge configuration, from the quda_laph log |
| `environmentJson` | host, timestamp, python, platform, gitRevision, codeVersion, numpy and h5py versions of the merge |
| `upstreamJson` | one entry per scratch file merged: path, kind, data set, contentHash, writtenAt, slurmJobId, inputHash, readTime |
| `history` | one entry per data set written: scope (the data set), oldHash (when replaced), newHash, timestamp |

The JSON fields are string data sets (no size limit), read e.g. with `json.loads(f["provenance/upstreamJson"][()])`.

## Conflicts

- A scratch file that is no longer the complete write its row of `production_data.csv` records (its attributes
  `written_at` or `slurm_job_id` differ, or `complete` is false) is refused. If a job of its config is still running,
  merge again once it has ended. Otherwise rerun the job if the file is incomplete (quda_laph completes it), or record
  the file with `check_h5_files.py record --manifest <manifest of the job that wrote it>`, then merge.
- A data set that is on project already with the same `content_hash` is left as it is.
- One with **other numbers** (e.g. a rerun after the merge) is refused: `merge_production.py --overwrite` replaces it,
  and the history records both hashes.
- Data of another identity (another config, smearing, or another κ for the same flavour, …) is never merged into an
  existing file.
- A refused data set does not stop the merge: the others are merged, and `merge_production.py` exits with status 1.
- The data sets are appended to the merged file in place. A merge killed while writing (e.g. a full project quota) can
  leave the file damaged; the cleanup reads every data set on project back and hashes it again before it deletes its
  scratch copy, so the scratch data of a damaged file is kept.
- Each merged file is written under an exclusive lock (`<file>.lock` next to it), so that two merges never write the
  same file at once.

## The records

| Record (in `quda-laph-run/`) | What the merge adds |
| --- | --- |
| `merged_data.csv` | one row per data set and job file copied: kind, ensemble, cfg, flavour, tsrc, tsnk, project_file, dataset, content_hash, source_path, source_written_at, source_slurm_job_id, size_bytes |
| `production_data.csv` | a row with status `merged` for every scratch file merged (then `deleted` after the cleanup) |
| `production_runs.csv` | a row with status `merged` for every run whose results and job files are on project (then `cleaned`) |

## Cleaning up scratch

`cleanup_production.py` deletes the scratch copies of what is merged, and nothing else:

- an HDF5 file only if `merged_data.csv` records the merge of its current write, the file is still that write (its
  size, and its attributes `written_at` and `slurm_job_id`, are the recorded ones, and it is complete: the size alone
  does not tell, since quda_laph allocates its data sets in full), and its copy on project is verified: every data set
  merged from it exists, is complete (`merge_complete`), has the recorded `content_hash`, and its numbers, read back
  and hashed again, still give that hash (not checked in a dry run, which does not read the numbers back);
- **the eigenvector files only with `--delete-eigenvectors`**: job 2 (`gen_perams`, `run_smearing: false`) reads them
  from scratch, also when it runs again after a failure, and eigenvectors computed again need not be the same
  numbers (quda_laph fixes their phases, but they agree only up to rounding and the tolerance of the eigensolver, and
  nearly degenerate levels may come out in another basis of the same space), so they would conflict with the merged
  ones. Use it once every job of their configs has run;
- nothing of a config that still has a run in state `submitted`. The jobs still recorded as submitted are first
  brought up to date from `sacct` (as `production_runs.py update` does), so that a job killed without a row of its own
  does not keep its config busy;
- the job files of a `merged` run only if their copy on project is recorded and has the recorded hash, and not while
  another run names them. A run is marked `cleaned` once none of its files had to be kept.

`--dry-run` lists what would be deleted, `--verbose` also what is kept and why. The cleanup needs numpy and h5py (to
verify the copies on project); `fyn run` installs them.

A data set whose numbers on project differ from those merged (`--verbose` lists its scratch file as kept: `… holds
other numbers than were merged …`) is a damaged copy on project. Its scratch file is kept: it is then the only good
copy. No tool rewrites such a data set yet: copy the scratch data set into it again by hand (with h5py), and check
its hash with `dataset_hash()` of `scripts/merge.py`, before the next cleanup.

## Size

The eigenvector file of one config holds T·Nev·Lx·Ly·Lz·3 complex numbers, e.g. about 6 GB (single precision) to
13 GB at 32³ × 64 with Nev = 128, so hundreds of configs need several TB: check the project quota before merging them.
`--no-eigenvectors` leaves them out (their eigenvalues are merged all the same); the runs are still marked `merged`
once everything else of them is, and their job files copied.

The eigenvalues are small. A perambulator data set holds T·Nev²·16 complex numbers per source time and flavour. A
generalized perambulator data set holds 16·N_q·N_t·Nev²·16 complex numbers per (source, sink) pair, which can be far
more than the eigenvectors: see [Memory](https://github.com/Tag-E/distillation_workspace/wiki/HDF5-files#memory) for
its size, and check the project quota for those too. The merge copies every data set in slabs of at most 256 MB, so
its memory use stays small whatever their size.

The cleanup reads back every data set it is about to free on scratch, to hash it again: one read of that much data
from project storage (e.g. about 13 s for a 13 GB eigenvector file at 1 GB/s).

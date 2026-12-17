Every run of `generate_jobs.py` with `paths.production: false` (a *development run*) records what it will produce,
and `quda-laph-run/clean_devel_data.py` shows that data and deletes it again. You no longer have to find the files
of old test runs by hand. Production runs record nothing here, and nothing of theirs is ever deleted (see
[Production mode](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml#production-mode)); the HDF5 files they write are listed in a record of
their own, `quda-laph-run/production_data.csv` (see
[The record of production files](https://github.com/Tag-E/distillation_workspace/wiki/HDF5-files#the-record-of-production-files)).

## The short version

```bash
cd quda-laph-run
./clean_devel_data.py --list                         # the development runs recorded, with their size
./clean_devel_data.py                                # list them, then choose what to delete
./clean_devel_data.py --timestamp 20261204_101010    # one run of generate_jobs.py, by the {timestamp} it printed
./clean_devel_data.py --yaml run_details/test.yaml   # every development run of one yaml
./clean_devel_data.py --all --dry-run                # what --all would delete, without deleting it
```

The script needs only the standard library of Python: plain `python3` works on a login node, no fyn, venv or pip
step is needed (`fyn run clean_devel_data.py …` works too). Run it on a login node of the cluster, where it can
reach the data and ask `squeue` about your jobs (see [Safety checks](#safety-checks)).

## What is recorded

A *generation* is one run of `generate_jobs.py`, named by the `{timestamp}` it prints (`Generation time: …`). The
same timestamp names its folders in `jobs/` and is what `run_jobs.py --timestamp` takes. With `paths.production`
false and without `--dry-run`, `generate_jobs.py` records the generation in `quda-laph-run/devel_data/devel_data.log`.
It does so after every check and **before it creates any folder** (step 9 of
[Generating jobs](https://github.com/Tag-E/distillation_workspace/wiki/Generating-jobs#what-it-does-in-order)). It prints one line:

```text
Devel data: recorded in /…/quda-laph-run/devel_data/devel_data.log (clean up with clean_devel_data.py)
```

What belongs to a generation, and how the cleanup knows it:

| What | Where | Known from |
| --- | --- | --- |
| the folders it created (its *roots*, below), with everything in them | by default the home folder, or new folders inside it | the record |
| its job files: input XML, submit script, SLURM script, `.out`, `.log` | the [job files](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml#job-files) | the record |
| its job folders | `quda-laph-run/jobs/<name>_timestamp<timestamp>/` (links) | the record |
| the work folders of its HDF5 checks | `<run dir>/h5_check/<job folder>/` (`h5_conversion/` for runs of workspace commit `6816368` and before) | the record |
| the run logs of its submitted jobs | `<run_log_stub>_time_<ts>_jobid_<id>.log` | found by their content |
| their copies | `quda-laph-run/run_logs/time_<ts>_jobid_<id>.log`, `quda-laph-run/most_recent_run_log.log` | found by their content |
| the PDFs of the [perambulator analysis](https://github.com/Tag-E/distillation_workspace/wiki/Perambulator-analysis) | `quda-laph-run/run_analysis/<id>_<HDF5 file name>.pdf` | the job ids of the run logs |
| the GPU logs of the [GPU monitor](https://github.com/Tag-E/distillation_workspace/wiki/Run-logs#gpu-monitor) | `<run dir>/gpu_usage_<id>.csv` | the job ids of the run logs |

The run logs are found when the cleanup runs, not recorded at submission. Every run log names the SLURM script of
its job and the `{timestamp}` of its generation (see [Run logs](https://github.com/Tag-E/distillation_workspace/wiki/Run-logs)), so the cleanup can match it by its
content. A copy in `run_logs/` names its run log on its `This file   :` line, so it is found even after the run log
itself was purged from scratch. This way the submit scripts stay exactly as they are (production jobs use the same
template), and jobs submitted by hand, with `sbatch` directly, or whose run log `scripts/run_log.sh` had to start
itself, are found all the same.

## Roots: the folders a run created

The unit of deletion is the folders a generation **created**: the folders that did not exist before it. Before it
creates anything, `generate_jobs.py` takes every folder it is about to create, and every folder its jobs will create
when they run (the run directories, the folders of relative paths inside them, the folders of the HDF5 files). For
each, it climbs up to the topmost folder that does not exist yet. That folder is a root: everything inside it was put
there by development runs, so it can be deleted whole.

- **A fresh home folder is one root.** With `homefolder: /p/scratch/<project>/<user>/devel_run3` and no such folder
  yet, the only root is that folder: every job file, run directory and data file of the run is inside it.
- **An existing home folder gives its new folders.** If the home folder exists already (e.g. from an earlier run),
  the roots are the folders the run adds to it, e.g. `h5_data/` the first time a run writes data there, and
  nothing that was there before.

The folders of the repository (`jobs/`, `run_logs/`, `run_analysis/`, `devel_data/`, `quda-laph-run/` and the
repository itself) are never roots, even in a fresh clone where they do not exist yet.

The simplest way to use this: give your development runs a home folder of their own, separate from the production
home folder, e.g. `homefolder: "/p/scratch/{account}/{userid}/devel"`, or one per test campaign. Never use the
production home folder in a yaml with `production: false`: `generate_jobs.py` warns about it, and records nothing
there.

## Shared folders

Generations that use the same home folder share the folders the first of them created. The data folders have no
`{timestamp}`, so a later run reuses them: e.g. its `gen_perams` job reads the eigenvectors an earlier `perams` job
wrote. The cleanup therefore works in two tiers:

1. **A generation's own files always go with it**: its job files (they carry its `{timestamp}`), its job folders,
   the work folders of its HDF5 checks, its run logs with their copies, PDFs and GPU logs.
2. **A root goes only when every generation still alive that has something inside it is selected.** A generation is
   alive while it has anything left to delete; one whose own files were deleted keeps nothing alive. Until then the
   root is kept, and the cleanup names the generations that keep it: `Kept: <folder> (still used by other
   generations: 20261205_093000)`. The interactive mode offers to add them to the selection.

A file that several generations recorded at the same path (a job file of a yaml without `{timestamp}`) is handled
like a shared root: it goes once all of them are selected. A root that the jobs create when they run (a run
directory, say) is only deleted if a job of its generation is known to have run: a run log of it was found, or its
`.out` exists, or an earlier cleanup deleted one of these. Otherwise the folder, if it exists, was created by someone
else: it is left alone, and only recorded as done (`disowned`), so that the generation can be forgotten all the same.

So deleting the oldest of several runs in one home folder only deletes its own files. `--all`, or selecting all the
runs of that home folder, deletes the home folder as well.

## Running the cleanup

Without a selection option, `clean_devel_data.py` lists the generations, with their yaml, their jobs, how many
were submitted, and the size and number of files of what is left of them:

```text
Development runs recorded in /…/quda-laph-run/devel_data/devel_data.log: 2
  [1] 20261204_101010  run_details/test.yaml  8 job(s), 2 submitted  12.34 GB in 4567 file(s)
      home folder /p/scratch/myproj/doe1/devel
  [2] 20261205_093000  run_details/test.yaml  8 job(s), 0 submitted  1.02 MB in 48 file(s)
      home folder /p/scratch/myproj/doe1/devel
Total: 12.34 GB in 4615 file(s)
```

It then asks `Delete [a]ll of them, [s]elect them one by one, or [q]uit?`. With `s`, it shows each generation with
its roots (size, newest file, what is in them) and asks `Delete this run? [y/N/q]` (`q` quits without deleting
anything). Then it shows what will be deleted, what is not on disk and what is kept, and asks once more,
`Continue? [y/N]`. Only `y` continues, as in the [clean scripts](https://github.com/Tag-E/distillation_workspace/wiki/Cleaning-up).

| Option | Meaning |
| --- | --- |
| `--list` | only list the generations, with their size |
| `--all` | select every generation |
| `--timestamp YYYYMMDD_HHMMSS …` | select the generations with these `{timestamp}`s |
| `--yaml PATH` | select every generation of this yaml (may be given more than once) |
| `--dry-run` | show what would be deleted (every path), delete nothing |
| `-y`, `--yes` | do not ask before deleting; needs `--all`, `--timestamp` or `--yaml` |
| `--no-queue-check` | do not ask `squeue` (see below) |

`--all`, `--timestamp` and `--yaml` together select every generation any of them names. The script exits with
status 0 when everything selected was handled (or there was nothing to do), and 1 when it refused, was aborted, or
a path could not be deleted.

Paths that are not on disk are only recorded as done. Examples: the `.out` of a job that never ran, or data the
scratch file system purged. A path whose file system is not there at all (e.g. `/p/scratch` on a laptop) is
"unreachable": nothing is done or recorded for it.

## Safety checks

Before anything is deleted, and again right before each path goes, the cleanup checks that it may go. It refuses:

- anything at, inside or above a production home folder: `/p/scratch/<account>/<user>/production` of **any**
  account and user (the `homefolder` entry of `PRODUCTION_LAYOUT`, also through a symbolic link of `/p/scratch`),
  and the production home folders recorded with the generations;
- the repository and its folders `jobs/`, `run_logs/`, `run_analysis/` and `devel_data/` (their contents may go,
  e.g. a job folder, the folders themselves never), and your home folder or a folder above it;
- a path fewer than 3 levels below `/`, and a path that now leads elsewhere because a folder on the way was replaced
  by a symbolic link;
- a folder that holds files of another user: the scratch file systems are group-writable, so a colleague may have
  put files into a folder a development run created.

Folders are deleted with Python's `shutil.rmtree`, which never follows a symbolic link: a link in a job folder is
deleted, never the file it points to.

**The queue.** The cleanup runs `squeue -h -u $USER -o '%i|%Z|%o'`, and refuses while one of your jobs, pending or
running, is a job of the selection, or runs in (or from a script in) a folder about to be deleted. That also catches
jobs the record knows nothing of. If `squeue` cannot be run (e.g. on a laptop), the cleanup refuses unless
`--no-queue-check` is given; then make sure yourself that no job of the selection is still queued or running. The
deletion itself starts with the jobs' folders in `jobs/` and their submit scripts, so that none of them can be
submitted any more. Then the queue is checked once more, and only then is the data deleted.

## The deletion logs

Every run that deletes something writes `quda-laph-run/devel_data/deletion_logs/deletion_<YYYYmmdd_HHMMSS>.log`.
It is written line by line while the deletion runs, so a run that stops half-way still leaves its record:

```text
======================================================================
Deletion log of clean_devel_data.py (see wiki/Devel-data.md)
Started     : 2026-12-06 10:00:00
User        : doe1  (host jrlogin05)
Command     : clean_devel_data.py --all --yes
Ledger      : /…/quda-laph-run/devel_data/devel_data.log
Selected    : 2 generation(s)
  20261204_101010-48151  /…/quda-laph-run/run_details/test.yaml  (home folder /p/scratch/myproj/doe1/devel)
  …
----------------------------------------------------------------------
  gone        job_file            file                              /p/…/slurm_out/A653/cfg2000_merge_…_slurm_out.out  (20261205_093000)
  deleted     job_folder          folder      402 B      3 file(s)  /…/quda-laph-run/jobs/perams_cfg2000_timestamp20261204_101010  (20261204_101010)
  deleted     run_log_copy        file      4.44 kB      1 file(s)  /…/quda-laph-run/run_logs/time_20261204_103000_jobid_4242.log  (20261204_101010)
  deleted     root                folder   12.30 GB   4500 file(s)  /p/scratch/myproj/doe1/devel  (20261204_101010)
--- Left in place: 1 data file(s) in folders no development run created ---
  /p/scratch/myproj/shared/eig/eigenvector_level0
----------------------------------------------------------------------
Total       : 12.34 GB in 4615 file(s) deleted (34 path(s)); 22 gone; 0 unreachable; 0 kept; 0 refused; 0 failed
Finished    : 2026-12-06 10:00:41
======================================================================
```

The status of a path is one of the following:

| Status | Meaning |
| --- | --- |
| `deleted` | deleted |
| `gone` | not on disk: recorded as done |
| `unreachable` | its file system is not there: nothing done |
| `kept` | kept, with the reason and the generations that keep it (or because it appeared after the plan was made) |
| `disowned` | a folder the jobs would have created, but none of them is known to have run: left alone, recorded as done |
| `REFUSED` | refused by a safety check, with the reason |
| `FAILED` | could not be deleted completely, with the first error; still listed next time, to try again |

Data a job wrote into a folder that existed before (so no development run created it) is never deleted: it may
hold other data too. It is listed under "Left in place".

## The ledger

`quda-laph-run/devel_data/devel_data.log` is written by `generate_jobs.py` and `clean_devel_data.py` only. Like every
generated file of `quda-laph-run/` it is git-ignored. It is append-only: deletions are records too, so it is the
complete history of the development runs.

- **Format.** JSON Lines: one JSON object per line (a *record*), after a comment header (lines starting with `#`)
  that explains the format. JSON escapes every character, so no path can break a line. A line that cannot be read
  (e.g. one cut short by a full disk) is skipped with a warning.
- **Fields.** Every record has `generation` (the `{timestamp}` and the process id of the run of `generate_jobs.py`,
  e.g. `20261204_101010-48151`, unique even for two runs within one second), `timestamp`, `time` and `kind`. Paths
  are stored as real paths, with every symbolic link resolved.
- **Kinds.** `generation` (the yaml, the home folder, the production home folder, the user, the host), `root` (with
  its existing parent `anchor`, and `made_by`: `generate_jobs` or `runtime`), `writes` (every folder the run writes
  into, which decides who uses a root), `job_folder`, `job_file`, `run_log_stub`, `run_dir`, `h5_work_dir`,
  `output` (the data the jobs write, for the "Left in place" list), `complete` (written once every file was
  written: a generation without it shows as "(interrupted)"), and `deleted` or `gone` (written by the cleanup, with
  the name of its deletion log).
- **Lock.** Both scripts hold a lock on `devel_data/.lock` while they write (Python's `fcntl.lockf`, which works on
  the GPFS file systems of JSC): a generation never records a folder while the cleanup decides about it. The cleanup
  reads the record again under the lock, and deletes nothing if it changed since it was shown.

The code is `quda-laph-run/scripts/devel_data.py`; its tests are in `tests/quda_laph_run/test_devel_data.py` (see
[Testing](https://github.com/Tag-E/distillation_workspace/wiki/Testing#test_devel_datapy)).

## Limits

- **Older runs are not recorded.** Only runs of `generate_jobs.py` since the record exists are known. Delete older
  files by hand (see [Cleaning up](https://github.com/Tag-E/distillation_workspace/wiki/Cleaning-up#job-files-and-outputs)).
- **Data in existing folders stays.** A run that writes into folders that existed before it (a data folder outside
  the home folder, say) can only have its own job files deleted. Its data is listed as "Left in place".
- **`run_jobs.py` without `--timestamp`** submits the newest generation of each job that is left: after the newest
  generation is deleted, that is an older one (see [Submitting jobs](https://github.com/Tag-E/distillation_workspace/wiki/Submitting-jobs#which-generation-is-submitted)).
- **Absolute paths.** The record holds absolute paths. After the repository is moved, its job folders and run-log
  copies are no longer found at their recorded places (they count as not on disk): delete them by hand.

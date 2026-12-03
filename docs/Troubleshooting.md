# Troubleshooting

The messages below are quoted as the scripts print them; `…` stands for the part that depends on your input. The
last section lists known limitations that print no message at all.

## Building

| Message | Cause | Fix |
| --- | --- | --- |
| `No known-good commit registered for branch '…' in aux_scripts/versions.sh` | `--commit` defaults to `known-good`, and the branch has no pinned commit; typical with `--repo-url` and a branch of your own. | Add `--commit latest` or `--commit <full SHA>`, or register a pin (see [Choosing a branch, commit, or fork](Choosing-a-branch-commit-or-fork.md#a-fork)). |
| `Unknown branch '…'. Allow-listed branches: …` | The branch is not in `*_BRANCHES` of `versions.sh`. For quda_laph with `--repo-path`, `--branch` must name the layout, `develop` or `ccmake_compat`. | Use an allow-listed branch, pass `--repo-url`, or add the branch (see [Configuring the build scripts](Configuring-the-build-scripts.md#adding-a-branch)). |
| `No CMake configuration mapping known for branch '…'.` | quda_laph only: the branch name has no entry in the `case` block of `build-quda-laph.sh`. This comes after the clean-up prompt and the fetch. | Build a private branch with `--repo-path` and the layout `develop` (see [Building a private branch that adds tasks](Choosing-a-branch-commit-or-fork.md#building-a-private-branch-that-adds-tasks)), or add a `case` entry (see [quda_laph branches](quda_laph-branches.md#adding-a-branch)). |
| `Invalid --commit value '…' (expected latest, known-good, or a full 40-character commit SHA)` | The value is neither keyword nor a full SHA of 40 hex digits. An abbreviated SHA is refused too: `git fetch --depth 1` cannot fetch a commit by an abbreviation. | Fix the value; give the full 40-character SHA (`git rev-parse <short SHA>` in a clone prints it). |
| `fatal: couldn't find remote ref …`, or another `fatal:` error of `git fetch` | The branch or commit does not exist in that repository, a known-good SHA registered in `versions.sh` is abbreviated, or the node cannot reach GitHub. | Check the name; register the full SHA; without network access, use `--repo-path`. |
| `--repo-path and --repo-url are mutually exclusive` | Both were given. | Pick one. |
| `--repo-path '…' is not a directory`, or `… overlaps the destination …` | Wrong path, or a path inside the package's own `source/` directory. | Point `--repo-path` at your own checkout, outside this repository's `source/`. |
| `--clover-reconstruct requires --clover-dynamic …` | QUDA refuses reconstruct without dynamic clover. | See [Clover term build options](Clover-term-build-options.md); usually: pass neither. |
| `Unknown option: …` | A misspelled option (the usage follows). | See `--help`. |
| `$2: unbound variable` | An option that needs an argument is the last word of the command line. | Give the argument. |
| `…: unbound variable` after the `--interactive` menu | The reply was not a number. | Type the number of an entry. |
| `Aborting. Run …/clean-quda.sh manually, then re-run this script.` | You answered no to removing the existing build. | Answer `y`, or clean it yourself (see [Cleaning up](Cleaning-up.md)). |
| `QUDA install not found at …`, then `Build QUDA now via …? [y/N]` | quda_laph is built before QUDA. | Answer `y`, or build QUDA first. |
| `setup_env.sh: could not determine CUDA toolkit root …` or `… CBLAS root …` | The CUDA or FlexiBLAS module did not load. | Check that the modules of `quda-laph-build/aux_scripts/setup_env.sh` exist in the current stage (`module avail`). |
| `… sets CMAKE_CXX_STANDARD to something other than 17 or 20; …` | quda_laph's `CMakeLists.txt` hardcodes a standard the C++20 patch does not know. | See [quda_laph branches](quda_laph-branches.md#the-c20-patch). |
| `module: command not found` | The scripts run off JURECA, or in a shell without the module system. Even `--help`, `--list` and the clean scripts load modules first. | Run them on JURECA. |
| a script refuses to run (`Permission denied`) | The executable bit got lost (e.g. a `.zip` download). | `chmod +x quda-build/*.sh quda-laph-build/*.sh` |

A failed build leaves a `compile.log` with the commands that ran and the exit code: see
[Build configuration logs](Build-configuration-logs.md). For the compiler's own messages, run the build again
with `2>&1 | tee full-output.log`.

## Generating jobs

| Message | Cause | Fix |
| --- | --- | --- |
| `quda_laph is not built yet.` | No executable at `quda-laph-build/install/quda_laph/bin/quda_laph`. Also stops `--dry-run`. | Build quda_laph (see [Building quda_laph](Building-quda_laph.md)). |
| `No yaml file found in …` / `Multiple yaml files found in …: … Pass --yaml to pick one.` | No `--yaml`, and not exactly one candidate in `run_details/`. | Pass `--yaml`. |
| `cluster.account is still the placeholder 'CHANGE_ME' - …` (and other `cluster.account …` messages) | The budget is not filled in, empty, not a string, or contains characters that a Slurm account name cannot have. | Set it to your budget; quote it if it is a number or yes/no/true/false. |
| `missing required key '…'` | A required key is missing (or misspelled). The message names its full yaml location, e.g. `jobs[0].slurm.nodes`. | Add the key; see [The run_details yaml](The-run_details-yaml.md). |
| `missing required key 'cluster.userid'` (or `'paths.homefolder'`, `'paths.production'`) | The yaml was written before these keys existed. | Add them, as in `run_details/example.yaml`: your login name, an absolute home folder, and `production: false`. |
| `cluster.userid must be your login name …` / `cluster.userid '…' must be a login name …` | Not a string (quote digits), empty, or with characters other than letters, digits, `_`, `.` and `-`. | Set it to your login name. |
| `paths.production must be a boolean (true/false), got …` | A quoted `"false"`, a number, or nothing. | Write `production: true` or `production: false`, unquoted. |
| `… unknown placeholder {…}` / `… has unbalanced curly braces …` / `… literal curly braces …` / `… without '!r'` / `… only {cfg} may have a format spec …` | Curly braces in a path that are not one of the [placeholders](The-run_details-yaml.md#placeholders-in-paths), e.g. a misspelled `{homefolder}`. | Fix the path. |
| `… may not use {date}: this path is only read, …` (or `{timestamp}`) | A path that a job only reads, such as `gauge_config_file`, contains the time of generation, which can never match the files of an earlier run. | Write the actual date or time into the path. |
| `… may not use {cfg}: the home folder is the same for every config number` / `paths.homefolder must be an absolute path …` | `paths.homefolder` breaks one of its rules. | Make it an absolute path without `{cfg}`. |
| `… ends in '/': it must name a file (or a file stub), not a folder` | A file name or stub ends in `/`. | Add the file name, e.g. `…/eigvecs/{cfg}/eigenvector`. |
| `ensemble.name '…' is used in a path ({ensemble_name}, e.g. by …), so it must be a plain folder name …` (or `cluster.account`, `cluster.userid`, or `jobs[…]: the job's name '…' is used in a path ({job}, …`) | The value would add a folder level, climb out of one, or put special characters into a path. `… (its default)` means a [job file](The-run_details-yaml.md#job-files) (or a job's `laph_eigenvalues_file_name`) left out of the yaml, whose default uses `{ensemble_name}` (and `{job}`). | Use only letters, digits, `_`, `.` and `-`, or give all six job files, the four `paths.h5_*` files (unless `h5_conversion: false`) and the `laph_eigenvalues_file_name` of every `perams` and `gen_perams` job without the placeholder. |
| `… may not use {job}: only the paths of the job files may use it …` | `{job}` in a path other than the six [job files](The-run_details-yaml.md#job-files). | Remove it there. |
| `paths.… must be an absolute path (starting with '/' or '{homefolder}') …` | A job file is relative. `generate_jobs.py` writes it before the run directory exists. | Start it with `/` or `{homefolder}`. |
| `paths.slurm_out_file … contains ' ' …` (or `'%'`, `'\\'`) | SLURM's output file goes unquoted into `#SBATCH --output=`, where a space ends it and `%` starts a SLURM pattern. Also through a space in `{homefolder}`. | Choose a path without these characters (or set `slurm_out_file` outside the home folder). |
| `… contains a control character (e.g. a newline or a tab)` | A path holds a newline or tab, e.g. from a multi-line yaml string. | Write it on one line. |
| `… job file(s) would be shared by several jobs or files:` and a list | Two jobs (or two keys of one job) would write the same input XML, script, `.out` or `.log`, e.g. a job file without `{cfg}` or `{job}`. Nothing was written. | Put `{cfg}` and `{job}` into the job files, as their defaults do. |
| `paths.production is true, so … must be '…' (here '…'), got '…'` | In production mode, this path is fixed. | Write the path shown, e.g. by copying it from [Production mode](The-run_details-yaml.md#production-mode), or set `production: false`. |
| `paths.production is true, so jobs[…] (a checks job) is not allowed: …` (or `merge`) | Production runs only have `perams` and `gen_perams` jobs. | Run checks and merges from a yaml with `production: false`. |
| `paths.gauge_config_file: … gauge configuration(s) do not exist:` and a list | An absolute gauge configuration is missing for these config numbers. Nothing was written. | Fix `gauge_config_file` or the config numbers. |
| `cannot create the folder …: Permission denied` | `generate_jobs.py` cannot create a folder that a job writes into. Often a wrong `paths.homefolder`, `cluster.account` or `cluster.userid`, e.g. still `example.yaml`'s `/p/scratch/account/user/homefolder`. | Fix the path; no job file has been written. |
| `… should be a folder, but it is a file` | A file is in the way of a folder a job writes into. | Move the file, or choose another path. |
| `Warning: cluster.userid is '…', but you are logged in as '…' …` | A path uses `{userid}`, which names someone else. | Fix `cluster.userid`, unless that is intended. |
| `Warning: … reads from …, which does not exist (no job of this yaml writes there) …` | A `checks` or `merge` job reads from an absolute folder that is missing. | Check the path, and run the job that writes there first. |
| `missing required key 'ensemble.eigensolver' - needed by jobs[…] (perams job), …` | A `perams` or `gen_perams` job needs the eigensolver settings. | Add the block (see [`ensemble.eigensolver`](The-run_details-yaml.md#ensembleeigensolver)). |
| `paths.gauge_config_file must contain a '{cfg}' placeholder` | The path has no literal `{cfg}`. | Add it, e.g. `cfg_{cfg}.lime`. |
| `paths: exactly one of 'cfg' or 'cfg_range' is required` (or `allowed, not both`) | Without `--cfg`/`--cfg-range`, the yaml needs exactly one of the two. | Fix `paths`, or pass an override. |
| `resolved config number list is empty - …` | `cfg_range`'s `max` is exclusive, or the step goes the wrong way. | E.g. `{min: 2000, max: 2001, step: 1}` for config 2000 alone. |
| `--cfg and --cfg-range cannot both be given` | Both overrides were given. | Pick one. |
| `jobs[…].slurm.npartitions product (…) must equal nodes*gpus_per_node (…)` | One MPI rank per GPU: the partitions must use every GPU. | Adjust `npartitions`, `nodes` or `gpus_per_node`. |
| `jobs[…].slurm.npartitions: …=… does not evenly divide lattice extent …` | Each partition count must divide the lattice extent of its direction. | Choose divisors of the extents. |
| `… must be an integer in [0, …], got …` | A time or an eigenvector index is out of range. | Times in [0, T−1], indices in [0, `number_laph_eigvecs`−1]. |
| `duplicate job names (add an explicit 'name:' to disambiguate): […]` | Two job templates have the same `name` (or the same `type` and no `name`). | Give them distinct `name`s, and see [the warning about jobs of the same type](Job-types.md#several-jobs-for-the-same-config). |
| `…file_list.file_name_stub (…) is also used by … for ordinary perambulators - generalized perambulators need their own stub` | A `gen_perams` output stub is also used for ordinary perambulators. | Give the generalized perambulators their own stub (see [Generalized perambulators](Generalized-perambulators.md#rules)). |
| `… is the same Dirac matrix as insertion_gammas[…] …` | Two entries of `insertion_gammas` are the same product, after resolving aliases. | Remove one. |
| `…computation_set: missing required key 'insertion_momentum_squared_max' - it is required in production mode …` | A `gen_perams` task of a production yaml does not say which [momenta of the current](Generalized-perambulators.md#momenta-of-the-current) it computes. | Add `insertion_momentum_squared_max` (0 for zero momentum only, 6 for the 81 momenta with $`{\vec n^2 \le 6}`$). |
| `….insertion_momentum_squared_max = … is too large for the lattice: momentum components up to … would alias …` | $`{2 \lfloor \sqrt{q^2_\mathrm{max}} \rfloor}`$ reaches a spatial lattice extent: two momenta would give the same phase, and quda_laph would abort. | Choose a smaller value. |
| `….insertion_momentum_squared_max is …, but … writes the same generalized-perambulator stub … with …` | Two `gen_perams` tasks write one stub with different momenta; quda_laph would abort on the second (the momenta are part of the file headers). | Use the same value, or give one of them its own `file_list` stub (not possible in production, where the stub is fixed). |
| `jobs[…].laph_eigenvalues_file_name (…) is the same file as jobs[…].smeared_gauge_file_name` (or `is the eigenvector file of level …`) | The LapH eigenvalue file would overwrite another output of the job; quda_laph would abort. | Choose another `laph_eigenvalues_file_name`, or leave it out for the default (see [Job types](Job-types.md#the-laph-eigenvalue-file)). |
| `jobs[…].laph_eigenvalues_file_name (…) differs from jobs[…].laph_eigenvalues_file_name, but both jobs share the eigenvector stub …` | Only the job that computes the eigenvectors writes the eigenvalues, so the other path would never get a file. | Give both jobs the same `laph_eigenvalues_file_name` (or leave it out in both). |
| `…: selects 3 of the 32 source LapH eigenvectors - that is only allowed with the top-level 'testing_mode: true' …` (or `selects … insertion times`, `lists … Dirac matrices`) | A `perams` or `gen_perams` computation selects less than the full set, without [testing mode](The-run_details-yaml.md#testing-mode). | For a real run, remove the selection keys: the full set is the default. For a test run, set `testing_mode: true`. |
| `paths.production is true, so testing_mode must be false: …` | Testing mode in a production yaml. | Remove `testing_mode` (or set it to `false`), and the subset selections with it. |
| `testing_mode must be a boolean (true/false), got …` | A quoted value, a number, or `testing_mode:` with nothing after it. | Write unquoted `true` or `false`, or remove the key. |
| `….index_min (…) must be below number_laph_eigvecs (…)` | A range starts past the last eigenvector; quda_laph would abort. | Fix `index_min` (`index_max` may reach past the last eigenvector). |
| `This quda_laph build does not support 'checks' jobs (LAPH_CHECK_PERAMBULATORS is only registered on the develop branch).` (or `'merge'`) | The installed quda_laph is `ccmake_compat` or unknown. | Rebuild from `develop` (the default), or use `--variant develop` if you are sure (see [Build variant detection](Build-variant-detection.md#overriding-the-detection)). |
| `This quda_laph build does not support 'gen_perams' jobs (LAPH_GENER_PERAMBULATORS is not registered in …)` | The installed quda_laph has no generalized-perambulator task. | Build a branch that adds it (see [Generalized perambulators](Generalized-perambulators.md#which-quda_laph-builds-can-run-them)). |
| `This quda_laph build has an older version of LAPH_GENER_PERAMBULATORS than 'gen_perams' jobs need.` | The task is from before quda_laph commit `beacecc` (the message names `PerambulatorFileListInfo`) or before commit `5a27c74` (it names `TestingMode`). | Update the checkout of the branch and rebuild. |
| `Warning: this quda_laph build doesn't match either known schema signature exactly …` | One of the two probed names is in the binary, the other is not. | See [Build variant detection](Build-variant-detection.md#probing-the-binary). |
| `Warning: this quda_laph build cannot save the LapH eigenvalues …` | The installed quda_laph is from before commit `54bb727` (or an upstream branch): it ignores `<LaphEigenvaluesFileName>`. The jobs are generated without it. | Nothing to do for a test run; rebuild from the current `private-work-gen-peramb` to save the eigenvalues (see [Build variant detection](Build-variant-detection.md#the-eigenvalue-probe)). |
| `paths.production is true, but this quda_laph build cannot save the LapH eigenvalues …` | The same, in production mode, where the eigenvalues are required. Nothing was written. | Rebuild quda_laph from commit `54bb727` or later of `private-work-gen-peramb`. |
| `….insertion_momentum_squared_max is …, but this quda_laph build ignores it and would compute zero momentum only …` (or `paths.production is true, but this quda_laph build cannot project the generalized perambulators onto the momenta of the current …`) | The installed quda_laph is from before commit `5bec64d`: it ignores `<InsertionMomentumSquaredMax>`. Nothing was written. | Rebuild quda_laph from commit `5bec64d` or later of `private-work-gen-peramb` (see [Build variant detection](Build-variant-detection.md#the-momentum-probe)). |
| `Warning: this quda_laph build cannot project the generalized perambulators onto momenta …` | The same, for a yaml that only asks for zero momentum outside production: the jobs are generated. | Nothing to do; rebuild to compute momenta. |
| `Found an existing job directory: …`, then `Overwrite it and continue? [y/N]` | The job was generated before. | Answer `y`, or pass `--overwrite`. |
| a Python `EOFError` at that prompt | No terminal to answer from. | Pass `--overwrite`. |
| a Python `ValueError` `… is not well-formed XML …` | A yaml value the XML cannot hold (e.g. a control character). Nothing was written: every file is rendered before any is written. | Fix the value. |
| `Warning: … have no effect on this quda_laph build (ccmake_compat) - …` | Options that only `develop` reads. | Nothing to do, or build `develop` (see [Job types](Job-types.md#differences-between-the-quda_laph-builds)). |

## Submitting jobs

| Message | Cause | Fix |
| --- | --- | --- |
| `The following jobs have not been generated yet (missing jobs/<name>_timestamp<timestamp>/submit_job.sh, …):` | `run_jobs.py` resolved jobs that `generate_jobs.py` did not write: another yaml, another `--cfg`/`--cfg-range`, or a job added since. | Run `generate_jobs.py` with the same options first. |
| `The following jobs have not been generated at <timestamp> (…):` | `run_jobs.py --timestamp`: these jobs have no folder of that generation in `jobs/`. Each is listed with the generations it does have. | Check the timestamp (`generate_jobs.py` prints the `run_jobs.py` command with it), or generate the jobs again. |
| `Note: <name>: submitting its newest generation, …; jobs/ also holds … older one(s)` | Not an error: the job was generated more than once, and `run_jobs.py` without `--timestamp` takes the newest generation (see [Submitting jobs](Submitting-jobs.md#which-generation-is-submitted)). | Pass `--timestamp` to submit another one. |
| `The submit scripts of the following jobs no longer exist (their links point nowhere):` | `submit_job.sh` in the job's folder in `jobs/` is a link to a submit script that was deleted, e.g. by the purge of old files on scratch. | Generate the jobs again. |
| `Found … file(s) of jobs that were generated (or run) before:` and `Overwrite them and continue? [y/N]` | `generate_jobs.py` would overwrite the files of these jobs. | Answer `y` (or pass `--overwrite`) only if none of them still waits in the queue: it would start with the new input XML. |
| `Warning: the run log of job … could not be written completely` / `Warning: the submit script of … could not write its run log` | The submit script could not write the run log, e.g. for lack of permission. The job was submitted. | Fix the permissions; the job builds a shorter run log when it starts (see [Run logs](Run-logs.md#jobs-without-a-submission-header)). |
| `Warning: …/most_recent_run_log.log is not a copy of a run log - not replaced` (or a file in `quda-laph-run/run_logs/`), from the submit script or in SLURM's output file | A file of that name is there that is not a copy of a run log (it has no `This file` line), e.g. notes of your own: it is never replaced. The run log itself is written. | Move the file away; the next copy is then written (see [Run logs](Run-logs.md#where-the-run-logs-are)). |
| `submit_job.sh failed for … (exit …) - aborting batch.` | `sbatch` refused the job (its own message is printed just before), e.g. for an account, partition or time limit it does not accept. The jobs before it were submitted. | Fix the yaml, generate again, and submit the remaining jobs. |
| `Warning: could not parse a job id from sbatch's output for …` | `sbatch` printed something unexpected. The job was submitted, but has no run-log header. | Check `squeue`; its run log is still written on the compute node. |
| `Warning: cannot tell the run directory of …: its submit_job.sh predates the RUN_DIR line …` | The job was generated before `submit_job.sh` printed its run directory, and `paths.output_dir` uses `{date}`/`{timestamp}`. The job was submitted, but has no run-log header. | Generate the jobs again before submitting them. |
| `fyn: command not found` | `~/.local/bin` is not on `PATH`. | See [Installing fyn](Running-quda_laph-jobs.md#installing-fyn). |
| `--analyze: the SLURM scripts of the following jobs were generated before the perambulator analysis existed …` | The jobs convert to HDF5 but have no analysis step: they would skip it silently. Nothing was submitted. | Generate them again with `--overwrite` (see [Perambulator analysis](Perambulator-analysis.md#how-it-runs-inside-a-job)). |
| `Warning: SBATCH_EXPORT=… is set, so sbatch may not pass QUDA_LAPH_RUN_ANALYZE on to the jobs …` | sbatch's environment variable for `--export` restricts what reaches the job. | Unset `SBATCH_EXPORT`, or include `ALL` in it. |

## While or after a job runs

| Symptom | Cause | Fix |
| --- | --- | --- |
| `unusable existing LapH eigenvalue file …` in the job's `.log`, after a framed `ERROR: LapH eigenvalue file … already exists but …` | The eigenvalue file is incomplete (a killed run), belongs to another config or smearing, or is not an eigenvalue file. quda_laph never overwrites it, and stops before the eigensolve so as not to write eigenvector files without eigenvalues. | Remove (or move) that file and run the job again (see [Job types](Job-types.md#the-laph-eigenvalue-file)). |
| `WARNING: the requested LapH eigenvalue file … was NOT written` in the job's `.log`, and `absent     eigenvalues (optional)` in the conversion summary | The eigenvector files of the config existed already (computed before the eigenvalues were saved), so quda_laph skipped the eigensolve, and the eigenvalues only come out of an eigensolve. The job still succeeds. | To get the eigenvalues, remove the eigenvector files `<smeared_quark_file_stub>_level.*` of that config and run the job again: both are then computed and written. |
| `GenPerambulator checkEqual failed...InsertionMomenta mismatch`, then `header ... does not match info in current Handler` in the job's `.log` | A generalized-perambulator file of the stub was written with another `insertion_momentum_squared_max` (files from before quda_laph commit `5bec64d` count as 0): one stub holds the files of one value only. The yaml check cannot see files already on disk. | Move the old files away (in production, where the stub is fixed), or give the new run its own stub (see [Generalized perambulators](Generalized-perambulators.md#momenta-of-the-current)). |
| `header ... does not match info in current Handler` in the job's `.log` (`paths.quda_laph_log_file`) | A file was written with different parameters than the current job's. The generated XML rounds floats to quda_laph's own precision, so with the same yaml this means a real difference (or a file written from a hand-made XML). | Compare the parameters; see [Generating jobs](Generating-jobs.md#floats-are-written-with-12-significant-digits). |
| a job ran with another input than expected | It reads its input XML when it starts: the jobs were generated again (with `--overwrite`) while it waited in the queue, or two yamls share job files (unnamed jobs of the same ensemble and config). The input it actually read is echoed at the top of its `.log` (`<EchoXML/>`). | Do not regenerate queued jobs; give the jobs of different yamls different `name`s (see [Submitting jobs](Submitting-jobs.md#dependent-jobs)). |
| a file in `quda-laph-run/run_logs/` or `most_recent_run_log.log` shows nothing, e.g. in an editor on a machine that mounts the folder with `sshfs` | It is a symbolic link, made before the run logs were copied there, and links do not work across the mount; or its run log was deleted, e.g. by the purge of old files on scratch. | Turn the links into copies, and delete those whose run log is gone (see [Run logs](Run-logs.md#links-made-before-the-copies)). |
| a copy in `quda-laph-run/run_logs/` or `most_recent_run_log.log` ends before the `Result` block of a job that has ended | The job was killed outright (`SIGKILL`, e.g. out of memory), before it could write its copies again, or a copy could not be written (see the warning in SLURM's output file). | Read the run log itself, whose path is on the copy's `This file` line (see [Run logs](Run-logs.md#where-the-run-logs-are)). |
| a `checks` or `merge` job found nothing, or not everything | It started before the jobs that write its inputs had finished. | Submit dependent jobs in stages (see [Submitting jobs](Submitting-jobs.md#dependent-jobs)). |
| SLURM rejects the job or gives it a huge time limit | An unquoted `time: 4:00:00` is read as 14400 minutes. | Quote times (see [Pitfalls of yaml](The-run_details-yaml.md#pitfalls-of-yaml)). |
| an optional setting has no effect | A misspelled key is ignored without a warning. | Check the spelling against [The run_details yaml](The-run_details-yaml.md). |
| the run log has no `Result` section | The job was killed with `SIGKILL` (out of memory, or no time left after the time limit). | See [Run logs](Run-logs.md#how-the-exit-status-is-recorded). |
| the GPU monitor shows fewer GPUs than the job used | It samples only the first node. | See [Run logs](Run-logs.md#gpu-monitor). |
| `Perambulator analysis: not requested` in the `.out` of a job submitted with `--analyze` | `QUDA_LAPH_RUN_ANALYZE` did not reach the job: sbatch did not export the environment. | Check `SBATCH_EXPORT`; run the analysis by hand with `analyze_perambulators.py --jobid <id>` (see [Perambulator analysis](Perambulator-analysis.md#by-hand-later)). |
| `Perambulator analysis FAILED: could not load the modules '…'` or `… cannot import numpy, h5py and matplotlib …` | The modules of `cluster.analysis_modules` (or `cluster.h5_modules`) do not exist, or provide no matplotlib. The job itself is not affected. | Check with `module spider matplotlib`, set `cluster.analysis_modules`, and run the analysis by hand meanwhile (the `.out` file prints the command). |
| `Analysis      : … (PROBLEMS found …)` in the run log | A perambulator file is missing, or a $`{\gamma_5}`$-hermiticity check failed. | See the `--- Perambulator analysis ---` block of the run log and [The checks](Perambulator-analysis.md#the-checks). |

## Known limitations

These are properties of the current code, documented here until they change:

- **A job reads its input XML when it starts**, where `generate_jobs.py` wrote it: generating it again while it
  waits in the queue changes its input, and running it again overwrites its `.out` and `.log` (see
  [Job files](The-run_details-yaml.md#job-files)).
- **`run_jobs.py` submits all jobs at once, without dependencies**, in the order of the yaml (see
  [Submitting jobs](Submitting-jobs.md#dependent-jobs)).
- **`generate_jobs.py` renders the files only after all checks**: a validation error leaves nothing behind, but a
  rare rendering error leaves the folders of the jobs before it.
- **The GPU monitor samples only the first node** of a multi-node job.
- **Unknown yaml keys are ignored without a warning.**
- **No option selects a named remote** of `versions.sh`, and **`--repo-url` with a branch of your own needs an
  explicit `--commit`** (see [Choosing a branch, commit, or fork](Choosing-a-branch-commit-or-fork.md#a-fork)).
- **Accepting QUDA's clean-up prompt also deletes the autotuning cache** shared with the quda_laph jobs (see
  [Cleaning up](Cleaning-up.md#consequences-to-keep-in-mind)).

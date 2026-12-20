This page takes you from a fresh checkout to a first submitted quda_laph job. Each step links to the page that
explains it in detail.

## Requirements

- **Access to JURECA** (JSC) with the `Stages/2026` module environment. The build scripts and the generated job
  scripts load their own toolchain with `module`, so nothing has to be loaded by hand. They start with
  `module --force purge`, so modules you loaded yourself are not used by the build (your own shell is not
  affected: the scripts run in their own process).
  - QUDA and quda_laph are built, and the jobs run, with `Stages/2026 GCC/14.3.0`, `CMake`, `CUDA`, `OpenMPI`,
    `MPI-settings/CUDA`, `HDF5` and `FlexiBLAS`.
- **NVIDIA A100 GPUs** (`sm_80`). The architecture is set in `quda-build/aux_scripts/setup_env.sh`, the place to
  change it for another GPU generation (see
  [Configuring the build scripts](https://github.com/Tag-E/distillation_workspace/wiki/Configuring-the-build-scripts#targeting-another-gpu)).
- **Network access to GitHub** from the machine you build on: the sources are fetched at build time, and QUDA's
  CMake configuration downloads Eigen 3.4.0 (`QUDA_DOWNLOAD_EIGEN=ON`). Without access to GitHub, build from a
  local copy of the sources with `--repo-path` (see
  [Choosing a branch, commit, or fork](https://github.com/Tag-E/distillation_workspace/wiki/Choosing-a-branch-commit-or-fork#building-from-a-local-directory-instead-of-cloning)).
- **A budget (compute project)** to bill the core hours of your jobs to, for the `cluster.account` key of the
  yaml.
- **Python ≥ 3.9** for the job tools in `quda-laph-run/`, which need `pyyaml` and `jinja2`. The recommended
  way to provide them is [fyn](https://github.com/duriantaco/fyn), installed once (step 5 below).

## 1. Clone the repository

```bash
git clone https://github.com/Tag-E/distillation_workspace.git
cd distillation_workspace
```

The repository is public, so no GitHub account is needed. With an SSH key registered on GitHub,
`git clone git@github.com:Tag-E/distillation_workspace.git` works as well.

## 2. Make sure the scripts are executable

Git records the executable bit of every `build-*.sh` and `clean-*.sh` script, so a normal `git clone` on Linux
or macOS leaves them ready to run: **no `chmod` step is needed**. If you got the files another way (a downloaded
`.zip`, a plain copy, a restrictive `umask`) and a script refuses to run, restore the bit with:

```bash
chmod +x quda-build/*.sh quda-laph-build/*.sh
```

## 3. Build QUDA

```bash
./quda-build/build-quda.sh
```

This fetches QUDA's `develop` branch at its known-good ("stable") pinned commit, configures it for JURECA's
A100s, builds it, and installs it to `quda-build/install/quda`. The script can be run from any directory. If a
previous build exists, it asks before removing it. The default build has the clover options that quda_laph's
exponential clover term needs, but upstream QUDA does not implement that term: for `exponential_clover: true`, build
a QUDA that does, from its own repository (see [Clover term build options](https://github.com/Tag-E/distillation_workspace/wiki/Clover-term-build-options#which-quda)).

[Building QUDA](https://github.com/Tag-E/distillation_workspace/wiki/Building-QUDA) describes every step and every CMake flag;
[Choosing a branch, commit, or fork](https://github.com/Tag-E/distillation_workspace/wiki/Choosing-a-branch-commit-or-fork) shows how to build something else.

## 4. Build quda_laph

```bash
./quda-laph-build/build-quda-laph.sh
```

This fetches quda_laph - the fork [Tag-E/quda_laph](https://github.com/Tag-E/quda_laph), branch `gen-peramb` - at its
known-good commit, links it against the QUDA install of
step 3, and installs the `quda_laph` executable to `quda-laph-build/install/quda_laph/bin/`. If the QUDA install
is missing, the script offers to build QUDA first (answer `y`), so steps 3 and 4 can also be done by this one
command. See [Building quda_laph](https://github.com/Tag-E/distillation_workspace/wiki/Building-quda_laph).

Both builds leave a [build configuration log](https://github.com/Tag-E/distillation_workspace/wiki/Build-configuration-logs) in their package directory
(`compile.log`), with the exact commit, modules and CMake commands that were used.

## 5. Install fyn (once)

The job tools carry their own list of Python dependencies, which [fyn](https://github.com/duriantaco/fyn) (a
community fork of [uv](https://docs.astral.sh/uv/)) installs automatically into a cached environment. JURECA has
no `fyn` module, so install it once on the login node:

```bash
python3 -m pip install --user fyn                          # run "ml Python" first if python3 -m pip is missing
echo 'export PATH="$HOME/.local/bin:$PATH"' >> ~/.bashrc   # where pip --user puts the fyn executable
source ~/.bashrc
```

[Running quda_laph jobs](https://github.com/Tag-E/distillation_workspace/wiki/Running-quda_laph-jobs#python-and-fyn) has the alternatives (uv, or a plain
`python3` with the packages installed).

## 6. Describe your jobs in a yaml file

```bash
cd quda-laph-run
cp run_details/example.yaml run_details/my_run.yaml
```

Edit `run_details/my_run.yaml`: at least `cluster.account` (your budget), `cluster.userid` (your login name),
`paths.homefolder` (an absolute folder of yours, e.g. on scratch), `paths.production` (`false`, unless this is a
[production run](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml#production-mode)), `paths.gauge_config_file`, `paths.output_dir` (a
directory on scratch storage; the example's `{homefolder}/run_folders/{ensemble_name}` is fine), the config
number(s), the `ensemble` block, and the `jobs` you want. The example writes every output under `paths.homefolder`,
in the structured file system of the [production layout](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml#production-mode): keep its
paths, and every file is found by its kind, ensemble and config number. Every file in `run_details/` except the
examples is git-ignored, so account names and paths never reach GitHub.

For production, copy the two workflow examples instead: `example_compute_eigvec.yaml` (job 1, the LapH eigenvectors
of each config) and `example_compute_genper.yaml` (job 2, the generalized and ordinary perambulators from those
eigenvectors, submitted once job 1 has finished); see
[The two jobs of production](https://github.com/Tag-E/distillation_workspace/wiki/Job-types#the-two-jobs-of-production).
[The run_details yaml](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml) explains every key, and
[Job types](https://github.com/Tag-E/distillation_workspace/wiki/Job-types) the jobs.

## 7. Check, generate and submit

```bash
fyn run generate_jobs.py --yaml run_details/my_run.yaml --dry-run   # validate only, write nothing
fyn run generate_jobs.py --yaml run_details/my_run.yaml             # write the files of every job
fyn run run_jobs.py --yaml run_details/my_run.yaml                  # submit them all
```

`generate_jobs.py` checks the whole yaml, and that the installed quda_laph can run every job type in it, before it
writes anything. For every config number and every job it writes the quda_laph input XML, the SLURM job script
and a submit script, by default under the home folder, and links them from a folder
`jobs/<name>_timestamp<timestamp>/`, one per job and run of `generate_jobs.py` (see
[Generating jobs](https://github.com/Tag-E/distillation_workspace/wiki/Generating-jobs)). `run_jobs.py` runs every submit script, which makes the run directory on
scratch, submits the job script and writes the job's run log (see [Submitting jobs](https://github.com/Tag-E/distillation_workspace/wiki/Submitting-jobs)).

`run_jobs.py` submits all jobs at once, with no ordering between them. If some jobs read or write what others write
(e.g. two jobs of one perambulator file), submit them in stages: see
[Submitting jobs](https://github.com/Tag-E/distillation_workspace/wiki/Submitting-jobs#dependent-jobs).

## 8. Find the results

Every file of a job is written once, where the yaml's [job files](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml#job-files) say. With the
defaults (`{job}` is the job's `name`, or its type; `{timestamp}` is the moment `generate_jobs.py` ran, so that
each run of it gets job files of its own and never overwrites those of an earlier run):

| What | Where (default) |
| --- | --- |
| quda_laph's output files (smeared fields, perambulators, …) | where the yaml's paths point: with the paths of `example.yaml` (and in [production](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml#production-mode)), `{homefolder}/h5_data/{ensemble_name}/<kind>/cfg{cfg}/…` (see [HDF5 files](https://github.com/Tag-E/distillation_workspace/wiki/HDF5-files)); a relative path is inside the run directory of the config, `<output_dir>/cfg<NNNN>/` |
| the input XML the job read | `{homefolder}/input_xml/{ensemble_name}/cfg{cfg}_{job}_timestamp{timestamp}_input_xml.xml` |
| the SLURM job script and the submit script | `{homefolder}/slurm_job/…/cfg{cfg}_{job}_timestamp{timestamp}_slurm_job.sh`, `{homefolder}/submit_script/…/cfg{cfg}_{job}_timestamp{timestamp}_submit_script.sh` |
| SLURM's output of the job script | `{homefolder}/slurm_out/{ensemble_name}/cfg{cfg}_{job}_timestamp{timestamp}_slurm_out.out` |
| quda_laph's own stdout and stderr | `{homefolder}/quda_laph_log/{ensemble_name}/cfg{cfg}_{job}_timestamp{timestamp}_quda_laph_log.log` |
| a summary of the job, with every path of it (submission, nodes, duration, status, `sacct`) | `{homefolder}/run_logs/{ensemble_name}/cfg{cfg}_time_<submission time>_jobid_<jobid>.log`, with a copy in `quda-laph-run/run_logs/` (see [Run logs](https://github.com/Tag-E/distillation_workspace/wiki/Run-logs)) |
| the run log of the job submitted last (a copy) | `quda-laph-run/most_recent_run_log.log` |

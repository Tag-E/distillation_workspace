`quda-laph-run/generate_jobs.py` reads a [run_details yaml](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml) and writes, for every
(config number × job template) pair, the three files needed to run that job: the input XML, the SLURM job script
and the submit script. Each is written once, where the yaml's [job files](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml#job-files) say
(by default under the home folder), and linked from a folder `jobs/<name>_timestamp<timestamp>/`. The
`<timestamp>` is the moment `generate_jobs.py` was started (`YYYYMMDD_HHMMSS`, the `{timestamp}` of the yaml's
paths): every run of the script gets files and folders of its own, so generating the jobs of a config again, e.g.
to add source times to a perambulator, never overwrites the input XML, scripts and logs of an earlier run.

```bash
cd quda-laph-run
fyn run generate_jobs.py --yaml run_details/my_run.yaml --dry-run   # check only
fyn run generate_jobs.py --yaml run_details/my_run.yaml             # write the jobs
```

## Options

| Option | Effect |
| --- | --- |
| `--yaml FILE` | The yaml to use. Without it, the only `*.yaml` in `run_details/` other than `example.yaml` is used. |
| `--overwrite` | Do not ask before overwriting the files of jobs generated (or run) before. |
| `--dry-run` | Do every check and render every file, list the jobs that would be generated, the folders that would be created, the files that would be written and the existing files that would need `--overwrite`, and write or create nothing. |
| `--cfg N` | Use only config number `N`, instead of the yaml's `paths.cfg`/`paths.cfg_range`. |
| `--cfg-range MIN MAX STEP` | Use `range(MIN, MAX, STEP)` instead (`MAX` exclusive). Not together with `--cfg`. |
| `--variant develop` or `--variant ccmake_compat` | Assert which quda_laph build layout is installed, instead of detecting it from the binary: see [Build variant detection](https://github.com/Tag-E/distillation_workspace/wiki/Build-variant-detection#overriding-the-detection). |
| `-h`, `--help` | Print the usage. |

## What it does, in order

1. **Finds the quda_laph executable**, `quda-laph-build/install/quda_laph/bin/quda_laph`, and stops with
   `quda_laph is not built yet` if it is missing. This happens first, so even `--dry-run` needs a built quda_laph.
2. **Finds out which quda_laph build is installed** (`develop`, `ccmake_compat` or `unknown`) by probing the
   binary, or takes `--variant`. It prints `Detected quda_laph build: …` and the executable it will use.
3. **Loads and checks the yaml**, including its paths and, in production mode, the production layout (see
   [The run_details yaml](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml#how-the-yaml-is-checked)).
4. **Resolves the config numbers**, from the yaml or from `--cfg`/`--cfg-range`, and prints them. It also prints
   the generation time, i.e. the values of `{date}` and `{timestamp}` for the whole batch, and whether
   [production mode](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml#production-mode) and [testing mode](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml#testing-mode)
   are on (`Testing mode: on` comes with a warning that the output files may not hold the full set). If the yaml
   has a `perams` or `gen_perams` job, it probes the binary for `<LaphEigenvaluesFileName>` and prints
   `LapH eigenvalues: saved …`; a build without it gets the jobs without the tag and a warning, or, in production
   mode, a refusal (see [Build variant detection](https://github.com/Tag-E/distillation_workspace/wiki/Build-variant-detection#the-eigenvalue-probe)). If a path
   uses `{userid}` and `cluster.userid` is not your login name, it warns.
5. **Checks that the build can run every job type** in the yaml: `checks` and `merge` need `develop`,
   `gen_perams` needs the `LAPH_GENER_PERAMBULATORS` task, in its version from quda_laph commit `5a27c74` on (see
   [Build variant detection](https://github.com/Tag-E/distillation_workspace/wiki/Build-variant-detection#the-gen_perams-probes)). Each type is checked once.
6. **Fills in the placeholders** of every path, for every (config number, job), checks that **no two jobs share a
   job file** (e.g. an input XML path without `{job}`: it lists the shared files and stops) and **that every
   absolute gauge configuration exists**. A missing one stops it, with the list of the missing files.
7. **Looks for files of jobs generated (or run) before**: existing job folders of this run
   (`jobs/<name>_timestamp<timestamp>/`), and existing input XMLs, scripts, `.out` and `.log` files at the paths of
   the jobs. If there are any, it lists them all and asks once, `Overwrite them and continue? [y/N]`; any answer
   but `y` stops it, before anything is written. With `--overwrite`, it does not ask; with `--dry-run`, it lists
   them. With the default job files, which hold the `{timestamp}` of the run, there are none (unless the script ran
   twice within one second): the question only comes up for job files of the yaml without `{timestamp}`.
8. **Renders every file** of every job (below), in memory.
9. **Creates the folders** the jobs write into: `paths.output_dir`, the folders of the job files, and the folder of
   every absolute path a job writes to, printing `Created folder …` for each (see
   [Absolute and relative paths](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml#absolute-and-relative-paths)). It warns about missing
   folders that a job only reads from. With `--dry-run`, it prints `Dry run: would create folder …` and
   `Dry run: would write …` instead, and stops here. Before it creates them, a development run
   (`paths.production: false`) is **recorded** in `quda-laph-run/devel_data/devel_data.log`, with the folders
   about to be created, the job files and the job folders, so that `clean_devel_data.py` can delete them later. It
   prints `Devel data: recorded in …` (see [Devel data](https://github.com/Tag-E/distillation_workspace/wiki/Devel-data)). A record that cannot be written only gives
   a warning.
10. **Writes the files** of every job at their paths, links them from `jobs/<name>_timestamp<timestamp>/`, closes
    the record of a development run, and prints the paths, the command to submit each job and the `run_jobs.py`
    command to submit them all (with
    `--timestamp <timestamp>`, so that it submits exactly this batch, see
    [Submitting jobs](https://github.com/Tag-E/distillation_workspace/wiki/Submitting-jobs#which-generation-is-submitted)).

Steps 1 to 8 write nothing: a mistake anywhere in the yaml, a missing gauge configuration, a job type the build
cannot run or a value the XML cannot hold never leaves a half-generated batch or stray folders behind.

The script reads from the terminal at step 7. Without a terminal (e.g. in a batch script), pass `--overwrite`.
Mind what overwriting means: a job reads its input XML when it **starts**, so a job of these that still waits in
the queue would start with the new one; and running a job again overwrites its `.out` and `.log`. With the default
job files, none of this happens: a new run of `generate_jobs.py` writes new files.

## Names of the generated files

`<name>` is `<job name>_cfg<NNNN>`, where the job name is the job's `name` key, or its `type` when it has none.
The config number is zero-padded to at least 4 digits, so that `1`, `10`, `100` and `2000` sort together
(`perams_cfg0001`, …, `perams_cfg2000`). The `{cfg}` placeholders of the yaml and the XML's `<ConfigNumber>`
stay unpadded, like the names of the real `.lime` files (see
[Placeholders in paths](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml#placeholders-in-paths)).

The job's folder in `jobs/` is `<name>_timestamp<timestamp>`, e.g. `jobs/perams_cfg2000_timestamp20261203_101010/`:
one folder per job and run of `generate_jobs.py`. Folders of earlier runs, and the `jobs/<name>/` folders written
before the folders got the timestamp, are left as they are.

| File | Written to (default) | Link in `jobs/<name>_timestamp<timestamp>/` | Template |
| --- | --- | --- | --- |
| the quda_laph input | `paths.input_xml_file` (`{homefolder}/input_xml/{ensemble_name}/cfg{cfg}_{job}_timestamp{timestamp}_input_xml.xml`) | `in_params_<type>_cfg<NNNN>.xml` | `input_file.xml.jinja` |
| the SLURM job script | `paths.slurm_job_file` (`{homefolder}/slurm_job/{ensemble_name}/cfg{cfg}_{job}_timestamp{timestamp}_slurm_job.sh`) | `in_job_<name>.sh` | `slurm_job.sh.jinja` |
| the submit script: makes the run directory, submits the job script, writes the run log | `paths.submit_script_file` (`{homefolder}/submit_script/{ensemble_name}/cfg{cfg}_{job}_timestamp{timestamp}_submit_script.sh`) | `submit_job.sh` | `submit_job.sh.jinja` (with `run_log_info.log.jinja`) |

`{job}` is the job's name (its `name`, or its type), `{timestamp}` the moment `generate_jobs.py` was started. The
files are written once, at their paths; the job's folder only holds symbolic links to them, under the names the
files had in `jobs/<name>/` before, so that `bash jobs/<name>_timestamp<timestamp>/submit_job.sh` submits the job.
`--overwrite` replaces old links (and real files) in the job's folder by new links; it never writes through a link.

[Templates](https://github.com/Tag-E/distillation_workspace/wiki/Templates) explains how each file is built from its template.

## The generated files

**The input XML** is a `<QudaLaph>` document with `<EchoXML/>` (quda_laph copies the input into its log),
`<LatticeLayoutInfo>`, `<QudaInfo>`, the root `<Verbosity>`, and then the tasks of the job type (see
[Job types](https://github.com/Tag-E/distillation_workspace/wiki/Job-types#overview)). It is parsed and re-indented before it is written, so it is always
well-formed XML. Every path in it has its placeholders filled in.

**The SLURM script** has:

- `#SBATCH` lines for the job name, time limit, partition, account, nodes, GPUs per node, the run directory as
  working directory (`--chdir`) and SLURM's output file (`--output`, `paths.slurm_out_file`), plus the mail lines
  if `cluster.mail_user` is set;
- the set-up of the [run log](https://github.com/Tag-E/distillation_workspace/wiki/Run-logs);
- `source quda-laph-build/aux_scripts/config.sh` (the modules and environment of the build), after the run log, so
  that a failing module set-up is recorded there too;
- the exported `QUDA_ENABLE_*`, `CUDA_VISIBLE_DEVICES` and thread-count variables;
- optionally, the [GPU monitor](https://github.com/Tag-E/distillation_workspace/wiki/Run-logs#gpu-monitor);
- `srun -n <nodes × gpus_per_node> quda_laph -i <input XML> -npartitions X Y Z T`, with quda_laph's output in
  `paths.quda_laph_log_file`.

It runs this repository's own `quda-laph-build/install/quda_laph/bin/quda_laph`, with absolute paths throughout,
quoted for the shell. It reads its input XML at `paths.input_xml_file`, and SLURM and quda_laph write their output
to `paths.slurm_out_file` and `paths.quda_laph_log_file`. Do not `sbatch` it directly: its submit script first
makes the run directory, which SLURM needs as working directory, and writes the run log.

**The submit script** is described on [Submitting jobs](https://github.com/Tag-E/distillation_workspace/wiki/Submitting-jobs#what-the-submit-script-does).

## Floats are written with 12 significant digits

Every float of the yaml is written into the XML rounded to 12 significant digits: for example,
`clover_coeff: 2.0951078761080555` becomes `<clovCoeff>2.09510787611</clovCoeff>`. This loses no precision that
quda_laph cares about: it *matches* quda_laph's own.

quda_laph writes floats with 12 significant digits (`numerical_to_string<double>` in `xml_handler.h`) whenever it
saves the header of a data file. Its header-consistency check (`QuarkActionInfo::operator==` and friends), though,
compares with a fixed absolute tolerance of `1e-12`. A value given with more digits than that, such as a
`clover_coeff` computed to full double precision, comes back from a stored header with a rounding error that can
exceed this tolerance. A later `checks` or `merge` job, or a second `perams` job appending to the same file list,
would then stop with `header ... does not match info in current Handler`, although the physics parameters are
identical. Rounding to 12 significant digits before the values reach quda_laph avoids this failure for every task
type.

The rounding is done by `xml_text()` in `scripts/render.py`, for every single value the XML templates write.
Values joined from a list (`lattice_extents`, `xyzt_block_extents`, `indices`, …) are written as Python prints
them, without rounding; they are integers in practice. A number in exponent notation without a decimal point, such
as `1e-9`, is a string for yaml 1.1, and is written exactly as typed.

## Warnings about ignored options

On a build that is not `develop`, some options have no effect, and the tags are left out of the XML. The script
then prints a warning on stderr while it writes the job:

- `smear_quark_field.verbosity` or `print_eigenvalues` (`perams` and `gen_perams` jobs);
- `print_coefficients` of a `perams` task without `verbosity: full`.

See [Job types](https://github.com/Tag-E/distillation_workspace/wiki/Job-types#differences-between-the-quda_laph-builds).

On a build that cannot save the LapH eigenvalues (before quda_laph commit `54bb727`, or an upstream branch), the
script warns once, `Warning: this quda_laph build cannot save the LapH eigenvalues …`, and leaves
`<LaphEigenvaluesFileName>` out of every job (in production mode it refuses instead): see
[Build variant detection](https://github.com/Tag-E/distillation_workspace/wiki/Build-variant-detection#the-eigenvalue-probe).

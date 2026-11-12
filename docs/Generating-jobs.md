# Generating jobs

`quda-laph-run/generate_jobs.py` reads a [run_details yaml](The-run_details-yaml.md) and writes, for every
(config number × job template) pair, a folder `jobs/<name>/` with the three files needed to run that job.

```bash
cd quda-laph-run
fyn run generate_jobs.py --yaml run_details/my_run.yaml --dry-run   # check only
fyn run generate_jobs.py --yaml run_details/my_run.yaml             # write the jobs
```

## Options

| Option | Effect |
| --- | --- |
| `--yaml FILE` | The yaml to use. Without it, the only `*.yaml` in `run_details/` other than `example.yaml` is used. |
| `--overwrite` | Do not ask before overwriting an existing `jobs/<name>/` folder. |
| `--dry-run` | Do every check and render every file, list the jobs that would be generated, the folders that would be created and the existing job folders that would need `--overwrite`, and write or create nothing. |
| `--cfg N` | Use only config number `N`, instead of the yaml's `paths.cfg`/`paths.cfg_range`. |
| `--cfg-range MIN MAX STEP` | Use `range(MIN, MAX, STEP)` instead (`MAX` exclusive). Not together with `--cfg`. |
| `--variant develop` or `--variant ccmake_compat` | Assert which quda_laph build layout is installed, instead of detecting it from the binary: see [Build variant detection](Build-variant-detection.md#overriding-the-detection). |
| `-h`, `--help` | Print the usage. |

## What it does, in order

1. **Finds the quda_laph executable**, `quda-laph-build/install/quda_laph/bin/quda_laph`, and stops with
   `quda_laph is not built yet` if it is missing. This happens first, so even `--dry-run` needs a built quda_laph.
2. **Finds out which quda_laph build is installed** (`develop`, `ccmake_compat` or `unknown`) by probing the
   binary, or takes `--variant`. It prints `Detected quda_laph build: …` and the executable it will use.
3. **Loads and checks the yaml**, including its paths and, in production mode, the production layout (see
   [The run_details yaml](The-run_details-yaml.md#how-the-yaml-is-checked)).
4. **Resolves the config numbers**, from the yaml or from `--cfg`/`--cfg-range`, and prints them. It also prints
   the generation time, i.e. the values of `{date}` and `{timestamp}` for the whole batch, and whether
   [production mode](The-run_details-yaml.md#production-mode) and [testing mode](The-run_details-yaml.md#testing-mode)
   are on (`Testing mode: on` comes with a warning that the output files may not hold the full set). If a path
   uses `{userid}` and `cluster.userid` is not your login name, it warns.
5. **Checks that the build can run every job type** in the yaml: `checks` and `merge` need `develop`,
   `gen_perams` needs the `LAPH_GENER_PERAMBULATORS` task, in its version from quda_laph commit `5a27c74` on (see
   [Build variant detection](Build-variant-detection.md#the-gen_perams-probes)). Each type is checked once.
6. **Fills in the placeholders** of every path, for every (config number, job), and **checks that every absolute
   gauge configuration exists**. A missing one stops it, with the list of the missing files.
7. **Looks for existing job folders.** For each `jobs/<name>/` that exists, it asks
   `Overwrite it and continue? [y/N]`; any answer but `y` stops it, before anything is written. With
   `--overwrite`, it does not ask; with `--dry-run`, it lists them.
8. **Renders every file** of every job (below), in memory.
9. **Creates the folders** the jobs write into: `paths.output_dir`, and the folder of every absolute path a job
   writes to, printing `Created folder …` for each (see
   [Absolute and relative paths](The-run_details-yaml.md#absolute-and-relative-paths)). It warns about missing
   folders that a job only reads from. With `--dry-run`, it prints `Dry run: would create folder …` instead, and
   stops here.
10. **Writes the files** of every job, and prints the command to submit each job and the `run_jobs.py` command to
    submit them all.

Steps 1 to 8 write nothing: a mistake anywhere in the yaml, a missing gauge configuration, a job type the build
cannot run or a value the XML cannot hold never leaves a half-generated batch or stray folders behind.

The script reads from the terminal at step 7. Without a terminal (e.g. in a batch script), pass `--overwrite`.
`--overwrite` replaces the three files in the folder but does not delete the folder first.

## Names of the generated files

`<name>` is `<job name>_cfg<NNNN>`, where the job name is the job's `name` key, or its `type` when it has none.
The config number is zero-padded to at least 4 digits, so that `1`, `10`, `100` and `2000` sort together
(`perams_cfg0001`, …, `perams_cfg2000`). The `{cfg}` placeholders of the yaml and the XML's `<ConfigNumber>`
stay unpadded, like the names of the real `.lime` files (see
[Placeholders in paths](The-run_details-yaml.md#placeholders-in-paths)).

| File | Content | Template |
| --- | --- | --- |
| `jobs/<name>/in_params_<type>_cfg<NNNN>.xml` | the quda_laph input | `input_file.xml.jinja` |
| `jobs/<name>/in_job_<name>.sh` | the SLURM batch script | `slurm_job.sh.jinja` |
| `jobs/<name>/submit_job.sh` | copies both into the run directory and submits them | `submit_job.sh.jinja` |

The `in_` prefix keeps the two generated inputs together and easy to spot next to the physics output in the
run directory. Note that the XML is named after the job's **type**, not its name, which matters when a config has
two jobs of the same type (see [Job types](Job-types.md#several-jobs-for-the-same-config)).

[Templates](Templates.md) explains how each file is built from its template.

## The generated files

**The input XML** is a `<QudaLaph>` document with `<EchoXML/>` (quda_laph copies the input into its log),
`<LatticeLayoutInfo>`, `<QudaInfo>`, the root `<Verbosity>`, and then the tasks of the job type (see
[Job types](Job-types.md#overview)). It is parsed and re-indented before it is written, so it is always
well-formed XML. Every path in it has its placeholders filled in.

**The SLURM script** has:

- `#SBATCH` lines for the job name, time limit, partition, account, nodes, GPUs per node, the run directory as
  working directory (`--chdir`) and SLURM's output file `<run dir>/<name>.out`, plus the mail lines if
  `cluster.mail_user` is set;
- `source quda-laph-build/aux_scripts/config.sh` (the modules and environment of the build);
- the set-up of the [run log](Run-logs.md);
- the exported `QUDA_ENABLE_*`, `CUDA_VISIBLE_DEVICES` and thread-count variables;
- optionally, the [GPU monitor](Run-logs.md#gpu-monitor);
- `srun -n <nodes × gpus_per_node> quda_laph -i <input XML> -npartitions X Y Z T`, with quda_laph's output in
  `<run dir>/<name>.log`.

It runs this repository's own `quda-laph-build/install/quda_laph/bin/quda_laph`, with absolute paths throughout.
Do not `sbatch` it from `jobs/`: it expects its input XML next to it in the run directory, where `submit_job.sh`
puts it.

**`submit_job.sh`** is described on [Submitting jobs](Submitting-jobs.md#what-submit_jobsh-does).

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

See [Job types](Job-types.md#differences-between-the-quda_laph-builds).

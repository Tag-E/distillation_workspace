# Running quda_laph jobs

`quda-laph-run/` turns one yaml file into ready-to-submit quda_laph jobs, and submits them. Account names,
ensemble parameters and data paths, which should not be committed to GitHub, then live in one git-ignored yaml
instead of in hand-edited XML inputs and shell scripts.

## The workflow

```text
run_details/my_run.yaml
        │  fyn run generate_jobs.py --yaml run_details/my_run.yaml
        ▼
jobs/<name>/                          one folder per (config number × job), each with:
    in_params_<type>_cfg<NNNN>.xml        the quda_laph input
    in_job_<name>.sh                      the SLURM script
    submit_job.sh                         copies both to the run directory, then runs sbatch
        │  fyn run run_jobs.py --yaml run_details/my_run.yaml   (or: bash jobs/<name>/submit_job.sh)
        ▼
<output_dir>/cfg<NNNN>/               the run directory on scratch: inputs, <name>.out, <name>.log,
                                      and quda_laph's output files
run_logs/time_<ts>_jobid_<id>.log     the run log of the job
```

1. **Describe the jobs** in a yaml file: [The run_details yaml](The-run_details-yaml.md), with the job types in
   [Job types](Job-types.md) and [Generalized perambulators](Generalized-perambulators.md).
2. **Generate them**: [Generating jobs](Generating-jobs.md).
3. **Submit them**: [Submitting jobs](Submitting-jobs.md). Every submitted job gets a [run log](Run-logs.md).

`generate_jobs.py` needs quda_laph to be built (see [Building quda_laph](Building-quda_laph.md)): it reads the
installed binary to find out which job types it can run (see [Build variant detection](Build-variant-detection.md))
and stops with `quda_laph is not built yet` otherwise. `run_jobs.py` only submits what was generated, and does
not look at the build again.

## What is in `quda-laph-run/`

| Path | Content | In git |
| --- | --- | --- |
| `generate_jobs.py` | reads a yaml, writes `jobs/<name>/` | yes |
| `run_jobs.py` | submits every job generated for a yaml | yes |
| `scripts/schema.py` | loading and validation of the yaml, names of the generated files | yes |
| `scripts/render.py` | fills the templates | yes |
| `scripts/repo_paths.py` | finds the repository and the quda_laph binary, and probes the binary | yes |
| `scripts/run_log.py`, `scripts/run_log.sh` | the run logs, at submission and on the compute node | yes |
| `jinja_templates/` | the templates of every generated file (see [Templates](Templates.md)) | yes |
| `tests/` | regression tests (see [Testing](Testing.md)) | yes |
| `run_details/example.yaml` | the documented example; copy it, don't edit it | yes |
| `run_details/*.yaml` | your own yaml files | no |
| `jobs/` | the generated job folders | no |
| `run_logs/` | the run logs | no |

## Python and fyn

Both scripts are plain Python (≥ 3.9) and need two packages: `pyyaml`, to read the yaml, and `jinja2`, to fill
the [templates](Templates.md). Instead of a hand-made virtual environment, they declare these at their top in a
[PEP 723](https://peps.python.org/pep-0723/) block:

```python
# /// script
# requires-python = ">=3.9"
# dependencies = [
#     "pyyaml",
#     "jinja2",
# ]
# ///
```

[fyn](https://github.com/duriantaco/fyn), a community fork of [uv](https://docs.astral.sh/uv/), reads this block:
`fyn run <script>.py` installs `pyyaml` and `jinja2` into a cached, isolated environment and runs the script in
it, with no setup step.

### Installing fyn

JURECA has no `fyn` module, so install it once on the login node:

```bash
python3 -m pip install --user fyn      # "ml Python" first if python3 -m pip is not available
```

PyPI ships fyn as a prebuilt binary, so nothing is compiled. pip puts the `fyn` executable in `~/.local/bin`
(strictly, `$(python3 -m site --user-base)/bin`), which is not necessarily on your `PATH` on JURECA. If `fyn`
then fails with `fyn: command not found`, add that directory to your `PATH` once, in `~/.bashrc`, so that every
new shell finds it:

```bash
echo 'export PATH="$HOME/.local/bin:$PATH"' >> ~/.bashrc
source ~/.bashrc
```

Alternatively, `python3 -m fyn run <script>.py` finds the binary without any change of `PATH`, as long as
`python3` is the interpreter you installed fyn with (the same `ml Python` state). Upgrade later with
`python3 -m pip install --user --upgrade fyn`. fyn honours the same `UV_*` environment variables as uv (e.g.
`UV_CACHE_DIR`), but keeps its own cache in `~/.cache/fyn` by default.

### Without fyn

**Using fyn is strongly advised.** If you cannot use it:

- **uv** works the same way, because the block is the PEP 723 standard and nothing fyn-specific:
  `uv run <script>.py`.
- **A plain `python3`** works if `pyyaml` and `jinja2` are importable in it: `./generate_jobs.py …` and
  `./run_jobs.py …`. Any `jinja2` from 2.11 on works; the templates are tested with 2.11 and 3.x.

The rest of these pages write `fyn run`; any of the three works.

### Where to run the scripts

The examples assume that the current directory is `quda-laph-run/`. The scripts themselves find their files from
their own location, so they also work from elsewhere. Two exceptions: a relative `--yaml` path is read from the
current directory, and so is a relative `paths.output_dir` in the yaml, so prefer absolute paths for the latter
(e.g. `{homefolder}/runs`).

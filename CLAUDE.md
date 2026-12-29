# CLAUDE.md

This file gives guidance to Claude Code (claude.ai/code) when working in this repository. The repository is
**public**: never write personal data into this file or into any other tracked file (see "Working rules", 7).

## What this repository is

distillation_workspace builds [QUDA](https://github.com/lattice/quda) and quda_laph on JURECA, the GPU cluster of the
Jülich Supercomputing Centre (NVIDIA A100, `sm_80`, the `Stages/2026` modules), with one script each. It also runs
quda_laph's distillation (LapH) workflow there. From one yaml file, the tools of `quda-laph-run/`:

- write every job's input XML and SLURM script, and submit the jobs;
- keep a run log of each job;
- check the HDF5 files quda_laph writes, at the end of each job, and record those of production runs;
- merge the results of production runs into one HDF5 file per kind and config on project storage, and delete their
  scratch copies on request;
- plot a quick-look pion correlator.

It is written in bash, Python and Jinja templates. Licence: GPL-3.0-or-later.

- quda_laph is not part of this repository. The build fetches it, or copies a local checkout (`--repo-path`). It is
  never vendored (rule 8).
- The only supported quda_laph is the user's fork [Tag-E/quda_laph](https://github.com/Tag-E/quda_laph), branch
  `gen-peramb`: generalized perambulators, saved LapH eigenvalues, momenta of the current, and all output in HDF5.
  `quda-laph-build/aux_scripts/versions.sh` pins it: the repository, the branch, the known-good commit (2dee0d7, the
  default of `--commit`) and the oldest accepted commit, 5deb7e3. `build-quda-laph.sh` refuses an older source and
  `generate_jobs.py` an older binary, both by the literal `default_ins_times` (`QUDA_LAPH_MIN_VERSION_LITERAL`,
  `repo_paths.MIN_VERSION_LITERAL`; a test keeps the two equal). During development it is built from a local
  checkout, usually a sibling folder of this one:

  ```bash
  ./quda-laph-build/build-quda-laph.sh --repo-path <quda_laph checkout> --genperamb-contract HOST
  ```

  Without `--genperamb-contract`, the default of `quda-laph-build/aux_scripts/setup_env.sh` applies: CUBLAS, which
  contracts the generalized perambulators on the GPU. The fork has its own CLAUDE.md, whose rules apply when working
  there. A new known-good commit must be pushed to the fork before `--commit known-good` can fetch it.
- The upstream branches `develop` and `ccmake_compat` of cosmon-collaboration/quda_laph are no longer supported:
  workspace commit 5f70b9d is the last one with their build layouts, the branch and fork options of the quda_laph
  build, and the schema-variant detection with its override option; commit 6816368 the last one with `convert_to_h5.py`, which converts
  their binary IOMap output.

## Layout

| Path | Contents |
| --- | --- |
| `common/lib.sh` | the helpers shared by the build scripts: fetch (`clone_ref`), copy (`copy_local_repo`), the guard against an earlier build (`guard_existing_build`), the build configuration log (`init_compile_log`, `run_logged`, …) |
| `quda-build/`, `quda-laph-build/` | one package each: `build-*.sh`, `clean-*.sh`, and `aux_scripts/` with `config.sh` (directory layout), `setup_env.sh` (modules, compilers, CMake flags) and `versions.sh` (allow-listed remotes, branches, known-good commits) |
| `quda-laph-run/` | the job tools `generate_jobs.py`, `run_jobs.py`, `check_h5_files.py`, `analyze_perambulators.py`, `compare_jobs.py`, `clean_devel_data.py`, `production_runs.py`, `merge_production.py` and `cleanup_production.py`; their modules in `scripts/` (those of `compare_jobs.py` in the package `scripts/comparison/`); the templates of every generated file in `jinja_templates/`; the example yamls `run_details/example.yaml` (everything in one yaml), `example_compute_eigvec.yaml` and `example_compute_genper.yaml` (the two jobs of production; `schema.EXAMPLE_YAMLS`, each with its `!` line in `.gitignore`) |
| `wiki/` | the documentation: the pages of the GitHub wiki |
| `tests/` | the tests, laid out like the repository: `tests/test_wiki.py`; `tests/quda_laph_run/` (with fixtures and golden files) for `quda-laph-run/`; `tests/quda_build/` and `tests/quda_laph_build/` for the options of the clean scripts, `tests/common/` for `guard_existing_build` of `common/lib.sh` (the build scripts themselves are not tested) |
| root | `run_checks.sh`, `setup_test_venv.sh`, `requirements-dev.txt`, `pytest.ini`, `ruff.toml`, `CITATION.cff`, and `.github/` (workflows, contributing guide, security policy, templates) |

- `.gitignore` starts with `/*` and then lists what is tracked. A new top-level file or folder, or a new kind of
  file in a package, needs its own `!` line, otherwise git ignores it without a word. Check with
  `git check-ignore -v <path>`.
- Generated and git-ignored:
  - in the build packages: `source/`, `build/`, `install/`, `compile.log` and `compile_logs/`;
  - in `quda-laph-run/`: `jobs/`, `run_logs/`, `run_analysis/`, `devel_data/`, `production_data.csv`, `production_runs.csv` and `merged_data.csv`;
  - at the root: `.venv/` and the caches;
  - everywhere: the user's own `run_details/*.yaml`.
- The job tools run with `fyn run <script>`, which reads the PEP 723 block at the top of each script, or with a
  plain `python3` that has the packages. They support **Python 3.9** (JURECA's system python3; `ruff.toml` targets
  it, and CI runs 3.9 and 3.12). So: no `match`, no `X | None` (use `typing.Optional`), and nothing else newer.
  There is deliberately no pyproject.toml; `.gitignore` says why.

## The job pipeline in a nutshell

`generate_jobs.py`, then `run_jobs.py`, then the job on the cluster:

1. `scripts/repo_paths.py` finds the installed binary (`require_quda_laph_built`) and probes it: whether it is
   quda_laph 5deb7e3 or later (`require_supported_build`), and whether its QUDA lacks the exponentiated clover term
   (`refuses_exponential_clover`).
2. `scripts/schema.py` loads and validates the yaml (`validate_config`), checking every rule quda_laph would
   enforce before anything is written. The job types are `eigvecs`, `perams` and `gen_perams` (`JOB_TYPES`); whether
   a job runs the smearing tasks is decided in one place, `path_policy.runs_smearing()` (`run_smearing: false` for
   job 2 of the two jobs per config of production).
3. `scripts/path_policy.py` fills in the placeholders of every path (`resolve_job`, `PLACEHOLDERS`,
   `PRODUCTION_LAYOUT`), except `{tsrc}`/`{tsnk}`, which quda_laph fills in (`UNIT_PLACEHOLDERS`).
4. `scripts/h5_manifest.py` lists the HDF5 files each job writes, named as quda_laph names them (`build_manifest`,
   `path_policy.h5_file_name`).
5. `scripts/render.py` renders the input XML, the SLURM script and the submit script of every job in memory, from
   `jinja_templates/`. `--dry-run` stops here.
6. The files are written where the yaml says (by default under `paths.homefolder`), and linked from
   `jobs/<name>_timestamp<timestamp>/`. A development run (`production: false`) is first recorded in `devel_data/`,
   for `clean_devel_data.py`.
7. `run_jobs.py` runs each job's submit script, which submits the job and starts its run log. `scripts/run_log.sh`
   continues the log on the compute node.
8. At the end of every job, `scripts/h5_check.sh` runs `check_h5_files.py`
   (`scripts/h5_check.py`), which checks every file of the manifest (exists, layout, complete). For a `perams` or
   `gen_perams` job it also reads the quda_laph log for solves above the requested tolerance (`scripts/solver_log.py`,
   the `Solves     :` line): a warning only, which changes no exit code (`check_h5_files.py solves` does the same by
   hand, e.g. for every production run before a merge). A production job then
   records its files in `production_data.csv` (`scripts/production_data.py`). Jobs generated by workspace commit
   6816368 or earlier call `scripts/h5_conversion.sh`, now a compatibility layer that only reports.
   A production job also records itself in `production_runs.csv` (`scripts/production_runs.py`): `submitted` from
   its submit script, `success`/`failure` from the EXIT trap of `scripts/run_log.sh` (`PRODUCTION_RUNS_SCRIPT`,
   set by the SLURM script of production jobs only). `run_jobs.py` deletes the files of the failures before it
   submits production jobs (`production_runs.clean()`, after `update()` from sacct); HDF5 files are never deleted,
   because a rerun completes a partial file.
9. With `run_jobs.py --analyze`, `scripts/peram_analysis.sh` runs `analyze_perambulators.py` at the end of a
   `perams` or `gen_perams` job (an `eigvecs` job writes no perambulators).
10. After two runs of the same job, `compare_jobs.py` (`scripts/comparison/`) compares them, by hand, into
    `run_analysis/comparison_<job id A>_<job id B>/`.
11. By hand, `merge_production.py` (`scripts/merge.py`, `scripts/merge_layout.py`) merges the complete HDF5 files
    of successful production runs into one file per kind and config on project (`/p/scratch/` → `/p/project1/`),
    with `/metaData` and `/provenance`, records them in `merged_data.csv` (`scripts/merged_data.py`) and marks them
    `merged`; `cleanup_production.py` (`scripts/production_cleanup.py`) deletes the scratch copies later.

## Where the workspace mirrors quda_laph

The two repositories are coupled through quda_laph's build, its input XML and its output, not through git. The
workspace re-implements these in bash and Python, from reading the C++:

| What | Where |
| --- | --- |
| the build: the CMake project `source/CMakeLists.txt`, which must contain `set(CMAKE_CXX_STANDARD 20)` (since quda_laph 5abd064) and the `GENPERAMB_CONTRACT` option (since 305cc6c), both found with grep; the minimum version, the literal `default_ins_times` (5deb7e3) somewhere in `source/`; `HAVE_CLOVER_EXPONENTIAL` read from `CMakeCache.txt` into the build log | `quda-laph-build/build-quda-laph.sh`, `quda-laph-build/aux_scripts/versions.sh` |
| the binary: the minimum version, recognised by the first 16 bytes of the literal `default_ins_times`, and a build without the exponentiated clover term by a piece of its error message (`needs a QUDA with the exponentiated clover term`) | `scripts/repo_paths.py` |
| the input: the tasks and tags of each job type, defaults and range checks, the Dirac-matrix indices (`DEFAULT_INSERTION_GAMMAS`), the momenta of the current, floats with 12 significant digits like quda_laph's `precision(12)` | `scripts/schema.py`, `jinja_templates/`, `scripts/render.py`, `scripts/h5_manifest.py` |
| the log: the lines of quda_laph and QUDA that the comparison reads (the printed eigenvalues, `GCR: Convergence`, `TRLM`, the mean plaquettes, the task times, the tune-cache saves) | `scripts/comparison/logs.py` |
| the log: quda_laph's residual lines (` Residual for src %d = %g`, ` Residual = %g`) and the `Inverter Info:` block before them, whose `<InverterInfo>` XML has the requested `<Tolerance>` as a direct child (a multigrid deflation has its own, deeper down); quda_laph saves a solution whatever its residual when the solve stayed below `<MaxIterations>` | `scripts/solver_log.py` |
| the output: the names of the HDF5 files (`LaphH5Layout::fileName`: `{tsrc}`/`{tsnk}` replaced or `_tsrc<t>` appended, `.h5` appended), which files each job writes, their data sets, shapes, attributes and layout versions (`LaphH5Layout::layoutVersion`), which jobs may share a file (one set of insertion times and Dirac matrices per generalized pair) | `scripts/path_policy.py`, `scripts/h5_manifest.py`, `scripts/h5_check.py`, `scripts/schema.py` |
| the identity of a write: every write of a file replaces it whole (a temporary file renamed into place) with new attributes `written_at`, `slurm_job_id` and `complete` (`LaphH5Layout::writeCompleteness`, `writeCommonAttributes`), and allocates its data sets in full (a partial file has the size of a complete one); the merge and the cleanup compare these attributes with the record | `scripts/production_data.py` (`write_of`, `write_mismatch`), `scripts/merge.py`, `scripts/production_cleanup.py` |

- A quda_laph change to any of these needs the matching change here. **The two sides are pushed together.**
- A session in the quda_laph checkout leaves an untracked note `NOTE_quda_laph_<topic>.txt` at this root, saying
  what has to change here. Untracked root files are ignored by `.gitignore`. Work through the note, tell the user,
  and delete it once everything in it is done.
- The other way round: a workspace change that needs a new quda_laph feature lands with or after the quda_laph
  commit that provides it. Name that commit in the message, on the wiki, and in the error of a build that lacks the
  feature, as the existing probes do ("commit 54bb727 or later").
- The fork's sources sit in tier folders (`source/tier1_infrastructure/` to `source/tier6_tasks/`, since quda_laph
  a6775f1). Bare file names such as `perambulator_handler.cc` are fine in comments.

## Cross-file invariants (easy to break)

- **Jobs already in the queue run today's code.** When they start, generated jobs source
  `quda-laph-build/aux_scripts/config.sh`, which makes `setup_env.sh` the job's runtime environment. They also
  source the helpers in `quda-laph-run/scripts/` (old jobs `scripts/h5_conversion.sh`, kept as a compatibility
  layer), and the analysis reads manifests of older versions (`READABLE_MANIFEST_VERSIONS`). Keep old submit scripts
  and old manifests working.
- **The run log is parsed.**
  - Other code reads its labels, such as `This file   :`, `Manifest   :` and `SLURM_SCRIPT_LABELS` in
    `scripts/devel_data.py`, and `Run log: … (job id …)`, `Input XML (input_xml_file)` and `Status    :` in
    `scripts/job_lookup.py`.
  - `copy_run_log()` in `jinja_templates/submit_job.sh.jinja` and `_run_log_copy()` in `scripts/run_log.sh` are the
    same function: keep them alike.
- **Version numbers.**
  - `EXPECTED_LAYOUT_VERSION` in `scripts/h5_check.py` mirrors quda_laph's `LaphH5Layout::layoutVersion`, per kind
    of file: a change there needs the same change here.
  - `MANIFEST_VERSION` (4) in `scripts/h5_manifest.py` goes up when the manifest gains a field; the check reads the
    current version only, the analysis every version of `READABLE_MANIFEST_VERSIONS`.
  - `FORMAT_VERSION` (2) of `scripts/production_data.py` goes up when the columns of the record change; a log of
    another format is never appended to. The same for `FORMAT_VERSION` (1) of `scripts/production_runs.py` and of
    `scripts/merged_data.py`.
- **Duplicated on purpose, kept equal by tests.**
  - `PRODUCTION_LAYOUT` of `scripts/path_policy.py`, the top comment of `run_details/example.yaml`, and
    `wiki/The-run_details-yaml.md`.
  - `SECTION_KEYS` of `compare_jobs.py` (so that its `--help` and `--list` work without numpy) and of
    `scripts/comparison/driver.py`.
- **Imports.**
  - `path_policy`, `repo_paths`, `devel_data`, `production_data`, `production_runs`, `merge_layout`, `merged_data`,
    `production_cleanup`, `h5_manifest`, `job_lookup` and `solver_log` import only the
    standard library. This lets `clean_devel_data.py`, and the HDF5 check on the compute nodes, run without pyyaml or
    jinja2, and `check_h5_files.py solves` without numpy or h5py.
  - The job lookup (`scripts/job_lookup.py`) and the γ5 arithmetic (`scripts/perambulator_math.py`) are shared by the
    analysis tools: change them there, not in a copy.
  - h5py is imported lazily (`h5_check._import_h5py`).
- **The build log.** In `common/lib.sh`, the build log's EXIT trap (`finalize_compile_log`) must never call `exit`.
  The order of the calls from a build script is written in the file's header.
- **The templates.** They get their paths already filled in, and a test refuses `.format(` in them. The golden files
  pin every byte they write.

## Build and checks

- **`./run_checks.sh` runs every check** in the test venv `.venv/`, and sets the venv up first when needed. The
  checks are:
  - `tests`: pytest on `tests/`;
  - `ruff`: the Python linter;
  - `format`: `ruff format --check`;
  - `shellcheck`: every tracked `*.sh`.

  Name some of them to run only those, e.g. `./run_checks.sh tests`. The tools are pinned in
  `requirements-dev.txt`, and CI runs the same script on Python 3.9 and 3.12 (`.github/workflows/checks.yml`).
- **It passes on `main`, locally and in CI, so any failure is caused by the change at hand.** Nothing is skipped in
  the test venv (the tests that need numpy, h5py or matplotlib are skipped only without them).
- One file or test: `.venv/bin/python -m pytest tests/quda_laph_run/test_schema.py -k <name>`.
- **Golden files.** `tests/quda_laph_run/test_render.py` compares every generated file, byte for byte, with
  `tests/quda_laph_run/golden/`. After an *intended* change of a template, or of what `generate_jobs.py` writes,
  run:

  ```bash
  python3 tests/quda_laph_run/test_render.py --update
  git diff tests/quda_laph_run/golden/
  ```

  Then go through the diff with the user. Never update golden files to silence a failure.
- **What only runs on JURECA, and only the user can run:**
  - the build scripts. They load modules (from `config.sh`) before parsing their options, so even `--help` needs
    JURECA. Locally, `bash -n <script>` and shellcheck are the checks;
  - anything that needs the installed quda_laph, SLURM or the GPUs: `generate_jobs.py` (it refuses to run without
    the binary; the tests use a fake install), the jobs, and the check of real HDF5 output.

  Say which runs a change needs: e.g. a build in HOST and CUBLAS mode, `generate_jobs.py --dry-run` on a yaml, or
  one small job compared with an earlier one.

## The wiki: where to look for what

The documentation is the [wiki](https://github.com/Tag-E/distillation_workspace/wiki). Its pages are the Markdown
files of `wiki/`, which `.github/workflows/wiki.yml` publishes at every push to `main` that changes them. Edit
`wiki/`, never the GitHub wiki.

| Looking for… | Page |
| --- | --- |
| the overview, and the list of pages | `wiki/Home.md` |
| a first build and a first job | `wiki/Getting-started.md` |
| the build scripts: options, layouts, branches, forks, logs | `wiki/Building-QUDA.md`, `wiki/Building-quda_laph.md`, `wiki/Choosing-a-branch-commit-or-fork.md`, `wiki/Build-configuration-logs.md` |
| modules, compilers, GPU architecture, allow-lists | `wiki/Configuring-the-build-scripts.md` |
| every key of the yaml, the placeholders, production and testing mode | `wiki/The-run_details-yaml.md` |
| the job types, and the generalized perambulators | `wiki/Job-types.md`, `wiki/Generalized-perambulators.md` |
| generating and submitting jobs, the run logs | `wiki/Generating-jobs.md`, `wiki/Submitting-jobs.md`, `wiki/Run-logs.md` |
| the HDF5 files quda_laph writes, their names and conventions, the check at the end of a job, the production record | `wiki/HDF5-files.md` |
| the merge of production data onto project, its metadata and provenance, the cleanup of scratch | `wiki/Merging-production-data.md` |
| the perambulator analysis, and the comparison of two runs of the same job | `wiki/Perambulator-analysis.md`, `wiki/Comparing-jobs.md` |
| the probes of the installed binary | `wiki/Build-variant-detection.md` |
| the templates; the tests, the golden files and the linters | `wiki/Templates.md`, `wiki/Testing.md` |
| quda_laph's branches and their layouts | `wiki/quda_laph-branches.md` |
| an error message | `wiki/Troubleshooting.md` |
| quda_laph itself: its tasks, tags and file formats | the [fork's wiki](https://github.com/Tag-E/quda_laph/wiki) (the `wiki/` folder of the quda_laph checkout) |

The conventions are in `.github/CONTRIBUTING.md` ("Documentation (wiki)"). `tests/test_wiki.py` checks them, in
this file too:

- The file name is the page name, and a page has no `# Title` line.
- A new page goes into `wiki/_Sidebar.md`, into the page list of `wiki/Home.md`, and into the documentation table of
  the README.
- Links use full addresses:
  - wiki pages: `https://github.com/Tag-E/distillation_workspace/wiki/Page-Name#section`;
  - files: `https://github.com/Tag-E/distillation_workspace/blob/main/<path>`;
  - README sections: `https://github.com/Tag-E/distillation_workspace#section`.
- `[[` is written only in code.
- Inline math is written `` $`{...}`$ ``, and display math in a math code block outside lists and quotes.
- Code, comments and messages cite pages as `wiki/<Page>.md#section`.
- The paths and script options named in the pages must exist.

## Working rules (every session)

1. **Check the request before doing it.** Is it correct against the code, and against the physics and the maths
   where they matter (e.g. the conventions of the HDF5 files)? Does it make sense? Is it good practice in a
   professional project? If not, say so, and propose the alternative, before implementing anything. Do this in
   every session, also for requests that sound routine.
2. **Explore before a big change.**
   - Before changing more than a line or two, read the code involved, the code that calls it, its tests and its
     wiki page.
   - For a change across several files or packages, explore first, then agree a plan with the user.
   - Grep for how the code already does a thing before writing a new helper.
3. **Double-check the user's statements and every change.**
   - Verify assumptions in the code, not from memory, and not from the notes: they can be out of date.
   - Review the full diff and run `./run_checks.sh`. Sanity-check the results: read the generated files and the
     golden diffs, not only the verdict of the tests.
   - State plainly what was tested and what could not be (anything that needs JURECA).
4. **Document everything.** The reader may know neither bash, Jinja, SLURM, HDF5 nor the physics.
   - Every file starts with a comment block (a docstring in Python) that says what it does. An entry script also
     says how to use it, and its `--help` prints the usage.
   - Every function has a docstring (Python) or a comment block (bash).
   - Inline comments say what a call does and why it is needed, not what the line already says.
   - A line that breaks a linter rule on purpose carries the suppression with its reason: `# noqa: <rule>`,
     `# fmt: skip` or `# shellcheck disable=SC<code>`.
   - Keep the existing style: the `# ----` section banners, lines of at most 120 characters, and error messages that
     point to `wiki/<Page>.md#section`.
5. **Use the code's own tools.**
   - In bash:
     - the helpers of `common/lib.sh`;
     - `set -euo pipefail`;
     - quoted variables, and arrays for argument lists.
   - In Python:
     - the modules of `quda-laph-run/scripts/`: paths through `path_policy`, yaml rules in `schema`, rendering in
       `render`;
     - `typing.Optional`, not `X | None`, which needs Python 3.10;
     - plain `print`, with warnings as `Warning: …` on stderr;
     - yaml errors through the `_fail()` of `scripts/schema.py`;
     - one exception class per module, such as `PathPolicyError` or `CheckError`.
   - In tests: `unittest`, with the fakes that already exist (the HDF5 files of `write_unit()` in
     `tests/quda_laph_run/test_h5_check.py`, fake binaries, and fake `sbatch`, `srun` and `sacct`).
6. **Git.**
   - Never commit, push, tag, open pull requests or issues, or create repositories, unless the user explicitly asks
     for it. Instead, prepare the change and give the user a commit message: a short title line, an empty line,
     then one bullet (`-`) per update. Start the title with `IMPORTANT UPDATE:` only when the user flags the change
     as important.
   - Never add a `Co-Authored-By` line or any other trailer. How a message mentions AI assistance is the user's
     choice.
   - Never mix moves, reformatting and code changes in one commit: `git log --follow` and `git blame` must stay
     readable.
   - `main` is protected: no force push, no deletion, linear history. A refused push means `git pull --rebase`.
     Never plan a history rewrite.
   - The history was rewritten once, before the repository went public, so workspace SHAs quoted in older notes
     may be old ones. quda_laph SHAs are stable, since the fork keeps upstream's history.
7. **No sensitive information: this repository is public.** A pushed commit stays public even after deletion, and a
   pushed secret must be revoked.
   - Never write any of these into code, comments, docs, test data or commit messages:
     - home, scratch or project paths of real machines (paths with placeholders, such as
       `/p/scratch/{account}/{userid}`, are fine);
     - account (budget) names, user names, e-mail addresses, host names;
     - tokens, keys, passwords.
   - Real values belong only in the git-ignored `run_details/*.yaml`. Tests and examples use placeholders
     (`CHANGE_ME`, `myproj`, `doe1`, `/fake/...`).
   - Build logs and run logs record the host, the user and absolute paths: never copy from them into a tracked
     file.
   - Leave internal review or ticket IDs out of code and messages: describe the change instead.
   - Grep the diff for all of the above before handing a change over.
8. **Things not to do** (decisions of the user):
   - adding support for upstream quda_laph branches or other forks: only `gen-peramb` of Tag-E/quda_laph is built;
   - vendoring quda_laph as a submodule, a subtree or a copy: it is fetched at build time;
   - deleting the support of a feature, a job type or a build without naming, in the commit message and on the
     wiki, the last commit that has it;
   - proposing versions, tags or releases, unless asked: they are deferred.
9. **Keep everything in step, in the same commit**:
   - the wiki pages and the README;
   - the header comments and `--help` texts;
   - the tests: a new behaviour gets a test, and a changed output an intended golden diff;
   - this file, when a fact in it changes.

   `tests/test_wiki.py` catches stale paths, options and links, not stale prose.
10. **Read the local notes first.** At the start of a session, read the untracked notes at the root, if they exist:
    - `HANDOFF_FOR_CLAUDE.txt`;
    - `ROADMAP_workspace.txt`: its STATUS block first, and its twin is in the quda_laph checkout;
    - any `NOTE_quda_laph_*.txt`.

    `.gitignore` ignores them, so they are never committed. If one of them is out of date, say so.

The build packages, `quda-build/` and `quda-laph-build/`, share one layout and one set of helpers. A build
script for another external library should follow the same pattern, so it gets the same guarantees (a
reproducible commit, the build guard, the build log) without copying any logic.

## The package layout

```text
<pkg>-build/
├── build-<pkg>.sh          # fetch or copy (common/lib.sh: clone_ref / copy_local_repo),
│                           # configure, build, install
├── clean-<pkg>.sh          # remove source/, build/, install/
└── aux_scripts/
    ├── config.sh           # directory layout; sources setup_env.sh, versions.sh, common/lib.sh
    ├── setup_env.sh        # modules, compilers, cmake flags
    └── versions.sh         # allow-listed remotes, branches, known-good commits
```

## The contract

`common/lib.sh` relies on a few conventions:

- The package directory sits **directly under the root of the repository**: `config.sh` finds the helpers as
  `$(dirname "$BASE_DIR")/common/lib.sh`.
- `config.sh` exports `BASE_DIR` (the package directory), `SOURCE_DIR`, `BUILD_DIR` and `INSTALL_DIR`. The build
  log is written to `$BASE_DIR/compile.log` and `$BASE_DIR/compile_logs/`.
- The build script saves its arguments before parsing them, `ORIGINAL_ARGV=("$@")`, so that the build log can
  record the exact command line.
- The clean script accepts `--yes` (and `-y`) as its first argument: the build guard calls it that way after
  the user agreed to remove the old build.
- `config.sh` is sourced, not executed, and must not overwrite the caller's `SCRIPT_DIR` (the existing ones use
  `_config_dir` for their own location).

## The helpers in `common/lib.sh`

| Function | Arguments | What it does |
| --- | --- | --- |
| `guard_existing_build` | `<pkg> <clean-script> <dir>…` | If any of the directories exists, lists them and asks whether to run the clean script (`<clean-script> --yes`); any answer but `y` exits with status 1. |
| `clone_ref` | `<url> <ref> <dest>` | `git init`, add the remote, `git fetch --depth 1 origin <ref>`, check out `FETCH_HEAD` (a detached `HEAD`). The ref is a branch name or a full commit SHA. Prints the resolved commit. |
| `copy_local_repo` | `<src> <dest>` | Copies a local directory with `cp -a` (refusing a source that overlaps the destination), and prints the `HEAD` commit if the copy has a `.git` directory. |
| `init_compile_log` | `<pkg> <argv…>` | Opens `compile.log` and a new `compile_logs/` file, installs the `EXIT` trap that finishes them, and writes the header. |
| `log_compile` | `<text…>` | Appends a line to both log files. |
| `log_compile_section` | `<title>` | Appends a `--- <title> ---` heading. |
| `log_compile_cmd` | `<argv…>` | Appends a command, shell-quoted. |
| `run_logged` | `<argv…>` | Logs a command, then runs it (its exit status is passed through). |
| `log_compile_vars` | `<name…>` | Appends `name = value` for each variable (`<unset>` if unset). |
| `log_compile_modules` | none | Appends the output of `module list`. |
| `finalize_compile_log` | `<exit code>` | The `EXIT` trap: writes the `Result` section. Never called directly. |

[Build configuration logs](https://github.com/Tag-E/distillation_workspace/wiki/Build-configuration-logs) describes the log they produce.

## Steps

1. Copy the layout of `quda-build/` to `<pkg>-build/`, and rename the scripts.
2. Point `versions.sh` at the new repository: its remotes, branches, a known-good commit, and the defaults.
3. Adapt `setup_env.sh` (modules, compilers, flags) and the CMake configuration in `build-<pkg>.sh`.
4. Keep the order of `build-quda.sh`: read and check the options; `init_compile_log`; log the repository and the
   environment; `guard_existing_build`; `clone_ref` or `copy_local_repo`; `run_logged` around the configure,
   build and install commands.
5. **Let git see the new files.** The `.gitignore` of this repository ignores everything except what it lists
   explicitly. Add rules like those for `quda-build/`:

   ```text
   !/<pkg>-build/
   /<pkg>-build/*
   !/<pkg>-build/*.sh
   !/<pkg>-build/aux_scripts/
   /<pkg>-build/aux_scripts/*
   !/<pkg>-build/aux_scripts/*.sh
   ```

   Check with `git status` that the scripts show up, and that `source/`, `build/` and `install/` do not.
6. Document the package in `wiki/` (a new page goes into `_Sidebar.md` and the page list of `Home.md` too) and in
   the repository layout of the README.

## Why a shallow fetch, and not a submodule

The source is fetched at build time with a shallow `git fetch` of one exact branch or commit, rather than
included with `git subtree` or `git submodule`. This repository deliberately keeps only the build scripts under
version control: `source/`, `build/` and `install/` are generated, git-ignored, and recreated on demand.

- `git subtree` would put the library's whole upstream history into this repository, permanently.
- `git submodule` would move the version pin into git's internal bookkeeping, instead of a plain file
  (`versions.sh`) that anyone can read, edit and `grep`.

A parameterized shallow fetch gives the same reproducibility (an exact branch, an exact pinned commit, or a
personal fork) without either drawback.

#!/bin/bash
# Shared helper functions for the per-package build-*.sh / clean-*.sh scripts.
# Meant to be sourced, not executed.

# Refuse to build over a previous checkout/build/install; offer to clean it first.
# Usage: guard_existing_build <pkg-name> <clean-script-path> <dir>...
guard_existing_build() {
    # local: the loop variable and the answer stay inside the function (not variables of the calling script).
    local pkg=$1 clean_script=$2 d reply
    shift 2
    local existing=()
    for d in "$@"; do
        [[ -e "$d" ]] && existing+=("$d")
    done
    (( ${#existing[@]} == 0 )) && return 0

    echo "Found an existing $pkg build:"
    printf '  - %s\n' "${existing[@]}"
    # read fails at the end of the input (stdin closed, or /dev/null when the script is run by another program):
    # the answer is then empty, i.e. "no". Without `|| reply=""`, `set -e` of the build script would end it
    # here without a word.
    read -rp "Run $(basename "$clean_script") to remove it and continue? [y/N] " reply || reply=""
    if [[ "$reply" =~ ^[Yy]$ ]]; then
        "$clean_script" --yes
    else
        echo "Aborting. Run $clean_script manually, then re-run this script." >&2
        exit 1
    fi
}

# Shallow-fetch a single ref (branch name OR full commit SHA) and check it out.
# Works uniformly for both cases: GitHub allows shallow-fetching an arbitrary
# reachable commit, not just branch tips, so no separate "pinned commit" path
# is needed and the checkout always stays --depth 1.
# Usage: clone_ref <repo-url> <ref> <dest-dir>
clone_ref() {
    local repo_url=$1 ref=$2 dest=$3
    mkdir -p "$dest"
    git -C "$dest" init -q
    git -C "$dest" remote add origin "$repo_url"
    git -C "$dest" fetch --depth 1 origin "$ref"
    git -C "$dest" checkout -q FETCH_HEAD
    echo "Checked out $repo_url @ $ref ($(git -C "$dest" rev-parse HEAD))"
}

# Copy a local working tree into place instead of cloning one over the network -
# the --repo-path alternative to clone_ref, for machines with no/restricted outbound
# internet access, or a private repo whose SSH auth a firewall blocks outright.
# Always a real copy (cp -a), never a symlink: some packages patch the checked-out
# tree in place during configure (e.g. quda_laph's CMAKE_CXX_STANDARD bump), and a
# symlink would let that mutate the caller's own original working tree. .git is
# preserved if present, so provenance (resolved commit) can still be logged.
# Usage: copy_local_repo <src-dir> <dest-dir>
copy_local_repo() {
    local src=${1%/} dest=$2

    if [[ ! -d "$src" ]]; then
        echo "--repo-path '$src' is not a directory" >&2
        exit 1
    fi

    local src_abs dest_parent_abs dest_abs
    src_abs="$(cd -- "$src" &> /dev/null && pwd)"
    mkdir -p "$(dirname -- "$dest")"
    dest_parent_abs="$(cd -- "$(dirname -- "$dest")" &> /dev/null && pwd)"
    dest_abs="$dest_parent_abs/$(basename -- "$dest")"
    if [[ "$dest_abs" == "$src_abs" || "$dest_abs" == "$src_abs"/* || "$src_abs" == "$dest_abs"/* ]]; then
        echo "--repo-path '$src' overlaps the destination ($dest) - refusing to copy onto itself" >&2
        exit 1
    fi

    rm -rf "$dest"
    cp -a "$src" "$dest"

    if [[ -d "$dest/.git" ]]; then
        echo "Copied $src -> $dest ($(git -C "$dest" rev-parse HEAD))"
    else
        echo "Copied $src -> $dest (no .git directory found - not a git checkout)"
    fi
}

# ---------------------------------------------------------------------------
# Build-configuration logging (metadata only - never actual compiler/linker
# stdout/stderr, which can run into the hundreds of MB). Writes to two
# places at once, always kept identical via tee:
#   $BASE_DIR/compile.log                         - overwritten every run
#   $BASE_DIR/compile_logs/compile_<ts>_<pid>.log  - one new file per run,
#                                                     never overwritten/pruned
# Lives at $BASE_DIR (the package directory itself, e.g. quda-build/), NOT
# under $BUILD_DIR - clean-*.sh wipes $SOURCE_DIR/$BUILD_DIR/$INSTALL_DIR/
# $RESOURCE_DIR but never $BASE_DIR itself, so the log archive survives any
# number of clean/rebuild cycles.
#
# Call order from a build-*.sh script:
#   1. ORIGINAL_ARGV=("$@")   before the option-parsing while-loop consumes it
#   2. init_compile_log "$PKG" "${ORIGINAL_ARGV[@]}"
#      - installs an EXIT trap, so a log is finalized (with failure status)
#        even when `set -euo pipefail` aborts the script partway through.
#   3. log_compile / log_compile_section / log_compile_vars /
#      log_compile_modules for metadata.
#   4. run_logged <argv...> instead of a bare <argv...> for every command
#      whose exact invocation should appear in the log (cmake configure,
#      build, install, quda_laph's manual-install mkdir/cp).
# No explicit "finalize" call is needed - the EXIT trap handles it.
# ---------------------------------------------------------------------------

# Usage: init_compile_log <pkg-name> <original-argv...>
init_compile_log() {
    local pkg=$1
    shift
    local argv=("$@")

    COMPILE_LOG_ARCHIVE_DIR="$BASE_DIR/compile_logs"
    mkdir -p "$COMPILE_LOG_ARCHIVE_DIR"

    COMPILE_LOG_FILE="$BASE_DIR/compile.log"
    COMPILE_LOG_ARCHIVE_FILE="$COMPILE_LOG_ARCHIVE_DIR/compile_$(date +%Y%m%d_%H%M%S)_$$.log"
    COMPILE_LOG_START_EPOCH="$(date +%s)"
    # Deliberately NOT `local`: finalize_compile_log (invoked later, from the
    # EXIT trap) needs to see these too.

    : > "$COMPILE_LOG_FILE"
    : > "$COMPILE_LOG_ARCHIVE_FILE"

    trap 'finalize_compile_log $?' EXIT

    log_compile "======================================================================"
    log_compile "Build configuration log: $pkg"
    log_compile "Run started : $(date -d "@$COMPILE_LOG_START_EPOCH" '+%Y-%m-%d %H:%M:%S %Z')"
    log_compile "Host        : $(hostname -f 2>/dev/null || hostname)"
    log_compile "User        : $(id -un)"
    log_compile_cmd "$0" "${argv[@]}"
    log_compile "======================================================================"
}

# Append one line (or a multi-line string) to both compile.log and its
# timestamped archive via a single `tee`, so the two can never disagree.
# Not buffered: each call flushes immediately, so a hard kill (SIGKILL from
# an OOM-killer or a SLURM walltime timeout, which bypasses the EXIT trap
# entirely) still leaves behind everything logged up to that point.
log_compile() {
    printf '%s\n' "$*" | tee -a "$COMPILE_LOG_FILE" "$COMPILE_LOG_ARCHIVE_FILE" >/dev/null
}

# Blank line + "--- <title> ---" divider.
log_compile_section() {
    log_compile ""
    log_compile "--- $1 ---"
}

# Log a command's argv as a single, shell-quoted line (printf %q).
log_compile_cmd() {
    local line
    line="$(printf '%q' "$1")"
    shift
    local arg
    for arg in "$@"; do
        line+=" $(printf '%q' "$arg")"
    done
    log_compile "\$ $line"
}

# Log, then execute, a command exactly as given - the only way any cmake
# configure/build/install (or quda_laph's manual-install cp/mkdir) command
# should be invoked from here on, so the log can never drift from what
# actually ran. Logs BEFORE executing, so a command that fails still leaves
# a record it was attempted; exit status propagates exactly as the bare
# command would, since "$@" is this function's last statement.
run_logged() {
    log_compile_cmd "$@"
    "$@"
}

# Log "name = value" for each variable name given, via indirect expansion.
# Logs "<unset>" (rather than silently omitting the line) for a name that
# isn't set, so a typo'd variable name is visible instead of just missing.
log_compile_vars() {
    local name
    for name in "$@"; do
        if [[ -n "${!name+x}" ]]; then
            log_compile "  $name = ${!name}"
        else
            log_compile "  $name = <unset>"
        fi
    done
}

# Log the currently loaded environment modules. setup_env.sh already runs
# `module list` once for its own terminal echo; this is a second,
# side-effect-free call purely to capture the same info into the log.
# `module` is usually a shell function (Lmod) that writes to stderr.
log_compile_modules() {
    log_compile "  (module list)"
    log_compile "$(module list 2>&1 || true)"
}

# Installed as an EXIT trap by init_compile_log - runs no matter how the
# script exits: falling off the end, an explicit `exit N`, or (most
# commonly) `set -e` aborting on the first failing cmake step. This is what
# guarantees a failed build still leaves behind a log recording what was
# attempted and that it failed, instead of producing no log at all.
#
# IMPORTANT: never call `exit` in here. Bash's actual exit code is whatever
# was already current when the trap fired (passed in as $1) regardless of
# what this function's own commands return; an explicit `exit` would
# overwrite that real code with this function's own.
finalize_compile_log() {
    local exit_code=$1
    set +e   # best-effort footer: a failure here must not hide the real status

    local end_epoch duration status
    end_epoch="$(date +%s)"
    duration=$(( end_epoch - COMPILE_LOG_START_EPOCH ))
    if [[ "$exit_code" == 0 ]]; then status="success"; else status="failed"; fi

    log_compile_section "Result"
    log_compile "Run ended   : $(date -d "@$end_epoch" '+%Y-%m-%d %H:%M:%S %Z')"
    log_compile "Duration    : ${duration}s"
    log_compile "Status      : $status (exit code $exit_code)"
    log_compile "======================================================================"

    echo "Build log      : $COMPILE_LOG_FILE"
    echo "Archived to    : $COMPILE_LOG_ARCHIVE_FILE"
}

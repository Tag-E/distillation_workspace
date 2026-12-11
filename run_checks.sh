#!/usr/bin/env bash
# run_checks.sh - run the tests and the checks of this repository, in the test venv (.venv/ at its root).
#
# For development machines only, like the venv itself (see wiki/Testing.md). The venv is set up by
# setup_test_venv.sh, which this script calls by itself first when it is needed: when .venv is missing or broken, or
# requirements-dev.txt changed since the last set-up (e.g. after a git pull). On a new machine, running this script
# is therefore the only step.
#
# The checks (all four by default, in this order):
#   - tests        every test of tests/, with pytest (tests/test_wiki.py, and one sub-folder per package with
#                  tests: tests/quda_laph_run/, tests/quda_build/, tests/quda_laph_build/)
#   - ruff         the linter of the Python code: `ruff check` (its rules are in ruff.toml)
#   - format       whether the Python code is laid out as `ruff format` would write it (changes nothing)
#   - shellcheck   the linter of the bash scripts, on every *.sh file under version control
# Every check runs even if an earlier one fails; a summary follows at the end. (Each line above starts with "- ",
# since a comment whose first word is "shellcheck" would be read by that linter as an instruction to itself.)
#
# Usage:
#   ./run_checks.sh [CHECK ...]        e.g. ./run_checks.sh tests, ./run_checks.sh ruff format
#   ./run_checks.sh -h | --help        print this help and exit
#
# Exit status: 0 if every check passed, 1 otherwise (or if the venv could not be set up).

# -e: stop at the first command that fails (the checks themselves are run inside `if`, which -e leaves alone);
# -u: an unset variable is an error; -o pipefail: a pipeline fails if any command in it fails.
set -euo pipefail

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------

# The root of the repository is the folder of this script (absolute, symbolic links resolved).
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
VENV_DIR="$REPO_ROOT/.venv"
VENV_BIN="$VENV_DIR/bin"
# Touched by setup_test_venv.sh after every successful set-up.
STAMP="$VENV_DIR/.setup_done"

# The checks this script knows, in the order they run.
ALL_CHECKS="tests ruff format shellcheck"

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

# Print the comment block at the top of this file (after the "#!" line, up to the first line that is not a comment),
# without the leading "# ", as the help text.
usage() {
    awk 'NR == 1 { next } /^#/ { sub(/^# ?/, ""); print; next } { exit }' "${BASH_SOURCE[0]}"
}

# Print "run_checks.sh: error: <message>" (all arguments, joined by spaces) to stderr and exit with status 1.
die() {
    echo "run_checks.sh: error: $*" >&2
    exit 1
}

# ---------------------------------------------------------------------------
# Which checks to run
# ---------------------------------------------------------------------------

CHECKS=""
while [ $# -gt 0 ]; do
    case "$1" in
        -h | --help)
            usage
            exit 0
            ;;
        tests | ruff | format | shellcheck)
            CHECKS="$CHECKS $1"
            shift
            ;;
        *)
            die "unknown check or option '$1' (the checks are: $ALL_CHECKS; see --help)"
            ;;
    esac
done
# No check named: all of them.
[ -n "$CHECKS" ] || CHECKS="$ALL_CHECKS"

# ---------------------------------------------------------------------------
# The venv: set it up when it is missing, broken or out of date
# ---------------------------------------------------------------------------

# [ A -nt B ] is true if file A is newer than file B (here: requirements-dev.txt was changed after the last set-up).
# `.venv/bin/python -c ''` runs an empty program: it fails if the venv's interpreter no longer starts.
if [ ! -e "$STAMP" ] || [ "$REPO_ROOT/requirements-dev.txt" -nt "$STAMP" ] || ! "$VENV_BIN/python" -c '' 2>/dev/null
then
    echo "==> setting up the test venv first (setup_test_venv.sh)"
    "$REPO_ROOT/setup_test_venv.sh" || die "the test venv could not be set up (see above)"
    echo
fi

# pytest and ruff look for their configuration (pytest.ini, ruff.toml) from the current folder upwards, and the lists
# of files below are relative to the root: run everything from there.
cd "$REPO_ROOT"

# ---------------------------------------------------------------------------
# The checks
# ---------------------------------------------------------------------------

# The *.sh files to check: those under version control (git ls-files), so that the sources of QUDA and quda_laph
# fetched into source/ by the build scripts are never included. Without git (a copy of the files, not a clone), the
# folders that .gitignore tracks are listed instead. Printed one per line; no tracked script has a space in its name.
# It is called by run_shellcheck() below, which the linter takes for unused (see there), hence the directive.
# shellcheck disable=SC2329
shell_scripts() {
    if git rev-parse --is-inside-work-tree >/dev/null 2>&1; then
        git ls-files -- '*.sh'
    else
        # With nullglob, a pattern that matches nothing expands to nothing instead of to itself. The sub-shell keeps
        # the setting local to this listing.
        (
            shopt -s nullglob
            for file in ./*.sh common/*.sh quda-build/*.sh quda-build/aux_scripts/*.sh quda-laph-build/*.sh \
                quda-laph-build/aux_scripts/*.sh quda-laph-run/scripts/*.sh; do
                echo "$file"
            done
        )
    fi
}

# Run one check: print a header line, run the command, and add "PASS" or "FAIL" for it to the summary.
SUMMARY=""
FAILED=0
run_check() {
    local name="$1"
    shift
    echo "==> $name: $*"
    if "$@"; then
        SUMMARY="$SUMMARY$(printf '  %-11s PASS' "$name")"$'\n'
    else
        SUMMARY="$SUMMARY$(printf '  %-11s FAIL' "$name")"$'\n'
        FAILED=1
    fi
    echo
}

# Run the bash linter, shellcheck, on every script of shell_scripts():
#   --shell=bash          the scripts are bash (some are only sourced, without a "#!" line to tell);
#   --external-sources    also read the files a script sources (lib.sh, config.sh, ...), to know their variables;
#   --source-path=SCRIPTDIR   look for those files relative to the folder of the script that sources them.
# xargs passes the list (one file per line) as arguments to shellcheck.
# It is called through run_check (as "$@"), which the linter cannot follow, hence the directive.
# shellcheck disable=SC2329
run_shellcheck() {
    shell_scripts | xargs "$VENV_BIN/shellcheck" --shell=bash --external-sources --source-path=SCRIPTDIR
}

for check in $CHECKS; do
    case "$check" in
        # pytest finds the tests through testpaths in pytest.ini. `python -m pytest` rather than bin/pytest:
        # the same thing, but it also puts the current folder (the root) on sys.path, as `python -m unittest` does.
        tests) run_check tests "$VENV_BIN/python" -m pytest ;;
        ruff) run_check ruff "$VENV_BIN/ruff" check . ;;
        # --check: only report the files that `ruff format` would change, one line per file
        # (--output-format=concise); `ruff format --diff .` in the venv shows how.
        format) run_check format "$VENV_BIN/ruff" format --check --output-format=concise . ;;
        shellcheck) run_check shellcheck run_shellcheck ;;
    esac
done

echo "==> summary"
printf '%s' "$SUMMARY"
exit "$FAILED"

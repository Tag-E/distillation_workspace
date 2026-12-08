#!/usr/bin/env bash
# setup_test_venv.sh - set up (or bring up to date) the test venv of this repository, .venv/ at its root.
#
# For development machines only (a laptop, a workstation), never needed on the cluster: there, only the build
# scripts and the job tools run, and the job tools get their Python packages from `fyn run` (see
# wiki/Running-quda_laph-jobs.md). On a development machine this script gives one Python environment with everything
# the tests and checks need (see wiki/Testing.md):
#   - pyyaml, jinja2, numpy, h5py, matplotlib: what the job tools import, so that every test runs (none is skipped
#     for a missing package) and the scripts themselves can be run with .venv/bin/python;
#   - pytest, ruff, shellcheck: the test runner, and the linters of the Python and of the bash code, pinned to exact
#     versions so that every venv gives the same verdict on the same code.
# The list, with the pins, lives in requirements-dev.txt.
#
# Run it once on every new development machine, and again whenever you like: it only does what is missing.
#   - no .venv yet, or a broken one (e.g. after an upgrade of the system Python): it is (re)created;
#   - a .venv that is fine: only packages that are missing, or a pinned tool at another version than its pin (e.g.
#     after the pins were bumped), are installed (nothing is downloaded otherwise).
# run_checks.sh calls it by itself when .venv is missing or requirements-dev.txt changed since the last set-up.
#
# Usage:
#   ./setup_test_venv.sh [--python PYTHON] [--recreate] [--upgrade]
#
# Options:
#   --python PYTHON   the interpreter that creates the venv (a name on PATH or a path; default: python3). It must
#                     be Python >= 3.9. It only matters when the venv is created: add --recreate to switch an
#                     existing venv to another Python.
#   --recreate        delete .venv and create it again from scratch
#   --upgrade         also upgrade pip and the packages that are already installed to their newest versions; the
#                     pinned tools (pytest, ruff, shellcheck-py) stay at the versions of requirements-dev.txt
#   -h, --help        print this help and exit
#
# Afterwards:
#   ./run_checks.sh                    # every test and check (see wiki/Testing.md)
#   source .venv/bin/activate          # or put the venv's python, pytest, ruff, shellcheck on PATH in this shell
#
# Requirements: python3 with its venv module (on Debian/Ubuntu: the package python3-venv), and access to PyPI the
# first time (or after --upgrade).

# -e: stop at the first command that fails; -u: an unset variable is an error, not an empty string; -o pipefail: a
# pipeline fails if any command in it fails, not only the last one.
set -euo pipefail

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------

# The root of the repository is the folder of this script. BASH_SOURCE[0] is the path the script was started with;
# "cd + pwd -P" turns it into an absolute path with symbolic links resolved, whichever folder it is started from.
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
VENV_DIR="$REPO_ROOT/.venv"
VENV_PYTHON="$VENV_DIR/bin/python"
# Touched at the end of a successful set-up. run_checks.sh compares its time with that of requirements-dev.txt, to
# know when the venv must be brought up to date.
STAMP="$VENV_DIR/.setup_done"
# The list of the packages to install.
REQUIREMENTS="$REPO_ROOT/requirements-dev.txt"

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

# Print the comment block at the top of this file (from its second line, after the "#!" line, up to the first line
# that is not a comment), without the leading "# ", as the help text. awk reads the file line by line: NR is the line
# number, sub() removes "#" and one optional space, and exit stops at the end of the block.
usage() {
    awk 'NR == 1 { next } /^#/ { sub(/^# ?/, ""); print; next } { exit }' "${BASH_SOURCE[0]}"
}

# Print a message on stderr, with the name of this script in front so that it is clear where it comes from.
say() {
    echo "setup_test_venv.sh: $*" >&2
}

# Print an error message and stop with exit status 1.
die() {
    say "error: $*"
    exit 1
}

# ---------------------------------------------------------------------------
# Command-line options
# ---------------------------------------------------------------------------

PYTHON="python3"
CREATED=0       # set to 1 below when the venv is created by this run
PYTHON_GIVEN=0  # whether --python was given (to warn when it cannot take effect)
RECREATE=0
UPGRADE=0
while [ $# -gt 0 ]; do
    case "$1" in
        --python)
            [ $# -ge 2 ] || die "--python needs a value, e.g. --python python3.12"
            PYTHON="$2"
            PYTHON_GIVEN=1
            shift 2
            ;;
        --recreate)
            RECREATE=1
            shift
            ;;
        --upgrade)
            UPGRADE=1
            shift
            ;;
        -h | --help)
            usage
            exit 0
            ;;
        *)
            die "unknown option '$1' (see --help)"
            ;;
    esac
done

# ---------------------------------------------------------------------------
# 1. The interpreter that creates the venv
# ---------------------------------------------------------------------------

# `command -v` prints the path of a command (or confirms that a given path is executable), and fails if there is
# none.
command -v "$PYTHON" >/dev/null 2>&1 || die "no Python interpreter '$PYTHON' found (give one with --python)"
# The job tools support Python >= 3.9 (requires-python in their PEP 723 blocks), so the tests are run with at least
# that. sys.version_info is a tuple such as (3, 12, 3, 'final', 0), which compares element by element.
"$PYTHON" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' \
    || die "'$PYTHON' is $("$PYTHON" --version 2>&1); Python >= 3.9 is needed (give another one with --python)"

# ---------------------------------------------------------------------------
# 2. The venv itself: keep it, or (re)create it
# ---------------------------------------------------------------------------

# Whether .venv holds a working venv: its python starts, and has pip. After an upgrade of the system Python, the
# interpreter a venv points to may be gone, and its bin/python no longer starts.
venv_works() {
    [ -x "$VENV_PYTHON" ] && "$VENV_PYTHON" -m pip --version >/dev/null 2>&1
}

# Delete .venv. VENV_DIR is always "<root of the repository>/.venv", built above from the location of this script;
# the check is only a safety net, so that a bug can never make this delete anything else.
remove_venv() {
    case "$VENV_DIR" in
        "$REPO_ROOT"/.venv) rm -rf -- "$VENV_DIR" ;;
        *) die "refusing to delete '$VENV_DIR', which is not the .venv of the repository" ;;
    esac
}

if [ -e "$VENV_DIR" ] && [ "$RECREATE" = 1 ]; then
    say "deleting $VENV_DIR (--recreate)"
    remove_venv
elif [ -e "$VENV_DIR" ] && ! venv_works; then
    say "$VENV_DIR exists but does not work (e.g. its Python was upgraded or removed): creating it again"
    remove_venv
elif [ -e "$VENV_DIR" ] && [ "$PYTHON_GIVEN" = 1 ]; then
    say "note: keeping the existing venv ($("$VENV_PYTHON" --version 2>&1)); --python only applies to a new venv," \
        "add --recreate to switch"
fi

if [ ! -e "$VENV_DIR" ]; then
    say "creating $VENV_DIR with $("$PYTHON" --version 2>&1) ($(command -v "$PYTHON"))"
    # `python -m venv DIR` creates a virtual environment: DIR/bin/python is a link to the interpreter, and the
    # packages installed with DIR/bin/python -m pip go into DIR/lib/, not into the system. --upgrade-deps is not used:
    # Python 3.9 does not know it; pip is brought up to date below instead (CREATED=1).
    if ! "$PYTHON" -m venv "$VENV_DIR"; then
        # A failed `venv` can leave a half-made folder behind (typically without pip), which would be taken for a
        # broken venv next time: remove it now.
        [ -e "$VENV_DIR" ] && remove_venv
        die "'$PYTHON -m venv' failed. On Debian/Ubuntu, install the venv module first, e.g." \
            "'sudo apt install python3-venv' (or python3.X-venv for your version), then run this script again."
    fi
    CREATED=1
fi

# ---------------------------------------------------------------------------
# 3. The packages of requirements-dev.txt
# ---------------------------------------------------------------------------

# pip itself first, in a venv that was just created (CREATED, set above) or with --upgrade: the pip a new venv starts
# with is the one bundled with its Python, which can be too old to find the current wheels of numpy and h5py (it would
# then try to compile them).
if [ "$CREATED" = 1 ] || [ "$UPGRADE" = 1 ]; then
    say "upgrading pip in the venv"
    "$VENV_PYTHON" -m pip install --quiet --disable-pip-version-check --upgrade pip \
        || die "could not upgrade pip (no network access to PyPI?)"
fi

# Then the packages. Those that are already installed are left as they are, without contacting PyPI, unless --upgrade
# asks for their newest versions. A pinned tool ("ruff==X.Y.Z" in requirements-dev.txt) is the exception both ways:
# pip replaces an installed version that differs from the pin, and --upgrade never moves it past the pin.
# "${UPGRADE_FLAG:+"$UPGRADE_FLAG"}" expands to --upgrade or to nothing at all (not to an empty argument), and works
# with `set -u` in every bash version.
UPGRADE_FLAG=""
[ "$UPGRADE" = 1 ] && UPGRADE_FLAG="--upgrade"
say "installing the packages of requirements-dev.txt${UPGRADE_FLAG:+ (with --upgrade)}"
"$VENV_PYTHON" -m pip install --quiet --disable-pip-version-check ${UPGRADE_FLAG:+"$UPGRADE_FLAG"} -r "$REQUIREMENTS" \
    || die "pip could not install the packages of requirements-dev.txt (no network access to PyPI?)"

# ---------------------------------------------------------------------------
# 4. Check the result, and record it
# ---------------------------------------------------------------------------

# Import every package the code and the tests import, and print their versions: a missing or broken one fails here,
# with a Python traceback, rather than as skipped or failing tests later.
say "checking the venv"
"$VENV_PYTHON" -c '
import sys

import h5py
import jinja2
import matplotlib
import numpy
import yaml

print(f"  python      {sys.version.split()[0]}  ({sys.executable})")
print(f"  pyyaml      {yaml.__version__}")
print(f"  jinja2      {jinja2.__version__}")
print(f"  numpy       {numpy.__version__}")
print(f"  h5py        {h5py.__version__}")
print(f"  matplotlib  {matplotlib.__version__}")
' || die "the packages are installed but cannot be imported (see the error above); try --recreate"
# The command-line tools that pip put into .venv/bin. `shellcheck --version` prints several lines; the second one
# is "version: X.Y.Z".
echo "  pytest      $("$VENV_DIR/bin/pytest" --version 2>&1 | sed 's/^pytest //')"
echo "  ruff        $("$VENV_DIR/bin/ruff" --version | sed 's/^ruff //')"
echo "  shellcheck  $("$VENV_DIR/bin/shellcheck" --version | sed -n 's/^version: //p')"

# A successful set-up: record its time for run_checks.sh (`touch` creates the file or updates its time).
touch "$STAMP"

cat <<EOF

The test venv is ready: $VENV_DIR

  ./run_checks.sh                  # every test and check (see wiki/Testing.md)
  ./run_checks.sh tests            # only the tests (the checks: tests, ruff, format, shellcheck)
  source .venv/bin/activate        # put the venv's python, pytest, ruff and shellcheck on PATH in this shell
EOF

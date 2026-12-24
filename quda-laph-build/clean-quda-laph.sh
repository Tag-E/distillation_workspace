#!/bin/bash
# Wipe the whole quda_laph build tree: source checkout, build tree, and
# install prefix. Leaves the project directory as if freshly cloned;
# build-quda-laph.sh recreates everything on its next run.
# Safe to re-run: missing paths are simply skipped.
# Does NOT touch the sibling quda-build/ tree (source, build, install, or its
# shared QUDA autotuning cache).
#
# Usage: ./quda-laph-build/clean-quda-laph.sh [-y|--yes]
#   (no option)   list what will be removed, and remove it only if you answer y
#   -y, --yes     remove it without asking (build-quda-laph.sh passes this
#                 after it has asked you itself)
#   -h, --help    print this help and exit
# Any other argument is refused before anything is created, loaded or removed.
set -euo pipefail

# Print the comment block at the top of this file (after the "#!" line, up to
# the first line that is not a comment), without the leading "# ", as the help
# text. The same as usage() in run_checks.sh.
usage() {
    awk 'NR == 1 { next } /^#/ { sub(/^# ?/, ""); print; next } { exit }' "${BASH_SOURCE[0]}"
}

# The options are read first, before config.sh is sourced: config.sh creates
# the build folders and loads the machine's modules (setup_env.sh), and neither
# should happen for --help or a mistyped option. build-quda-laph.sh already
# confirms with the user before calling us with -y/--yes.
assume_yes=false
while [[ $# -gt 0 ]]; do
    case "$1" in
        -y|--yes) assume_yes=true; shift ;;
        -h|--help) usage; exit 0 ;;
        *) echo "Unknown option: $1" >&2; usage >&2; exit 1 ;;
    esac
done

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" &> /dev/null && pwd)"
source "$SCRIPT_DIR/aux_scripts/config.sh"

targets=(
    "$SOURCE_DIR"
    "$BUILD_DIR"
    "$INSTALL_DIR"
)

echo "The following will be permanently removed:"
printf '  - %s\n' "${targets[@]}"
if ! $assume_yes; then
    # At the end of the input (stdin closed or /dev/null) read fails: the answer is then empty, i.e. "no",
    # and the script says "Aborted." instead of ending without a word under set -e.
    read -rp "Continue? [y/N] " reply || reply=""
    [[ "$reply" =~ ^[Yy]$ ]] || { echo "Aborted."; exit 1; }
fi

rm -rf "${targets[@]}"

echo "Clean complete."

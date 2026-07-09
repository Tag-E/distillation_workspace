#!/bin/bash
# Wipe the whole build tree: source checkouts, build trees, install prefixes,
# and the tuning cache. Leaves the project directory as if freshly cloned;
# build-quda.sh recreates everything on its next run.
# Safe to re-run: missing paths are simply skipped.
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" &> /dev/null && pwd)"
source "$SCRIPT_DIR/aux_scripts/config.sh"

targets=(
    "$SOURCE_DIR"
    "$BUILD_DIR"
    "$INSTALL_DIR"
    "$RESOURCE_DIR"
)

# build-quda.sh already confirms with the user before calling us with -y/--yes
assume_yes=false
[[ "${1:-}" == "-y" || "${1:-}" == "--yes" ]] && assume_yes=true

echo "The following will be permanently removed:"
printf '  - %s\n' "${targets[@]}"
if ! $assume_yes; then
    read -rp "Continue? [y/N] " reply
    [[ "$reply" =~ ^[Yy]$ ]] || { echo "Aborted."; exit 1; }
fi

rm -rf "${targets[@]}"

echo "Clean complete."

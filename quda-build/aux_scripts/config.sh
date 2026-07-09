#!/bin/bash
# Shared configuration: directory layout + machine environment.
# Meant to be sourced (not executed) by build-quda.sh / clean-quda.sh.
# Lives in aux_scripts/, one level below the project root.

# Resolve our own location so callers can source us from any cwd
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" &> /dev/null && pwd)"

# Root directory for everything QUDA-related; kept in sync with our own
# location so the whole tree stays relocatable instead of relying on a
# hardcoded path (SCRIPT_DIR is aux_scripts/, BASE_DIR is its parent)
export BASE_DIR="$(dirname "$SCRIPT_DIR")"

# Directory layout under BASE_DIR
export SOURCE_DIR="$BASE_DIR/source"       # cloned repositories
export BUILD_DIR="$BASE_DIR/build"         # CMake build trees
export INSTALL_DIR="$BASE_DIR/install"     # install prefixes
export RESOURCE_DIR="$BASE_DIR/quda_resources"  # QUDA autotuning cache (QUDA_RESOURCE_PATH)

mkdir -p "$SOURCE_DIR" "$BUILD_DIR" "$INSTALL_DIR" "$RESOURCE_DIR"

# Machine-specific modules and compiler/runtime environment (uses BASE_DIR above)
source "$SCRIPT_DIR/setup_env.sh"

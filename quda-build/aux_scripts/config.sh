#!/bin/bash
# Shared configuration: directory layout + machine environment.
# Meant to be sourced (not executed) by build-quda.sh / clean-quda.sh.
# Lives in aux_scripts/, one level below the project root.

# Resolve our own location (aux_scripts/) so callers can source us from any
# cwd. Named _config_dir, NOT SCRIPT_DIR: this file is `source`d rather than
# executed, so it runs in the caller's shell - reusing the name "SCRIPT_DIR"
# here would silently clobber the caller's own SCRIPT_DIR (build-quda.sh /
# clean-quda.sh each set their own SCRIPT_DIR to their own directory before
# sourcing us, and build-quda.sh still needs its copy afterwards).
_config_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" &> /dev/null && pwd)"

# Root directory for everything QUDA-related; kept in sync with our own
# location so the whole tree stays relocatable instead of relying on a
# hardcoded path (_config_dir is aux_scripts/, BASE_DIR is its parent).
# Assigned first and exported on its own line: `export X="$(cmd)"` would hide a
# failure of cmd, because the exit status of that line is the one of `export`.
BASE_DIR="$(dirname "$_config_dir")"
export BASE_DIR

# Directory layout under BASE_DIR
export SOURCE_DIR="$BASE_DIR/source"       # cloned repositories
export BUILD_DIR="$BASE_DIR/build"         # CMake build trees
export INSTALL_DIR="$BASE_DIR/install"     # install prefixes
export RESOURCE_DIR="$BASE_DIR/quda_resources"  # QUDA autotuning cache (QUDA_RESOURCE_PATH)

mkdir -p "$SOURCE_DIR" "$BUILD_DIR" "$INSTALL_DIR" "$RESOURCE_DIR"

# Machine-specific modules and compiler/runtime environment (uses BASE_DIR above)
source "$_config_dir/setup_env.sh"

# Allow-listed remotes/branches/known-good commits for this package
source "$_config_dir/versions.sh"

# Shared clone/build-guard helpers, reused across all *-build/ packages
source "$(dirname "$BASE_DIR")/common/lib.sh"

unset _config_dir

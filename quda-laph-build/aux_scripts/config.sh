#!/bin/bash
# Shared configuration: directory layout + machine environment.
# Meant to be sourced (not executed) by build-quda-laph.sh / clean-quda-laph.sh.
# Lives in aux_scripts/, one level below the project root.

# Resolve our own location (aux_scripts/) so callers can source us from any
# cwd. Named _config_dir, NOT SCRIPT_DIR: this file is `source`d rather than
# executed, so it runs in the caller's shell - reusing the name "SCRIPT_DIR"
# here would silently clobber the caller's own SCRIPT_DIR (build-quda-laph.sh
# / clean-quda-laph.sh each set their own SCRIPT_DIR to their own directory
# before sourcing us, and build-quda-laph.sh still needs its copy afterwards).
_config_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" &> /dev/null && pwd)"

# Root directory for everything quda_laph-related; kept in sync with our own
# location so the whole tree stays relocatable instead of relying on a
# hardcoded path (_config_dir is aux_scripts/, BASE_DIR is its parent)
export BASE_DIR="$(dirname "$_config_dir")"

# Directory layout under BASE_DIR
export SOURCE_DIR="$BASE_DIR/source"       # cloned repositories
export BUILD_DIR="$BASE_DIR/build"         # CMake build trees
export INSTALL_DIR="$BASE_DIR/install"     # install prefixes

mkdir -p "$SOURCE_DIR" "$BUILD_DIR" "$INSTALL_DIR"

# quda_laph links against an already-built QUDA install. That build lives in
# the sibling quda-build/ project (see ../../quda-build), produced by its own
# build-quda.sh (must be QUDA_MPI=ON, QUDA_INTERFACE_QDP=ON). The QUDA autotuning
# cache belongs to that library, not to quda_laph, so we reuse it rather than
# creating a separate one.
export QUDA_BASE_DIR="$(dirname "$BASE_DIR")/quda-build"
export QUDA_INSTALL_DIR="$QUDA_BASE_DIR/install/quda"
export QUDA_RESOURCE_DIR="$QUDA_BASE_DIR/quda_resources"

# Machine-specific modules and compiler/runtime environment (uses BASE_DIR above)
source "$_config_dir/setup_env.sh"

# Allow-listed remotes/branches/known-good commits for this package
source "$_config_dir/versions.sh"

# Shared clone/build-guard helpers, reused across all *-build/ packages
source "$(dirname "$BASE_DIR")/common/lib.sh"

unset _config_dir

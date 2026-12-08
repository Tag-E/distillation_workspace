#!/bin/bash
# shellcheck disable=SC2034
# Allow-listed remotes/branches/known-good commits for QUDA.
# Sourced by config.sh. Edit this file to add branches, known-good pins, or
# a personal fork once you start patching QUDA.
#
# The directive above (it applies to the whole file because it follows the
# "#!" line directly) silences shellcheck's SC2034, "variable appears unused":
# this file only defines variables, and build-quda.sh, which sources it through
# config.sh, is the one that reads them.

declare -A QUDA_REMOTES=(
    [upstream]="https://github.com/lattice/quda.git"
    # Add a personal fork here when actively patching QUDA, e.g.:
    # [fork]="https://github.com/<you>/quda.git"
)

declare -A QUDA_BRANCHES=(
    [develop]="develop"
)

# Display order for --interactive (bash associative arrays have no defined
# iteration order, so this drives the menu instead). Add new branches here
# too, in the order they should appear.
QUDA_BRANCH_ORDER=(develop)

# Known-good pinned commits, keyed by branch name. Optional: only branches
# you've actually verified need an entry here. Used by --commit known-good,
# and shown as the "(stable)" interactive option for that branch.
declare -A QUDA_KNOWN_GOOD=(
    [develop]="c8e10c3cba5c1313d98d0f43f74f272d3d2ad412"
)

QUDA_DEFAULT_REMOTE=upstream
QUDA_DEFAULT_BRANCH=develop
QUDA_DEFAULT_COMMIT=known-good   # i.e. "stable" - see QUDA_KNOWN_GOOD above

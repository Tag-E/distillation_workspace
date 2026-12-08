#!/bin/bash
# shellcheck disable=SC2034
# Allow-listed remotes/branches/known-good commits for quda_laph.
# Sourced by config.sh. Edit this file to add branches, known-good pins, or
# a personal fork once you start patching quda_laph.
#
# The directive above (it applies to the whole file because it follows the
# "#!" line directly) silences shellcheck's SC2034, "variable appears unused":
# this file only defines variables, and build-quda-laph.sh, which sources it
# through config.sh, is the one that reads them.

declare -A QUDA_LAPH_REMOTES=(
    [upstream]="https://github.com/cosmon-collaboration/quda_laph.git"
    # Add a personal fork here when actively patching quda_laph, e.g.:
    # [fork]="https://github.com/<you>/quda_laph.git"
)

declare -A QUDA_LAPH_BRANCHES=(
    [develop]="develop"
    [ccmake_compat]="ccmake_compat"
)

# Display order for --interactive (bash associative arrays have no defined
# iteration order, so this drives the menu instead). Add new branches here
# too, in the order they should appear.
QUDA_LAPH_BRANCH_ORDER=(develop ccmake_compat)

# Known-good pinned commits, keyed by branch name. Optional: only branches
# you've actually verified need an entry here. Used by --commit known-good,
# and shown as the "(stable)" interactive option for that branch.
declare -A QUDA_LAPH_KNOWN_GOOD=(
    [develop]="e74c74b776126237c37c7fe70879b0552ea61114"
    [ccmake_compat]="48bd78c13b779fe83064f4910c883b3f48e1eba4"
)

QUDA_LAPH_DEFAULT_REMOTE=upstream
QUDA_LAPH_DEFAULT_BRANCH=develop
QUDA_LAPH_DEFAULT_COMMIT=known-good   # i.e. "stable" - see QUDA_LAPH_KNOWN_GOOD above

#!/bin/bash
# Shared helper functions for the per-package build-*.sh / clean-*.sh scripts.
# Meant to be sourced, not executed.

# Refuse to build over a previous checkout/build/install; offer to clean it first.
# Usage: guard_existing_build <pkg-name> <clean-script-path> <dir>...
guard_existing_build() {
    local pkg=$1 clean_script=$2
    shift 2
    local existing=()
    for d in "$@"; do
        [[ -e "$d" ]] && existing+=("$d")
    done
    (( ${#existing[@]} == 0 )) && return 0

    echo "Found an existing $pkg build:"
    printf '  - %s\n' "${existing[@]}"
    read -rp "Run $(basename "$clean_script") to remove it and continue? [y/N] " reply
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

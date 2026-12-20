#!/bin/bash
# shellcheck disable=SC2034
# The quda_laph that build-quda-laph.sh builds: the fork https://github.com/Tag-E/quda_laph, branch gen-peramb
# (generalized perambulators, all output in HDF5). Sourced by config.sh.
#
# Only this fork is supported. Upstream's develop and ccmake_compat branches (cosmon-collaboration/quda_laph) wrote
# binary IOMap files and had other build layouts; workspace commit 5f70b9d is the last one that could still build them
# (see wiki/quda_laph-branches.md).
#
# The directive above (it applies to the whole file because it follows the "#!" line directly) silences shellcheck's
# SC2034, "variable appears unused": this file only defines variables, and build-quda-laph.sh, which sources it
# through config.sh, is the one that reads them.

# The remote that is fetched (git fetch --depth 1, see clone_ref in common/lib.sh).
QUDA_LAPH_REPO_URL="https://github.com/Tag-E/quda_laph.git"

# The branch that --commit latest builds (its newest commit).
QUDA_LAPH_BRANCH="gen-peramb"

# The known-good ("stable") commit: what --commit known-good builds, and the default. A full 40-character SHA,
# because git fetches a single commit only by its full name. It must be pushed to the remote above. Move it forward
# when a newer commit of the fork has been built and run on the cluster (and the workspace follows it: see
# "Where the workspace mirrors quda_laph" in CLAUDE.md).
#   2dee0d7  "Check the configuration of the LapH eigenvector file; remove unused code" (after f07ce80, which removed
#            the tasks LAPH_CHECK_PERAMBULATORS and LAPH_MERGE_PERAMBULATORS)
QUDA_LAPH_KNOWN_GOOD="2dee0d7e7a422e73225154f1b16243e6b04ef33f"

# The oldest quda_laph the workspace generates jobs for: 5deb7e3 ("Write the generalized perambulators in HDF5"),
# recognized by a literal that it introduced, default_ins_times (the name of an attribute of the generalized
# perambulator files). build-quda-laph.sh refuses a source without it before configuring; the job generator refuses
# a binary without it (quda-laph-run/scripts/repo_paths.py, MIN_QUDA_LAPH_COMMIT and MIN_VERSION_LITERAL - keep the
# two in step).
QUDA_LAPH_MIN_COMMIT="5deb7e3"
QUDA_LAPH_MIN_VERSION_LITERAL="default_ins_times"

QUDA_LAPH_DEFAULT_COMMIT=known-good   # i.e. "stable": QUDA_LAPH_KNOWN_GOOD above

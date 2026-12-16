#!/bin/bash
# Clone, configure, build, and install quda_laph (develop branch by default,
# see --help; develop has LAPH_CHECK_PERAMBULATORS + LAPH_MERGE_PERAMBULATORS).
# The CMake project root and several cache variable names differ between
# allow-listed branches (develop vs. ccmake_compat) - see the per-branch case
# statement below, which is the single source of truth for how each branch is
# configured.
#
# Sources with quda_laph's GENPERAMB_CONTRACT option (commit 305cc6c and later
# of the generalized-perambulator branch) also get -DGENPERAMB_CONTRACT: where
# the generalized perambulators are contracted, HOST (CPU) or CUBLAS (GPU).
# The default comes from aux_scripts/setup_env.sh, --genperamb-contract
# overrides it; see the block after the C++20 patch below.
#
# Requires an existing QUDA install produced by quda-build/build-quda.sh
# (must be QUDA_MPI=ON, QUDA_INTERFACE_QDP=ON).
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" &> /dev/null && pwd)"
source "$SCRIPT_DIR/aux_scripts/config.sh"

PKG=quda_laph

# Saved before the option-parsing while-loop below consumes "$@" via shift,
# so init_compile_log can still log the original invocation verbatim.
ORIGINAL_ARGV=("$@")

# Print the help text (-h/--help): every option, with the defaults that
# versions.sh and setup_env.sh set (sourced by config.sh above, which is why
# even --help needs the cluster's modules). Also printed to stderr after an
# unknown option.
usage() {
    cat <<EOF
Usage: $(basename "$0") [options]

  --branch <name>          Branch to build (default: $QUDA_LAPH_DEFAULT_BRANCH).
  --commit latest|known-good|<sha>
                            Which point on that branch to build (default: $QUDA_LAPH_DEFAULT_COMMIT).
                            A <sha> must be the full 40-character commit SHA.
  --repo-url <url>          Override the remote entirely (e.g. a personal fork).
                            Pairs with --branch (default: $QUDA_LAPH_DEFAULT_BRANCH); disables the
                            branch allow-list check.
  --repo-path <dir>         Build from a local directory instead of cloning; copies it into
                            place (never symlinks - the source tree is patched during configure).
                            Mutually exclusive with --repo-url; --commit is ignored, but --branch
                            still matters: it selects which build layout (develop/ccmake_compat)
                            your local copy matches (default: $QUDA_LAPH_DEFAULT_BRANCH).
  -i, --interactive         Pick a build option (branch + stable/latest, a private
                            fork, or a local copy) from a single menu instead of flags.
  --genperamb-contract HOST|CUBLAS
                            Where the generalized perambulators (LAPH_GENER_PERAMBULATORS)
                            are contracted: HOST (CPU, host CBLAS) or CUBLAS (GPU, cuBLAS)
                            (default: $GENPERAMB_CONTRACT, from aux_scripts/setup_env.sh).
                            Passed as -DGENPERAMB_CONTRACT only to a source whose
                            CMakeLists.txt has that option (quda_laph commit 305cc6c and later
                            of the generalized-perambulator branch); giving it explicitly for
                            any other source stops the build.
  --list                    Show the allow-listed remotes/branches/known-good commits.
  -h, --help                Show this help.
EOF
}

# Checks that $1 is a value quda_laph's GENPERAMB_CONTRACT accepts: exactly
# HOST or CUBLAS. quda_laph's CMakeLists.txt compares it with STREQUAL, which is
# case-sensitive, and stops with a FATAL_ERROR for anything else - but only at
# the cmake step, after the clean-up and the fetch. Checking it here, before any
# of that, fails at once instead. $2 says where the value came from, for the
# message. Exits the script (status 1) on a bad value.
check_genperamb_contract() {
    case "$1" in
        HOST|CUBLAS) ;;
        *)
            echo "Invalid $2 value '$1' (expected HOST or CUBLAS)" >&2
            exit 1
            ;;
    esac
}

# Print the allow-list of aux_scripts/versions.sh (--list): the known remotes
# (name -> URL) and the allow-listed branches, each with its registered
# known-good commit, if any (what --commit known-good builds: "stable" in the
# -i menu).
list_versions() {
    echo "Allow-listed remotes:"
    for r in "${!QUDA_LAPH_REMOTES[@]}"; do
        echo "  $r -> ${QUDA_LAPH_REMOTES[$r]}"
    done
    echo "Allow-listed branches:"
    for b in "${QUDA_LAPH_BRANCH_ORDER[@]}"; do
        echo "  $b (known-good: ${QUDA_LAPH_KNOWN_GOOD[$b]:-<none registered>})"
    done
}

branch="$QUDA_LAPH_DEFAULT_BRANCH"
commit_choice="$QUDA_LAPH_DEFAULT_COMMIT"
remote_name="$QUDA_LAPH_DEFAULT_REMOTE"
repo_url=""
repo_path=""
skip_branch_check=false
interactive=false
# Where the generalized perambulators are contracted (quda_laph's
# GENPERAMB_CONTRACT, see setup_env.sh): the machine default from
# setup_env.sh, unless --genperamb-contract overrides it below. The flag
# contract_from_cli remembers whether the value was asked for
# explicitly: an explicit request for a source without the option stops the
# build, while the setup_env.sh default is then silently left out (so that the
# default upstream develop build still works; see the block after the C++20
# patch below).
contract_choice="$GENPERAMB_CONTRACT"
contract_from_cli=false

while [[ $# -gt 0 ]]; do
    case "$1" in
        --branch) branch=$2; shift 2 ;;
        --commit) commit_choice=$2; shift 2 ;;
        --repo-url) repo_url=$2; skip_branch_check=true; shift 2 ;;
        --repo-path) repo_path=$2; shift 2 ;;
        -i|--interactive) interactive=true; shift ;;
        --genperamb-contract) contract_choice=$2; contract_from_cli=true; shift 2 ;;
        --list) list_versions; exit 0 ;;
        -h|--help) usage; exit 0 ;;
        *) echo "Unknown option: $1" >&2; usage >&2; exit 1 ;;
    esac
done

# Check the contraction choice now, before the interactive menu, the QUDA check,
# the build log, the clean-up and the fetch: a typo then costs nothing. The
# value comes either from the command line or from setup_env.sh, and the
# message names the one that is wrong.
if $contract_from_cli; then
    check_genperamb_contract "$contract_choice" "--genperamb-contract"
else
    check_genperamb_contract "$contract_choice" "GENPERAMB_CONTRACT (aux_scripts/setup_env.sh)"
fi

if $interactive; then
    # One menu, built from the allow-list: "<branch> (stable)" (only if a
    # known-good commit is registered) and "<branch> (latest)" for each
    # branch in QUDA_LAPH_BRANCH_ORDER, plus a trailing custom-fork entry.
    # Note: a fork branch not in QUDA_LAPH_BRANCHES also needs a matching
    # entry in build-quda-laph.sh's per-branch CMake case statement below
    # (develop/ccmake_compat have different build systems - see there).
    menu_labels=()
    menu_branch=()
    menu_commit=()
    for b in "${QUDA_LAPH_BRANCH_ORDER[@]}"; do
        if [[ -n "${QUDA_LAPH_KNOWN_GOOD[$b]+x}" ]]; then
            menu_labels+=("$b (stable)")
            menu_branch+=("$b")
            menu_commit+=("known-good")
        fi
        menu_labels+=("$b (latest)")
        menu_branch+=("$b")
        menu_commit+=("latest")
    done
    menu_labels+=("private fork (specify URL, branch, commit)")
    menu_labels+=("local copy (specify path + build layout)")

    echo "Select a build option:"
    # `select` needs a variable name, but the choice is read from $REPLY (the
    # number typed), so `opt` itself is never used: hence the directive.
    # shellcheck disable=SC2034
    select opt in "${menu_labels[@]}"; do
        idx=$((REPLY - 1))
        (( idx >= 0 && idx < ${#menu_labels[@]} )) || continue
        if (( idx == ${#menu_labels[@]} - 1 )); then
            read -rp "Local path: " repo_path
            read -rp "Build layout (develop/ccmake_compat) [$QUDA_LAPH_DEFAULT_BRANCH]: " branch
            branch="${branch:-$QUDA_LAPH_DEFAULT_BRANCH}"
        elif (( idx == ${#menu_labels[@]} - 2 )); then
            read -rp "Repo URL: " repo_url
            read -rp "Branch name: " branch
            read -rp "Commit [latest]: " commit_choice
            commit_choice="${commit_choice:-latest}"
            skip_branch_check=true
        else
            branch="${menu_branch[$idx]}"
            commit_choice="${menu_commit[$idx]}"
        fi
        break
    done
fi

if [[ -n "$repo_path" && -n "$repo_url" ]]; then
    echo "--repo-path and --repo-url are mutually exclusive" >&2
    exit 1
fi

git_ref=""
if [[ -z "$repo_path" ]]; then
    if [[ -z "$repo_url" ]]; then
        if [[ -z "${QUDA_LAPH_REMOTES[$remote_name]+x}" ]]; then
            echo "Unknown remote '$remote_name'. Allow-listed remotes: ${!QUDA_LAPH_REMOTES[*]}" >&2
            exit 1
        fi
        repo_url="${QUDA_LAPH_REMOTES[$remote_name]}"
    fi

    case "$commit_choice" in
        latest)
            git_ref="$branch"
            ;;
        known-good)
            if [[ -z "${QUDA_LAPH_KNOWN_GOOD[$branch]+x}" ]]; then
                echo "No known-good commit registered for branch '$branch' in aux_scripts/versions.sh" >&2
                exit 1
            fi
            git_ref="${QUDA_LAPH_KNOWN_GOOD[$branch]}"
            ;;
        *)
            # A commit SHA must be given in full: exactly 40 hex digits (=~ is bash's regular-expression match, and
            # ^...$ makes the pattern cover the whole value). clone_ref (common/lib.sh) fetches the commit with
            # `git fetch --depth 1 origin <ref>`, and git fetches a commit only by its full object name: an
            # abbreviation is looked up as a branch or tag name instead, and the fetch fails.
            if [[ "$commit_choice" =~ ^[0-9a-fA-F]{40}$ ]]; then
                git_ref="$commit_choice"
            else
                echo "Invalid --commit value '$commit_choice' (expected latest, known-good, or a full 40-character commit SHA)" >&2
                exit 1
            fi
            ;;
    esac
fi

# Runs for ALL flows except --repo-url/the private-fork menu entry (i.e. also
# for --repo-path): with --repo-path, "branch" is repurposed from "git ref to
# check out" into "which build layout (see the per-branch CMake case below)
# does my local copy match" - and QUDA_LAPH_BRANCHES happens to be exactly
# that set of two recognized layouts, so this same allow-list check is still
# the right validation, not something to bypass.
if ! $skip_branch_check && [[ -z "${QUDA_LAPH_BRANCHES[$branch]+x}" ]]; then
    echo "Unknown branch '$branch'. Allow-listed branches: ${!QUDA_LAPH_BRANCHES[*]}" >&2
    if [[ -n "$repo_path" ]]; then
        echo "(with --repo-path, --branch selects the build layout your local copy matches -" >&2
        echo " it must be one of the above; see the per-branch CMake block in this script)" >&2
    else
        echo "(pass --repo-url to build an arbitrary fork/branch)" >&2
    fi
    exit 1
fi

if [[ ! -d "$QUDA_INSTALL_DIR" ]]; then
    echo "QUDA install not found at $QUDA_INSTALL_DIR"
    read -rp "Build QUDA now via $QUDA_BASE_DIR/build-quda.sh? [y/N] " reply
    if [[ "$reply" =~ ^[Yy]$ ]]; then
        "$QUDA_BASE_DIR/build-quda.sh"
        if [[ ! -d "$QUDA_INSTALL_DIR" ]]; then
            echo "QUDA build finished but $QUDA_INSTALL_DIR is still missing; aborting." >&2
            exit 1
        fi
    else
        echo "Aborting. Build QUDA first: (cd \"$QUDA_BASE_DIR\" && ./build-quda.sh)" >&2
        exit 1
    fi
fi

if [[ -n "$repo_path" ]]; then
    echo "Building $PKG from local path $repo_path"
    echo "  build layout: $branch"
else
    echo "Building $PKG from $repo_url"
    echo "  branch: $branch"
    echo "  ref:    $git_ref"
fi

init_compile_log "$PKG" "${ORIGINAL_ARGV[@]}"
log_compile_section "Repository"
if [[ -n "$repo_path" ]]; then
    log_compile "Local source path : $repo_path"
    log_compile "Build layout      : $branch"
else
    log_compile "Repository URL   : $repo_url"
    log_compile "Branch           : $branch"
    log_compile "Commit selector  : $commit_choice"
    log_compile "Git ref resolved : $git_ref"
fi

log_compile_section "Environment"
log_compile_modules
# GENPERAMB_CONTRACT here is setup_env.sh's default; the value actually used
# (which --genperamb-contract may have overridden) and whether it was passed to
# CMake at all are logged in the "Per-branch CMake configuration" section below.
log_compile_vars CC CXX CMAKE CMAKE_EXTRA_FLAGS CMAKE_MAKE_FLAGS \
    ARCH HOSTCBLAS CBLAS_LIB CBLAS_INC GPUTOOLKIT_DIR GENPERAMB_CONTRACT \
    BASE_DIR SOURCE_DIR BUILD_DIR INSTALL_DIR \
    QUDA_BASE_DIR QUDA_INSTALL_DIR QUDA_RESOURCE_DIR

guard_existing_build "$PKG" "$SCRIPT_DIR/clean-quda-laph.sh" \
    "$SOURCE_DIR/$PKG" "$BUILD_DIR/$PKG" "$INSTALL_DIR/$PKG"

mkdir -p "$BUILD_DIR/$PKG" "$INSTALL_DIR/$PKG"

if [[ -n "$repo_path" ]]; then
    copy_local_repo "$repo_path" "$SOURCE_DIR/$PKG"
else
    clone_ref "$repo_url" "$git_ref" "$SOURCE_DIR/$PKG"
fi

if [[ -d "$SOURCE_DIR/$PKG/.git" ]]; then
    resolved_commit="$(git -C "$SOURCE_DIR/$PKG" rev-parse HEAD)"
    log_compile "Resolved commit  : $resolved_commit"
else
    log_compile "Resolved commit  : n/a (local copy has no .git directory)"
fi

# quda_laph's build system is NOT identical across branches: which
# directory is the actual CMake project root, the names/shapes of cache
# variables, whether the branch's own CMakeLists.txt correctly wires up
# OpenMP/BLAS/install for every target, and which test executables even
# compile against the QUDA we build, all differ. Each allow-listed branch
# needs an entry here; unrecognized branches fail fast with a clear message
# rather than guessing.
#
# ccmake_compat in particular is a much rougher branch than develop: besides
# different cache-variable names, its CMakeLists.txt has real bugs we work
# around here rather than patching the (freshly re-cloned every run) source:
#   - tests/CMakeLists.txt's targets and the QudaLaph static lib never link
#     OpenMP::OpenMP_CXX (only the main quda_laph exe does) -> undefined
#     reference to omp_get_max_threads at link time. Worked around with
#     global -fopenmp compile/link cache flags below.
#   - source/CMakeLists.txt add_subdirectory()s its Field/Quarks/etc source
#     dirs *before* it sets USE_OPENBLAS / the BLAS include path later in the
#     same file, so those dirs never see either -> undeclared cblas_* errors
#     in the QudaLaph library itself, regardless of which BLAS library is
#     configured. Worked around with global -DUSE_OPENBLAS -I<blas_inc>
#     compile flags below (not a BLAS-library choice - FlexiBLAS is still
#     correct here, see the BLAS_INC/BLAS_LIB comment below).
#   - 8 of its 17 test executables call one of colorCrossQudaV(),
#     colorContractQudaV(), or innerProductQudaV(), none of which exist in
#     mainline lattice/quda (verified against the installed QUDA's headers)
#     - only some LapH-specific QUDA fork we don't have. Skipped via an
#     explicit --build --target list.
#   - TestBatchGEMM calls blasGEMMQuda(..., cublas_param) passing a
#     QudaBLASParam by value; the installed QUDA's blasGEMMQuda wants a
#     QudaBLASParam* (a real, isolated source bug in this one test file, no
#     other call site in the tree - verified). Also skipped rather than
#     patched, by design: less to maintain than a source patch, at the
#     cost of this one test binary.
#   - TestMesonContract and TestBaryonContract call cblas_zdotu, the
#     non-standard, function-return-style OpenBLAS extension (not the
#     standard cblas_zdotu_sub) that FlexiBLAS's real cblas.h on this cluster
#     doesn't declare - confirmed via the compiler's own "did you mean
#     cblas_zrotg" (a real routine FlexiBLAS does have). Exactly 7 test files
#     call cblas_zdotu tree-wide; the other 5 were already excluded above for
#     the *QudaV reason. Skipped rather than switching BLAS library again
#     (the only alternative tried, a raw OpenBLAS module, turned out to be an
#     ILP64 build with incompatible suffixed symbol names - see the
#     BLAS_INC/BLAS_LIB comment below) or hand-writing a shim (risky: a
#     complex-number return-by-value ABI mismatch would fail silently with
#     wrong numerical results, not a build error).
#   - it has zero install() rules anywhere, and CMAKE_INSTALL_PREFIX is
#     hardcoded to "." via a plain set() -> `cmake --install` is a silent
#     no-op. Worked around by copying the known build outputs ourselves.
# 11 of the 17 test executables end up skipped; the other 6 plus the main
# quda_laph executable build and link cleanly.
# A future branch that hits the same class of issues should set
# laph_build_targets/laph_install_mode too, not just laph_cmake_args.
case "$branch" in
    develop)
        # source/CMakeLists.txt is the project root (no top-level
        # CMakeLists.txt on this branch). ARCH is a PARALLEL/SERIAL string;
        # CBLAS_LIB is a path to the .so file itself (used as an imported
        # target's IMPORTED_LOCATION).
        cmake_src_dir="$SOURCE_DIR/$PKG/source"
        laph_cmake_args=(
            -DARCH="$ARCH"
            -DCBLAS_LIB="$CBLAS_LIB"
            -DCBLAS_INC="$CBLAS_INC"
        )
        laph_build_targets=()       # empty -> build the default "all" target
        laph_install_mode=cmake     # -> $CMAKE --install . (has real install() rules)
        ;;
    ccmake_compat)
        # The top-level CMakeLists.txt is now the project root (it
        # add_subdirectory(source)s the old one). PARALLEL_BUILD is a bool;
        # BLAS_LIB is a *directory* (used with link_directories()), not a
        # path to the .so file.
        cmake_src_dir="$SOURCE_DIR/$PKG"
        [[ "$ARCH" == "PARALLEL" ]] && parallel_build=ON || parallel_build=OFF

        # Use FlexiBLAS (same as every other package here), not a raw
        # OpenBLAS module: this cluster's OpenBLAS/0.3.30-GCC-14.3.0 module
        # turned out to be an ILP64 build exposing only the 64_-suffixed
        # symbol names (cblas_zaxpy64_ etc, confirmed via flags.make + the
        # compiler's own "did you mean" hints), which quda_laph's plain,
        # unsuffixed calls can never match. FlexiBLAS exists precisely to
        # present a stable, standard (unsuffixed) API to callers regardless
        # of the backend it dispatches to internally, so it's the correct
        # choice here, not a fallback.
        laph_blas_inc="$CBLAS_INC"
        laph_blas_lib="$(dirname "$CBLAS_LIB")"

        laph_cmake_args=(
            -DPARALLEL_BUILD="$parallel_build"
            -DBLAS_LIB="$laph_blas_lib"
            -DBLAS_INC="$laph_blas_inc"
            # tests/CMakeLists.txt and the QudaLaph static lib never link
            # OpenMP::OpenMP_CXX (upstream bug); these global cache flags
            # reach every target's compile/link line regardless.
            #
            # source/CMakeLists.txt also add_subdirectory()s Field/, Quarks/,
            # Dilution/, IO/, Quda_Interface/, Tasks/, and Utils/ BEFORE it
            # sets USE_OPENBLAS / the BLAS include path later in that same
            # file - CMake directory properties only propagate to
            # subdirectories added *after* the property is set, so none of
            # those directories ever see USE_OPENBLAS or -I$BLAS_INC, and
            # QudaLaphIncludes.h's `#ifdef USE_OPENBLAS #include <cblas.h>`
            # is silently skipped for all of them (undeclared cblas_* errors
            # in the QudaLaph library itself - this is independent of which
            # BLAS library BLAS_INC/BLAS_LIB point at above). Force both
            # globally as raw compiler flags to bypass the broken
            # directory-scoped CMake calls.
            -DCMAKE_CXX_FLAGS="-fopenmp -DUSE_OPENBLAS -I$laph_blas_inc"
            -DCMAKE_C_FLAGS="-fopenmp -DUSE_OPENBLAS -I$laph_blas_inc"
            -DCMAKE_EXE_LINKER_FLAGS=-fopenmp
        )
        # Skipped: TestColorCross, TestBaryonKernel, TestBaryonTripletA,
        # TestQuartet, TestQuartetKernel, TestColorContract, TestMesonDoublet,
        # TestMesonKernel - all call one of colorCrossQudaV(),
        # colorContractQudaV(), or innerProductQudaV(), a family of
        # LapH-specific QUDA extension functions that don't exist anywhere
        # in mainline lattice/quda (verified against the installed QUDA's
        # headers - see comment above).
        # Also skipped: TestBatchGEMM (blasGEMMQuda signature mismatch, see
        # comment above - a real isolated source bug, not a QUDA-fork gap).
        # Also skipped: TestMesonContract, TestBaryonContract - both call
        # cblas_zdotu (the non-standard, function-return-style OpenBLAS
        # extension, not the standard cblas_zdotu_sub), which FlexiBLAS's
        # real cblas.h on this cluster genuinely doesn't declare (confirmed
        # via the compiler error itself - "did you mean cblas_zrotg", a real
        # standard routine FlexiBLAS does have). Grepped the whole tree:
        # exactly 7 files call cblas_zdotu, and the other 5 were already
        # excluded above for the *QudaV reason - these are the last 2, no
        # more to discover for this specific issue.
        # Grepped every remaining test file below for calls to any
        # *QudaV-suffixed function or cblas_zdotu; none found. The other 6
        # of the 17 test executables build fine.
        laph_build_targets=(
            quda_laph
            TestRephase TestMomenta TestPeramSrc TestNoise
            TestBaryonTripletB TestDWF
        )
        laph_install_mode=manual    # no install() rules exist on this branch
        ;;
    *)
        echo "No CMake configuration mapping known for branch '$branch'." >&2
        echo "Add one to build-quda-laph.sh (see the 'develop'/'ccmake_compat' cases) -" >&2
        echo "check that branch's CMakeLists.txt for its project root and cache variables." >&2
        exit 1
        ;;
esac

log_compile_section "Per-branch CMake configuration"
log_compile "CMake project root : $cmake_src_dir"
log_compile "Install mode        : $laph_install_mode"
if (( ${#laph_build_targets[@]} > 0 )); then
    log_compile "Build targets       : ${laph_build_targets[*]}"
else
    log_compile "Build targets       : (default 'all' target)"
fi

# On the develop branch, quda_laph's CMakeLists.txt hardcodes
# CMAKE_CXX_STANDARD 17, but the installed QUDA headers it includes (e.g.
# array.h) now use C++20 concepts/requires-clauses and fail to parse under
# -std=c++17. QUDA itself is built as C++20 (see build-quda.sh), so bump
# quda_laph to match; this is a plain set() (not CACHE), so the
# -DCMAKE_CXX_STANDARD=20 cache default passed to cmake below would
# otherwise be silently overridden by the project itself.
#
# Other allow-listed branches (e.g. ccmake_compat) already hardcode 20
# themselves, or don't hardcode a standard at all - either way there's
# nothing to patch. So does the fork's gen-peramb branch since quda_laph
# commit 5abd064 (its CMakeLists.txt has exactly set(CMAKE_CXX_STANDARD 20)),
# whose build log therefore says "not needed". Only bail out if a branch
# hardcodes some *other* standard we don't recognize, since that would need
# this patch updated.
CMAKELISTS="$cmake_src_dir/CMakeLists.txt"
if grep -q 'set(CMAKE_CXX_STANDARD 17)' "$CMAKELISTS"; then
    sed -i 's/set(CMAKE_CXX_STANDARD 17)/set(CMAKE_CXX_STANDARD 20)/' "$CMAKELISTS"
    log_compile "CMakeLists patch    : bumped CMAKE_CXX_STANDARD 17 -> 20 in $CMAKELISTS"
elif grep -q 'set(CMAKE_CXX_STANDARD [0-9]*)' "$CMAKELISTS" && ! grep -q 'set(CMAKE_CXX_STANDARD 20)' "$CMAKELISTS"; then
    echo "$CMAKELISTS sets CMAKE_CXX_STANDARD to something other than 17 or 20;" >&2
    echo "check whether it still needs patching to 20 for the installed QUDA headers." >&2
    exit 1
else
    log_compile "CMakeLists patch    : not needed ($CMAKELISTS already targets C++20+, or hardcodes no standard)"
fi

# Where the generalized perambulators are contracted. quda_laph commit 305cc6c
# (generalized-perambulator branch) added the cache option GENPERAMB_CONTRACT
# to source/CMakeLists.txt:
#   HOST   (quda_laph's default) - host CBLAS zgemm on the CPU;
#   CUBLAS - cuBLAS on the GPU: defines USE_CUBLAS_CONTRACTION, which turns
#            on the GPU code of gen_perambulator_gpu.cc (the file is always
#            compiled, but its whole body is inside #ifdef
#            USE_CUBLAS_CONTRACTION, so HOST builds compile it empty), and
#            links CUDA::cublas, CUDA::cudart_static and
#            CUDA::cuda_driver. These targets already
#            exist after the project's find_package(QUDA), because QUDA's CMake
#            package runs find_dependency(CUDAToolkit), so no module or flag
#            beyond -DGENPERAMB_CONTRACT is needed.
# The same commit also links OpenMP::OpenMP_CXX when CMake finds OpenMP (it
# does with GCC), so such a source is compiled with -fopenmp in both modes,
# without any flag from here.
#
# The option exists only on new enough sources: upstream develop and
# ccmake_compat don't have it, and CMake would only warn about an unused
# -DGENPERAMB_CONTRACT there, making the build log claim a GPU contraction that
# isn't in the binary. So the flag is passed only when the project's own
# CMakeLists.txt (the same file as the C++20 patch above) names the option;
# grep -w matches the whole word, so a longer name containing it doesn't count.
# Without the option, an explicit --genperamb-contract stops the build (the
# requested build can't be made), while the setup_env.sh default is left out
# and the build goes on as before.
if grep -qw 'GENPERAMB_CONTRACT' "$CMAKELISTS"; then
    laph_cmake_args+=(-DGENPERAMB_CONTRACT="$contract_choice")
    contract_status="$contract_choice"
    if $contract_from_cli; then
        contract_status+=" (from --genperamb-contract)"
    else
        contract_status+=" (from setup_env.sh)"
    fi
elif $contract_from_cli; then
    # Written to the build log too, so that its "failed" result says why.
    log_compile "GENPERAMB_CONTRACT  : requested $contract_choice, but $CMAKELISTS has no GENPERAMB_CONTRACT option"
    echo "--genperamb-contract $contract_choice needs a quda_laph source with the GENPERAMB_CONTRACT option" >&2
    echo "(commit 305cc6c or later of the generalized-perambulator branch); $CMAKELISTS has none." >&2
    echo "Build without --genperamb-contract, or from a source that has the option." >&2
    exit 1
else
    contract_status="not passed ($CMAKELISTS has no GENPERAMB_CONTRACT option)"
fi
log_compile "GENPERAMB_CONTRACT  : $contract_status"

echo "QUDA_DIR       = $QUDA_INSTALL_DIR"
echo "GPUTOOLKIT_DIR = $GPUTOOLKIT_DIR"
if [[ "$branch" == ccmake_compat ]]; then
    echo "BLAS_LIB       = $laph_blas_lib (FlexiBLAS)"
    echo "BLAS_INC       = $laph_blas_inc (FlexiBLAS)"
else
    echo "CBLAS_LIB      = $CBLAS_LIB"
    echo "CBLAS_INC      = $CBLAS_INC"
fi
echo "GENPERAMB_CONTRACT = $contract_status"

pushd "$BUILD_DIR/$PKG" > /dev/null

cmake_args=(
    -S "$cmake_src_dir" -B "$BUILD_DIR/$PKG"
    -DCMAKE_CXX_COMPILER="$CXX"
    -DCMAKE_C_COMPILER="$CC"
    -DCMAKE_INSTALL_PREFIX="$INSTALL_DIR/$PKG"
    -DCMAKE_CXX_STANDARD=20
    -DHOSTCBLAS="$HOSTCBLAS"
    -DQUDA_DIR="$QUDA_INSTALL_DIR"
    -DGPUTOOLKIT_DIR="$GPUTOOLKIT_DIR"
    -DCMAKE_BUILD_TYPE="RELEASE"
    "${laph_cmake_args[@]}"
)

log_compile_section "Commands"
# CMAKE_EXTRA_FLAGS and CMAKE_MAKE_FLAGS (setup_env.sh) each hold several flags in
# one string ("--parallel 128"), so they are left unquoted on purpose: the shell
# splits them at spaces into separate arguments (wiki/Configuring-the-build-scripts.md).
# The directives tell shellcheck (SC2086, "double quote to prevent word
# splitting") that this splitting is intended.
# shellcheck disable=SC2086
run_logged "$CMAKE" "${cmake_args[@]}" $CMAKE_EXTRA_FLAGS

# Whether this quda_laph can use the exponentiated clover term
# (<ExponentialClover/>, exponential_clover: true in a run_details yaml).
# Since quda_laph commit 94c6c4f, its configure step compiles a small test
# program against QUDA's quda.h and defines HAVE_CLOVER_EXPONENTIAL if QUDA's
# struct QudaInvertParam has the field clover_exponential: only a QUDA that
# implements the term has it, upstream QUDA (build-quda.sh's default) does not.
# CMake prints the answer in its configuration summary, but the build log never
# holds CMake's output, so it is read here from the build folder's
# CMakeCache.txt, where check_struct_has_member() keeps it as
# "HAVE_CLOVER_EXPONENTIAL:INTERNAL=1" (found) or "...=" (not found). A source
# without the check (older ones, the upstream branches) has no such line.
# Logged before the compile, so that a failed build has it too. grep -m1
# returns at most one line; "|| true" keeps a missing line from stopping the
# script under set -e/pipefail.
clover_cache_line=$(grep -m1 '^HAVE_CLOVER_EXPONENTIAL:INTERNAL=' "$BUILD_DIR/$PKG/CMakeCache.txt" || true)
case "$clover_cache_line" in
    "")
        clover_status="not checked (source without the check: quda_laph before 94c6c4f, or upstream)" ;;
    *=1)
        clover_status="yes (QUDA's QudaInvertParam has clover_exponential)" ;;
    *)
        clover_status="no (QUDA without clover_exponential: jobs with exponential_clover: true are refused)" ;;
esac
log_compile "Exponential clover  : $clover_status"
echo "Exponential clover = $clover_status"

if (( ${#laph_build_targets[@]} > 0 )); then
    target_flags=()
    for t in "${laph_build_targets[@]}"; do
        target_flags+=(--target "$t")
    done
    # shellcheck disable=SC2086
    run_logged "$CMAKE" --build . "${target_flags[@]}" $CMAKE_MAKE_FLAGS
else
    # shellcheck disable=SC2086
    run_logged "$CMAKE" --build . $CMAKE_MAKE_FLAGS
fi

if [[ "$laph_install_mode" == manual ]]; then
    # No install() rules exist on this branch (see case statement above) -
    # copy the binaries we know we built rather than relying on
    # `cmake --install`, which would silently do nothing.
    run_logged mkdir -p "$INSTALL_DIR/$PKG/bin/tests" "$INSTALL_DIR/$PKG/lib"
    run_logged cp quda_laph "$INSTALL_DIR/$PKG/bin/"
    run_logged cp source/libQudaLaph.a "$INSTALL_DIR/$PKG/lib/"
    for t in "${laph_build_targets[@]}"; do
        [[ "$t" == quda_laph ]] && continue
        run_logged cp "tests/$t" "$INSTALL_DIR/$PKG/bin/tests/"
    done
else
    run_logged "$CMAKE" --install .
fi
popd > /dev/null

log_compile "Installed to : $INSTALL_DIR/$PKG"
echo "quda_laph installed to $INSTALL_DIR/$PKG"

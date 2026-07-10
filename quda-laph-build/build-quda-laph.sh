#!/bin/bash
# Clone, configure, build, and install quda_laph (develop branch by default,
# see --help; develop has LAPH_CHECK_PERAMBULATORS + LAPH_MERGE). The CMake
# project root and several cache variable names differ between allow-listed
# branches (develop vs. ccmake_compat) - see the per-branch case statement
# below, which is the single source of truth for how each branch is
# configured.
#
# Requires an existing QUDA install produced by quda-build/build-quda.sh
# (must be QUDA_MPI=ON, QUDA_INTERFACE_QDP=ON).
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" &> /dev/null && pwd)"
source "$SCRIPT_DIR/aux_scripts/config.sh"

PKG=quda_laph

usage() {
    cat <<EOF
Usage: $(basename "$0") [options]

  --branch <name>          Branch to build (default: $QUDA_LAPH_DEFAULT_BRANCH).
  --commit latest|known-good|<sha>
                            Which point on that branch to build (default: $QUDA_LAPH_DEFAULT_COMMIT).
  --repo-url <url>          Override the remote entirely (e.g. a personal fork).
                            Pairs with --branch (default: $QUDA_LAPH_DEFAULT_BRANCH); disables the
                            branch allow-list check.
  -i, --interactive         Pick a build option (branch + stable/latest, or a
                            private fork) from a single menu instead of flags.
  --list                    Show the allow-listed remotes/branches/known-good commits.
  -h, --help                Show this help.
EOF
}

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
skip_branch_check=false
interactive=false

while [[ $# -gt 0 ]]; do
    case "$1" in
        --branch) branch=$2; shift 2 ;;
        --commit) commit_choice=$2; shift 2 ;;
        --repo-url) repo_url=$2; skip_branch_check=true; shift 2 ;;
        -i|--interactive) interactive=true; shift ;;
        --list) list_versions; exit 0 ;;
        -h|--help) usage; exit 0 ;;
        *) echo "Unknown option: $1" >&2; usage >&2; exit 1 ;;
    esac
done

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

    echo "Select a build option:"
    select opt in "${menu_labels[@]}"; do
        idx=$((REPLY - 1))
        (( idx >= 0 && idx < ${#menu_labels[@]} )) || continue
        if (( idx == ${#menu_labels[@]} - 1 )); then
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

if [[ -z "$repo_url" ]]; then
    if [[ -z "${QUDA_LAPH_REMOTES[$remote_name]+x}" ]]; then
        echo "Unknown remote '$remote_name'. Allow-listed remotes: ${!QUDA_LAPH_REMOTES[*]}" >&2
        exit 1
    fi
    repo_url="${QUDA_LAPH_REMOTES[$remote_name]}"
fi

if ! $skip_branch_check && [[ -z "${QUDA_LAPH_BRANCHES[$branch]+x}" ]]; then
    echo "Unknown branch '$branch'. Allow-listed branches: ${!QUDA_LAPH_BRANCHES[*]}" >&2
    echo "(pass --repo-url to build an arbitrary fork/branch)" >&2
    exit 1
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
        if [[ "$commit_choice" =~ ^[0-9a-fA-F]{7,40}$ ]]; then
            git_ref="$commit_choice"
        else
            echo "Invalid --commit value '$commit_choice' (expected latest, known-good, or a commit SHA)" >&2
            exit 1
        fi
        ;;
esac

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

echo "Building $PKG from $repo_url"
echo "  branch: $branch"
echo "  ref:    $git_ref"

guard_existing_build "$PKG" "$SCRIPT_DIR/clean-quda-laph.sh" \
    "$SOURCE_DIR/$PKG" "$BUILD_DIR/$PKG" "$INSTALL_DIR/$PKG"

mkdir -p "$BUILD_DIR/$PKG" "$INSTALL_DIR/$PKG"

clone_ref "$repo_url" "$git_ref" "$SOURCE_DIR/$PKG"

# quda_laph's build system is NOT identical across branches: which
# directory is the actual CMake project root, and the names/shapes of a
# handful of cache variables, differ. Each allow-listed branch needs an
# entry here; unrecognized branches fail fast with a clear message rather
# than guessing.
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
        ;;
    ccmake_compat)
        # The top-level CMakeLists.txt is now the project root (it
        # add_subdirectory(source)s the old one). PARALLEL_BUILD is a bool;
        # BLAS_LIB is a *directory* (used with link_directories()), not a
        # path to the .so file, so derive it from CBLAS_LIB.
        cmake_src_dir="$SOURCE_DIR/$PKG"
        [[ "$ARCH" == "PARALLEL" ]] && parallel_build=ON || parallel_build=OFF
        laph_cmake_args=(
            -DPARALLEL_BUILD=$parallel_build
            -DBLAS_LIB="$(dirname "$CBLAS_LIB")"
            -DBLAS_INC="$CBLAS_INC"
        )
        ;;
    *)
        echo "No CMake configuration mapping known for branch '$branch'." >&2
        echo "Add one to build-quda-laph.sh (see the 'develop'/'ccmake_compat' cases) -" >&2
        echo "check that branch's CMakeLists.txt for its project root and cache variables." >&2
        exit 1
        ;;
esac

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
# nothing to patch. Only bail out if a branch hardcodes some *other*
# standard we don't recognize, since that would need this patch updated.
CMAKELISTS="$cmake_src_dir/CMakeLists.txt"
if grep -q 'set(CMAKE_CXX_STANDARD 17)' "$CMAKELISTS"; then
    sed -i 's/set(CMAKE_CXX_STANDARD 17)/set(CMAKE_CXX_STANDARD 20)/' "$CMAKELISTS"
elif grep -q 'set(CMAKE_CXX_STANDARD [0-9]*)' "$CMAKELISTS" && ! grep -q 'set(CMAKE_CXX_STANDARD 20)' "$CMAKELISTS"; then
    echo "$CMAKELISTS sets CMAKE_CXX_STANDARD to something other than 17 or 20;" >&2
    echo "check whether it still needs patching to 20 for the installed QUDA headers." >&2
    exit 1
fi

echo "QUDA_DIR       = $QUDA_INSTALL_DIR"
echo "GPUTOOLKIT_DIR = $GPUTOOLKIT_DIR"
echo "CBLAS_LIB      = $CBLAS_LIB"
echo "CBLAS_INC      = $CBLAS_INC"

pushd "$BUILD_DIR/$PKG" > /dev/null
$CMAKE -S "$cmake_src_dir" -B "$BUILD_DIR/$PKG"                             \
       -DCMAKE_CXX_COMPILER=$CXX                                            \
       -DCMAKE_C_COMPILER=$CC                                               \
       -DCMAKE_INSTALL_PREFIX="$INSTALL_DIR/$PKG"                          \
       -DCMAKE_CXX_STANDARD=20                                              \
       -DHOSTCBLAS=$HOSTCBLAS                                               \
       -DQUDA_DIR="$QUDA_INSTALL_DIR"                                       \
       -DGPUTOOLKIT_DIR="$GPUTOOLKIT_DIR"                                   \
       -DCMAKE_BUILD_TYPE="RELEASE"                                        \
       "${laph_cmake_args[@]}"                                              \
       $CMAKE_EXTRA_FLAGS
$CMAKE --build . $CMAKE_MAKE_FLAGS
$CMAKE --install .
popd > /dev/null

echo "quda_laph installed to $INSTALL_DIR/$PKG"

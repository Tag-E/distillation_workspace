#!/bin/bash
# Clone, configure, build, and install QUDA (develop branch by default; see --help).
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" &> /dev/null && pwd)"
source "$SCRIPT_DIR/aux_scripts/config.sh"

PKG=quda

# Saved before the option-parsing while-loop below consumes "$@" via shift,
# so init_compile_log can still log the original invocation verbatim.
ORIGINAL_ARGV=("$@")

# Print the help text (-h/--help): every option, with the defaults that
# versions.sh sets (sourced by config.sh above, which is why even --help needs
# the cluster's modules). Also printed to stderr after an unknown option.
usage() {
    cat <<EOF
Usage: $(basename "$0") [options]

  --branch <name>          Branch to build (default: $QUDA_DEFAULT_BRANCH).
  --commit latest|known-good|<sha>
                            Which point on that branch to build (default: $QUDA_DEFAULT_COMMIT).
                            A <sha> must be the full 40-character commit SHA.
  --repo-url <url>          Override the remote entirely (e.g. a personal fork).
                            Pairs with --branch (default: $QUDA_DEFAULT_BRANCH); disables the
                            branch allow-list check.
  --repo-path <dir>         Build from a local directory instead of cloning; copies it into
                            place (never symlinks - the source tree may be patched during
                            configure). Mutually exclusive with --repo-url; --branch/--commit
                            are ignored (they only ever applied to the git checkout).
  -i, --interactive         Pick a build option (branch + stable/latest, a private
                            fork, or a local copy) from a single menu instead of flags.
  --clover-dynamic          Build with -DQUDA_CLOVER_DYNAMIC=ON (invert the clover term on
                            the fly inside every dslash instead of storing its inverse).
                            Default is OFF - quda_laph's exponential clover term
                            (clover_exponential) needs both this and
                            QUDA_CLOVER_RECONSTRUCT off, so a warning is printed whenever
                            either one is turned on.
  --clover-reconstruct      Build with -DQUDA_CLOVER_RECONSTRUCT=ON (compressed clover
                            storage). Requires --clover-dynamic (QUDA's own CMake refuses
                            QUDA_CLOVER_RECONSTRUCT=ON without QUDA_CLOVER_DYNAMIC=ON).
                            Default is OFF - the compression is only valid for the linear
                            clover term and silently corrupts the exponential clover term
                            (clover_exponential), so it stays off unless asked for
                            explicitly.
  --list                    Show the allow-listed remotes/branches/known-good commits.
  -h, --help                Show this help.

Upstream QUDA has no exponentiated clover term (no clover_exponential in its
QudaInvertParam): for exponential_clover: true, build a QUDA that has it with
--repo-path or --repo-url (see wiki/Clover-term-build-options.md#which-quda).
EOF
}

# Print the allow-list of aux_scripts/versions.sh (--list): the known remotes
# (name -> URL) and the allow-listed branches, each with its registered
# known-good commit, if any (what --commit known-good builds: "stable" in the
# -i menu).
list_versions() {
    echo "Allow-listed remotes:"
    for r in "${!QUDA_REMOTES[@]}"; do
        echo "  $r -> ${QUDA_REMOTES[$r]}"
    done
    echo "Allow-listed branches:"
    for b in "${QUDA_BRANCH_ORDER[@]}"; do
        echo "  $b (known-good: ${QUDA_KNOWN_GOOD[$b]:-<none registered>})"
    done
}

# Warning text for a build with QUDA_CLOVER_DYNAMIC and/or QUDA_CLOVER_RECONSTRUCT
# turned on (callers only invoke it in that case). Written to stdout so the same
# text can go both to the terminal (clover_warning >&2) and into the compile log
# (log_compile "$(clover_warning)"). Reads the clover_*/clover_*_flag globals,
# so it must only be called after they are resolved below.
#   - RECONSTRUCT=ON: the compression assumes an identity that only the linear
#     clover term satisfies, so the exponential term comes out wrong.
#   - DYNAMIC=ON, RECONSTRUCT=OFF: quda_laph computes the clover term on the GPU
#     (loadCloverQuda(NULL, NULL, ...) -> createCloverQuda), which then calls
#     cloverInvert(clover, /*trlog only=*/ Reconstruct() = false). With dynamic
#     clover there is no separate inverse field - the "inverse" accessor aliases
#     the clover term itself - so the term is overwritten by its own inverse,
#     and the dslash then inverts that again on the fly. That hits the linear
#     clover term too, hence the extra line.
clover_warning() {
    cat <<EOF
WARNING: building QUDA with QUDA_CLOVER_DYNAMIC=$clover_dynamic_flag and QUDA_CLOVER_RECONSTRUCT=$clover_reconstruct_flag.
  quda_laph runs with the exponential clover action (exponential_clover: true in a
  quda-laph-run run_details yaml) cannot be used reliably with this build. Rebuild
  without --clover-dynamic/--clover-reconstruct for exponential-clover runs.
EOF
    if $clover_dynamic && ! $clover_reconstruct; then
        cat <<EOF
  QUDA_CLOVER_DYNAMIC=ON with QUDA_CLOVER_RECONSTRUCT=OFF also affects the LINEAR
  clover term in quda_laph: QUDA's createCloverQuda() overwrites the clover term
  with its own inverse in this combination (see wiki/Clover-term-build-options.md).
EOF
    fi
}

branch="$QUDA_DEFAULT_BRANCH"
commit_choice="$QUDA_DEFAULT_COMMIT"
remote_name="$QUDA_DEFAULT_REMOTE"
repo_url=""
repo_path=""
skip_branch_check=false
interactive=false
clover_dynamic=false
clover_reconstruct=false

while [[ $# -gt 0 ]]; do
    case "$1" in
        --branch) branch=$2; shift 2 ;;
        --commit) commit_choice=$2; shift 2 ;;
        --repo-url) repo_url=$2; skip_branch_check=true; shift 2 ;;
        --repo-path) repo_path=$2; shift 2 ;;
        -i|--interactive) interactive=true; shift ;;
        --clover-dynamic) clover_dynamic=true; shift ;;
        --clover-reconstruct) clover_reconstruct=true; shift ;;
        --list) list_versions; exit 0 ;;
        -h|--help) usage; exit 0 ;;
        *) echo "Unknown option: $1" >&2; usage >&2; exit 1 ;;
    esac
done

if $interactive; then
    # One menu, built from the allow-list: "<branch> (stable)" (only if a
    # known-good commit is registered) and "<branch> (latest)" for each
    # branch in QUDA_BRANCH_ORDER, plus a trailing custom-fork entry.
    menu_labels=()
    menu_branch=()
    menu_commit=()
    for b in "${QUDA_BRANCH_ORDER[@]}"; do
        if [[ -n "${QUDA_KNOWN_GOOD[$b]+x}" ]]; then
            menu_labels+=("$b (stable)")
            menu_branch+=("$b")
            menu_commit+=("known-good")
        fi
        menu_labels+=("$b (latest)")
        menu_branch+=("$b")
        menu_commit+=("latest")
    done
    menu_labels+=("private fork (specify URL, branch, commit)")
    menu_labels+=("local copy (specify path)")

    echo "Select a build option:"
    # `select` needs a variable name, but the choice is read from $REPLY (the
    # number typed), so `opt` itself is never used: hence the directive.
    # shellcheck disable=SC2034
    select opt in "${menu_labels[@]}"; do
        idx=$((REPLY - 1))
        (( idx >= 0 && idx < ${#menu_labels[@]} )) || continue
        if (( idx == ${#menu_labels[@]} - 1 )); then
            read -rp "Local path: " repo_path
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

# QUDA's own CMakeLists.txt rejects QUDA_CLOVER_RECONSTRUCT=ON without
# QUDA_CLOVER_DYNAMIC=ON (a SEND_ERROR at configure time). Catch that here,
# before anything is cleaned, cloned or logged, instead of failing only at the
# cmake step after a full clone.
if $clover_reconstruct && ! $clover_dynamic; then
    echo "--clover-reconstruct requires --clover-dynamic (QUDA rejects QUDA_CLOVER_RECONSTRUCT=ON without QUDA_CLOVER_DYNAMIC=ON)" >&2
    exit 1
fi

# Turn the two booleans into the ON/OFF values passed to cmake below (and shown
# by clover_warning / the compile log).
clover_dynamic_flag="OFF"
if $clover_dynamic; then
    clover_dynamic_flag="ON"
fi
clover_reconstruct_flag="OFF"
if $clover_reconstruct; then
    clover_reconstruct_flag="ON"
fi

# Any non-default clover setting is a valid QUDA build, but not one that
# quda_laph's exponential clover term can rely on - say so up front, before
# any clean-up prompt and the long build that follows.
if $clover_dynamic || $clover_reconstruct; then
    clover_warning >&2
fi

git_ref=""
if [[ -z "$repo_path" ]]; then
    if [[ -z "$repo_url" ]]; then
        if [[ -z "${QUDA_REMOTES[$remote_name]+x}" ]]; then
            echo "Unknown remote '$remote_name'. Allow-listed remotes: ${!QUDA_REMOTES[*]}" >&2
            exit 1
        fi
        repo_url="${QUDA_REMOTES[$remote_name]}"
    fi

    if ! $skip_branch_check && [[ -z "${QUDA_BRANCHES[$branch]+x}" ]]; then
        echo "Unknown branch '$branch'. Allow-listed branches: ${!QUDA_BRANCHES[*]}" >&2
        echo "(pass --repo-url or --repo-path to build an arbitrary fork/branch/local checkout)" >&2
        exit 1
    fi

    case "$commit_choice" in
        latest)
            git_ref="$branch"
            ;;
        known-good)
            if [[ -z "${QUDA_KNOWN_GOOD[$branch]+x}" ]]; then
                echo "No known-good commit registered for branch '$branch' in aux_scripts/versions.sh" >&2
                exit 1
            fi
            git_ref="${QUDA_KNOWN_GOOD[$branch]}"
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

if [[ -n "$repo_path" ]]; then
    echo "Building $PKG from local path $repo_path"
else
    echo "Building $PKG from $repo_url"
    echo "  branch: $branch"
    echo "  ref:    $git_ref"
fi

init_compile_log "$PKG" "${ORIGINAL_ARGV[@]}"
log_compile_section "Repository"
if [[ -n "$repo_path" ]]; then
    log_compile "Local source path : $repo_path"
else
    log_compile "Repository URL   : $repo_url"
    log_compile "Branch           : $branch"
    log_compile "Commit selector  : $commit_choice"
    log_compile "Git ref resolved : $git_ref"
fi

log_compile_section "Environment"
log_compile_modules
log_compile_vars CC CXX CMAKE GPU_ARCH CMAKE_EXTRA_FLAGS CMAKE_MAKE_FLAGS \
    BASE_DIR SOURCE_DIR BUILD_DIR INSTALL_DIR RESOURCE_DIR

guard_existing_build "$PKG" "$SCRIPT_DIR/clean-quda.sh" \
    "$SOURCE_DIR/$PKG" "$BUILD_DIR/$PKG" "$INSTALL_DIR/$PKG"

# guard_existing_build may have just run clean-quda.sh, which also wipes
# RESOURCE_DIR (config.sh only created it once, before the guard ran) - so
# recreate it here too, not just BUILD_DIR/INSTALL_DIR.
mkdir -p "$BUILD_DIR/$PKG" "$INSTALL_DIR/$PKG" "$RESOURCE_DIR"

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

log_compile_section "Clover options"
log_compile "QUDA_CLOVER_DYNAMIC     : $clover_dynamic_flag"
log_compile "QUDA_CLOVER_RECONSTRUCT : $clover_reconstruct_flag"
if $clover_dynamic || $clover_reconstruct; then
    log_compile "$(clover_warning)"
fi

pushd "$BUILD_DIR/$PKG" > /dev/null

cmake_args=(
    -S "$SOURCE_DIR/$PKG" -B "$BUILD_DIR/$PKG"
    -DCMAKE_CXX_COMPILER="$CXX"
    -DCMAKE_C_COMPILER="$CC"
    -DCMAKE_INSTALL_PREFIX="$INSTALL_DIR/$PKG"
    -DCMAKE_CXX_STANDARD=20
    -DCMAKE_CXX_EXTENSIONS=OFF
    -DQUDA_GPU_ARCH="$GPU_ARCH"
    -DQUDA_DIRAC_DEFAULT_OFF=ON
    -DQUDA_DIRAC_WILSON=ON
    -DQUDA_DIRAC_CLOVER=ON
    -DQUDA_DIRAC_LAPLACE=ON
    -DQUDA_DIRAC_CLOVER_HASENBUSCH=OFF
    -DQUDA_DIRAC_DOMAIN_WALL=OFF
    -DQUDA_MDW_FUSED_LS_LIST="8,12,16,20"
    -DQUDA_DIRAC_STAGGERED=OFF
    -DQUDA_DIRAC_TWISTED_MASS=OFF
    -DQUDA_DIRAC_TWISTED_CLOVER=OFF
    -DQUDA_CLOVER_DYNAMIC="$clover_dynamic_flag"
    -DQUDA_CLOVER_RECONSTRUCT="$clover_reconstruct_flag"
    -DQUDA_QDPJIT=OFF
    -DQUDA_INTERFACE_QDPJIT=OFF
    -DQUDA_INTERFACE_MILC=OFF
    -DQUDA_INTERFACE_CPS=OFF
    -DQUDA_INTERFACE_QDP=ON
    -DQUDA_INTERFACE_TIFR=OFF
    -DQUDA_QIO=OFF
    -DQUDA_OPENMP=ON
    -DQUDA_MPI=ON
    -DQUDA_QMP=OFF
    -DQUDA_MULTIGRID=ON
    -DQUDA_NVSHMEM=OFF
    -DQUDA_MAX_MULTI_BLAS_N=9
    -DQUDA_DOWNLOAD_EIGEN=ON
    -DQUDA_EIGEN_VERSION=3.4.0
    -DQUDA_DOWNLOAD_USQCD=OFF
    -DCMAKE_BUILD_TYPE="RELEASE"
    -DBUILD_SHARED_LIBS=ON
    -DQUDA_BUILD_SHAREDLIB=ON
    -DQUDA_BUILD_ALL_TESTS=ON
    -DQUDA_CTEST_DISABLE_BENCHMARKS=OFF
    -DQUDA_BACKWARDS=ON
)

log_compile_section "Commands"
# CMAKE_EXTRA_FLAGS and CMAKE_MAKE_FLAGS (setup_env.sh) each hold several flags in
# one string ("--parallel 128"), so they are left unquoted on purpose: the shell
# splits them at spaces into separate arguments (wiki/Configuring-the-build-scripts.md).
# The directives tell shellcheck (SC2086, "double quote to prevent word
# splitting") that this splitting is intended.
# shellcheck disable=SC2086
run_logged "$CMAKE" "${cmake_args[@]}" $CMAKE_EXTRA_FLAGS
# shellcheck disable=SC2086
run_logged "$CMAKE" --build . $CMAKE_MAKE_FLAGS
run_logged "$CMAKE" --install .
popd > /dev/null

log_compile "Installed to     : $INSTALL_DIR/$PKG"
echo "QUDA installed to $INSTALL_DIR/$PKG"

# Repeat the warning printed before the build: by now it has scrolled far out
# of view behind the compiler output.
if $clover_dynamic || $clover_reconstruct; then
    clover_warning >&2
fi

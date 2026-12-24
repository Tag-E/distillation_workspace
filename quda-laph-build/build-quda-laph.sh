#!/bin/bash
# Fetch (or copy), configure, build, and install quda_laph: the fork https://github.com/Tag-E/quda_laph, branch
# gen-peramb, the only quda_laph the workspace supports (see aux_scripts/versions.sh and --help).
#
# Which commit: the known-good ("stable") commit of versions.sh by default, the newest commit of the branch with
# --commit latest, a given full SHA with --commit <sha>, or a local checkout with --repo-path (copied, never fetched:
# for a checkout with changes of your own, or a machine without access to GitHub). Every source must be quda_laph
# commit 5deb7e3 or later (QUDA_LAPH_MIN_COMMIT of versions.sh): an older one is refused before CMake runs, as the job
# generator refuses its binary.
#
# Upstream's branches develop and ccmake_compat (cosmon-collaboration/quda_laph) had their own CMake layouts, which
# this script supported until workspace commit 5f70b9d (wiki/quda_laph-branches.md).
#
# The fork's CMake project is source/CMakeLists.txt. Besides the options every build passes (compilers, QUDA, CBLAS,
# the CUDA toolkit), it gets -DGENPERAMB_CONTRACT: where the generalized perambulators are contracted, HOST (CPU) or
# CUBLAS (GPU). The default comes from aux_scripts/setup_env.sh, --genperamb-contract overrides it.
#
# Requires an existing QUDA install produced by quda-build/build-quda.sh (must be QUDA_MPI=ON, QUDA_INTERFACE_QDP=ON).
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

Builds quda_laph from $QUDA_LAPH_REPO_URL, branch $QUDA_LAPH_BRANCH.

  --commit latest|known-good|<sha>
                            Which commit of $QUDA_LAPH_BRANCH to build (default: $QUDA_LAPH_DEFAULT_COMMIT).
                            known-good: the tested commit of aux_scripts/versions.sh ("stable");
                            latest: the newest commit of the branch; <sha>: a full 40-character
                            commit SHA of the fork.
  --repo-path <dir>         Build from a local checkout of the fork instead of fetching; copies it
                            into place (never symlinks). --commit is then ignored.
  -i, --interactive         Pick stable, latest, or a local copy from a menu instead of flags.
  --genperamb-contract HOST|CUBLAS
                            Where the generalized perambulators (LAPH_GENER_PERAMBULATORS)
                            are contracted: HOST (CPU, host CBLAS) or CUBLAS (GPU, cuBLAS)
                            (default: $GENPERAMB_CONTRACT, from aux_scripts/setup_env.sh).
  --list                    Show the repository, the branch, and the known-good commit.
  -h, --help                Show this help.

Every source must be quda_laph commit $QUDA_LAPH_MIN_COMMIT or later.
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

# Print what aux_scripts/versions.sh pins (--list): the repository, the branch
# that --commit latest follows, the known-good commit ("stable" in the -i menu)
# and the oldest commit that is accepted at all.
list_versions() {
    echo "Repository        : $QUDA_LAPH_REPO_URL"
    echo "Branch            : $QUDA_LAPH_BRANCH (--commit latest)"
    echo "Known-good commit : $QUDA_LAPH_KNOWN_GOOD (--commit known-good, the default)"
    echo "Oldest accepted   : $QUDA_LAPH_MIN_COMMIT"
}

commit_choice="$QUDA_LAPH_DEFAULT_COMMIT"
repo_path=""
interactive=false
# Where the generalized perambulators are contracted (quda_laph's
# GENPERAMB_CONTRACT, see setup_env.sh): the machine default from
# setup_env.sh, unless --genperamb-contract overrides it below. The flag
# contract_from_cli only says, in the messages and the build log, where the
# value came from.
contract_choice="$GENPERAMB_CONTRACT"
contract_from_cli=false

while [[ $# -gt 0 ]]; do
    case "$1" in
        --commit) commit_choice=$2; shift 2 ;;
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
    # One menu: the known-good commit, the newest commit of the branch, or a
    # local checkout. `select` prints the numbered entries and reads a number.
    menu_labels=(
        "$QUDA_LAPH_BRANCH (stable: ${QUDA_LAPH_KNOWN_GOOD:0:7})"
        "$QUDA_LAPH_BRANCH (latest)"
        "local copy (specify path)"
    )
    echo "Select a build option:"
    # `select` needs a variable name, but the choice is read from $REPLY (the
    # number typed), so `opt` itself is never used: hence the directive.
    # shellcheck disable=SC2034
    select opt in "${menu_labels[@]}"; do
        case "$REPLY" in
            1) commit_choice=known-good ;;
            2) commit_choice=latest ;;
            3) read -rp "Local path: " repo_path ;;
            *) continue ;;
        esac
        break
    done
fi

# The git ref to fetch: a branch name (latest) or a full commit SHA. Not needed
# for a local copy, which is taken as it is.
git_ref=""
if [[ -z "$repo_path" ]]; then
    case "$commit_choice" in
        latest)
            git_ref="$QUDA_LAPH_BRANCH"
            ;;
        known-good)
            git_ref="$QUDA_LAPH_KNOWN_GOOD"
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

if [[ ! -d "$QUDA_INSTALL_DIR" ]]; then
    echo "QUDA install not found at $QUDA_INSTALL_DIR"
    # At the end of the input (stdin closed or /dev/null) read fails: the answer is then empty, i.e. "no",
    # and the script says why it stops instead of ending without a word under set -e.
    read -rp "Build QUDA now via $QUDA_BASE_DIR/build-quda.sh? [y/N] " reply || reply=""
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
else
    echo "Building $PKG from $QUDA_LAPH_REPO_URL"
    echo "  branch: $QUDA_LAPH_BRANCH"
    echo "  ref:    $git_ref"
fi

init_compile_log "$PKG" "${ORIGINAL_ARGV[@]}"
log_compile_section "Repository"
if [[ -n "$repo_path" ]]; then
    log_compile "Local source path : $repo_path"
else
    log_compile "Repository URL   : $QUDA_LAPH_REPO_URL"
    log_compile "Branch           : $QUDA_LAPH_BRANCH"
    log_compile "Commit selector  : $commit_choice"
    log_compile "Git ref resolved : $git_ref"
fi

log_compile_section "Environment"
log_compile_modules
# GENPERAMB_CONTRACT here is setup_env.sh's default; the value actually used
# (which --genperamb-contract may have overridden) is logged in the
# "CMake configuration" section below.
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
    clone_ref "$QUDA_LAPH_REPO_URL" "$git_ref" "$SOURCE_DIR/$PKG"
fi

if [[ -d "$SOURCE_DIR/$PKG/.git" ]]; then
    resolved_commit="$(git -C "$SOURCE_DIR/$PKG" rev-parse HEAD)"
    log_compile "Resolved commit  : $resolved_commit"
else
    log_compile "Resolved commit  : n/a (local copy has no .git directory)"
fi

# The fork's CMake project: source/CMakeLists.txt (there is no top-level
# CMakeLists.txt). ARCH is a PARALLEL/SERIAL string; CBLAS_LIB is the path of
# the .so file itself (used as an imported target's IMPORTED_LOCATION).
cmake_src_dir="$SOURCE_DIR/$PKG/source"
CMAKELISTS="$cmake_src_dir/CMakeLists.txt"
if [[ ! -f "$CMAKELISTS" ]]; then
    log_compile "Source check        : $CMAKELISTS is missing"
    echo "$CMAKELISTS is missing: this is not a checkout of quda_laph's $QUDA_LAPH_BRANCH branch." >&2
    exit 1
fi

# The oldest quda_laph the workspace supports: commit QUDA_LAPH_MIN_COMMIT
# (5deb7e3), recognized by the literal it introduced (QUDA_LAPH_MIN_VERSION_LITERAL,
# default_ins_times). The job generator looks for the same literal in the
# installed binary (quda-laph-run/scripts/repo_paths.py) and refuses an older
# build; checking the source here refuses it before the build, not after.
# grep -r searches every file below source/, -q only sets the exit status, -F
# takes the literal as plain text (not a regular expression).
if ! grep -rqF "$QUDA_LAPH_MIN_VERSION_LITERAL" "$cmake_src_dir"; then
    log_compile "Source check        : too old (no '$QUDA_LAPH_MIN_VERSION_LITERAL': needs $QUDA_LAPH_MIN_COMMIT or later)"
    echo "This quda_laph source is older than commit $QUDA_LAPH_MIN_COMMIT ('$QUDA_LAPH_MIN_VERSION_LITERAL'" >&2
    echo "is nowhere in $cmake_src_dir): the workspace cannot generate jobs for it." >&2
    echo "Build --commit known-good, --commit latest, or a newer checkout (wiki/Building-quda_laph.md)." >&2
    exit 1
fi
log_compile "Source check        : ok ($QUDA_LAPH_MIN_COMMIT or later)"

log_compile_section "CMake configuration"
log_compile "CMake project root : $cmake_src_dir"

# quda_laph is compiled as C++20, like QUDA (its installed headers use C++20
# concepts). The fork sets that itself since quda_laph commit 5abd064, with a
# plain set(CMAKE_CXX_STANDARD 20) that no -D option can change; upstream's
# branches set 17 and were patched here until workspace commit 5f70b9d. Every
# source older than 5abd064 is refused above already, so another value means
# that the source changed: stop rather than build it with the wrong standard.
if ! grep -q 'set(CMAKE_CXX_STANDARD 20)' "$CMAKELISTS"; then
    log_compile "C++ standard        : $CMAKELISTS does not set CMAKE_CXX_STANDARD 20"
    echo "$CMAKELISTS does not contain set(CMAKE_CXX_STANDARD 20): the installed QUDA headers need C++20." >&2
    echo "Check the source's CMakeLists.txt, and this script, before building." >&2
    exit 1
fi
log_compile "C++ standard        : 20 (set by $CMAKELISTS)"

# Where the generalized perambulators are contracted: quda_laph's cache option
# GENPERAMB_CONTRACT (since quda_laph commit 305cc6c, older than every accepted
# source):
#   HOST   (quda_laph's default) - host CBLAS zgemm on the CPU;
#   CUBLAS - cuBLAS on the GPU: defines USE_CUBLAS_CONTRACTION, which turns on
#            the GPU code of gen_perambulator_gpu.cc, and links CUDA::cublas,
#            CUDA::cudart_static and CUDA::cuda_driver. These targets already
#            exist after the project's find_package(QUDA), because QUDA's CMake
#            package runs find_dependency(CUDAToolkit), so no module or flag
#            beyond -DGENPERAMB_CONTRACT is needed.
# The project also links OpenMP::OpenMP_CXX when CMake finds OpenMP (it does
# with GCC), so it is compiled with -fopenmp in both modes. CMake would only
# warn about an unknown -D option, and the build log would then claim a
# contraction that is not in the binary: so the option must be in the project's
# CMakeLists.txt (grep -w matches the whole word only).
if ! grep -qw 'GENPERAMB_CONTRACT' "$CMAKELISTS"; then
    log_compile "GENPERAMB_CONTRACT  : $CMAKELISTS has no GENPERAMB_CONTRACT option"
    echo "$CMAKELISTS has no GENPERAMB_CONTRACT option (quda_laph commit 305cc6c or later has it)." >&2
    echo "Check the source's CMakeLists.txt, and this script, before building." >&2
    exit 1
fi
if $contract_from_cli; then
    contract_status="$contract_choice (from --genperamb-contract)"
else
    contract_status="$contract_choice (from setup_env.sh)"
fi
log_compile "GENPERAMB_CONTRACT  : $contract_status"

echo "QUDA_DIR       = $QUDA_INSTALL_DIR"
echo "GPUTOOLKIT_DIR = $GPUTOOLKIT_DIR"
echo "CBLAS_LIB      = $CBLAS_LIB"
echo "CBLAS_INC      = $CBLAS_INC"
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
    -DARCH="$ARCH"
    -DCBLAS_LIB="$CBLAS_LIB"
    -DCBLAS_INC="$CBLAS_INC"
    -DGENPERAMB_CONTRACT="$contract_choice"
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
# Since quda_laph commit 94c6c4f (older than every accepted source), its
# configure step compiles a small test program against QUDA's quda.h and defines
# HAVE_CLOVER_EXPONENTIAL if QUDA's struct QudaInvertParam has the field
# clover_exponential: only a QUDA that implements the term has it, upstream QUDA
# (build-quda.sh's default) does not. CMake prints the answer in its
# configuration summary, but the build log never holds CMake's output, so it is
# read here from the build folder's CMakeCache.txt, where
# check_struct_has_member() keeps it as "HAVE_CLOVER_EXPONENTIAL:INTERNAL=1"
# (found) or "...=" (not found). Logged before the compile, so that a failed
# build has it too. grep -m1 returns at most one line; "|| true" keeps a missing
# line from stopping the script under set -e/pipefail.
clover_cache_line=$(grep -m1 '^HAVE_CLOVER_EXPONENTIAL:INTERNAL=' "$BUILD_DIR/$PKG/CMakeCache.txt" || true)
case "$clover_cache_line" in
    *=1)
        clover_status="yes (QUDA's QudaInvertParam has clover_exponential)" ;;
    "")
        clover_status="unknown (no HAVE_CLOVER_EXPONENTIAL in CMakeCache.txt)" ;;
    *)
        clover_status="no (QUDA without clover_exponential: jobs with exponential_clover: true are refused)" ;;
esac
log_compile "Exponential clover  : $clover_status"
echo "Exponential clover = $clover_status"

# shellcheck disable=SC2086
run_logged "$CMAKE" --build . $CMAKE_MAKE_FLAGS
run_logged "$CMAKE" --install .
popd > /dev/null

log_compile "Installed to : $INSTALL_DIR/$PKG"
echo "quda_laph installed to $INSTALL_DIR/$PKG"

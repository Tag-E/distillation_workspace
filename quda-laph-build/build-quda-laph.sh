#!/bin/bash
# Clone, configure, build, and install quda_laph (develop branch: has
# LAPH_CHECK_PERAMBULATORS + LAPH_MERGE). develop uses source/CMakeLists.txt
# (no top-level CMakeLists) and requires the cache vars ARCH, HOSTCBLAS,
# QUDA_DIR, GPUTOOLKIT_DIR, CBLAS_LIB, CBLAS_INC.
#
# Requires an existing QUDA install produced by quda-build/build-quda.sh
# (must be QUDA_MPI=ON, QUDA_INTERFACE_QDP=ON).
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" &> /dev/null && pwd)"
source "$SCRIPT_DIR/aux_scripts/config.sh"

PKG=quda_laph
BRANCH=develop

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

# Refuse to build over a previous checkout/build/install; offer to clean it first
existing=()
for d in "$SOURCE_DIR/$PKG" "$BUILD_DIR/$PKG" "$INSTALL_DIR/$PKG"; do
    [[ -e "$d" ]] && existing+=("$d")
done
if (( ${#existing[@]} > 0 )); then
    echo "Found an existing $PKG build:"
    printf '  - %s\n' "${existing[@]}"
    read -rp "Run clean-quda-laph.sh to remove it and continue? [y/N] " reply
    if [[ "$reply" =~ ^[Yy]$ ]]; then
        "$SCRIPT_DIR/clean-quda-laph.sh" --yes
    else
        echo "Aborting. Run ./clean-quda-laph.sh manually, then re-run this script." >&2
        exit 1
    fi
fi

mkdir -p "$BUILD_DIR/$PKG" "$INSTALL_DIR/$PKG"

pushd "$SOURCE_DIR" > /dev/null
git clone --branch "$BRANCH" --depth 1 https://github.com/cosmon-collaboration/quda_laph.git "$PKG"
popd > /dev/null

# quda_laph/source/CMakeLists.txt hardcodes CMAKE_CXX_STANDARD 17, but the
# installed QUDA headers it includes (e.g. array.h) now use C++20 concepts/
# requires-clauses and fail to parse under -std=c++17. QUDA itself is built
# as C++20 (see build-quda.sh), so bump quda_laph to match; this is a plain
# set() (not CACHE), so -DCMAKE_CXX_STANDARD=20 on the command line below
# would otherwise be silently overridden by the project itself.
CMAKELISTS="$SOURCE_DIR/$PKG/source/CMakeLists.txt"
if ! grep -q 'set(CMAKE_CXX_STANDARD 17)' "$CMAKELISTS"; then
    echo "Expected 'set(CMAKE_CXX_STANDARD 17)' not found in $CMAKELISTS" >&2
    echo "Upstream quda_laph may have changed; check its C++ standard manually." >&2
    exit 1
fi
sed -i 's/set(CMAKE_CXX_STANDARD 17)/set(CMAKE_CXX_STANDARD 20)/' "$CMAKELISTS"

echo "QUDA_DIR       = $QUDA_INSTALL_DIR"
echo "GPUTOOLKIT_DIR = $GPUTOOLKIT_DIR"
echo "CBLAS_LIB      = $CBLAS_LIB"
echo "CBLAS_INC      = $CBLAS_INC"

pushd "$BUILD_DIR/$PKG" > /dev/null
$CMAKE -S "$SOURCE_DIR/$PKG/source" -B "$BUILD_DIR/$PKG"                    \
       -DCMAKE_CXX_COMPILER=$CXX                                            \
       -DCMAKE_C_COMPILER=$CC                                               \
       -DCMAKE_INSTALL_PREFIX="$INSTALL_DIR/$PKG"                          \
       -DARCH=$ARCH                                                         \
       -DHOSTCBLAS=$HOSTCBLAS                                               \
       -DQUDA_DIR="$QUDA_INSTALL_DIR"                                       \
       -DGPUTOOLKIT_DIR="$GPUTOOLKIT_DIR"                                   \
       -DCBLAS_LIB="$CBLAS_LIB"                                             \
       -DCBLAS_INC="$CBLAS_INC"                                            \
       -DCMAKE_BUILD_TYPE="RELEASE"                                        \
       $CMAKE_EXTRA_FLAGS
$CMAKE --build . $CMAKE_MAKE_FLAGS
$CMAKE --install .
popd > /dev/null

echo "quda_laph installed to $INSTALL_DIR/$PKG"

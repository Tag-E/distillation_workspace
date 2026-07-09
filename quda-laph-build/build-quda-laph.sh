#!/bin/bash
# Build quda_laph from the develop branch (has LAPH_CHECK_PERAMBULATORS + LAPH_MERGE).
# develop uses source/CMakeLists.txt (no top-level CMakeLists) and requires the cache
# vars ARCH, HOSTCBLAS, QUDA_DIR, GPUTOOLKIT_DIR, CBLAS_LIB, CBLAS_INC.
source config.sh
PKG=quda_laph
BRANCH=develop

rm -rf $SOURCE_DIR/$PKG
rm -rf $BUILD_DIR/$PKG
mkdir -p $BUILD_DIR/$PKG $INSTALL_DIR/$PKG

pushd $SOURCE_DIR
git clone --branch $BRANCH https://github.com/cosmon-collaboration/quda_laph.git $PKG
popd

# QUDA install produced by build-quda.sh (must be QUDA_MPI=ON, QUDA_INTERFACE_QDP=ON)
QUDA_INSTALL=$INSTALL_DIR/quda

# CUDA toolkit root (from the loaded CUDA module) and host CBLAS (FlexiBLAS/OpenBLAS module)
GPUTOOLKIT_DIR=${CUDA_HOME:-${CUDA_ROOT:-${EBROOTCUDA}}}
CBLAS_ROOT=${EBROOTFLEXIBLAS:-${EBROOTOPENBLAS}}
CBLAS_LIB=${CBLAS_ROOT}/lib/libflexiblas.so
CBLAS_INC=${CBLAS_ROOT}/include

echo "QUDA_DIR       = $QUDA_INSTALL"
echo "GPUTOOLKIT_DIR = $GPUTOOLKIT_DIR"
echo "CBLAS_LIB      = $CBLAS_LIB"
echo "CBLAS_INC      = $CBLAS_INC"

pushd $BUILD_DIR/$PKG
$CMAKE -S $SOURCE_DIR/$PKG/source -B $BUILD_DIR/$PKG                         \
       -DCMAKE_CXX_COMPILER=$CXX                                            \
       -DCMAKE_C_COMPILER=$CC                                               \
       -DCMAKE_INSTALL_PREFIX=$INSTALL_DIR/$PKG                            \
       -DARCH=PARALLEL                                                      \
       -DHOSTCBLAS=OPENBLAS                                                 \
       -DQUDA_DIR=$QUDA_INSTALL                                            \
       -DGPUTOOLKIT_DIR=$GPUTOOLKIT_DIR                                    \
       -DCBLAS_LIB=$CBLAS_LIB                                              \
       -DCBLAS_INC=$CBLAS_INC                                              \
       -DCMAKE_BUILD_TYPE="RELEASE"                                        \
       $CMAKE_EXTRA_FLAGS
$CMAKE --build . $CMAKE_MAKE_FLAGS
$CMAKE --install .
popd


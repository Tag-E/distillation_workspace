#!/bin/bash
source config.sh
PKG=quda
#rm -rf $SOURCE_DIR/$PKG
#rm -rf $BUILD_DIR/$PKG
#rm -rf $INSTALL_DIR/$PKG
mkdir $BUILD_DIR/$PKG
mkdir $INSTALL_DIR/$PKG
pushd $SOURCE_DIR
git clone --branch develop https://github.com/lattice/quda.git $PKG
popd
pushd $BUILD_DIR/$PKG
$CMAKE -S $SOURCE_DIR/$PKG -B $BUILD_DIR/$PKG                               \
       -DCMAKE_CXX_COMPILER=$CXX                                            \
       -DCMAKE_C_COMPILER=$CC                                               \
       -DCMAKE_INSTALL_PREFIX=$INSTALL_DIR/$PKG                            \
       -DCMAKE_CXX_STANDARD=20                                              \
       -DCMAKE_CXX_EXTENSIONS=OFF                                           \
       -DQUDA_GPU_ARCH=$GPU_ARCH                                            \
       -DQUDA_DIRAC_DEFAULT_OFF=ON                                          \
       -DQUDA_DIRAC_WILSON=ON                                               \
       -DQUDA_DIRAC_CLOVER=ON                                               \
       -DQUDA_DIRAC_LAPLACE=ON                                              \
       -DQUDA_DIRAC_CLOVER_HASENBUSCH=OFF                                   \
       -DQUDA_DIRAC_DOMAIN_WALL=OFF                                         \
       -DQUDA_MDW_FUSED_LS_LIST="8,12,16,20"                                \
       -DQUDA_DIRAC_STAGGERED=OFF                                           \
       -DQUDA_DIRAC_TWISTED_MASS=OFF                                        \
       -DQUDA_DIRAC_TWISTED_CLOVER=OFF                                      \
       -DQUDA_CLOVER_DYNAMIC=ON                                             \
       -DQUDA_CLOVER_RECONSTRUCT=ON                                        \
       -DQUDA_QDPJIT=OFF                                                    \
       -DQUDA_INTERFACE_QDPJIT=OFF                                          \
       -DQUDA_INTERFACE_MILC=OFF                                            \
       -DQUDA_INTERFACE_CPS=OFF                                             \
       -DQUDA_INTERFACE_QDP=ON                                              \
       -DQUDA_INTERFACE_TIFR=OFF                                            \
       -DQUDA_QIO=OFF                                                       \
       -DQUDA_OPENMP=ON                                                     \
       -DQUDA_MPI=ON                                                        \
       -DQUDA_QMP=OFF                                                       \
       -DQUDA_MULTIGRID=ON                                                  \
       -DQUDA_NVSHMEM=OFF                                                   \
       -DQUDA_MAX_MULTI_BLAS_N=9                                            \
       -DQUDA_DOWNLOAD_EIGEN=ON                                             \
       -DQUDA_EIGEN_VERSION=3.4.0                                           \
       -DQUDA_DOWNLOAD_USQCD=OFF                                            \
       -DCMAKE_BUILD_TYPE="RELEASE"                                         \
       -DBUILD_SHARED_LIBS=ON                                               \
       -DQUDA_BUILD_SHAREDLIB=ON                                            \
       -DQUDA_BUILD_ALL_TESTS=ON                                            \
       -DQUDA_CTEST_DISABLE_BENCHMARKS=OFF                                  \
       -DQUDA_BACKWARDS=ON                                                  \
       $CMAKE_EXTRA_FLAGS
$CMAKE --build . $CMAKE_MAKE_FLAGS
$CMAKE --install .
popd


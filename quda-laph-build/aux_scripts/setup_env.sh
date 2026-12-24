#!/bin/bash
# Machine environment for quda_laph builds. Sourced by config.sh (BASE_DIR is
# already set). Must load the same toolchain used to build QUDA in quda-build,
# since quda_laph links against that installed library.

# Reset to a known-clean module state, then load the toolchain
module --force purge
module load Stages/2026 GCC/14.3.0
module load CMake
module load CUDA
module load OpenMPI
module load MPI-settings/CUDA
module load HDF5
module load FlexiBLAS
module list

## COMPILE ENV
export CC=mpicc
export CXX=mpicxx
export CMAKE=cmake
export CMAKE_EXTRA_FLAGS="-DCMAKE_EXPORT_COMPILE_COMMANDS=1"
# Assigned, then exported: `export X="$(nproc)"` would hide a failure of nproc
# (the exit status of that line would be the one of `export`).
CMAKE_MAKE_FLAGS="--parallel $(nproc)"
export CMAKE_MAKE_FLAGS

## quda_laph-specific CMake cache variables (see quda_laph/source/CMakeLists.txt)
export ARCH=PARALLEL          # PARALLEL (MPI) or SERIAL
export HOSTCBLAS=OPENBLAS     # GSLCBLAS or OPENBLAS (FlexiBLAS presents an
                               # OpenBLAS-compatible API to callers regardless
                               # of its actual backend. The raw OpenBLAS module
                               # of this cluster is an ILP64 build exposing only
                               # 64_-suffixed symbol names, which quda_laph's
                               # plain cblas_* calls can't match - confirmed on
                               # an earlier build. Use FlexiBLAS for this package.)

# Where the generalized perambulators (LAPH_GENER_PERAMBULATORS, gen_perams jobs)
# are contracted: quda_laph's GENPERAMB_CONTRACT cache option, added by commit
# 305cc6c of the generalized-perambulator branch.
#   HOST   - the host CBLAS zgemm on the CPU (quda_laph's own default; works
#            with any QUDA, also a HIP one)
#   CUBLAS - cuBLAS on the GPU, called from quda_laph's host code. Needs a CUDA
#            build of QUDA, which quda-build/ produces: find_package(QUDA) then
#            already provides the CUDA::cublas, CUDA::cudart_static and
#            CUDA::cuda_driver targets that quda_laph links in this mode.
# CUBLAS is the default here because JURECA's A100s are idle during the CPU
# contraction. Note that the quda_laph wiki page gen_perambulator_gpu, section
# Origin (https://github.com/Tag-E/quda_laph/wiki/gen_perambulator_gpu#origin),
# still lists the comparison of a HOST and a CUBLAS build on the cluster as to do:
# build-quda-laph.sh --genperamb-contract HOST overrides this value for one build.
# The value must be exactly HOST or CUBLAS (CMake compares it case-sensitively),
# and build-quda-laph.sh checks that before it does anything else.
export GENPERAMB_CONTRACT=CUBLAS

# CUDA toolkit root, from the loaded CUDA module
export GPUTOOLKIT_DIR="${CUDA_HOME:-${CUDA_ROOT:-${EBROOTCUDA:-}}}"
if [[ -z "$GPUTOOLKIT_DIR" ]]; then
    echo "setup_env.sh: could not determine CUDA toolkit root (CUDA_HOME/CUDA_ROOT/EBROOTCUDA all unset); is the CUDA module loaded?" >&2
    exit 1
fi

# Host CBLAS, from the loaded FlexiBLAS module only: CBLAS_LIB below is FlexiBLAS's own library, and the raw OpenBLAS
# module is no substitute (see HOSTCBLAS above), so there is no fallback to EBROOTOPENBLAS.
CBLAS_ROOT="${EBROOTFLEXIBLAS:-}"
if [[ -z "$CBLAS_ROOT" ]]; then
    echo "setup_env.sh: could not determine CBLAS root (EBROOTFLEXIBLAS unset); is the FlexiBLAS module loaded?" >&2
    exit 1
fi
export CBLAS_LIB="$CBLAS_ROOT/lib/libflexiblas.so"
export CBLAS_INC="$CBLAS_ROOT/include"

## RUNTIME ENV
export QUDA_RESOURCE_PATH="$QUDA_RESOURCE_DIR"  # QUDA's autotuning cache, shared with quda-build
export QUDA_TUNE_VERSION_CHECK=0

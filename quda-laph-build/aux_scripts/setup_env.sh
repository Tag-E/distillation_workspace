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
export CMAKE_MAKE_FLAGS="--parallel $(nproc)"

## quda_laph-specific CMake cache variables (see quda_laph/source/CMakeLists.txt)
export ARCH=PARALLEL          # PARALLEL (MPI) or SERIAL
export HOSTCBLAS=OPENBLAS     # GSLCBLAS or OPENBLAS (FlexiBLAS presents an
                               # OpenBLAS-compatible API to callers regardless
                               # of its actual backend - confirmed on this
                               # cluster: linking quda_laph's ccmake_compat
                               # branch straight against the raw OpenBLAS
                               # module instead failed, because that module is
                               # an ILP64 build exposing only 64_-suffixed
                               # symbol names that quda_laph's plain calls
                               # can't match. Use FlexiBLAS for this package.)

# CUDA toolkit root, from the loaded CUDA module
export GPUTOOLKIT_DIR="${CUDA_HOME:-${CUDA_ROOT:-${EBROOTCUDA:-}}}"
if [[ -z "$GPUTOOLKIT_DIR" ]]; then
    echo "setup_env.sh: could not determine CUDA toolkit root (CUDA_HOME/CUDA_ROOT/EBROOTCUDA all unset); is the CUDA module loaded?" >&2
    exit 1
fi

# Host CBLAS, from the loaded FlexiBLAS module
CBLAS_ROOT="${EBROOTFLEXIBLAS:-${EBROOTOPENBLAS:-}}"
if [[ -z "$CBLAS_ROOT" ]]; then
    echo "setup_env.sh: could not determine CBLAS root (EBROOTFLEXIBLAS/EBROOTOPENBLAS both unset); is the FlexiBLAS module loaded?" >&2
    exit 1
fi
export CBLAS_LIB="$CBLAS_ROOT/lib/libflexiblas.so"
export CBLAS_INC="$CBLAS_ROOT/include"

## RUNTIME ENV
export QUDA_RESOURCE_PATH="$QUDA_RESOURCE_DIR"  # QUDA's autotuning cache, shared with quda-build
export QUDA_TUNE_VERSION_CHECK=0

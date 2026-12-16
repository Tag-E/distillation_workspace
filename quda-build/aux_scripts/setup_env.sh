#!/bin/bash
# Machine environment for QUDA builds. Sourced by config.sh (BASE_DIR is already set).

# Reset to a known-clean module state, then load the toolchain
module --force purge
module load Stages/2026 GCC/14.3.0
module load CMake
# No Ruby: QUDA's CMake build does not use it. The only Ruby code of QUDA and
# quda_laph was quda_laph's old build scripts (aux/build_quda*.rb), which these
# scripts never ran and which quda_laph removed in its commit 330fc8d.
module load CUDA
module load OpenMPI
module load MPI-settings/CUDA
module load HDF5
module load FlexiBLAS
module list

## COMPILE ENV
export GPU_ARCH=sm_80                                        # target GPU architecture (A100)
export CC=mpicc
export CXX=mpicxx
export CMAKE=cmake
export CMAKE_EXTRA_FLAGS="-DCMAKE_EXPORT_COMPILE_COMMANDS=1"
# Assigned, then exported: `export X="$(nproc)"` would hide a failure of nproc
# (the exit status of that line would be the one of `export`).
CMAKE_MAKE_FLAGS="--parallel $(nproc)"
export CMAKE_MAKE_FLAGS

## RUNTIME ENV
export QUDA_RESOURCE_PATH="$RESOURCE_DIR"  # autotuning cache; must exist before QUDA runs
export QUDA_TUNE_VERSION_CHECK=0

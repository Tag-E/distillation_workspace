#!/usr/bin/bash


module --force purge
module load Stages/2026 GCC/14.3.0
module load CMake
module load Ruby/3.4.7
module load CUDA
module load OpenMPI
module load MPI-settings/CUDA
module load HDF5
module load FlexiBLAS
module list

QUDA=quda

## COMPILE ENV
export GPU_ARCH=sm_80
export CC=mpicc
export CXX=mpicxx
export CMAKE=cmake
export CMAKE_EXTRA_FLAGS="-DCMAKE_EXPORT_COMPILE_COMMANDS=1"
export CMAKE_MAKE_FLAGS="--parallel $(nproc)"

## RUNTIME ENV
export CODE_BASE_DIR="/p/project1/my_project/workspace_qlaph_chroma/quda-build"
export QUDA_RESOURCE_PATH="$CODE_BASE_DIR/quda_resources"
export QUDA_TUNE_VERSION_CHECK=0


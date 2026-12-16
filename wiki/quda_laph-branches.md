quda_laph's `develop` and `ccmake_compat` branches are not just different commits of the same build: they are
different CMake projects, with a different project root directory and different names and shapes for several
cache variables. `build-quda-laph.sh` therefore has a `case "$branch" in …` block that maps each allow-listed
branch to its own CMake invocation. An unknown branch stops with a clear message instead of a guess.

## The two layouts

| | `develop` | `ccmake_compat` |
| --- | --- | --- |
| CMake project root | `source/CMakeLists.txt` (there is no top-level one) | the top-level `CMakeLists.txt`, which adds `source/` |
| MPI | `ARCH=PARALLEL` (a string, `PARALLEL` or `SERIAL`) | `PARALLEL_BUILD=ON` (a boolean) |
| BLAS library | `CBLAS_LIB`: the path of the `.so` file | `BLAS_LIB`: the *directory* of the library |
| BLAS headers | `CBLAS_INC` | `BLAS_INC` |
| C++ standard | hardcodes C++17, patched to C++20 (below); the fork's `gen-peramb` sets C++20 itself (since commit `5abd064`) | not patched: no C++17 to change |
| Built | everything | `quda_laph` and 6 test programs (below) |
| Installed by | `cmake --install .` | the script itself (below) |
| `LAPH_CHECK_PERAMBULATORS`, `LAPH_MERGE_PERAMBULATORS` | yes | no |
| `GENPERAMB_CONTRACT` (CPU or GPU contraction of the generalized perambulators) | not on `develop` itself; passed when the source has it, as the generalized-perambulator branch does from commit `305cc6c` | no |

How the job tools adapt their XML to the branch is on [Build variant detection](https://github.com/Tag-E/distillation_workspace/wiki/Build-variant-detection).
`build-quda-laph.sh` passes `GENPERAMB_CONTRACT` whatever the layout, but only to a source whose project
`CMakeLists.txt` names it (see
[Building quda_laph](https://github.com/Tag-E/distillation_workspace/wiki/Building-quda_laph#the-contraction-of-the-generalized-perambulators)).

## The C++20 patch

`develop`'s `source/CMakeLists.txt` hardcodes `set(CMAKE_CXX_STANDARD 17)`, but the installed QUDA headers it
includes use C++20 concepts and fail to parse as C++17. QUDA itself is built as C++20, so quda_laph has to match.
This is a plain `set()`, not a cache variable, so the `-DCMAKE_CXX_STANDARD=20` passed on the command line would be
silently overridden by the project. `build-quda-laph.sh` therefore edits the fetched (or copied) source after it
has selected the configuration of the branch, on every fresh build:

- if the project's `CMakeLists.txt` contains exactly `set(CMAKE_CXX_STANDARD 17)`, it is changed to 20, and the
  build log says `bumped CMAKE_CXX_STANDARD 17 -> 20`;
- if it sets some other standard and no `set(CMAKE_CXX_STANDARD 20)`, the script stops, since the patch would
  have to be updated for it;
- otherwise (it already sets 20, or sets no standard at all), nothing is changed, and the log says
  `CMakeLists patch    : not needed (…)`. This is the case for `ccmake_compat`, and for the fork's `gen-peramb`
  since its commit `5abd064`, whose `source/CMakeLists.txt` has exactly `set(CMAKE_CXX_STANDARD 20)`.

Only the source copy in `quda-laph-build/source/` is changed, never your own checkout: `--repo-path` copies it
first.

## The workarounds for `ccmake_compat`

`ccmake_compat` is a rougher, less mature branch than `develop`, and its own `CMakeLists.txt` has several real
bugs. Switching to the interactive `ccmake` would not fix them either: `ccmake` only edits the same cache
variables that the script already passes with `-D`. The `ccmake_compat` case of `build-quda-laph.sh` works around
all of them **without changing the fetched source**, so the workarounds survive a fresh fetch at every build:

- **OpenMP is not linked everywhere.** Neither the test targets (quda_laph's `tests/` folder) nor the `QudaLaph` static
  library link `OpenMP::OpenMP_CXX` (only the main `quda_laph` executable does), which gives an undefined reference
  to `omp_get_max_threads` at link time. Worked around with global `-fopenmp` compile and link flags.
- **The BLAS settings come too late.** `source/CMakeLists.txt` adds its `Field/`, `Quarks/`, `Dilution/`, `IO/`,
  `Quda_Interface/`, `Tasks/` and `Utils/` subdirectories *before* it sets `USE_OPENBLAS` and the BLAS include
  path, later in the same file. CMake directory properties only reach subdirectories added *after* they are set,
  so the library's own sources never see either, and fail with undeclared `cblas_*` functions, whichever BLAS
  library is configured. Worked around with global `-DUSE_OPENBLAS -I<BLAS include>` compile flags.
- **The BLAS library is FlexiBLAS.** `BLAS_INC` and `BLAS_LIB` point at FlexiBLAS, not at an OpenBLAS module: the
  only OpenBLAS module on JURECA is an ILP64 build whose symbols carry a `64_` suffix, which quda_laph's plain,
  unsuffixed calls cannot match. FlexiBLAS offers the standard, unsuffixed interface whatever its backend, so it is
  the right choice here, not a fallback.
- **11 of the 17 test programs are skipped**, through an explicit list of `cmake --build --target` targets. The
  configuration still registers all 17; only the 6 that work (`TestRephase`, `TestMomenta`, `TestPeramSrc`,
  `TestNoise`, `TestBaryonTripletB`, `TestDWF`) and the main `quda_laph` executable are compiled. The others are
  skipped rather than patched, because each is broken for a genuine reason, not a configuration mistake:
  - 8 (`TestColorCross`, `TestBaryonKernel`, `TestBaryonTripletA`, `TestQuartet`, `TestQuartetKernel`,
    `TestColorContract`, `TestMesonDoublet`, `TestMesonKernel`) call `colorCrossQudaV()`, `colorContractQudaV()`
    or `innerProductQudaV()`. None of these exist in mainline `lattice/quda`, only in some LapH-specific fork of
    QUDA that this workspace has no access to.
  - `TestBatchGEMM` passes a `QudaBLASParam` by value to `blasGEMMQuda()`, which wants a pointer: a bug of this one
    test file.
  - `TestMesonContract` and `TestBaryonContract` call `cblas_zdotu`, a non-standard OpenBLAS extension that returns
    its result (not the standard `cblas_zdotu_sub`), which FlexiBLAS's header does not declare.
- **There are no install rules.** The branch has no `install()` rule anywhere, and `CMAKE_INSTALL_PREFIX` is
  hardcoded to `.` with a plain `set()`, so `cmake --install` silently does nothing. The script copies the build
  outputs itself: `quda_laph` to `install/quda_laph/bin/`, the 6 tests to `install/quda_laph/bin/tests/`, and
  `libQudaLaph.a` to `install/quda_laph/lib/`.

## Adding a branch

A new quda_laph branch needs three things:

1. an entry in `QUDA_LAPH_BRANCHES` and `QUDA_LAPH_BRANCH_ORDER` of `quda-laph-build/aux_scripts/versions.sh`, and
   optionally a known-good commit (see
   [Configuring the build scripts](https://github.com/Tag-E/distillation_workspace/wiki/Configuring-the-build-scripts#adding-a-branch));
2. a `case` entry in `build-quda-laph.sh`, **even if its build system is the same as `develop`'s**: the script
   stops with `No CMake configuration mapping known for branch '…'` for any other name. Copy the `develop` entry
   if the layout is the same;
3. for a branch that hits the same kind of problems as `ccmake_compat`, the entry must also set
   `laph_build_targets` (what to build) and `laph_install_mode` (`cmake` or `manual`), not only the `-D` flags in
   `laph_cmake_args`.

A branch that only adds tasks to `develop` without changing its build system does not need any of this: build it
with `--repo-path` and the layout `develop` (see
[Building a private branch that adds tasks](https://github.com/Tag-E/distillation_workspace/wiki/Choosing-a-branch-commit-or-fork#building-a-private-branch-that-adds-tasks)).
The branch `gen-peramb` of the fork [Tag-E/quda_laph](https://github.com/Tag-E/quda_laph), which adds the
generalized perambulators, is such a branch: it has the layout `develop`.

Since commit `a6775f1`, the sources of `gen-peramb` are sorted into one folder per tier, `source/tier1_infrastructure/`
to `source/tier6_tasks/` (see the [source layout](https://github.com/Tag-E/quda_laph/wiki#source-layout) in the
fork's wiki). The build scripts do not need to know the folders: `source/CMakeLists.txt` is still the project root
and lists every `.cc` file with its folder. Of the two things `build-quda-laph.sh` looks for in it, the option
`GENPERAMB_CONTRACT` is still there, and since commit `5abd064` the file sets `set(CMAKE_CXX_STANDARD 20)` itself, so
the [C++20 patch](#the-c20-patch) leaves it alone. The same commit made the file self-contained: every option keeps
its name and meaning, and new defaults apply only to options that are not given, while `build-quda-laph.sh` gives
them all. The fork's [Building](https://github.com/Tag-E/quda_laph/wiki/Building) page documents its CMake options.

The workspace supports one quda_laph: the fork [Tag-E/quda_laph](https://github.com/Tag-E/quda_laph), branch
`gen-peramb`, from commit `5deb7e3` on. This page says what that branch is, how the build scripts treat it, and what
happened to the support of upstream's branches.

## The branch `gen-peramb`

`gen-peramb` started from upstream's `develop` (cosmon-collaboration/quda_laph) and has moved far from it:

- the task `LAPH_GENER_PERAMBULATORS`, the generalized perambulators of
  [`gen_perams` jobs](https://github.com/Tag-E/distillation_workspace/wiki/Generalized-perambulators), with the
  momenta of the current and a contraction on the CPU or the GPU (`GENPERAMB_CONTRACT`);
- the LapH eigenvalues saved in a file of their own (`<LaphEigenvaluesFileName>`);
- all output in HDF5, written in parallel (see [HDF5 files](https://github.com/Tag-E/distillation_workspace/wiki/HDF5-files));
- since commit `f07ce80`, no `LAPH_CHECK_PERAMBULATORS` and `LAPH_MERGE_PERAMBULATORS` (checking HDF5 files is the
  workspace's job); since `2dee0d7`, a perambulator task refuses an eigenvector file of another gauge configuration.

The sources sit in one folder per tier, `source/tier1_infrastructure/` to `source/tier6_tasks/` (since commit
`a6775f1`, see the [source layout](https://github.com/Tag-E/quda_laph/wiki#source-layout) in the fork's wiki).
`source/CMakeLists.txt` is the CMake project root and lists every `.cc` file with its folder. Of what
`build-quda-laph.sh` looks for in it, `set(CMAKE_CXX_STANDARD 20)` is there since commit `5abd064`, and the option
`GENPERAMB_CONTRACT` since `305cc6c`; the script stops if either is missing (see
[Building quda_laph](https://github.com/Tag-E/distillation_workspace/wiki/Building-quda_laph#what-the-script-does)).
The fork's [Building](https://github.com/Tag-E/quda_laph/wiki/Building) page documents its CMake options.

Which commit is built - the known-good one, the newest, a given SHA or a local checkout - is on
[Choosing a branch, commit, or fork](https://github.com/Tag-E/distillation_workspace/wiki/Choosing-a-branch-commit-or-fork).

## Upstream's branches

Until workspace commit `5f70b9d`, the build scripts also built upstream's `develop` and `ccmake_compat`, and the job
tools adapted their input XML to them:

- `develop` and `ccmake_compat` were different CMake projects (project root, `ARCH` or `PARALLEL_BUILD`,
  `CBLAS_LIB` or a BLAS folder); `build-quda-laph.sh` had one configuration for each, raised `develop`'s C++17 to
  C++20, and worked around several bugs of `ccmake_compat`'s `CMakeLists.txt` (OpenMP not linked everywhere, the BLAS
  settings applied too late, 11 of 17 test programs that could not build, no install rules);
- `generate_jobs.py` told the two apart by probing the binary (an option overrode it): `ccmake_compat` read
  `<Verbosity>` inside `<QuarkPerambulatorInfo>` and had no `<PrintCoefficients/>`, nor `LAPH_CHECK_PERAMBULATORS`
  and `LAPH_MERGE_PERAMBULATORS`.

Both write binary IOMap files, which the workspace converted to HDF5 until workspace commit `6816368`, and lack
everything of the list above, so they could no longer run any job. A checkout of `5f70b9d` still builds them; a
checkout of `6816368` converts their binary output.

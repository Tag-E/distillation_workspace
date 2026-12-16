QUDA has two CMake options for how it stores the clover term, `QUDA_CLOVER_DYNAMIC` and
`QUDA_CLOVER_RECONSTRUCT`. Upstream QUDA turns both on by default. `build-quda.sh` turns **both off** by default,
because quda_laph's exponentiated clover term needs that, and because one of the other combinations gives a wrong
clover term even for the linear action.

The options are necessary for the exponentiated term, not sufficient: the term also needs a QUDA that implements
it, which upstream QUDA does not ([below](#which-quda)).

## The options of `build-quda.sh`

| Options | `QUDA_CLOVER_DYNAMIC` | `QUDA_CLOVER_RECONSTRUCT` | Linear clover term | Exponential clover term |
| --- | --- | --- | --- | --- |
| none (the default) | `OFF` | `OFF` | correct | correct |
| `--clover-dynamic` | `ON` | `OFF` | **wrong** (see below) | **wrong** |
| `--clover-dynamic --clover-reconstruct` (QUDA's upstream default) | `ON` | `ON` | correct | **wrong** |
| `--clover-reconstruct` alone | | | rejected before anything runs | |

`--clover-reconstruct` alone is rejected up front, because QUDA's own CMake refuses `QUDA_CLOVER_RECONSTRUCT=ON`
without `QUDA_CLOVER_DYNAMIC=ON`; the script catches this before anything is cleaned, fetched or logged.

With either option, the script prints a warning that exponential-clover runs are not reliable with this build,
once before the build and once after it, and writes it into the
[build configuration log](https://github.com/Tag-E/distillation_workspace/wiki/Build-configuration-logs). With `--clover-dynamic` alone, the warning adds that the
linear clover term is affected too.

The exponential term is selected per ensemble in the yaml, with `exponential_clover: true` in `ensemble.action`
(see [The run_details yaml](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml#ensemble)). It becomes `<ExponentialClover/>` in the XML, which
quda_laph passes on to QUDA as the field `clover_exponential` of QUDA's `QudaInvertParam`.

**Neither problem below raises an error or a warning when the job runs.** The results are just wrong. Only pass
`--clover-dynamic --clover-reconstruct` for builds that will exclusively run the linear clover term, and never
`--clover-dynamic` alone.

## Which QUDA

The field `clover_exponential` exists only in a QUDA that implements the exponentiated clover term: a fork of QUDA,
not public yet. **Upstream QUDA does not have it**: neither the commit of `develop` that `build-quda.sh` builds by
default, nor `develop` itself (checked in December 2026). Build such a fork with `build-quda.sh --repo-path` (a local
clone) or `--repo-url` (see
[Choosing a branch, commit, or fork](https://github.com/Tag-E/distillation_workspace/wiki/Choosing-a-branch-commit-or-fork)), with the default clover options of the table
above, and then quda_laph against it.

quda_laph (branch `gen-peramb` of the fork [Tag-E/quda_laph](https://github.com/Tag-E/quda_laph), from commit
`94c6c4f` on) builds against either QUDA, and tells which one it has, in the build log
(see [Building quda_laph](https://github.com/Tag-E/distillation_workspace/wiki/Building-quda_laph#the-exponentiated-clover-term)). With a QUDA without the field, a
job with `exponential_clover: true` would stop at the start of its perambulator task, so `generate_jobs.py` refuses
it (see [the exponential clover probe](https://github.com/Tag-E/distillation_workspace/wiki/Build-variant-detection#the-exponential-clover-probe)). The fork's
page [Building](https://github.com/Tag-E/quda_laph/wiki/Building#which-quda) has more on the two QUDAs.

## Why reconstruct breaks the exponential term

With `QUDA_CLOVER_RECONSTRUCT=ON`, QUDA stores the clover matrix compressed and rebuilds half of it from the other
half, using an identity: `A(i,i) + A(i+3,i+3)` equal to a fixed constant, and the off-diagonal parts of the two
chirality blocks being exact negatives of each other. This identity holds exactly for the standard, linear clover
term, but not for the exponentiated one beyond leading order in the clover coefficient. With the exponential term,
the reconstructed clover matrix is therefore silently wrong.

## Why dynamic without reconstruct breaks the linear term too

quda_laph has QUDA compute the clover term on the GPU (`loadCloverQuda(NULL, NULL, ...)`, which calls
`createCloverQuda`). That ends with `cloverInvert(clover, Reconstruct())`, which, with reconstruct off, stores the
full inverse. With dynamic clover, there is no separate field for the inverse: the inverse goes into the storage of
the clover term itself, and the Dirac operator then inverts it again on the fly. As a result, $`{A}`$ and
$`{A^{-1}}`$ are used in each other's places.

Upstream QUDA `develop` has the same code. This was found by reading the source, not reproduced in a run.

## Checking a build

The `Clover options` section of `quda-build/compile.log` (and of every file in `quda-build/compile_logs/`) records
the two values for each build. Rebuild QUDA, and then quda_laph, without the options to get the default back.

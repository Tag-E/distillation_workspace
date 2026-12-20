The input XML that `generate_jobs.py` writes is the one of one quda_laph: the fork
[Tag-E/quda_laph](https://github.com/Tag-E/quda_laph), branch `gen-peramb`, commit `5deb7e3` or later. Before it
writes anything, it checks the installed binary for that, and for one property of the QUDA it was built against. This
page explains the two probes.

## Probing the binary

Instead of trusting the source checkout in `quda-laph-build/source/`, which can be fetched again independently of
the last build and so differ from what is installed, `generate_jobs.py` reads the installed binary,
`quda-laph-build/install/quda_laph/bin/quda_laph`, and searches its bytes for string literals that only some builds
contain. It prints the executable it will use:

```text
Using quda_laph executable: …/quda-laph-build/install/quda_laph/bin/quda_laph (5deb7e3 or later)
```

`run_jobs.py` does not probe the binary again: the jobs are fixed when they are generated.

### Why only 16 bytes

The search uses the first 16 bytes of each literal (`default_ins_time` for `default_ins_times`), not the whole
literal. An optimized (`RELEASE`) GCC build often stores a string literal longer than 16 bytes, when it builds a
`std::string` from it, as one 16-byte chunk plus a few separately stored bytes, so the full literal never appears in
one piece. The first 16 bytes stay together: this was checked with `strings` on the GCC 14 build these scripts
produce. Long messages, which the compiler copies from one piece, keep the whole text.

## The minimum version

The workspace generates jobs for quda_laph commit `5deb7e3` ("Write the generalized perambulators in HDF5") and its
descendants on the fork's branch `gen-peramb`: every output file is HDF5, the job's
[HDF5 check](https://github.com/Tag-E/distillation_workspace/wiki/HDF5-files#the-check-at-the-end-of-a-job) reads
them, and the input XML is the one of that commit and later. The probe is `default_ins_time`, the first 16 bytes of
`default_ins_times`, an attribute of the HDF5 files of generalized perambulators that `5deb7e3` introduced. It occurs
in no older version (checked with `git grep` on the commit before `5deb7e3`, on `3710ed8`, on upstream's `develop`,
`ccmake_compat` and `sparse_grid`, and on the private branches). Without it, every job is refused, before the yaml is
read further:

```text
This quda_laph build is older than commit 5deb7e3 of https://github.com/Tag-E/quda_laph (branch gen-peramb),
or not a build of that fork: 'default_ins_times' is not in …/quda_laph.
The workspace generates jobs only for that fork, from that commit on. Rebuild with:
  ./quda-laph-build/build-quda-laph.sh                       (the known-good commit)
  ./quda-laph-build/build-quda-laph.sh --repo-path /path/to/quda_laph-checkout
Binary data that an older build wrote can be converted with convert_to_h5.py of workspace commit 6816368
(see wiki/Build-variant-detection.md#the-minimum-version).
```

[`build-quda-laph.sh`](https://github.com/Tag-E/distillation_workspace/wiki/Building-quda_laph) refuses a source
without the same literal before it configures, so a refused binary is only met when it was built some other way, or
before the workspace raised its minimum. The commit and the literal are kept in two places, which a test keeps equal:
`QUDA_LAPH_MIN_COMMIT` and `QUDA_LAPH_MIN_VERSION_LITERAL` of `quda-laph-build/aux_scripts/versions.sh`, and
`MIN_QUDA_LAPH_COMMIT` and `MIN_VERSION_LITERAL` of `quda-laph-run/scripts/repo_paths.py`.

Every earlier change that the workspace once probed for separately is an ancestor of `5deb7e3`, so this one probe
covers them all:

| quda_laph commit | What it brought |
| --- | --- |
| `beacecc` | `LAPH_GENER_PERAMBULATORS` also writes the ordinary perambulators (`<PerambulatorFileListInfo>`) |
| `5a27c74` | the full set by default, subsets only in [testing mode](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml#testing-mode) (`<TestingMode>`) |
| `54bb727` | the LapH eigenvalue file (`<LaphEigenvaluesFileName>`) |
| `5bec64d` | the momenta of the current (`<InsertionMomentumSquaredMax>`) |
| `3710ed8` | all output in HDF5, except the generalized perambulators |
| `5deb7e3` | the generalized perambulators in HDF5 too |

Workspace commit `5f70b9d` is the last one that probed for each of them, and that told upstream's `develop` and
`ccmake_compat` layouts apart (they had different places for `<Verbosity>` and no `<PrintCoefficients/>` on
`ccmake_compat`; see [quda_laph branches](https://github.com/Tag-E/distillation_workspace/wiki/quda_laph-branches)).

## The exponential clover probe

`exponential_clover: true` (see [The run_details yaml](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml#ensemble)) needs a quda_laph built
against a QUDA that implements the exponentiated clover term, which upstream QUDA does not (see
[Clover term build options](https://github.com/Tag-E/distillation_workspace/wiki/Clover-term-build-options#which-quda)). Since quda_laph commit `94c6c4f`, quda_laph
builds against a QUDA without it too, and then stops every perambulator task whose action has `<ExponentialClover/>`
when the task sets up its solver: after the job's wait in the queue and its smearing tasks, with
`<ExponentialClover> needs a QUDA with the exponentiated clover term …` in the job's `.log`. This depends on the QUDA
that quda_laph was built against, not on the quda_laph commit, so it has a probe of its own.

Only such a build contains that message, so this probe works the other way round from the minimum version: finding
it means the build cannot run the term. The message starts with `<ExponentialClover>`, as do two other messages that
every build has, so the probe is not the start of the message but `needs a QUDA wit`, the first 16 bytes of the piece
`needs a QUDA with the exponentiated clover term` from its middle. The message is about 200 bytes long, and the
compiler keeps a literal that long in one piece (see [Why only 16 bytes](#why-only-16-bytes)). The piece occurs in no
other version of quda_laph (checked with `git grep` on `gen-peramb`, on upstream's `develop` and `ccmake_compat`, and
on the commit before `94c6c4f`). When the yaml has `exponential_clover: true` and a `perams` or `gen_perams` job,
`generate_jobs.py` probes the binary:

| Found | `generate_jobs.py` |
| --- | --- |
| no | prints `Clover term: exponentiated (…)` and generates the jobs: the build has the term |
| yes | refuses, before anything is written, in production and in testing mode alike: the jobs could only fail |

The [build log](https://github.com/Tag-E/distillation_workspace/wiki/Building-quda_laph#the-exponentiated-clover-term) of quda_laph says the same at build
time, in its line `Exponential clover  : …`.

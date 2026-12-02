# Build variant detection

The input XML that `generate_jobs.py` writes depends on which quda_laph is installed. This page explains how it
finds out, and how to override it.

## Why the build matters

quda_laph has two buildable upstream branches (see [quda_laph branches](quda_laph-branches.md)) with different
XML schemas for the tasks these tools write:

| | `develop` | `ccmake_compat` |
| --- | --- | --- |
| tasks for the job tools | `SMEAR_GAUGE_FIELD`, `SMEAR_QUARK_FIELD`, `LAPH_QUARK_PERAMBULATORS`, `LAPH_CHECK_PERAMBULATORS`, `LAPH_MERGE_PERAMBULATORS` | the same, without `LAPH_CHECK_PERAMBULATORS` and `LAPH_MERGE_PERAMBULATORS` |
| task `<Verbosity>` of `LAPH_QUARK_PERAMBULATORS` | a child of `<Task>`, next to `<ComputationSet>` | inside `<QuarkPerambulatorInfo>` |
| `<PrintCoefficients/>` | read | not read: coefficients are printed only at verbosity `full` |
| `<Verbosity>`, `<PrintEigenvalues/>` of `SMEAR_QUARK_FIELD` | read | not read |

Besides that, a build can register extra tasks that neither upstream branch has. The one these tools know is
`LAPH_GENER_PERAMBULATORS`, for [`gen_perams` jobs](Generalized-perambulators.md). And a build can read extra tags:
the one these tools know is `<LaphEigenvaluesFileName>` of `SMEAR_QUARK_FIELD`, which saves the LapH eigenvalues
([below](#the-eigenvalue-probe)).

## Probing the binary

Instead of trusting the source checkout in `quda-laph-build/source/`, which can be fetched again independently of
the last build and so differ from what is installed, `generate_jobs.py` reads the installed binary,
`quda-laph-build/install/quda_laph/bin/quda_laph`, and searches its bytes for task and tag names that exist on only
one branch:

| Found in the binary | Result |
| --- | --- |
| `LAPH_CHECK_PERAM` and `PrintCoefficient` | `develop` |
| neither | `ccmake_compat` |
| one but not the other | `unknown`, with a warning |

It prints the result, `Detected quda_laph build: develop`, adding `(checks/merge jobs not available on this
build)` for the other two.

An `unknown` build gets the more conservative `ccmake_compat` layout, and `checks` and `merge` jobs are refused.
This happens, for example, with a private fork whose local patches touch one of the two probed names (one present,
the other absent) without changing which tasks are registered.

### Why only 16 bytes

The search uses the first 16 bytes of each name (`LAPH_CHECK_PERAM` for `LAPH_CHECK_PERAMBULATORS`,
`PrintCoefficient` for `PrintCoefficients`), not the whole name. An optimized (`RELEASE`) GCC build often stores a
string literal longer than 16 bytes as one 16-byte chunk plus a few separately stored bytes, so the full
`PrintCoefficients` never appears in one piece. Searching for whole names made such `develop` builds come out as
`unknown`. The first 16 bytes stay together: this was checked with `strings` on the GCC 14 build these scripts
produce. Neither prefix appears anywhere in `ccmake_compat`'s source.

## Which job types each build can run

| Job type | `develop` | `ccmake_compat` | `unknown` |
| --- | --- | --- | --- |
| `perams` | yes | yes | yes, with the `ccmake_compat` layout |
| `checks`, `merge` | yes | no | no |
| `gen_perams` | only if the binary has the task (below) | only if the binary has the task | only if the binary has the task |

A job type the build cannot run is refused before anything is written, with a message that says how to rebuild.

### The `gen_perams` probes

For `gen_perams` jobs, `generate_jobs.py` probes the binary three times more, whatever the variant, and refuses the
jobs at the first probe that fails:

1. for `LAPH_GENER_PERAM`, the first 16 bytes of the task name: without it, the build does not have the task;
2. for `PerambulatorFile`, the first 16 bytes of the `PerambulatorFileListInfo` tag, which only the version of the
   task from quda_laph commit `beacecc` on contains: without it, the build has the older version, which cannot
   read the XML these tools write;
3. for `TestingMode`, the tag of the version from quda_laph commit `5a27c74` on, which computes the full set by
   default and allows subsets only in [testing mode](The-run_details-yaml.md#testing-mode): without it, the build
   requires `<InsertionGammas>` and the insertion times, which the generated XML leaves out unless the yaml selects
   them. The name is shorter than 16 bytes, so it is searched for whole; it also occurs inside long error messages
   of that version, which the compiler keeps in one piece.

`perams` jobs need no such probe: every build computes all source eigenvectors when no index is given, and a build
without testing mode ignores the `<TestingMode>` tag.

See [Generalized perambulators](Generalized-perambulators.md#which-quda_laph-builds-can-run-them).

### The eigenvalue probe

Since quda_laph commit `54bb727` (branch `private-work-gen-peramb`), `SMEAR_QUARK_FIELD` saves the LapH eigenvalues
into the file named by `<LaphEigenvaluesFileName>` (the job's `laph_eigenvalues_file_name`, see
[Job types](Job-types.md#the-laph-eigenvalue-file)). Every other build ignores that tag without a word, since
quda_laph only reads the tags it knows: it would never write the file, and the HDF5 conversion would look for it
in vain. So when the yaml has a `perams` or `gen_perams` job, `generate_jobs.py` probes the binary, whatever the
variant, for `LaphEigenvaluesF`, the first 16 bytes of the tag. They occur in no other version of quda_laph
(checked with `git grep` on every branch of the quda_laph repository and on the commit before `54bb727`).

| Found | `generate_jobs.py` |
| --- | --- |
| yes | prints `LapH eigenvalues: saved by the perams/gen_perams jobs (…)`, writes the tag into every `SMEAR_QUARK_FIELD` task and converts the eigenvalue file to HDF5 |
| no, `paths.production: false` | warns (`Warning: this quda_laph build cannot save the LapH eigenvalues …`) and generates the jobs without the tag and without the eigenvalue HDF5 file; everything else is as before |
| no, `paths.production: true` | refuses, before anything is written: production data sets must have their eigenvalues |

## Overriding the detection

If auto-detection cannot tell, e.g. for the private fork above, assert the layout yourself:

```bash
fyn run generate_jobs.py --yaml run_details/my_run.yaml --variant develop      # or --variant ccmake_compat
```

It prints `Using quda_laph schema variant override: develop (--variant, auto-detection skipped)`. This skips only
the variant probe: the binary must still exist, and the `gen_perams` probes and the eigenvalue probe still run,
because `--variant` says which XML layout the build follows, not which tasks and tags it has. It also bypasses the safety check that the probe
exists to provide: confirm yourself that your build's task registration and tag placement match the layout you
assert.

`run_jobs.py` has no `--variant` and does not probe the binary: the variant is fixed in the files when they are
generated. The [run log](Run-logs.md#stage-2-job-start-compute-node) of each job records it.

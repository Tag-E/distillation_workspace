The input XML that `generate_jobs.py` writes depends on which quda_laph is installed. This page explains how it
finds out, and how to override it.

## Why the build matters

quda_laph has two buildable upstream branches (see [quda_laph branches](https://github.com/Tag-E/distillation_workspace/wiki/quda_laph-branches)) with different
XML schemas for the tasks these tools write:

| | `develop` | `ccmake_compat` |
| --- | --- | --- |
| tasks for the job tools | `SMEAR_GAUGE_FIELD`, `SMEAR_QUARK_FIELD`, `LAPH_QUARK_PERAMBULATORS`, `LAPH_CHECK_PERAMBULATORS`, `LAPH_MERGE_PERAMBULATORS` | the same, without `LAPH_CHECK_PERAMBULATORS` and `LAPH_MERGE_PERAMBULATORS` |
| task `<Verbosity>` of `LAPH_QUARK_PERAMBULATORS` | a child of `<Task>`, next to `<ComputationSet>` | inside `<QuarkPerambulatorInfo>` |
| `<PrintCoefficients/>` | read | not read: coefficients are printed only at verbosity `full` |
| `<Verbosity>`, `<PrintEigenvalues/>` of `SMEAR_QUARK_FIELD` | read | not read |

Besides that, a build can register extra tasks that neither upstream branch has. The one these tools know is
`LAPH_GENER_PERAMBULATORS`, for [`gen_perams` jobs](https://github.com/Tag-E/distillation_workspace/wiki/Generalized-perambulators). And a build can read extra tags:
the ones these tools know are `<LaphEigenvaluesFileName>` of `SMEAR_QUARK_FIELD`, which saves the LapH eigenvalues
([below](#the-eigenvalue-probe)), and `<InsertionMomentumSquaredMax>` of `LAPH_GENER_PERAMBULATORS`, which selects the
momenta of the inserted current ([below](#the-momentum-probe)). A build can lack the exponentiated clover term
of the yaml's `exponential_clover`, when QUDA lacks it ([below](#the-exponential-clover-probe)). And, first of all, the
build must write its output in HDF5 ([below](#hdf5-output)): every other build is refused for every job type.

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

## HDF5 output

The workspace generates jobs only for a quda_laph that writes all its output in HDF5: the fork's branch `gen-peramb`
at commit `3710ed8` or later (`5deb7e3` or later for `gen_perams` jobs, whose generalized perambulators were still
binary at `3710ed8`; `73138ba` or later is recommended, for the synchronisation of the ranks of a parallel write). The
input XML names HDF5 files, and the job's [HDF5 check](https://github.com/Tag-E/distillation_workspace/wiki/HDF5-files#the-check-at-the-end-of-a-job) reads them. So
`generate_jobs.py` probes the binary first, whatever the job type and the variant, for `n_missing_record`, the first
16 bytes of the attribute name `n_missing_records` that every HDF5 file of quda_laph has. They occur in no earlier
version (checked with `git grep` on the commit before `3710ed8`, upstream's `develop`, `ccmake_compat` and
`sparse_grid`, and the private branches). Without them, every job type is refused:

```text
This quda_laph build does not write HDF5 files ('n_missing_records' is not in …/quda_laph): it writes
binary IOMap files, which the workspace no longer handles. Jobs need a quda_laph that writes HDF5:
the fork's branch gen-peramb, commit 3710ed8 or later (5deb7e3 or later for gen_perams jobs). Rebuild with:
  ./quda-laph-build/build-quda-laph.sh --repo-path /path/to/quda_laph-checkout
Binary data already on disk can be converted with convert_to_h5.py of workspace commit 6816368
(see wiki/Build-variant-detection.md#hdf5-output).
```

This ends, in practice, the use of upstream's `develop` and `ccmake_compat` for jobs: they can still be built (see
[quda_laph branches](https://github.com/Tag-E/distillation_workspace/wiki/quda_laph-branches)), but they write binary files, which the workspace converted to HDF5
until commit `6816368` (see [Files of the earlier conversion](https://github.com/Tag-E/distillation_workspace/wiki/HDF5-files#files-of-the-earlier-conversion)).
The removal of their support from the build scripts and the variant detection is planned. Every build that passes
this probe is newer than the eigenvalue and momentum commits below, so those probes always succeed on it.

## Which job types each build can run

The table assumes a build that writes HDF5 ([above](#hdf5-output)); any other is refused for every job type.

| Job type | `develop` | `ccmake_compat` | `unknown` |
| --- | --- | --- | --- |
| `perams` | yes | yes | yes, with the `ccmake_compat` layout |
| `checks`, `merge` | yes | no | no |
| `gen_perams` | only if the binary has the task (below) | only if the binary has the task | only if the binary has the task |

A job type the build cannot run is refused before anything is written, with a message that says how to rebuild.

### The `gen_perams` probes

For `gen_perams` jobs, `generate_jobs.py` probes the binary four times more, whatever the variant, and refuses the
jobs at the first probe that fails:

1. for `LAPH_GENER_PERAM`, the first 16 bytes of the task name: without it, the build does not have the task;
2. for `PerambulatorFile`, the first 16 bytes of the `PerambulatorFileListInfo` tag, which only the version of the
   task from quda_laph commit `beacecc` on contains: without it, the build has the older version, which cannot
   read the XML these tools write;
3. for `TestingMode`, the tag of the version from quda_laph commit `5a27c74` on, which computes the full set by
   default and allows subsets only in [testing mode](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml#testing-mode): without it, the build
   requires `<InsertionGammas>` and the insertion times, which the generated XML leaves out unless the yaml selects
   them. The name is shorter than 16 bytes, so it is searched for whole; it also occurs inside long error messages
   of that version, which the compiler keeps in one piece;
4. for `default_ins_time`, the first 16 bytes of the attribute `default_ins_times` of the HDF5 files of generalized
   perambulators, from quda_laph commit `5deb7e3` on: without it, the task still writes binary files.

`perams` jobs need no such probe: every build computes all source eigenvectors when no index is given, and a build
without testing mode ignores the `<TestingMode>` tag.

See [Generalized perambulators](https://github.com/Tag-E/distillation_workspace/wiki/Generalized-perambulators#which-quda_laph-builds-can-run-them).

### The eigenvalue probe

Since quda_laph commit `54bb727` (branch `gen-peramb` of the fork
[Tag-E/quda_laph](https://github.com/Tag-E/quda_laph)), `SMEAR_QUARK_FIELD` saves the LapH eigenvalues
into the file named by `<LaphEigenvaluesFileName>` (the job's `laph_eigenvalues_file_name`, see
[Job types](https://github.com/Tag-E/distillation_workspace/wiki/Job-types#the-laph-eigenvalue-file)). Every other build ignores that tag without a word, since
quda_laph only reads the tags it knows: it would never write the file, and the job's HDF5 check would look for it
in vain. So when the yaml has a `perams` or `gen_perams` job, `generate_jobs.py` probes the binary, whatever the
variant, for `LaphEigenvaluesF`, the first 16 bytes of the tag. They occur in no other version of quda_laph
(checked with `git grep` on every branch of the quda_laph repository and on the commit before `54bb727`).

| Found | `generate_jobs.py` |
| --- | --- |
| yes | prints `LapH eigenvalues: saved by the perams/gen_perams jobs (…)`, writes the tag into every `SMEAR_QUARK_FIELD` task and lists the eigenvalue file in the job's manifest |
| no, `paths.production: false` | warns (`Warning: this quda_laph build cannot save the LapH eigenvalues …`) and generates the jobs without the tag and without the eigenvalue file in the manifest; everything else is as before |
| no, `paths.production: true` | refuses, before anything is written: production data sets must have their eigenvalues |

### The momentum probe

Since quda_laph commit `5bec64d` (branch `gen-peramb` of the fork), `LAPH_GENER_PERAMBULATORS` projects the
generalized perambulators onto the momenta of the inserted current, selected by `<InsertionMomentumSquaredMax>` (the
task's `computation_set.insertion_momentum_squared_max`, see
[Generalized perambulators](https://github.com/Tag-E/distillation_workspace/wiki/Generalized-perambulators#momenta-of-the-current)). Earlier builds of the task ignore
that tag without a word and compute zero momentum only. That is not wrong as such: it is what a yaml without the key,
or with 0, asks for. So unlike the [`gen_perams` probes](#the-gen_perams-probes) above, this probe does not refuse the
job type: when the yaml has a `gen_perams` job, `generate_jobs.py` probes the binary, whatever the variant, for
`InsertionMomentu`, the first 16 bytes of the tag, and decides from what the yaml asks for. They occur in no other
version of quda_laph (checked with `git grep` on every branch of the quda_laph repository and on the commit before
`5bec64d`). The check runs after the `gen_perams` probes, so a build without the task at all gets that message
first.

| Found | `generate_jobs.py` |
| --- | --- |
| yes | prints `Momenta of the current (gen_perams): q^2max = 6 (81 momenta) (…)`, one entry per value of the yaml |
| no, a task asks for `insertion_momentum_squared_max` > 0 | refuses, before anything is written: the build would compute zero momentum only |
| no, `paths.production: true` | refuses, before anything is written: production files must carry the momenta in their header (and production requires the key) |
| no, otherwise | warns (`Warning: this quda_laph build cannot project the generalized perambulators onto momenta …`) and generates the jobs, which compute zero momentum only; a tag with 0 is ignored by such a build |

### The exponential clover probe

`exponential_clover: true` (see [The run_details yaml](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml#ensemble)) needs a quda_laph built
against a QUDA that implements the exponentiated clover term, which upstream QUDA does not (see
[Clover term build options](https://github.com/Tag-E/distillation_workspace/wiki/Clover-term-build-options#which-quda)). Since quda_laph commit `94c6c4f` (branch
`gen-peramb`), quda_laph builds against a QUDA without it too, and then stops every perambulator task whose action has
`<ExponentialClover/>` when the task sets up its solver: after the job's wait in the queue and its smearing tasks,
with `<ExponentialClover> needs a QUDA with the exponentiated clover term …` in the job's `.log`.

Only such a build contains that message, so this probe works the other way round from the others: finding it means
the build cannot run the term. The message starts with `<ExponentialClover>`, as do two other messages that every
build has, so the probe is not the start of the message but `needs a QUDA wit`, the first 16 bytes of the piece
`needs a QUDA with the exponentiated clover term` from its middle. The message is about 200 bytes long, and the
compiler keeps a literal that long in one piece (see [Why only 16 bytes](#why-only-16-bytes) for the short ones it
does not). The piece occurs in no other version of quda_laph (checked with `git grep` on `gen-peramb`, on upstream's
`develop` and `ccmake_compat`, and on the commit before `94c6c4f`). When the yaml has `exponential_clover: true` and
a `perams` or `gen_perams` job, `generate_jobs.py` probes the binary, whatever the variant:

| Found | `generate_jobs.py` |
| --- | --- |
| no | prints `Clover term: exponentiated (…)` and generates the jobs: the build has the term, or is older than `94c6c4f` (which only compiled against a QUDA with the term) |
| yes | refuses, before anything is written, in production and in testing mode alike: the jobs could only fail |

`checks` and `merge` jobs are never refused: they only read the headers of existing files, which such a build still
can. The [build log](https://github.com/Tag-E/distillation_workspace/wiki/Building-quda_laph#the-exponentiated-clover-term) of quda_laph says the same at build
time, in its line `Exponential clover  : …`.

## Overriding the detection

If auto-detection cannot tell, e.g. for the private fork above, assert the layout yourself:

```bash
fyn run generate_jobs.py --yaml run_details/my_run.yaml --variant develop      # or --variant ccmake_compat
```

It prints `Using quda_laph schema variant override: develop (--variant, auto-detection skipped)`. This skips only
the variant probe: the binary must still exist, and the HDF5 probe, the `gen_perams` probes, the eigenvalue probe,
the momentum probe and the exponential clover probe still run, because `--variant` says which XML layout the build
follows, not which output format, tasks and tags it has. It also bypasses the safety check that the probe exists to
provide: confirm yourself that your build's task registration and tag placement match the layout you assert.

`run_jobs.py` has no `--variant` and does not probe the binary: the variant is fixed in the files when they are
generated. The [run log](https://github.com/Tag-E/distillation_workspace/wiki/Run-logs#stage-2-job-start-compute-node) of each job records it.

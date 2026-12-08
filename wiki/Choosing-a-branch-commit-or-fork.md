By default, both build scripts build the allow-listed default branch, `develop`, at its known-good ("stable")
pinned commit. No option is needed for that. This page shows how to build anything else: another branch, the tip
of a branch, a given commit, a fork, or a copy of a local directory.

The examples use `build-quda.sh`; `build-quda-laph.sh` takes the same options (without the clover ones). The
differences for quda_laph are noted where they matter.

## What is allow-listed

```bash
./quda-build/build-quda.sh --list              # remotes, branches and their known-good commits
./quda-laph-build/build-quda-laph.sh --list
```

The lists live in each package's `aux_scripts/versions.sh` (see
[Configuring the build scripts](https://github.com/Tag-E/distillation_workspace/wiki/Configuring-the-build-scripts#versionssh-remotes-branches-and-known-good-commits)):

| Package | Remote `upstream` | Branches | Default |
| --- | --- | --- | --- |
| QUDA | `https://github.com/lattice/quda.git` | `develop` | `develop`, known-good commit |
| quda_laph | `https://github.com/cosmon-collaboration/quda_laph.git` | `develop`, `ccmake_compat` | `develop`, known-good commit |

## Branch and commit

```bash
./quda-build/build-quda.sh --branch develop --commit known-good   # the default, written out
./quda-build/build-quda.sh --branch develop --commit latest       # the tip of the branch instead of the pin
./quda-laph-build/build-quda-laph.sh --branch ccmake_compat       # another allow-listed branch, at its pin
./quda-build/build-quda.sh --commit <40-character SHA>            # one given commit
```

- `--commit known-good` (the default) builds the commit registered for the branch in `versions.sh`. If none is
  registered, the script stops with `No known-good commit registered for branch '…'`.
- `--commit latest` builds whatever the tip of the branch is at that moment.
- `--commit <sha>` is an escape hatch for a commit that is not registered yet. It must be **the full 40-character
  SHA**, and the script refuses anything shorter: the source is fetched with `git fetch --depth 1 origin <ref>`,
  and a server only hands out a commit by its full name, not by an abbreviation. Nothing checks that the commit
  is on `--branch`; for quda_laph, `--branch` still selects the CMake configuration.

The build log records the commit that was actually checked out (see
[Build configuration logs](https://github.com/Tag-E/distillation_workspace/wiki/Build-configuration-logs)).

## The interactive menu

```bash
./quda-laph-build/build-quda-laph.sh --interactive     # or -i
```

The menu has one entry per allow-listed branch and per choice of commit, "stable" (the known-good commit, only
shown when one is registered) and "latest", followed by "private fork" and "local copy". For `quda-laph-build`:

```text
1) develop (stable)
2) develop (latest)
3) ccmake_compat (stable)
4) ccmake_compat (latest)
5) private fork (specify URL, branch, commit)
6) local copy (specify path + build layout)
```

`develop (stable)` is always first: it is what the script builds without any option. Type the number of an entry.
A number out of range asks again; anything that is not a number stops the script (`…: unbound variable`).

- "private fork" then asks for the repository URL, the branch and the commit. The commit defaults to `latest`
  when you just press Enter (on the command line, `--commit` defaults to `known-good`).
- "local copy" asks for the path of the directory, and for quda_laph also for the build layout (`develop` or
  `ccmake_compat`).

## A fork

To build a personal fork, for example while you patch QUDA or quda_laph, pass its URL with `--repo-url`:

```bash
./quda-build/build-quda.sh --repo-url https://github.com/<you>/quda.git --branch my-feature-branch --commit latest
```

`--repo-url` skips the branch allow-list, since it is your own repository. **Give `--commit latest` or a SHA**
for a branch that has no known-good commit: `--commit` still defaults to `known-good`, and without a commit
registered for `my-feature-branch` the script stops with `No known-good commit registered for branch
'my-feature-branch'`. With `--commit known-good` and a branch name that does have a pin (e.g. `develop`), the
pinned commit is fetched from the fork, which only works if the fork contains that commit.

For quda_laph, the branch name also selects the CMake configuration, so `--repo-url` only works with a branch
called `develop` or `ccmake_compat`. For any other name, see
[Building a private branch that adds tasks](#building-a-private-branch-that-adds-tasks) below.

A fork can also be registered by name in the `*_REMOTES` list of `versions.sh`. It is then shown by `--list`, but
no option selects it: the scripts always fetch from the default remote (`QUDA_DEFAULT_REMOTE`,
`QUDA_LAPH_DEFAULT_REMOTE`, both `upstream`). Set that variable to the fork's name to build from it by default,
or use `--repo-url`.

Neither the fork nor any branch built from it is ever committed to this repository. See
[Adding a new external library](https://github.com/Tag-E/distillation_workspace/wiki/Adding-a-new-external-library#why-a-shallow-fetch-and-not-a-submodule) for why
the sources are fetched at build time instead of being vendored with `git subtree` or `git submodule`.

## Building from a local directory instead of cloning

If the machine you build on has no (or firewalled) access to the network, or a private fork needs SSH
authentication that the node's firewall blocks, pass a local directory with `--repo-path` instead of a URL:

```bash
./quda-build/build-quda.sh --repo-path /path/to/your/local/quda-checkout
./quda-laph-build/build-quda-laph.sh --repo-path /path/to/your/local/quda_laph-checkout --branch ccmake_compat
```

- The directory is **copied** into `source/<pkg>/` with `cp -a`, never linked. Some builds change the source tree
  (quda_laph's [C++20 patch](https://github.com/Tag-E/distillation_workspace/wiki/quda_laph-branches#the-c20-patch)), and a link would let that change your own
  working tree. Point it at a clean working tree: everything in it is copied, including `.git` and any old
  `build/` or `install/` folders, which can make the copy large and slow.
- `--repo-path` cannot be combined with `--repo-url`, and a directory that overlaps the destination is refused.
- If the directory is a git checkout (it has a `.git` **directory**), the build log records its `HEAD` commit, as
  for a fetched source. Otherwise, the log says that no `.git` was found. A git worktree, whose `.git` is a file,
  counts as "no `.git`".
- For QUDA, `--branch` and `--commit` only apply to fetching, so they are ignored.
- For quda_laph, `--branch` still matters: the two allow-listed branches are different CMake projects (see
  [quda_laph branches](https://github.com/Tag-E/distillation_workspace/wiki/quda_laph-branches)), so with `--repo-path` it says which of the two layouts the local
  copy has. It must be `develop` (the default) or `ccmake_compat`. `--commit` is ignored.
- QUDA's configuration still downloads Eigen (`QUDA_DOWNLOAD_EIGEN=ON`), so a QUDA build without any network
  access also needs that flag changed (see [Building QUDA](https://github.com/Tag-E/distillation_workspace/wiki/Building-QUDA#cmake-configuration)).

## Building a private branch that adds tasks

Some quda_laph branches add tasks to `develop` but keep its build system. One example is the branch that adds
`LAPH_GENER_PERAMBULATORS`, the task of [`gen_perams` jobs](https://github.com/Tag-E/distillation_workspace/wiki/Generalized-perambulators). Such a branch builds
with `build-quda-laph.sh` as it is: check it out in a local clone, and pass the clone with `--repo-path`, keeping
the default build layout `develop`:

```bash
git -C /path/to/your/quda_laph-checkout fetch origin
git -C /path/to/your/quda_laph-checkout checkout <your-branch>
./quda-laph-build/build-quda-laph.sh --repo-path /path/to/your/quda_laph-checkout   # layout: develop
```

The script finds the existing install and asks before cleaning it, as for any rebuild. The
[build log](https://github.com/Tag-E/distillation_workspace/wiki/Build-configuration-logs) records the clone's `HEAD` commit. Once the build is installed,
`generate_jobs.py` probes the new binary on its next run (see [Build variant detection](https://github.com/Tag-E/distillation_workspace/wiki/Build-variant-detection)).

### The fork with the generalized perambulators

The branch that adds `LAPH_GENER_PERAMBULATORS`, and with it the saved LapH eigenvalues and the momenta of the
current, is public: it is the branch `gen-peramb` of [Tag-E/quda_laph](https://github.com/Tag-E/quda_laph), a fork
of quda_laph that keeps upstream's history. Clone it once, anywhere outside this repository, and build it as above:

```bash
git clone --branch gen-peramb https://github.com/Tag-E/quda_laph.git /path/to/quda_laph-gen-peramb
./quda-laph-build/build-quda-laph.sh --repo-path /path/to/quda_laph-gen-peramb   # layout: develop
```

To build a newer state later, update the clone (`git -C /path/to/quda_laph-gen-peramb pull`) and run the second
command again; to build a given commit, `git -C /path/to/quda_laph-gen-peramb checkout <sha>` first.

`--repo-url <fork> --branch <your-branch>` does **not** work for this. Without `--commit`, it stops at once with
`No known-good commit registered for branch '<your-branch>'`. With `--commit latest`, it gets further but then
stops with `No CMake configuration mapping known for branch '<your-branch>'`, because for quda_laph `--branch` also
selects the CMake setup in the per-branch `case` block of `build-quda-laph.sh`. By then the script has already
removed the old build (if you agreed to the clean-up) and fetched the branch. With `--repo-path`, `--branch` is only
the layout, so the branch itself can have any name.

This works as long as the branch keeps `develop`'s CMake layout and adds its code either to `.cc` files that
already exist or to the explicit `target_sources` list in `source/CMakeLists.txt` (the list is not globbed). The
generalized-perambulator branch does both: it puts most of its code in `perambulator_handler.cc` and
`task_quark_perambulators.cc`, and adds new files to that list: `gen_perambulator_kernels.cc` since commit `5bec64d`
(the momenta of the current), and `gen_perambulator_gpu.cc` since commit `305cc6c` (the contraction on the GPU).
CMake picks the files up from the list. Since commit `a6775f1`, which sorted the sources into one folder per tier,
the list names each file with its folder: `task_quark_perambulators.cc` is in `source/tier6_tasks/`, the other
three in `source/tier5_handlers/` (see
[quda_laph branches](https://github.com/Tag-E/distillation_workspace/wiki/quda_laph-branches#adding-a-branch)).
The library calls of these files are the BLAS routine `cblas_zgemm`, from the FlexiBLAS that the build already links
(`-DCBLAS_LIB`, `-DCBLAS_INC` in `build-quda-laph.sh`), and, since commit `305cc6c`, cuBLAS and OpenMP, which that
commit's own `CMakeLists.txt` links. The one addition the build scripts make for that commit is the flag
`-DGENPERAMB_CONTRACT`, which chooses between the CPU and the GPU contraction (see
[Building quda_laph](https://github.com/Tag-E/distillation_workspace/wiki/Building-quda_laph#the-contraction-of-the-generalized-perambulators)).

QUDA does not need rebuilding either: that branch calls the same QUDA functions as the existing perambulator
code, and the cuBLAS of the GPU contraction comes from the CUDA toolkit that QUDA's CMake package already finds. A
branch that needs QUDA features the current QUDA build leaves out would fail when quda_laph is linked; in that
case, rebuild QUDA first.

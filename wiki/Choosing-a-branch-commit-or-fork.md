By default, both build scripts build a pinned, known-good ("stable") commit: QUDA's `develop` branch, and quda_laph's
fork [Tag-E/quda_laph](https://github.com/Tag-E/quda_laph), branch `gen-peramb`. No option is needed for that. This
page shows how to build anything else: the tip of a branch, a given commit, a fork of QUDA, or a copy of a local
directory.

## What is pinned

```bash
./quda-build/build-quda.sh --list              # remotes, branches and their known-good commits
./quda-laph-build/build-quda-laph.sh --list    # the fork, its branch, the known-good and the oldest accepted commit
```

The lists live in each package's `aux_scripts/versions.sh` (see
[Configuring the build scripts](https://github.com/Tag-E/distillation_workspace/wiki/Configuring-the-build-scripts#versionssh-remotes-branches-and-known-good-commits)):

| Package | Repository | Branches | Default |
| --- | --- | --- | --- |
| QUDA | `https://github.com/lattice/quda.git` (remote `upstream`) | `develop` (allow-listed) | `develop`, known-good commit |
| quda_laph | `https://github.com/Tag-E/quda_laph.git` | `gen-peramb` only | its known-good commit |

quda_laph is only built from the fork: upstream's `develop` and `ccmake_compat` were supported until workspace commit
`5f70b9d` (see [quda_laph branches](https://github.com/Tag-E/distillation_workspace/wiki/quda_laph-branches)).

## Branch and commit

```bash
./quda-build/build-quda.sh --branch develop --commit known-good   # the default, written out
./quda-build/build-quda.sh --branch develop --commit latest       # the tip of the branch instead of the pin
./quda-build/build-quda.sh --commit <40-character SHA>            # one given commit
./quda-laph-build/build-quda-laph.sh --commit latest              # the tip of gen-peramb
./quda-laph-build/build-quda-laph.sh --commit <40-character SHA>  # one given commit of the fork
```

- `--commit known-good` (the default) builds the commit registered in `versions.sh`: for QUDA the one of the
  branch (if none is registered, the script stops with `No known-good commit registered for branch '…'`), for
  quda_laph `QUDA_LAPH_KNOWN_GOOD`.
- `--commit latest` builds whatever the tip of the branch is at that moment.
- `--commit <sha>` builds one given commit, e.g. the one that produced older data. It must be **the full
  40-character SHA**, and the script refuses anything shorter: the source is fetched with
  `git fetch --depth 1 origin <ref>`, and a server only hands out a commit by its full name, not by an abbreviation.
  Nothing checks that the commit is on the branch. For quda_laph it must be commit `5deb7e3` or later: the script
  refuses an older source before CMake runs (see
  [Building quda_laph](https://github.com/Tag-E/distillation_workspace/wiki/Building-quda_laph#what-the-script-does)).
- quda_laph has no `--branch`: it always fetches from the fork, and `latest` follows `gen-peramb`.

The build log records the commit that was actually checked out (see
[Build configuration logs](https://github.com/Tag-E/distillation_workspace/wiki/Build-configuration-logs)).

## The interactive menu

```bash
./quda-build/build-quda.sh --interactive            # or -i
./quda-laph-build/build-quda-laph.sh --interactive
```

QUDA's menu has one entry per allow-listed branch and per choice of commit, "stable" (the known-good commit, only
shown when one is registered) and "latest", followed by "private fork" and "local copy". quda_laph's has three:

```text
1) gen-peramb (stable: 2dee0d7)
2) gen-peramb (latest)
3) local copy (specify path)
```

The first entry is what the script builds without any option. Type the number of an entry. A number out of range
asks again; for QUDA, anything that is not a number stops the script (`…: unbound variable`).

- QUDA's "private fork" then asks for the repository URL, the branch and the commit. The commit defaults to
  `latest` when you just press Enter (on the command line, `--commit` defaults to `known-good`).
- "local copy" asks for the path of the directory.

## A fork

To build a personal fork of QUDA, for example while you patch it, pass its URL with `--repo-url`:

```bash
./quda-build/build-quda.sh --repo-url https://github.com/<you>/quda.git --branch my-feature-branch --commit latest
```

`--repo-url` skips the branch allow-list, since it is your own repository. **Give `--commit latest` or a SHA**
for a branch that has no known-good commit: `--commit` still defaults to `known-good`, and without a commit
registered for `my-feature-branch` the script stops with `No known-good commit registered for branch
'my-feature-branch'`. With `--commit known-good` and a branch name that does have a pin (e.g. `develop`), the
pinned commit is fetched from the fork, which only works if the fork contains that commit.

A fork can also be registered by name in `QUDA_REMOTES` of `versions.sh`. It is then shown by `--list`, but no option
selects it: the script always fetches from the default remote (`QUDA_DEFAULT_REMOTE`, `upstream`). Set that variable
to the fork's name to build from it by default, or use `--repo-url`.

quda_laph has no `--repo-url`: the fork it builds is fixed in `versions.sh` (`QUDA_LAPH_REPO_URL`). Changes of your
own are built from a local checkout ([below](#the-fork-with-the-generalized-perambulators)).

Neither fork, nor any branch built from them, is ever committed to this repository. See
[Adding a new external library](https://github.com/Tag-E/distillation_workspace/wiki/Adding-a-new-external-library#why-a-shallow-fetch-and-not-a-submodule) for why
the sources are fetched at build time instead of being vendored with `git subtree` or `git submodule`.

## Building from a local directory instead of cloning

If the machine you build on has no (or firewalled) access to the network, or you build changes of your own that are
not pushed yet, pass a local directory with `--repo-path` instead of fetching:

```bash
./quda-build/build-quda.sh --repo-path /path/to/your/local/quda-checkout
./quda-laph-build/build-quda-laph.sh --repo-path /path/to/your/local/quda_laph-checkout
```

- The directory is **copied** into `source/<pkg>/` with `cp -a`, never linked, so that nothing the build does can
  change your own working tree. Point it at a clean working tree: everything in it is copied, including `.git` and
  any old `build/` or `install/` folders, which can make the copy large and slow.
- A directory that overlaps the destination is refused. For QUDA, `--repo-path` cannot be combined with
  `--repo-url`.
- If the directory is a git checkout (it has a `.git` **directory**), the build log records its `HEAD` commit, as
  for a fetched source. Otherwise, the log says that no `.git` was found. A git worktree, whose `.git` is a file,
  counts as "no `.git`".
- `--branch` (QUDA) and `--commit` only apply to fetching, so they are ignored.
- QUDA's configuration still downloads Eigen (`QUDA_DOWNLOAD_EIGEN=ON`), so a QUDA build without any network
  access also needs that flag changed (see [Building QUDA](https://github.com/Tag-E/distillation_workspace/wiki/Building-QUDA#cmake-configuration)).

### The fork with the generalized perambulators

The usual way to build quda_laph with changes of your own is a clone of the fork, anywhere outside this repository:

```bash
git clone --branch gen-peramb https://github.com/Tag-E/quda_laph.git /path/to/quda_laph-gen-peramb
./quda-laph-build/build-quda-laph.sh --repo-path /path/to/quda_laph-gen-peramb
```

To build a newer state later, update the clone (`git -C /path/to/quda_laph-gen-peramb pull`) and run the second
command again; to build a given commit, `git -C /path/to/quda_laph-gen-peramb checkout <sha>` first. The script finds
the existing install and asks before cleaning it, as for any rebuild. The
[build log](https://github.com/Tag-E/distillation_workspace/wiki/Build-configuration-logs) records the clone's `HEAD`
commit. Once the build is installed, `generate_jobs.py` probes the new binary on its next run (see
[the minimum version](https://github.com/Tag-E/distillation_workspace/wiki/Build-variant-detection#the-minimum-version)).

New source files of the branch are picked up without any change here, as long as they are added to the explicit
`target_sources` list of `source/CMakeLists.txt` (the list is not globbed): `gen_perambulator_kernels.cc` (since
commit `5bec64d`, the momenta of the current) and `gen_perambulator_gpu.cc` (since `305cc6c`, the contraction on the
GPU) were added that way. The library calls of these files are the BLAS routine `cblas_zgemm`, from the FlexiBLAS that
the build already links (`-DCBLAS_LIB`, `-DCBLAS_INC`), and, since commit `305cc6c`, cuBLAS and OpenMP, which the
fork's own `CMakeLists.txt` links. The one addition the build scripts make for them is the flag `-DGENPERAMB_CONTRACT`,
which chooses between the CPU and the GPU contraction (see
[Building quda_laph](https://github.com/Tag-E/distillation_workspace/wiki/Building-quda_laph#the-contraction-of-the-generalized-perambulators)).

QUDA does not need rebuilding either: the fork calls the same QUDA functions as upstream's perambulator code, and the
cuBLAS of the GPU contraction comes from the CUDA toolkit that QUDA's CMake package already finds. A change that
needs QUDA features the current QUDA build leaves out would fail when quda_laph is linked; in that case, rebuild QUDA
first.

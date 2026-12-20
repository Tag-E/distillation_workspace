"""Repo-root discovery, and the probes of the installed quda_laph binary.

The workspace supports one quda_laph: the fork https://github.com/Tag-E/quda_laph, branch gen-peramb, from commit
5deb7e3 on (quda-laph-build/aux_scripts/versions.sh). Rather than trust the source checkout under
quda-laph-build/source/ (which can be re-fetched independently of the last build and so go stale relative to what is
actually installed), generate_jobs.py probes the built binary's raw bytes for literal strings that only some builds
have. See binary_contains() for why only the first 16 bytes of each literal are searched for. Two probes are left:

  - The minimum version (require_supported_build()). Since quda_laph commit 5deb7e3 ("Write the generalized
    perambulators in HDF5") every output file is HDF5, and the input the templates write is the one of that commit
    and its descendants. Its literal "default_ins_times" is in no older build, so a binary without it is refused for
    every job. Every earlier change the workspace once probed for separately (54bb727: the LapH eigenvalue file;
    5bec64d: the momenta of the current; beacecc and 5a27c74: the input of LAPH_GENER_PERAMBULATORS; 3710ed8: HDF5
    output) is an ancestor of 5deb7e3, so this one probe covers them all. Upstream's develop and ccmake_compat
    branches, whose two XML layouts the workspace told apart until workspace commit 5f70b9d, fail it too.
  - The exponentiated clover term (refuses_exponential_clover()). It depends on the QUDA that quda_laph was built
    against, not on the quda_laph commit, and works the other way round: it looks for a literal that only a build
    WITHOUT the feature has. Since quda_laph commit 94c6c4f, quda_laph also builds against a QUDA that lacks the
    exponentiated clover term (upstream QUDA, which build-quda.sh builds by default). Such a build stops every
    perambulator task whose action has <ExponentialClover/>, at the start of the task, with an error message that is
    compiled into that build only. generate_jobs.py refuses those jobs before they wait in the queue.

See wiki/Build-variant-detection.md.
"""

import os
import subprocess
import sys
from pathlib import Path


def find_repo_root() -> Path:
    """Return the root folder of the repository checkout this file belongs to.

    git is asked first: `git -C <folder> rev-parse --show-toplevel` prints the top folder of the
    working tree that <folder> is in, whatever the current folder is. If git is not installed
    (FileNotFoundError) or this copy is not a git working tree (git exits with an error, which
    subprocess.run(check=True) turns into CalledProcessError), the folder two levels above this
    file is used instead, which is the same folder in a normal checkout. Never exits or warns.

    generate_jobs.py builds two kinds of paths from the result: the installed quda_laph
    (quda_laph_exec_path()), and the files every generated SLURM script sources
    (quda-laph-build/aux_scripts/config.sh and quda-laph-run/scripts/run_log.sh).
    """
    # The folder of this file, with any symbolic link on the way resolved (Path.resolve()), so
    # the answer does not depend on how the scripts were reached.
    script_dir = Path(__file__).resolve().parent
    try:
        out = subprocess.run(
            ["git", "-C", str(script_dir), "rev-parse", "--show-toplevel"],
            capture_output=True,
            text=True,
            check=True,
        )
        return Path(out.stdout.strip())
    except (subprocess.CalledProcessError, FileNotFoundError):
        # quda-laph-run/scripts/repo_paths.py -> repo root is two levels up
        return script_dir.parent.parent


def quda_laph_exec_path(repo_root: Path) -> Path:
    """Return the path at which quda-laph-build/build-quda-laph.sh installs the quda_laph executable.

    That is <repo_root>/quda-laph-build/install/quda_laph/bin/quda_laph (the build script installs
    into $INSTALL_DIR/quda_laph, with INSTALL_DIR set in quda-laph-build/aux_scripts/config.sh).
    Only the path is built here: nothing is looked up on disk, so the file may not exist yet.
    require_quda_laph_built() is the check that it does.
    """
    return repo_root / "quda-laph-build" / "install" / "quda_laph" / "bin" / "quda_laph"


# The local index of the run logs, inside quda-laph-run/ (see wiki/Run-logs.md#where-the-run-logs-are). The real
# run logs are written at paths.run_log_stub; these are copies of them (real files, not symbolic links, so that
# they can be read on a laptop that mounts this folder with sshfs), written again while the job runs:
#   run_logs/time_<YYYYmmdd_HHMMSS>_jobid_<jobid>.log   one copy per job, named as the run logs were before
#   most_recent_run_log.log                            a copy of the run log created last
LOCAL_RUN_LOGS_DIRNAME = "run_logs"
MOST_RECENT_RUN_LOG_NAME = "most_recent_run_log.log"


def local_run_logs_dir(run_package_dir: Path) -> Path:
    """Return the folder of the local run-log copies, <quda-laph-run>/run_logs.

    `run_package_dir` is the quda-laph-run/ folder (generate_jobs.HERE, run_jobs.HERE), passed in rather than
    derived from the repository root so that the tests can point it into a temporary folder.
    """
    return run_package_dir / LOCAL_RUN_LOGS_DIRNAME


def most_recent_run_log_path(run_package_dir: Path) -> Path:
    """Return the path of the copy of the newest run log, <quda-laph-run>/most_recent_run_log.log."""
    return run_package_dir / MOST_RECENT_RUN_LOG_NAME


def require_quda_laph_built(repo_root: Path) -> Path:
    """Return the path of the installed quda_laph executable, or exit if quda_laph is not built yet.

    The executable is expected at quda_laph_exec_path(repo_root). If no file is there, or the
    current user may not execute it (os.access(..., os.X_OK) checks the permission bits the way
    the system does when the program is started), a message naming the expected path and the
    build script is printed to stderr and the program exits with status 1.

    generate_jobs.py calls this before it reads the yaml, because everything after needs the
    binary: its version is probed from the file (require_supported_build()), and every generated
    job script runs it.
    """
    exec_path = quda_laph_exec_path(repo_root)
    if not exec_path.is_file() or not os.access(exec_path, os.X_OK):
        print(
            "quda_laph is not built yet.\n"
            f"Expected executable at: {exec_path}\n"
            "Run ./quda-laph-build/build-quda-laph.sh first, then re-run this generator.",
            file=sys.stderr,
        )
        sys.exit(1)
    return exec_path


# Number of leading bytes of a string literal that is searched for in the binary - see
# _literal_probe() for why this isn't the whole literal.
_PROBE_PREFIX_LEN = 16


def _literal_probe(needle: str) -> bytes:
    """Return the byte pattern that reliably marks `needle` as present in an optimized binary.

    An optimizing GCC build (quda_laph is configured with CMAKE_BUILD_TYPE=RELEASE) often does
    not store a string literal longer than 16 bytes in one piece. When the literal is used to
    build a std::string - e.g. a task-map key such as TaskMap["LAPH_GENER_PERAMBULATORS"] or an
    attribute name passed to setBoolAttribute("default_ins_times", ...) - the compiler copies it
    with one 16-byte vector load from a constant pool plus immediate stores for the remaining
    bytes. So the binary holds e.g. "default_ins_time" (without the trailing "s") and
    "SMEAR_QUARK_FIEL" (without the "D"), and a search for the complete name finds nothing. That
    once made the workspace misjudge real builds.

    The first 16 bytes stay together: they are either the whole literal (when it is 16 bytes or
    shorter) or that constant-pool chunk. This was checked on the GCC 14 RELEASE build this
    repo produces (`strings` shows SMEAR_QUARK_FIEL, PrintCoefficient, ...). Since the full
    literal contains its own prefix, this probe matches every binary a full-string search
    matches, plus the optimized ones.
    """
    return needle.encode()[:_PROBE_PREFIX_LEN]


def binary_contains(exec_path: Path, needle: str) -> bool:
    """Return True if the binary at `exec_path` contains the string literal `needle`.

    Matches on the literal's first 16 bytes only - see _literal_probe() for why.
    """
    return _literal_probe(needle) in exec_path.read_bytes()


# The minimum version of quda_laph: commit 5deb7e3 of the fork ("Write the generalized perambulators in HDF5"), and a
# literal that only it and its descendants have: the name of the attribute default_ins_times of the HDF5 files of
# generalized perambulators, which says whether the insertion times are the default ones. It is 17 bytes, passed to
# setBoolAttribute() as a std::string, so its first 16 bytes "default_ins_time" are searched for (see _literal_probe()).
# They occur in no older version: 0 hits with git grep on 5deb7e3^ and 3710ed8 (the first HDF5 build, which still wrote
# the generalized perambulators in binary), upstream's develop, ccmake_compat and sparse_grid, private-work and
# private-work-gen-peramb. quda-laph-build/aux_scripts/versions.sh holds the same two values (QUDA_LAPH_MIN_COMMIT,
# QUDA_LAPH_MIN_VERSION_LITERAL), with which build-quda-laph.sh refuses an older source before it builds: keep the two
# files in step.
MIN_QUDA_LAPH_COMMIT = "5deb7e3"
MIN_VERSION_LITERAL = "default_ins_times"

# The fork and the branch the workspace supports, named in the message that refuses an older build.
QUDA_LAPH_FORK = "https://github.com/Tag-E/quda_laph"
QUDA_LAPH_BRANCH = "gen-peramb"

# The last workspace commit that still converted quda_laph's binary IOMap output to HDF5 (convert_to_h5.py), named in
# the message that refuses an older build: a checkout of it converts binary data that is still on disk.
LAST_CONVERTER_COMMIT = "6816368"


def require_supported_build(exec_path: Path) -> None:
    """Exit with an explanation unless the quda_laph binary at `exec_path` is commit 5deb7e3 or later of the fork.

    That is the case when the binary holds MIN_VERSION_LITERAL (see there why it is a reliable sign). Every job the
    workspace generates needs such a build: the input XML is the one of that commit and its descendants, and the job's
    HDF5 check reads the files it writes. An older build of the fork, and every build of upstream's develop and
    ccmake_compat branches, is refused, whatever the yaml's jobs are. Called by generate_jobs.py once, before the yaml
    is read further.
    """
    if binary_contains(exec_path, MIN_VERSION_LITERAL):
        return
    print(
        f"This quda_laph build is older than commit {MIN_QUDA_LAPH_COMMIT} of {QUDA_LAPH_FORK} (branch "
        f"{QUDA_LAPH_BRANCH}),\nor not a build of that fork: '{MIN_VERSION_LITERAL}' is not in {exec_path}.\n"
        "The workspace generates jobs only for that fork, from that commit on. Rebuild with:\n"
        "  ./quda-laph-build/build-quda-laph.sh                       (the known-good commit)\n"
        "  ./quda-laph-build/build-quda-laph.sh --repo-path /path/to/quda_laph-checkout\n"
        "Binary data that an older build wrote can be converted with convert_to_h5.py of workspace commit "
        f"{LAST_CONVERTER_COMMIT}\n"
        "(see wiki/Build-variant-detection.md#the-minimum-version).",
        file=sys.stderr,
    )
    sys.exit(1)


# A piece of the error message with which quda_laph stops a perambulator task (perams, gen_perams) whose action has
# <ExponentialClover/>, when quda_laph was built against a QUDA without the exponentiated clover term:
#   "<ExponentialClover> needs a QUDA with the exponentiated clover term (the field clover_exponential of
#    QudaInvertParam), but this build of quda_laph uses a QUDA without it: see …" (a page of quda_laph's own wiki)
# from quda_laph commit 94c6c4f ("Build against a QUDA without the exponentiated clover term"), in
# QuarkActionInfo::setQudaInvertParam() of quark_action_info.cc.
#   - quda_laph's CMake compiles a test program against QUDA's quda.h and defines HAVE_CLOVER_EXPONENTIAL when the
#     struct QudaInvertParam has the field clover_exponential, i.e. for a QUDA that implements the term (upstream QUDA
#     does not). The message sits in the #else branch, so it is in the binary only WITHOUT the term: its presence is
#     the sign of a build that refuses <ExponentialClover/>. Its absence means a build with the term, or a build from
#     before 94c6c4f (which has the term too, since from quda_laph e97e4e8 to 94c6c4f the source only compiled against
#     a QUDA with the field; before e97e4e8 quda_laph ignored the tag).
#   - Unlike the other probes, this one is not the start of the literal: the literal starts with "<ExponentialClover>",
#     as do two other messages of quark_action_info.cc that every build has ("At most one <ExponentialClover> tag is
#     allowed", "Invalid <ExponentialClover> value: ..."). binary_contains() searches for the first 16 bytes of the
#     needle, "needs a QUDA wit", which lies in the middle of the literal. The 16-byte split that _literal_probe()
#     describes concerns short literals copied with immediate stores; a literal of about 200 bytes, as this one, is
#     copied from one piece in the read-only data (checked with GCC 15 at -O2 and -O3 on a copy of the call, and by
#     the quda_laph session on host builds of the real sources: present without HAVE_CLOVER_EXPONENTIAL, absent with
#     it). Should the compiler ever split it, the probe would only miss, and the job would stop at run time as before.
#   - "needs a QUDA wit" occurs in no other version of quda_laph: checked with git grep on gen-peramb, on upstream's
#     develop and ccmake_compat, on private-work (0d85cd0) and on 94c6c4f^, the commit before it.
EXPONENTIAL_CLOVER_REFUSAL = "needs a QUDA with the exponentiated clover term"


def refuses_exponential_clover(exec_path: Path) -> bool:
    """Return True if the quda_laph binary at `exec_path` stops perambulator tasks that use <ExponentialClover/>.

    That is a build of quda_laph commit 94c6c4f or later against a QUDA without the exponentiated clover term (e.g.
    upstream QUDA): see EXPONENTIAL_CLOVER_REFUSAL for why the literal is a reliable sign, and why False also covers
    older builds. Never exits: generate_jobs.py decides what to do with the answer (refuse the perams and gen_perams
    jobs of an action with exponential_clover: true - see its exponential_clover_support()).
    """
    return binary_contains(exec_path, EXPONENTIAL_CLOVER_REFUSAL)

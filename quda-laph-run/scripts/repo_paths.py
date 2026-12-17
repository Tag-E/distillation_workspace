"""Repo-root discovery and quda_laph build / schema-variant detection.

quda_laph has two buildable branches (see quda-laph-build/aux_scripts/versions.sh) with
genuinely different XML schemas for the tasks this generator produces:

- "develop" registers SMEAR_GAUGE_FIELD, SMEAR_QUARK_FIELD, LAPH_QUARK_PERAMBULATORS,
  LAPH_CHECK_PERAMBULATORS, LAPH_MERGE_PERAMBULATORS, and reads Verbosity/PrintCoefficients/
  ReportGflops as <Task>-level siblings of <QuarkPerambulatorInfo>, plus an optional
  Verbosity/PrintEigenvalues on SMEAR_QUARK_FIELD.
- "ccmake_compat" has no LAPH_CHECK_PERAMBULATORS task at all, reads Verbosity nested
  *inside* <QuarkPerambulatorInfo> instead (full/low/none, tied to coefficient printing),
  and does not read Verbosity/PrintEigenvalues on SMEAR_QUARK_FIELD at all.

Rather than trust the source checkout under quda-laph-build/source/ (which can be re-fetched
independently of the last build and so go stale relative to what's actually installed), we
probe the built binary's raw bytes for literal task/tag names that only exist on one branch.
See binary_contains() for why only the first 16 bytes of each name are searched for.

Separately from the develop/ccmake_compat schema variant, a build may register extra tasks
that neither upstream branch has. The one this generator knows about is
LAPH_GENER_PERAMBULATORS (generalized perambulators, 'gen_perams' jobs), added on a private
branch based on develop. Its presence is probed on its own (see require_task_supported()),
because it says nothing about which schema variant the rest of the build follows.

That task's input changed on the private branch itself, twice, and the generator only writes
the newest input, so a build of the task is also probed for one literal per change:
  - since quda_laph commit beacecc it also computes the ordinary perambulators and needs a
    <PerambulatorFileListInfo> block, which the earlier version of the task cannot read (it
    aborts on the second <FileListInfo>): probed with "PerambulatorFileListInfo";
  - since quda_laph commit 5a27c74 it computes the full set by default (all 16 Dirac matrices,
    all insertion times between source and sink, all source eigenvectors) and reads
    <TestingMode>. The generator leaves out <InsertionGammas> and the insertion times when the
    yaml does not select them, which the earlier versions reject ("Must have one
    <InsertionGammas> tag", "Each <Computation> needs <InsertionTimes> ..."): probed with
    "TestingMode".
The LAPH_QUARK_PERAMBULATORS task of 'perams' jobs needs no such probe: every build (develop,
ccmake_compat and the private branches) computes all source eigenvectors when no index tag is
given, and a build without testing mode ignores <TestingMode> and computes any subset anyway.

One more probe concerns the SMEAR_QUARK_FIELD task of both 'perams' and 'gen_perams' jobs: since
quda_laph commit 54bb727 (on the same private branch) it can write the LapH eigenvalues into a
file of their own, named by the optional tag <LaphEigenvaluesFileName> (binary at first, HDF5 since
3710ed8). Every other build ignores that tag without a word (quda_laph only reads the tags it knows),
so it would never write the file that the job's HDF5 check then looks for. generate_jobs.py
therefore asks supports_laph_eigenvalues() and writes the tag only for a build that reads it (see that
function, and wiki/Build-variant-detection.md).

The last probe is for the LAPH_GENER_PERAMBULATORS task again: since quda_laph commit 5bec64d it
projects the generalized perambulators onto the momenta of the inserted current, selected by the
optional <InsertionMomentumSquaredMax> of <ComputationSet>. Older builds of the task ignore that tag
and compute zero momentum only, which is what a yaml without the key asks for anyway. So this is not a
layout probe that refuses every older build: generate_jobs.py asks supports_insertion_momenta() and
refuses only a task that asks for momenta (and, in production, every gen_perams job).

The output format is probed first, for every job type: since quda_laph commit 3710ed8 (fork, branch gen-peramb)
quda_laph writes all its output in HDF5, and since 5deb7e3 the generalized perambulators too. The workspace only
generates jobs for such builds: their input names HDF5 files (wiki/HDF5-files.md), and the job's HDF5 check reads
them. Every other build - upstream's develop and ccmake_compat, and the fork before 3710ed8 - writes binary IOMap files,
which the workspace converted to HDF5 until workspace commit 6816368. require_task_supported() refuses them with a
message naming that commit (writes_hdf5()), and gen_perams jobs on a build from before 5deb7e3 (the last entry of
_EXTRA_TASK_LAYOUT_PROBES). Every such build is also newer than the eigenvalue and momentum commits below, so their
probes always succeed on a build that passes; they stay until the support of the upstream branches is removed.

The exponential clover probe works the other way round: it looks for a literal that only a build WITHOUT a feature
has. Since quda_laph commit 94c6c4f, quda_laph also builds against a QUDA that lacks the exponentiated clover term
(upstream QUDA, which build-quda.sh builds by default). Such a build stops every perambulator task whose action has
<ExponentialClover/>, at the start of the task, with an error message that is compiled into that build only.
generate_jobs.py asks refuses_exponential_clover() and refuses those jobs before they wait in the queue.
"""

import os
import subprocess
import sys
from pathlib import Path

SchemaVariant = str  # "develop" | "ccmake_compat" | "unknown"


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
    binary: its schema variant and its tasks are probed from the file (detect_schema_variant(),
    require_task_supported()), and every generated job script runs it.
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
    build a std::string - e.g. the task-map key in TaskMap["LAPH_CHECK_PERAMBULATORS"] or the
    tag name in xml_tag_count(xmltask, "PrintCoefficients") - the compiler copies it with one
    16-byte vector load from a constant pool plus immediate stores for the remaining bytes. So
    the binary holds e.g. "PrintCoefficient" (without the trailing "s") and "SMEAR_QUARK_FIEL"
    (without the "D"), and a search for the complete name finds nothing. That is what made
    detect_schema_variant() report develop builds as "unknown".

    The first 16 bytes stay together: they are either the whole literal (when it is 16 bytes or
    shorter) or that constant-pool chunk. This was checked on the GCC 14 RELEASE build this
    repo produces (`strings` shows LAPH_CHECK_PERAM, LAPH_MERGE_PERAM, PrintCoefficient, ...).
    The first 16 bytes of every needle used in this module occur nowhere in the source of the
    branches that lack it (checked with git grep on quda_laph's develop and ccmake_compat).
    And since the full literal contains its own prefix, this probe matches every binary the
    old full-string search matched, plus the optimized ones.
    """
    return needle.encode()[:_PROBE_PREFIX_LEN]


def binary_contains(exec_path: Path, needle: str) -> bool:
    """Return True if the binary at `exec_path` contains the string literal `needle`.

    Matches on the literal's first 16 bytes only - see _literal_probe() for why.
    """
    return _literal_probe(needle) in exec_path.read_bytes()


def detect_schema_variant(exec_path: Path) -> SchemaVariant:
    """Return the XML schema variant of the quda_laph binary at `exec_path`.

    The binary is probed for two names that only the develop branch has: the task
    LAPH_CHECK_PERAMBULATORS and the tag PrintCoefficients (the module docstring describes how
    the two branches differ). The result is
      - "develop" if both are found;
      - "ccmake_compat" if neither is found;
      - "unknown" if only one of them is found. A warning is printed to stderr in this case
        only. The templates then write the more conservative ccmake_compat layout, and
        require_task_supported() still refuses checks and merge jobs, which need "develop".
    Never exits. generate_jobs.py skips this probe when its --variant option is given.
    """
    # Read the binary once and probe it for both develop-only names (see _literal_probe() for
    # why only their first 16 bytes are searched for).
    data = exec_path.read_bytes()
    has_checks = _literal_probe("LAPH_CHECK_PERAMBULATORS") in data
    has_print_coeffs = _literal_probe("PrintCoefficients") in data
    if has_checks and has_print_coeffs:
        return "develop"
    if not has_checks and not has_print_coeffs:
        return "ccmake_compat"
    print(
        "Warning: this quda_laph build doesn't match either known schema signature exactly "
        f"(LAPH_CHECK_PERAMBULATORS {'present' if has_checks else 'absent'}, "
        f"PrintCoefficients {'present' if has_print_coeffs else 'absent'}). "
        "Falling back to the more conservative ccmake_compat XML shape for 'perams' jobs; "
        "'checks' and 'merge' jobs will still be refused.",
        file=sys.stderr,
    )
    return "unknown"


_DEVELOP_ONLY_TASKS = {
    "checks": "LAPH_CHECK_PERAMBULATORS",
    "merge": "LAPH_MERGE_PERAMBULATORS",
}


# Job types whose quda_laph task exists on neither upstream branch, only on private branches
# that add it. They are gated by probing the installed binary for the task name itself.
_EXTRA_TASKS = {
    "gen_perams": "LAPH_GENER_PERAMBULATORS",
}


# Literals that must ALSO be in the binary for an extra task's input layout to be the one the
# XML templates write (jinja_templates/input_file_xml_imports/task_*.xml.jinja). Each job type
# maps to a tuple of (literal, short description of the version that introduced it) pairs,
# oldest change first. They are checked in that order, only after the task name itself was
# found, and the first one missing refuses the job type.
#
# "PerambulatorFileListInfo": the wrapper tag of the ordinary perambulator file list, which
# LAPH_GENER_PERAMBULATORS requires since quda_laph commit beacecc ("Compute ordinary
# perambulators together with the generalized ones"). It appears there as a tag name in
# xml_tag_count()/FileListInfo() calls and inside several error messages. Its first 16 bytes,
# "PerambulatorFile", occur nowhere in the earlier version of the task (commit 49eb768) nor
# on develop, ccmake_compat or main (checked with git grep), so a build that has the task but
# lacks this literal has the earlier input layout.
#
# "TestingMode": the task flag that quda_laph commit 5a27c74 ("Compute the full set of
# (generalized) perambulators by default; subsets only in testing mode") introduced, together
# with the defaults the templates now rely on (no <InsertionGammas>, no insertion times). The
# literal is only 11 bytes, so the probe is the whole of it (see _literal_probe()). It occurs
# in that version's source 31 times, among them inside long message literals passed as later
# arguments of make_str() (e.g. make_str(taskname, ": <TestingMode> must contain true or
# false")). make_str() takes those by reference, so the compiler keeps them in one piece: a
# RELEASE build from before 5a27c74 stores its literals of the same kind whole too (e.g.
# " ... will not overwrite so computation aborted", checked with grep -a). It occurs nowhere in
# commits beacecc and 49eb768, nor on develop, ccmake_compat, main or private-work (0d85cd0, an
# older state of the gen-peramb branch of https://github.com/Tag-E/quda_laph; checked with git
# grep), and that same pre-5a27c74 build does not contain it.
#
# "default_ins_times": the attribute of the HDF5 files of generalized perambulators that says whether the insertion
# times are the default ones, written since quda_laph commit 5deb7e3 ("Write the generalized perambulators in HDF5").
# Before it, the task wrote binary IOMap files, even in a build that writes everything else in HDF5 (3710ed8). The
# literal is 17 bytes, passed to setBoolAttribute() as a std::string, so its first 16 bytes "default_ins_time" are
# searched for (see _literal_probe()); they occur in no older version (0 hits with git grep on 3710ed8, develop,
# sparse_grid, private-work and private-work-gen-peramb).
_EXTRA_TASK_LAYOUT_PROBES = {
    "gen_perams": (
        (
            "PerambulatorFileListInfo",
            "the version that also computes the ordinary perambulators and needs "
            "<PerambulatorFileListInfo> (quda_laph commit beacecc or later)",
        ),
        (
            "TestingMode",
            "the version that computes the full set (all Dirac matrices, insertion times and "
            "source eigenvectors) by default and reads <TestingMode> (quda_laph commit 5a27c74 or later)",
        ),
        (
            "default_ins_times",
            "the version that writes the generalized perambulators in HDF5 (quda_laph commit 5deb7e3 or later)",
        ),
    ),
}


# The SMEAR_QUARK_FIELD tag that names the file of the LapH eigenvalues (quda_laph commit 54bb727, "Save the LapH
# eigenvalues to a binary file"). The tag is in the binary as the argument of xml_tag_count() and xmlreadif() in
# doSmearQuarkField() - std::string constructions, the case _literal_probe() describes - and inside many messages of
# that version (e.g. "SMEAR_QUARK_FIELD: the tag <LaphEigenvaluesFileName> may appear at most once"). Its first 16
# bytes, "LaphEigenvaluesF", occur in no other version: checked with git grep on every branch of the quda_laph
# checkout and its remotes (develop, ccmake_compat, main, private-work = 0d85cd0, upstream/sc25,
# upstream/sparse_grid, ...) and on 54bb727^, the commit before it, with 0 hits each. So a build that lacks them
# ignores the tag.
LAPH_EIGENVALUES_TAG = "LaphEigenvaluesFileName"


def supports_laph_eigenvalues(exec_path: Path) -> bool:
    """Return True if the quda_laph binary at `exec_path` can write the LapH eigenvalues to a file.

    That is the case from quda_laph commit 54bb727 on, whose SMEAR_QUARK_FIELD task reads <LaphEigenvaluesFileName>
    (see LAPH_EIGENVALUES_TAG for why its literal is a reliable sign). Every earlier build, and both upstream branches,
    silently ignore the tag and write no eigenvalue file. Never exits: generate_jobs.py decides what to do with the
    answer (write the tag; or leave it out with a warning; or, in production, refuse - see its eigenvalue_support()).
    Like the probes of require_task_supported(), it does not depend on the schema variant, so --variant does not
    change it.
    """
    return binary_contains(exec_path, LAPH_EIGENVALUES_TAG)


# The <ComputationSet> tag of LAPH_GENER_PERAMBULATORS that selects the momenta of the inserted current (quda_laph
# commit 5bec64d, "Add momentum projection at the current to the generalized perambulators"). The tag is in the
# binary as the argument of xml_tag_count() and xmlread() in GenPerambulatorHandler::selectInsertionMomentumSqMax() -
# std::string constructions, the case _literal_probe() describes - and inside several messages of that version (e.g.
# "More than one <InsertionMomentumSquaredMax> tag in <ComputationSet>"). Its first 16 bytes, "InsertionMomentu",
# occur in no other version: checked with git grep on every branch of the quda_laph checkout and its remotes
# (develop, ccmake_compat, main, private-work = 0d85cd0, upstream/sc25, upstream/sparse_grid, ...) and on 5bec64d^,
# the commit before it, with 0 hits each. (The class InsertionMomentumPhases of the same commit shares the prefix,
# which does not matter: it is not in any older build either.) A build that lacks them ignores the tag and computes
# zero momentum only, writing files without the <InsertionMomenta> header block.
INSERTION_MOMENTA_TAG = "InsertionMomentumSquaredMax"


def supports_insertion_momenta(exec_path: Path) -> bool:
    """Return True if the quda_laph binary at `exec_path` projects the generalized perambulators onto momenta.

    That is the case from quda_laph commit 5bec64d on, whose LAPH_GENER_PERAMBULATORS task reads
    <InsertionMomentumSquaredMax> (see INSERTION_MOMENTA_TAG for why its literal is a reliable sign). Earlier builds of
    the task silently ignore the tag and compute zero momentum only. Never exits: generate_jobs.py decides what to do
    with the answer (go on; warn; or refuse a task that asks for momenta, and every gen_perams job in production - see
    its momentum_support()). Like the probes of require_task_supported(), it does not depend on the schema variant,
    so --variant does not change it.
    """
    return binary_contains(exec_path, INSERTION_MOMENTA_TAG)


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
    jobs of an action with exponential_clover: true - see its exponential_clover_support()). Like the probes of
    require_task_supported(), it does not depend on the schema variant, so --variant does not change it.
    """
    return binary_contains(exec_path, EXPONENTIAL_CLOVER_REFUSAL)


# A literal that only a quda_laph build writing HDF5 files has: the name of the attribute n_missing_records of every
# HDF5 file of quda_laph (LaphH5Layout::writeCompleteness in tier3_io/laph_h5_layout.cc, and the checks of the files
# that are read back), from quda_laph commit 3710ed8 ("Write the output in HDF5 (smearing and perambulators) ..."). It
# is 17 bytes long and is passed to std::string parameters (setIntAttribute(), getIntAttribute()): the case
# _literal_probe() describes, so only its first 16 bytes "n_missing_record" are searched for. They occur in no older
# version: checked with git grep on ee17824 (the commit before 3710ed8), upstream's develop, ccmake_compat and
# sparse_grid, and private-work (0d85cd0), with 0 hits each; 3710ed8 has 10.
HDF5_OUTPUT_LITERAL = "n_missing_records"

# The last workspace commit that still converted quda_laph's binary IOMap output to HDF5 (convert_to_h5.py), named in
# the message that refuses a build without HDF5 output: a checkout of it converts binary data that is still on disk.
LAST_CONVERTER_COMMIT = "6816368"


def writes_hdf5(exec_path: Path) -> bool:
    """Return True if the quda_laph binary at `exec_path` writes its output in HDF5 (quda_laph commit 3710ed8 or
    later of the fork, branch gen-peramb; see HDF5_OUTPUT_LITERAL for why its literal is a reliable sign).

    Every other build (upstream's develop and ccmake_compat, the fork before 3710ed8) writes binary IOMap files, which
    the workspace no longer handles. Never exits: require_task_supported() refuses those builds. Like the probes of
    require_task_supported(), it does not depend on the schema variant, so --variant does not change it.
    """
    return binary_contains(exec_path, HDF5_OUTPUT_LITERAL)


def require_task_supported(variant: SchemaVariant, job_type: str, exec_path: Path) -> None:
    """Exit with an explanation if the installed quda_laph can't run `job_type` jobs.

    Args:
        variant: the schema variant from detect_schema_variant() or the --variant override.
        job_type: a job's `type` from the run_details yaml (perams, checks, merge, gen_perams).
        exec_path: the installed quda_laph executable, probed for the tasks in _EXTRA_TASKS
            and for the input-layout literals in _EXTRA_TASK_LAYOUT_PROBES, and (for every job type) for HDF5 output
            (writes_hdf5()).
    """
    # Every job type reads or writes quda_laph's data files, which the workspace handles in HDF5 only: a build that
    # writes binary IOMap files is refused first, whatever the job type, and whatever --variant says.
    if not writes_hdf5(exec_path):
        print(
            f"This quda_laph build does not write HDF5 files ('{HDF5_OUTPUT_LITERAL}' is not in {exec_path}): it "
            "writes\nbinary IOMap files, which the workspace no longer handles. Jobs need a quda_laph that writes "
            "HDF5:\nthe fork's branch gen-peramb, commit 3710ed8 or later (5deb7e3 or later for gen_perams jobs). "
            "Rebuild with:\n"
            "  ./quda-laph-build/build-quda-laph.sh --repo-path /path/to/quda_laph-checkout\n"
            f"Binary data already on disk can be converted with convert_to_h5.py of workspace commit "
            f"{LAST_CONVERTER_COMMIT}\n"
            "(see wiki/Build-variant-detection.md#hdf5-output).",
            file=sys.stderr,
        )
        sys.exit(1)

    task_name = _DEVELOP_ONLY_TASKS.get(job_type)
    if task_name and variant != "develop":
        print(
            f"This quda_laph build does not support '{job_type}' jobs "
            f"({task_name} is only registered on the develop branch).\n"
            "Rebuild with: ./quda-laph-build/build-quda-laph.sh   (develop is the default)",
            file=sys.stderr,
        )
        sys.exit(1)

    # Extra tasks are always probed, even when --variant was given: --variant asserts which
    # XML layout the build follows, not which tasks it registers. A failed probe can be
    # trusted: registering the task puts its name into the binary as a TaskMap key, built
    # exactly like the LAPH_CHECK_PERAMBULATORS key whose first 16 bytes the variant probe
    # finds (see _literal_probe()). The task's own code repeats the name many more times.
    task_name = _EXTRA_TASKS.get(job_type)
    if task_name and not binary_contains(exec_path, task_name):
        print(
            f"This quda_laph build does not support '{job_type}' jobs "
            f"({task_name} is not registered in {exec_path}).\n"
            "It only exists on quda_laph branches that add it (based on develop). Rebuild from a\n"
            "local checkout of such a branch with:\n"
            "  ./quda-laph-build/build-quda-laph.sh --repo-path /path/to/quda_laph-checkout\n"
            "(see wiki/Choosing-a-branch-commit-or-fork.md#building-a-private-branch-that-adds-tasks).",
            file=sys.stderr,
        )
        sys.exit(1)

    # The task is there; now check that it reads the input layout the XML templates write.
    # An older build of the task would only fail at run time, after the queue wait and the
    # smearing tasks, so it is refused here instead. The probes are tried oldest change first,
    # and the first literal missing names the version that is needed.
    for literal, version in _EXTRA_TASK_LAYOUT_PROBES.get(job_type, ()):
        if binary_contains(exec_path, literal):
            continue
        print(
            f"This quda_laph build has an older version of {task_name} than '{job_type}' jobs need.\n"
            f"They need {version};\n"
            f"'{literal}' is not in {exec_path}.\n"
            "Update your local checkout of the branch and rebuild with:\n"
            "  ./quda-laph-build/build-quda-laph.sh --repo-path /path/to/quda_laph-checkout\n"
            "(see wiki/Choosing-a-branch-commit-or-fork.md#building-a-private-branch-that-adds-tasks).",
            file=sys.stderr,
        )
        sys.exit(1)

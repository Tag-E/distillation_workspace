"""Convert quda_laph's binary output (eigenvectors, eigenvalues, (generalized) perambulators) to HDF5, in parallel.

This is the code behind quda-laph-run/convert_to_h5.py, which every perams and gen_perams job runs right after
quda_laph (jinja_templates/slurm_job.sh.jinja, scripts/h5_conversion.sh). What to convert comes from the job's
manifest (scripts/h5_manifest.py): one "unit" per HDF5 file to write. The layout of the HDF5 files is described in
wiki/H5-conversion.md#the-hdf5-files.

How it works: three phases, run by the orchestrator orchestrate() ("convert_to_h5.py run")
---------------------------------------------------------------------------------------------
 1. plan (one process): find the binary files of every unit (by the <FileKey> of their headers), read their record
    maps, count missing records, and skip the units whose HDF5 file is already up to date (same inputs, same
    converter version: see unit_signature()). For every other unit, create the HDF5 file - under a temporary name
    next to its final place - with h5py: all metadata, and the big data set allocated at its full size but not yet
    written. The data set is CONTIGUOUS (stored as one block of bytes, in C order) and uncompressed, so its
    position in the file (its "offset") is known right away. Then cut the work into tasks: each task fills one
    range of the time axis of one data set - sink times of a perambulator, insertion times of a generalized
    perambulator (for every Dirac matrix and momentum at once - or, when one insertion time alone is too big for a
    task, for a range of Dirac matrices: see split_tasks()), (time slice, eigenvector) pairs of the eigenvectors,
    time slices of the eigenvalues. Everything goes to <work dir>/tasks.json.
 2. fill (many processes, possibly on many nodes): each worker takes its share of the tasks (a deterministic
    schedule, schedule(), computed by every worker from the same tasks.json - no MPI, no communication), reads the
    records it needs from the binary files with large positioned reads (os.pread), reorders them in memory with
    numpy and writes them into the HDF5 file with positioned writes (os.pwrite) at their offset: one write for a
    perambulator, eigenvector or eigenvalue task, one per (Dirac matrix, momentum) for a generalized perambulator
    (whose data set has the Dirac matrix and the momentum of the current as its first two axes, so each pair's range
    of insertion times is its own block of the file).
    Bypassing h5py for the bulk data is what lets many processes write one HDF5 file at the same time (h5py alone
    allows one writer per file). The workers never import h5py. Each worker appends one JSON line per task to its
    report file.
    Tasks that failed (or never ran) are retried once, in a single process.
 3. finalize (one process): for every unit whose tasks all succeeded, compare a few random records of the HDF5
    file with the binary files (through h5py, an end-to-end check of the offsets and the byte layout; the whole
    table for the small eigenvalue files), add the eigenvalues printed in the quda_laph log to the eigenvector file,
    flush it to disk and rename it to its final name - atomically, so that the final name never shows a
    half-written file. Print a summary with the timings, and append it to the job's run log. Units whose tasks
    failed are reported, and their temporary file is deleted.

Inside a SLURM job, plan and finalize run as one-task srun steps and fill as an srun step over all nodes of the
allocation (a module-provided h5py may be built with MPI, which must start inside an srun step). Outside SLURM
(e.g. converting again by hand), all three run as local processes.

The work directory (by default the folder of the manifest, <run dir>/h5_conversion/<job folder>/, where <job folder>
is the job's folder in jobs/, <name>_timestamp<timestamp>: one per job and run of generate_jobs.py, see
scripts/render.py:h5_work_dir()) holds manifest.json, tasks.json, phases.json (timings), reports/*.jsonl (one per
worker) and summary.txt.

Exit codes of every phase and of orchestrate(): 0 = every unit converted, up to date, or optional and absent;
1 = at least one unit failed (the others are fine); 2 = the conversion itself could not run.

The record of production files: the manifest of a production job (paths.production true) names the log
quda-laph-run/production_data.csv ("production_log", see scripts/h5_manifest.py). When every unit of such a
conversion is converted, up to date or absent, finalize appends a row per HDF5 file written to it
(scripts/production_data.py: a file already recorded is not recorded again), and says so in the summary
("Production :"). record_manifest() does the same on request, without converting anything (`convert_to_h5.py
record`): for jobs generated before the record existed, or the good files of a conversion that partly failed.
Recording never changes the exit status of the conversion.
"""

import hashlib
import heapq
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
import traceback
from datetime import datetime

# Optional[X]: an X or None, for the type annotations (X | None needs Python 3.10; the job tools support 3.9).
from typing import Optional

import numpy as np

from . import h5_manifest, iomap, production_data
from .h5_manifest import KIND_EIGENVALUES, KIND_EIGENVECTORS, KIND_GEN_PERAMBULATORS, KIND_PERAMBULATORS, NSPIN

# The version of the HDF5 files this module writes (their layout and conventions).
#   1  the first version: generalized perambulators (n_t, n_gamma, Nev, Nev, 4, 4)
#   2  generalized perambulators (n_gamma, n_t, Nev, Nev, 4, 4): the Dirac matrix first, so that every
#      (generalized) perambulator data set ends in (times, Nev, Nev, 4, 4) (wiki/H5-conversion.md#paths-and-axes)
#   3  generalized perambulators (n_gamma, N_q, n_t, Nev, Nev, 4, 4): the momenta of the current (quda_laph commit
#      5bec64d) on the second axis, listed in the new data set "momenta". The other kinds did not change.
# The HDF5 files of the LapH eigenvalues (a new kind of file, added between 2 and 3) did not change any existing file,
# so the version stayed 2 then.
CONVERTER_VERSION = 3

# The version in which the layout of each kind last changed. THIS is what a file of the kind stores as its
# "converter_version" attribute, and what unit_signature() hashes - not CONVERTER_VERSION. So raising the version for
# a change of one kind makes only the existing files of that kind count as out of date (the next job that lists them
# converts them again, into the new layout), while the files of the other kinds, whose layout is the same, stay up to
# date: version 3 changed the generalized perambulators only, and reconverting every eigenvector and perambulator
# file - the largest files of all - would gain nothing. tests/quda_laph_run/test_h5_convert.py checks with frozen
# signatures that the kinds at version 2 still hash exactly as before.
LAYOUT_VERSION = {
    KIND_EIGENVECTORS: 2,
    KIND_EIGENVALUES: 2,
    KIND_PERAMBULATORS: 2,
    KIND_GEN_PERAMBULATORS: 3,
}

# The name of the main data set of each kind, and its axes (written as the attribute "axes"). The names are those of
# the earlier stand-alone converters of quda_laph_conversion (peramb_reader, genperamb_reader, eigvec_reader), so
# that analysis code written for their files keeps working. The eigenvalues had no such converter: their data set is
# called "eigenvalues", like the (T, Nev) data set of the same numbers that finalize adds to an eigenvector file when
# the quda_laph log prints them, so that both files are read the same way.
DATASET_NAME = {
    KIND_EIGENVECTORS: "eigvecs",
    KIND_EIGENVALUES: "eigenvalues",
    KIND_PERAMBULATORS: "peram",
    KIND_GEN_PERAMBULATORS: "genperamb",
}
AXES = {
    KIND_EIGENVECTORS: "t, n, z, y, x, color",
    KIND_EIGENVALUES: "t, n",
    KIND_PERAMBULATORS: "t_snk, n_snk, k_src, s_snk, s_src",
    KIND_GEN_PERAMBULATORS: "g, i_q, i_t, n_snk, k_src, s_snk, s_src",
}
# The quda_laph file ID of each kind's binary files.
FILE_ID = {
    KIND_EIGENVECTORS: iomap.EIGVEC_FILE_ID,
    KIND_EIGENVALUES: iomap.EIGVAL_FILE_ID,
    KIND_PERAMBULATORS: iomap.PERAMB_FILE_ID,
    KIND_GEN_PERAMBULATORS: iomap.GEN_PERAMB_FILE_ID,
}

# Why an optional unit (manifest "required": false) may have no input, for the summary line of an "absent" unit.
# build_manifest() (scripts/h5_manifest.py) makes only units of these two kinds optional; the other kinds are
# always required there, and a missing input of theirs is an error.
ABSENT_MESSAGE = {
    KIND_PERAMBULATORS: "no input files (the sink leg is written only when quda_laph inverts it)",
    KIND_EIGENVALUES: (
        "no eigenvalue file: quda_laph writes it only when it computes the eigenvectors, and it skips that when the "
        "eigenvector files <smeared_quark_file_stub>_level.* exist already (its log then has a WARNING about the "
        "eigenvalue file). To get it, remove the eigenvector files and run the job again: both are then computed and "
        "written. (Without such a WARNING, the job ran with a quda_laph build that cannot save the eigenvalues.)"
    ),
}

# Files of the work directory.
TASKS_FILE = "tasks.json"
PHASES_FILE = "phases.json"
REPORTS_DIR = "reports"
SUMMARY_FILE = "summary.txt"
RETRY_REPORT = "retry.jsonl"

# Task sizes: each task holds its slice of the output in memory (plus about the same again while reading), so
# max_task_bytes bounds the memory of each worker. Tasks are cut so that each worker gets about TASKS_PER_WORKER of
# them (for a good balance), but never smaller than MIN_TASK_BYTES: a smaller slice of a perambulator means shorter
# pieces to read from its files (see iomap.read_vector_records()), and per-task overhead.
DEFAULT_MAX_TASK_BYTES = 1 << 30
MIN_TASK_BYTES = 64 << 20
TASKS_PER_WORKER = 4

# How many records of each unit finalize compares with the binary files.
SPOT_CHECKS = 6

EXIT_OK, EXIT_UNITS_FAILED, EXIT_ERROR = 0, 1, 2

# Test hook (tests/quda_laph_run/test_h5_convert.py only): a comma-separated list of task ids that the fill phase
# makes fail, to test the retry and the handling of failed units. With FAIL_TASKS_ONCE set too, they fail only in the
# first try.
FAIL_TASKS_ENV = "H5_CONVERT_TEST_FAIL_TASKS"
FAIL_TASKS_ONCE_ENV = "H5_CONVERT_TEST_FAIL_ONCE"


class ConversionError(Exception):
    """One unit cannot be converted (missing or inconsistent input files, ...). The message is for the user."""


# =================================================================================================================
# Small helpers
# =================================================================================================================


def _import_h5py():
    """Import h5py, only where it is needed (plan and finalize): the fill workers must never import it."""
    import h5py  # noqa: PLC0415 - deliberately deferred, see the module docstring

    return h5py


def _write_json(path: str, data) -> None:
    """Write `data` as JSON to `path` atomically: into a temporary file first, then renamed over `path`."""
    temporary = f"{path}.tmp-{os.getpid()}"
    with open(temporary, "w") as handle:
        json.dump(data, handle, indent=1, sort_keys=True)
    os.replace(temporary, path)


def _fsync_path(path: str, directory: bool = False) -> None:
    """Flush a file (or, with directory=True, a folder's list of names) to disk: os.fsync on a fresh descriptor."""
    fd = os.open(path, os.O_RDONLY | (os.O_DIRECTORY if directory else 0))
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _size(nbytes: float) -> str:
    """Format a number of bytes for people: gigabytes (10^9 bytes) from 1 GB on, e.g. "1.27 GB", else megabytes
    (10^6 bytes), e.g. "10.9 MB"."""
    if nbytes >= 1e9:
        return f"{nbytes / 1e9:.2f} GB"
    return f"{nbytes / 1e6:.1f} MB"


def default_gamma_names() -> list:
    """The 16 Dirac matrices quda_laph inserts by default, in gamma-index order: Gamma_g = gamma1^i gamma2^j gamma3^k
    gamma4^l with g = i + 2j + 4k + 8l ("1", "gamma1", "gamma2", "gamma1 gamma2", ...). The same list as
    scripts/schema.py:DEFAULT_INSERTION_GAMMAS, rebuilt here because schema.py needs pyyaml;
    tests/quda_laph_run/test_h5_manifest.py (test_the_converter_has_the_same_default_dirac_matrices) checks that the
    two stay equal."""
    return [" ".join(f"gamma{mu}" for mu in range(1, 5) if (g >> (mu - 1)) & 1) or "1" for g in range(16)]


def load_manifest(path: str) -> dict:
    """Load a manifest (scripts/h5_manifest.py) and check its version; raises ConversionError otherwise.

    Every version of h5_manifest.READABLE_MANIFEST_VERSIONS is accepted: version 1 (from before the eigenvalue units)
    reads like version 2 without an eigenvalue unit, and the generalized-perambulator units of versions 1 and 2 (from
    before the momenta of the current) read like version 3 units with q^2max 0, so jobs generated before an update
    still convert. A newer version
    comes from a generate_jobs.py newer than this converter (this repository was taken back to an older state), an
    older unknown one from a job generated long ago: the message says which of the two to fix.
    """
    with open(path) as handle:
        manifest = json.load(handle)
    version = manifest.get("manifest_version")
    if version not in h5_manifest.READABLE_MANIFEST_VERSIONS:
        readable = ", ".join(str(known) for known in h5_manifest.READABLE_MANIFEST_VERSIONS)
        newer = isinstance(version, int) and not isinstance(version, bool) and version > h5_manifest.MANIFEST_VERSION
        hint = (
            "update this repository: the job was generated by a newer generate_jobs.py"
            if newer
            else "generate the job again with the current generate_jobs.py"
        )
        raise ConversionError(f"{path}: manifest version {version!r}, but this converter reads versions {readable} - "
                              f"{hint}")  # fmt: skip
    return manifest


def load_plan(work_dir: str) -> dict:
    """Load <work_dir>/tasks.json, written by the plan phase."""
    with open(os.path.join(work_dir, TASKS_FILE)) as handle:
        return json.load(handle)


# =================================================================================================================
# Finding the binary files of a unit
# =================================================================================================================


def stub_files(stub: str, levels: bool = False) -> list:
    """Return the files of a stub as a sorted list of (number, path).

    Perambulators: <stub>.<n> (quda_laph's FileListInfo, numbered from min_file_number). Eigenvectors
    (levels=True): <stub>_level.<k>, one file per eigenvector level k. Only names of exactly this form count, so
    e.g. <stub>_part1.3 or <stub>.3.bak are not taken for files of <stub>. A missing folder gives [].
    """
    directory, base = os.path.split(stub)
    pattern = re.compile(re.escape(base) + (r"_level" if levels else "") + r"\.(\d+)")
    found = []
    try:
        # os.scandir lists a folder's entries with their type, cheaper than glob + stat on a parallel file system.
        with os.scandir(directory or ".") as entries:
            for entry in entries:
                match = pattern.fullmatch(entry.name)
                if match and entry.is_file():
                    found.append((int(match.group(1)), entry.path))
    except FileNotFoundError:
        return []
    return sorted(found)


class HeaderScan:
    """The headers of the files of one stub, read once and shared by every unit that uses the stub.

    For each file of the stub with the expected file ID: its path and its parsed XML header. Files of another kind
    (another file ID) are skipped; a file whose prefix cannot be read at all is remembered as `unreadable`.
    """

    def __init__(self, stub: str, file_id: str):
        """List the files of `stub` (stub_files()) and read the header of each, once.

        A file with the file ID `file_id` goes into `files`; one with another file ID is skipped; one whose prefix
        or XML header cannot be read goes into `unreadable`, with the reason.
        """
        self.stub = stub
        self.files = []  # (path, header root element, IOMapHeader)
        self.unreadable = []  # (path, message)
        for _, path in stub_files(stub):
            fd = os.open(path, os.O_RDONLY)
            try:
                header = iomap.read_header(fd, path)
            except iomap.IOMapError as err:
                self.unreadable.append((path, str(err)))
                continue
            finally:
                os.close(fd)
            if header.file_id != file_id:
                continue
            try:
                root = iomap.parse_header_xml(header.header_xml, path)
            except iomap.IOMapError as err:
                self.unreadable.append((path, str(err)))
                continue
            self.files.append((path, root, header))


class Scanner:
    """Cache of HeaderScan objects: each stub's folder is listed and its headers read only once per plan."""

    def __init__(self):
        """Start with an empty cache, (stub, file ID) -> HeaderScan."""
        self._scans = {}

    def scan(self, stub: str, file_id: str) -> HeaderScan:
        """Return the HeaderScan of the files of `stub` with the file ID `file_id`, reading them on the first call."""
        key = (stub, file_id)
        if key not in self._scans:
            self._scans[key] = HeaderScan(stub, file_id)
        return self._scans[key]


def record_coordinates(unit: dict, keys: np.ndarray):
    """Map the record keys of one (generalized) perambulator file of `unit` to their place in the output.

    Returns four int64 arrays, one entry per record:
      lead   the index along the output's TIME axis: the sink time t for perambulators; for generalized
             perambulators the position i_t of the insertion time in unit["ins_times"];
      plane  the index along the axis in front of it: always 0 for perambulators (whose data set has no such axis:
             a single "plane"), the Dirac-matrix index g for generalized perambulators;
      k, a   the source eigenvector and the sink spin.
    `lead` is -1 for records outside the output: an insertion time or a Dirac matrix the job did not ask for (e.g.
    written by another job), or an index out of range. The output's place of a record is then [lead, :, k, a, b] for
    a perambulator, with the record's vector over the sink eigenvector n on the ':' axis, and [plane, :, lead, :, k,
    a, b] for a generalized perambulator (b = the file's source spin), with the record reshaped to (N_q, nev) - the
    momenta of the current and the sink eigenvector - on the two ':' axes.
    """
    a, t, k = iomap.decode_spin_time_ev(keys[:, 0])
    valid = (a < NSPIN) & (k < unit["nev"])
    if unit["kind"] == KIND_PERAMBULATORS:
        valid &= t < unit["nt"]
        lead = t
        plane = np.zeros_like(t)
    else:
        plane = keys[:, 1].astype(np.int64)  # the Dirac-matrix index g of each record
        # lookup[t] = position of insertion time t in ins_times, or -1 (the time is 15 bits, so < 2**15).
        lookup = np.full(1 << 15, -1, dtype=np.int64)
        lookup[np.asarray(unit["ins_times"], dtype=np.int64)] = np.arange(len(unit["ins_times"]))
        lead = lookup[t]
        valid &= (lead >= 0) & (plane < unit["n_gamma"])
    # np.where(valid, lead, -1) keeps `lead` where the record belongs to the output and puts -1 everywhere else.
    return np.where(valid, lead, -1), plane, k, a


# =================================================================================================================
# Phase 1: plan
# =================================================================================================================


def unit_signature(unit: dict, manifest: dict, inputs: list) -> str:
    """Return the "source signature" of a unit: a SHA-256 hash of everything its HDF5 file is made from.

    That is the layout version of its kind (LAYOUT_VERSION), the unit (kind, stub, times, insertion times, Dirac
    matrices and, for a generalized perambulator, q^2max of the momenta of the current), the lattice, the number of
    eigenvectors, the gamma_4 convention and, for each input file, its path, size and modification time (which change
    whenever quda_laph adds records to it). It is stored in the HDF5 file; a later plan that computes the same
    signature knows the file is up to date and skips the unit - e.g. the eigenvectors that the perams and the
    gen_perams job of a config share are converted only by the first of the two.

    The payload of the kinds whose layout did not change in version 3 is exactly the one of version 2 (same keys, same
    values), so the existing files of those kinds keep their signature and are not converted again; the momenta are
    added for generalized perambulators only (see LAYOUT_VERSION).
    """
    kind = unit["kind"]
    payload = {
        # The key keeps its old name: renaming it would change the hash of every kind.
        "converter_version": LAYOUT_VERSION[kind],
        "kind": kind,
        "stub": unit["stub"],
        "tsrc": unit.get("tsrc"),
        "tsnk": unit.get("tsnk"),
        "ins_times": unit.get("ins_times"),
        "gammas": unit.get("gammas"),
        "lattice_extents": manifest["lattice_extents"],
        "nev": manifest["nev"],
        "remove_gamma4": manifest.get("remove_gamma4", True),
        "inputs": sorted([item["path"], item["size"], item["mtime_ns"]] for item in inputs),
    }
    if kind == KIND_GEN_PERAMBULATORS:
        # Only here: an extra key in the payload of the other kinds would change their hash. Normalized, so that a
        # unit of a version 1 or 2 manifest (no key) and a version 3 unit with q^2max 0 give the same signature.
        payload["max_momentum_squared"] = h5_manifest.unit_max_momentum_squared(unit)
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def _attr_text(value):
    """Return an HDF5 string attribute as str (h5py may return bytes for fixed-length strings), None as None."""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return None if value is None else str(value)


def existing_output_state(path: str, signature: str, stub: str, h5py) -> str:
    """Say what is at a unit's final HDF5 path: "missing", "up_to_date" (same source_signature), "other_stub" (made
    from another binary file set: never overwritten without --force) or "outdated" (anything else, also an
    unreadable file or one written by another tool, which is converted again)."""
    if not os.path.exists(path):
        return "missing"
    try:
        with h5py.File(path, "r") as handle:
            old_signature = _attr_text(handle.attrs.get("source_signature"))
            old_stub = _attr_text(handle.attrs.get("source_stub"))
    except Exception:  # noqa: BLE001 - an unreadable file is simply replaced
        return "outdated"
    if old_stub is not None and old_stub != stub:
        return "other_stub"
    return "up_to_date" if old_signature == signature else "outdated"


def scan_vector_inputs(unit: dict, manifest: dict, scanner: Scanner) -> dict:
    """Find and check the binary files of a perambulator or generalized-perambulator unit (its plan, see
    plan_unit(): the manifest's unit plus nev, nt and, for generalized perambulators, n_gamma, the momenta and n_mom).

    The files of the unit's stub are matched by their header's <FileKey>: SourceTime == tsrc (and SinkTime == tsnk),
    one file per SourceSpin 1..4. Each file's header must agree with the manifest (4 spin components, nev; the
    Dirac matrices and the momenta of the current of a generalized perambulator), and its map must be complete.
    Returns a dict with the inputs (path, 0-based source spin b, size, mtime) and the record counts; raises
    ConversionError (or IOMapError) for anything inconsistent.
    """
    kind = unit["kind"]
    scan = scanner.scan(unit["stub"], FILE_ID[kind])
    where = f"{h5_manifest.unit_label(unit)} of {unit['stub']}"
    by_spin = {}
    for path, root, header in scan.files:
        key = root.find("FileKey")
        if key is None:
            continue
        if iomap.xml_int(root, "FileKey/SourceTime", path) != unit["tsrc"]:
            continue
        if kind == KIND_GEN_PERAMBULATORS and iomap.xml_int(root, "FileKey/SinkTime", path) != unit["tsnk"]:
            continue
        spin = iomap.xml_int(root, "FileKey/SourceSpin", path)
        if not 1 <= spin <= NSPIN:
            raise ConversionError(f"{path}: SourceSpin {spin} is not one of 1..{NSPIN}")
        if spin - 1 in by_spin:
            raise ConversionError(f"{where}: two files hold source spin {spin}: {by_spin[spin - 1][0]} and {path}")
        by_spin[spin - 1] = (path, root, header)
    if not by_spin and scan.unreadable and unit["required"]:
        # The files we could not even read might be the ones we are looking for: say so. Only the message of the
        # first one is used; it already names its file (HeaderScan stores the IOMapError's text, which starts with
        # the path).
        _, message = scan.unreadable[0]
        raise ConversionError(f"{where}: no readable input file; {len(scan.unreadable)} unreadable, e.g. {message}")
    inputs, n_present, n_ignored = [], 0, 0
    gamma_matrices = None
    first_header = ""
    for spin in sorted(by_spin):
        path, root, header = by_spin[spin]
        if iomap.xml_int(root, "NumSpinComponents", path) != NSPIN:
            raise ConversionError(f"{path}: NumSpinComponents is not {NSPIN}")
        nev = iomap.xml_int(root, "QuarkLaphSmearingInfo/NumberLaphEigvecs", path)
        if nev != manifest["nev"]:
            raise ConversionError(f"{path}: NumberLaphEigvecs is {nev}, but the job has {manifest['nev']}")
        if kind == KIND_GEN_PERAMBULATORS:
            names, matrices = iomap.insertion_gammas(root, path)
            if names != unit["gammas"]:
                raise ConversionError(
                    f"{path}: the file's Dirac matrices {names} differ from the job's {unit['gammas']}"
                )
            gamma_matrices = matrices
            # The momenta of the current (quda_laph commit 5bec64d): they fix the length of every record (N_q * nev
            # numbers) and the meaning of its momentum index, so they must be exactly the job's, in the same order.
            # A header without them (an older file) counts as q^2max 0, as in quda_laph (iomap.insertion_momenta()).
            q2max, momenta = iomap.insertion_momenta(root, path)
            if q2max != unit["max_momentum_squared"] or momenta != unit["momenta"]:
                raise ConversionError(
                    f"{path}: the file holds the momenta of q^2max {q2max} ({len(momenta)} momenta), but the job "
                    f"asks for insertion_momentum_squared_max {unit['max_momentum_squared']} "
                    f"({len(unit['momenta'])} momenta) - a stub holds the files of one q^2max only"
                )
        fd = os.open(path, os.O_RDONLY)
        try:
            info = iomap.open_iomap(fd, path, FILE_ID[kind])  # also refuses an unfinished file (map start 0)
            keys, _ = iomap.read_map(fd, info)
        finally:
            os.close(fd)
        if kind == KIND_GEN_PERAMBULATORS and info.keysize != 8:
            raise ConversionError(f"{path}: key size {info.keysize}, expected 8 for generalized perambulators")
        if kind == KIND_PERAMBULATORS and info.keysize != 4:
            raise ConversionError(f"{path}: key size {info.keysize}, expected 4 for perambulators")
        lead, plane, k, a = record_coordinates(unit, keys)
        valid = lead >= 0
        # The place of each record in the output, as one number; two equal numbers would be a damaged map. (Any
        # one-to-one numbering of (lead, plane, k, a) does: plane < n_planes, k < nev and a < NSPIN.)
        n_planes = unit.get("n_gamma", 1)
        place = ((lead[valid] * n_planes + plane[valid]) * manifest["nev"] + k[valid]) * NSPIN + a[valid]
        if np.unique(place).size != place.size:
            raise ConversionError(f"{path}: the record map lists the same record twice - the file is damaged")
        n_present += int(valid.sum())
        n_ignored += int((~valid).sum())
        stat = os.stat(path)
        inputs.append({"path": path, "spin": spin, "size": stat.st_size, "mtime_ns": stat.st_mtime_ns})
        first_header = first_header or header.header_xml
    return {
        "inputs": inputs,
        "n_present": n_present,
        "n_ignored": n_ignored,
        "gamma_matrices": gamma_matrices,
        "header_xml": first_header,
    }


def scan_eigvec_inputs(unit: dict, manifest: dict) -> dict:
    """Find and check the eigenvector files <stub>_level.<k> of an eigenvector unit, k = 0 .. nev-1.

    Each must be a complete IOMap file of one record whose key is its level, holding a field of the job's lattice
    extents; all must have the same precision. Returns the inputs (path, level, position of the field, size, mtime),
    the field layout and the header of level 0; returns {"inputs": []} if there is no level file at all, and raises
    ConversionError if only some are missing.
    """
    nx, ny, nz, nt = manifest["lattice_extents"]
    nev = manifest["nev"]
    files = dict(stub_files(unit["stub"], levels=True))  # level -> path
    if not files:
        return {"inputs": []}
    missing = [level for level in range(nev) if level not in files]
    if missing:
        raise ConversionError(
            f"eigenvectors of {unit['stub']}: {len(missing)} of the {nev} level files are missing (e.g. "
            f"{unit['stub']}_level.{missing[0]})"
        )
    inputs, layout, first_header = [], None, ""
    for level in range(nev):
        path = files[level]
        fd = os.open(path, os.O_RDONLY)
        try:
            info = iomap.open_iomap(fd, path, iomap.EIGVEC_FILE_ID)
            if iomap.xml_int(info.header_root(), "Level", path) != level:
                raise ConversionError(f"{path}: the header's <Level> is not {level}")
            keys, positions = iomap.read_map(fd, info)
            if info.nrec != 1 or int(keys[0, 0]) != level:
                raise ConversionError(f"{path}: expected one record with key {level}, found {info.nrec} records")
            this = iomap.eigvec_field_layout(fd, info, int(positions[0]))
        finally:
            os.close(fd)
        if this.extents != (nx, ny, nz, nt):
            raise ConversionError(f"{path}: a {this.extents} field, but the job's lattice is {(nx, ny, nz, nt)}")
        if layout is not None and this.bytes_per_site != layout.bytes_per_site:
            raise ConversionError(f"{path}: another precision than level 0 ({this.dtype} vs {layout.dtype})")
        layout = layout or this
        first_header = first_header or info.header_xml
        stat = os.stat(path)
        inputs.append({"path": path, "level": level, "data_offset": this.data_offset, "size": stat.st_size,
                       "mtime_ns": stat.st_mtime_ns})  # fmt: skip
    return {"inputs": inputs, "layout": layout, "header_xml": first_header}


# The size of the uint64 size field and of the int32 count field before the T doubles of an eigenvalue record (see
# iomap.eigenvalue_record_dtype()): lambda_k(0) is at <record position> + EIGVAL_VALUES_OFFSET.
EIGVAL_VALUES_OFFSET = 8 + 4

# The header blocks that tell whose eigenvalues a file holds - the same three infos quda_laph compares when it decides
# whether an existing eigenvalue file matches its task (QuarkSmearingHandler::checkHeader(XMLHandler&) in
# quark_smearing_handler.cc) - and the children of <GaugeConfigurationInfo> it does NOT compare: the configuration's
# file name and format (GaugeConfigurationInfo::operator== in gauge_configuration_info.cc).
EIGVAL_HEADER_BLOCKS = ("GaugeConfigurationInfo", "GluonStoutSmearingInfo", "QuarkLaphSmearingInfo")
EIGVAL_HEADER_IGNORED = ("GaugeConfigurationInfo/FileName", "GaugeConfigurationInfo/FileFormat")


def _smearing_header_fields(root) -> dict:
    """Return {"Block/Tag": text} for every child of the EIGVAL_HEADER_BLOCKS of a parsed eigenvalue or eigenvector
    header (except EIGVAL_HEADER_IGNORED), with the whitespace of the text normalized. A missing block gives no
    entries."""
    fields = {}
    for block in EIGVAL_HEADER_BLOCKS:
        element = root.find(block)
        if element is None:
            continue
        for child in element:
            key = f"{block}/{child.tag}"
            if key not in EIGVAL_HEADER_IGNORED:
                fields[key] = " ".join((child.text or "").split())
    return fields


def _same_header_value(first: str, second: str) -> bool:
    """True if two header values are the same: as numbers within quda_laph's tolerance of 1e-12 (it writes floats
    with 12 significant digits) when both are numbers, else as text."""
    try:
        a, b = float(first), float(second)
    except ValueError:
        return first == second
    return abs(a - b) <= 1e-12 * max(1.0, abs(a), abs(b))


def check_eigenvalues_match_eigenvectors(path: str, root, manifest: dict) -> None:
    """Raise ConversionError if the eigenvalue file `path` (header `root`) belongs to other eigenvectors than the job's.

    quda_laph writes the eigenvalue file only together with the eigenvectors. When it finds the eigenvector files on
    disk it skips the eigensolve and leaves an existing eigenvalue file alone - with only a warning if that file
    belongs to another configuration or smearing. Converting such a file would label foreign eigenvalues as this
    config's. So its gauge configuration (without the file name and format) and its gluon and quark smearing are
    compared with the header of the job's eigenvector files (level 0 of the manifest's eigenvector unit; a generated
    manifest has exactly one), field by field, for the fields both headers have. Nothing is compared when the
    eigenvector files cannot be read (that unit then fails or is reported on its own).
    """
    stubs = [unit["stub"] for unit in manifest["units"] if unit["kind"] == KIND_EIGENVECTORS]
    if not stubs:
        return
    level0 = f"{stubs[0]}_level.0"
    try:
        fd = os.open(level0, os.O_RDONLY)
    except OSError:
        return
    try:
        eigvec_root = iomap.parse_header_xml(iomap.read_header(fd, level0).header_xml, level0)
    except iomap.IOMapError:
        return
    finally:
        os.close(fd)
    ours, theirs = _smearing_header_fields(root), _smearing_header_fields(eigvec_root)
    differing = [key for key in sorted(set(ours) & set(theirs)) if not _same_header_value(ours[key], theirs[key])]
    if differing:
        details = ", ".join(f"{key} {ours[key]!r} (eigenvectors: {theirs[key]!r})" for key in differing)
        raise ConversionError(
            f"{path}: the eigenvalues of other eigenvectors than {stubs[0]}_level.* - the headers differ in {details}"
        )


def scan_eigval_inputs(unit: dict, manifest: dict) -> dict:
    """Find and check the LapH eigenvalue file of an eigenvalue unit (its plan, see plan_unit()).

    The unit's "stub" is the eigenvalue file itself (quda_laph's <LaphEigenvaluesFileName>). Returns {"inputs": []}
    if there is no such file: quda_laph writes it only when it runs the eigensolve, so plan_unit() then reports the
    (optional) unit "absent". A file that is there must be complete and match the job, else ConversionError (or
    IOMapError) is raised and the unit fails:
      - a complete IOMap file of the eigenvalue file ID (iomap.open_iomap() refuses one whose map start is still 0,
        i.e. one left by a run that stopped while writing it);
      - its header is <LaphEigenvalues> with NumberLaphEigvecs = nev and ConfigNumber = the job's config, and its
        gauge configuration and smearing are those of the job's eigenvector files
        (check_eigenvalues_match_eigenvectors());
      - one-word keys (key size 4), exactly nev records with the keys (levels) 0 .. nev-1;
      - every record holds T doubles (checked by iomap.read_eigenvalue_records(), which reads them all: the file is
        small).
    Returns the input (path, size, mtime), the header and "level_offsets": for each level k, the absolute position of
    lambda_k(0) in the file - the fill workers read lambda_k(t) at level_offsets[k] + 8 t.
    """
    path = unit["stub"]
    nt, nev = unit["nt"], manifest["nev"]
    if not os.path.isfile(path):
        return {"inputs": []}
    fd = os.open(path, os.O_RDONLY)
    try:
        info = iomap.open_iomap(fd, path, iomap.EIGVAL_FILE_ID)
        root = info.header_root()
        if root.tag != "LaphEigenvalues":
            raise ConversionError(f"{path}: the header's root is <{root.tag}>, expected <LaphEigenvalues>")
        file_nev = iomap.xml_int(root, "QuarkLaphSmearingInfo/NumberLaphEigvecs", path)
        if file_nev != nev:
            raise ConversionError(f"{path}: NumberLaphEigvecs is {file_nev}, but the job has {nev}")
        file_cfg = iomap.xml_int(root, "GaugeConfigurationInfo/ConfigNumber", path)
        if file_cfg != manifest["cfg"]:
            raise ConversionError(f"{path}: the eigenvalues of config {file_cfg}, but the job is for config "
                                  f"{manifest['cfg']}")  # fmt: skip
        # Another ensemble, Markov chain or smearing: compared with the job's eigenvector files.
        check_eigenvalues_match_eigenvectors(path, root, manifest)
        if info.nrec and info.keysize != 4:
            raise ConversionError(f"{path}: key size {info.keysize}, expected 4 for the eigenvalue file")
        keys, positions = iomap.read_map(fd, info)
        levels = sorted(int(level) for level in keys[:, 0]) if info.nrec else []
        if levels != list(range(nev)):
            raise ConversionError(f"{path}: {info.nrec} records, expected one per level 0 .. {nev - 1}")
        # Reading every record checks its size and count fields (T doubles each); the values themselves are read
        # again by the fill workers, and compared by spot_check().
        iomap.read_eigenvalue_records(fd, info, positions, nt)
    finally:
        os.close(fd)
    # The position of each level's record: keys[i, 0] is the level of the record at positions[i].
    position_of_level = {int(level): int(position) for level, position in zip(keys[:, 0], positions)}
    stat = os.stat(path)
    return {
        "inputs": [{"path": path, "size": stat.st_size, "mtime_ns": stat.st_mtime_ns}],
        "header_xml": info.header_xml,
        "level_offsets": [position_of_level[level] + EIGVAL_VALUES_OFFSET for level in range(nev)],
    }


def _complex_type(itemsize: int, h5py):
    """Return the HDF5 type of a complex number of `itemsize` bytes: a compound {r, i} of two little-endian floats.

    That is the type h5py itself uses for numpy complex numbers (h5py reads it back as complex128/complex64), with
    exactly the bytes of numpy's "<c16"/"<c8" and of quda_laph's std::complex: real part, then imaginary part. It is
    built explicitly rather than with h5py.h5t.py_create(), so that the file looks the same with every h5py/HDF5
    version (HDF5 2.0 has a native complex type, which older readers cannot open).
    """
    base = h5py.h5t.IEEE_F64LE if itemsize == 16 else h5py.h5t.IEEE_F32LE
    complex_type = h5py.h5t.create(h5py.h5t.COMPOUND, itemsize)
    complex_type.insert(b"r", 0, base)
    complex_type.insert(b"i", itemsize // 2, base)
    return complex_type


def create_contiguous_dataset(group, name: str, shape: tuple, dtype: str, h5py):
    """Create a data set whose storage is ONE contiguous block of the file, allocated now and not filled.

    h5py's low-level API is used, because the high-level create_dataset() cannot set these properties:
      - layout CONTIGUOUS: the elements are stored in C order in one block (no chunks, no compression), so element
        [i, j, ...] is at a fixed byte offset from the start of the block;
      - allocation time EARLY: the block is reserved in the file immediately, so its offset (get_offset()) is known
        before anything is written;
      - fill time NEVER: HDF5 does not write fill values into the block (which would mean writing the whole data set
        once more); the fill phase writes every byte of it.
    Returns the h5py Dataset. Raises ConversionError unless HDF5 reports the expected offset and size.
    """
    nbytes = int(np.prod(shape)) * np.dtype(dtype).itemsize
    if np.dtype(dtype).kind == "c":
        type_id = _complex_type(np.dtype(dtype).itemsize, h5py)
    else:
        type_id = h5py.h5t.py_create(np.dtype(dtype))
    space = h5py.h5s.create_simple(tuple(shape))
    properties = h5py.h5p.create(h5py.h5p.DATASET_CREATE)
    properties.set_layout(h5py.h5d.CONTIGUOUS)
    properties.set_alloc_time(h5py.h5d.ALLOC_TIME_EARLY)
    properties.set_fill_time(h5py.h5d.FILL_TIME_NEVER)
    dataset_id = h5py.h5d.create(group.id, name.encode(), type_id, space, dcpl=properties)
    dataset = h5py.Dataset(dataset_id)
    if dataset_id.get_offset() is None or dataset_id.get_storage_size() != nbytes:
        raise ConversionError(
            f"HDF5 did not allocate the data set {name!r} as one block of {nbytes} bytes (offset "
            f"{dataset_id.get_offset()}, size {dataset_id.get_storage_size()})"
        )
    return dataset


def _open_h5_for_writing(path: str, h5py):
    """Create (truncate) an HDF5 file for writing, aligning big objects to 1 MiB if this h5py can.

    The alignment puts the big data set on a 1 MiB boundary of the file, which parallel file systems handle better.
    alignment_threshold/alignment_interval exist since h5py 3.5; older versions simply do without.
    """
    try:
        return h5py.File(path, "w", libver="earliest", alignment_threshold=1 << 20, alignment_interval=1 << 20)
    except TypeError:
        return h5py.File(path, "w", libver="earliest")


def _common_attributes(planned: dict, manifest: dict, header_xml: str) -> dict:
    """The attributes every converted HDF5 file gets (see wiki/H5-conversion.md#attributes)."""
    return {
        "format": "quda_laph output converted to HDF5 by quda-laph-run (wiki/H5-conversion.md)",
        # The version in which the layout of this kind of file last changed (see LAYOUT_VERSION), consistent with the
        # file's source_signature: e.g. 3 for generalized perambulators with the momentum axis, 2 for the others.
        "converter_version": LAYOUT_VERSION[planned["kind"]],
        "ensemble": manifest["ensemble"],
        "cfg": manifest["cfg"],
        "lattice_extents": np.asarray(manifest["lattice_extents"], dtype=np.int64),
        "nt": manifest["lattice_extents"][3],
        "nev": manifest["nev"],
        "axes": AXES[planned["kind"]],
        "source_stub": planned["stub"],
        "source_files": [item["path"] for item in planned["inputs"]],
        "source_signature": planned["signature"],
        "header_xml": header_xml,
        "job_name": manifest["job_name"],
        "slurm_job_id": os.environ.get("SLURM_JOB_ID", ""),
        "n_expected_records": planned["n_expected"],
        "n_missing_records": planned["n_missing"],
        "complete": planned["n_missing"] == 0,
    }


def create_output(planned: dict, manifest: dict, scanned: dict, h5py, job_tag: str) -> None:
    """Create the unit's HDF5 file under its temporary name, with its metadata and its allocated data set.

    The temporary file is ".<final name>.tmp-<job tag>" in the final file's folder (created if needed): the final
    rename then stays within one file system, which makes it atomic. Temporary files of earlier, interrupted runs
    of the same output are removed first. Records in `planned`: `temp` (the temporary file's path) BEFORE the file is
    created, so that plan_unit() can remove it if anything below fails; `dataset_offset` only at the end, once the
    read-back check has confirmed it.
    """
    output = planned["output"]
    directory, base = os.path.split(output)
    os.makedirs(directory, exist_ok=True)
    for name in os.listdir(directory):
        if name.startswith(f".{base}.tmp-"):
            os.remove(os.path.join(directory, name))
    temp = os.path.join(directory, f".{base}.tmp-{job_tag}")
    # Recorded right away, before _open_h5_for_writing() creates the file: plan_unit()'s cleanup of a failed unit
    # finds the temporary file only through planned["temp"]. Recorded at the end instead, a failure in between (the
    # data set, an attribute, the read-back check) would leave a file the size of the whole output on scratch.
    planned["temp"] = temp
    kind = planned["kind"]
    attributes = _common_attributes(planned, manifest, scanned.get("header_xml", ""))
    with _open_h5_for_writing(temp, h5py) as handle:
        dataset = create_contiguous_dataset(handle, planned["dataset"], planned["shape"], planned["dtype"], h5py)
        offset = dataset.id.get_offset()
        if kind == KIND_EIGENVECTORS:
            attributes.update({
                "precision": "double" if planned["dtype"] == "<c16" else "single",
                "extents_xyzt": np.asarray(manifest["lattice_extents"], dtype=np.int64),
                "phase_convention": "colour 0 of site (0, 0, 0) is real and positive on every time slice (quda_laph)",
                "eigenvalues_available": False,  # set by finalize if the quda_laph log has them
            })  # fmt: skip
        elif kind == KIND_EIGENVALUES:
            # The LapH eigenvalues: real numbers, written by quda_laph in double precision whatever the ensemble's
            # cpu_precision. What they are, and how they relate to the eigenvector file (wiki/H5-conversion.md).
            attributes.update({
                "precision": "double",
                "extents_xyzt": np.asarray(manifest["lattice_extents"], dtype=np.int64),
                "stored_quantity": (
                    "lambda_n(t): the n-th eigenvalue of -Laplacian (the 3D gauge-covariant Laplacian of the "
                    "stout-smeared links) on time slice t, in lattice units; eigenvalues[t, n] belongs to the "
                    "eigenvector eigvecs[t, n] of the eigenvector file"
                ),
                "ordering": "ascending in n on every time slice (as sorted by QUDA's eigensolver)",
            })  # fmt: skip
        else:
            attributes.update({
                "src_time": planned["tsrc"],
                "nspin": NSPIN,
                "gamma4_removed": True,
                "gamma_basis": "Dirac-Pauli",
                "spin_indexing": "0-based: s = 0, 1, 2, 3",
                "missing_value": "NaN + NaN j for every record that is not on file (see n_missing_records)",
            })  # fmt: skip
            if kind == KIND_PERAMBULATORS:
                attributes["stored_quantity"] = (
                    "tau(t_snk, t_src) = V^dag(t_snk) M^-1(t_snk, t_src) V(t_src), without quda_laph's trailing gamma_4"
                )
            else:
                ins_times = planned["ins_times"]
                low, high = min(planned["tsrc"], planned["tsnk"]), max(planned["tsrc"], planned["tsnk"])
                attributes.update({
                    "snk_time": planned["tsnk"],
                    "n_gamma": planned["n_gamma"],
                    "n_momenta": planned["n_mom"],
                    "max_momentum_squared": planned["max_momentum_squared"],
                    "stored_quantity": (
                        "J_G(t_snk, t, t_src; q) = sum_x exp(-i q.x) V^dag(t_snk) M^-1(t_snk; x, t) G "
                        "M^-1(x, t; t_src) V(t_src), summed over the sites x of the time slice t = ins_times[i_t], "
                        "with q = 2 pi (nx/X, ny/Y, nz/Z) for (nx, ny, nz) = momenta[i_q], without quda_laph's "
                        "trailing gamma_4"
                    ),
                    "momentum_phase_convention": (
                        "exp(-i q.x) = exp(-2 pi i (nx x/X + ny y/Y + nz z/Z)) at the insertion site, x, y, z = "
                        "global site coordinates (origin at site 0); with sink interpolators O(p) = sum_x exp(-i p.x) "
                        "O(x), momentum conservation reads p_snk = p_src - q (quda_laph commit 5bec64d)"
                    ),
                    "default_ins_times": list(ins_times) == list(range(low, high + 1)),
                    "default_gammas": list(planned["gammas"]) == default_gamma_names(),
                })  # fmt: skip
                handle.create_dataset("ins_times", data=np.asarray(ins_times, dtype=np.int64))
                handle.create_dataset("gamma_names", data=np.array(planned["gammas"], dtype=h5py.string_dtype()))
                handle.create_dataset("gamma_matrices", data=scanned["gamma_matrices"])
                # The momenta of the current, (N_q, 3) integers (nx, ny, nz) in the order of the i_q axis - a data set,
                # not an attribute: the loop below would turn a list attribute into strings.
                handle.create_dataset("momenta", data=np.asarray(planned["momenta"], dtype=np.int64).reshape(-1, 3))
        for key, value in attributes.items():
            if isinstance(value, list):  # a list of strings: an array of variable-length UTF-8 strings
                value = np.array(value, dtype=h5py.string_dtype())
            handle.attrs[key] = value
    # Read back: the data set must still be where the fill phase will write it.
    with h5py.File(temp, "r") as handle:
        dataset_id = handle[planned["dataset"]].id
        if dataset_id.get_offset() != offset or handle[planned["dataset"]].compression is not None:
            raise ConversionError(f"{temp}: the data set moved or is compressed after closing the file")
    # The byte offset of the data set in the file, where the fill workers write: only valid after the check above.
    planned["dataset_offset"] = int(offset)


def plan_unit(index: int, unit: dict, manifest: dict, scanner: Scanner, h5py, force: bool, job_tag: str) -> dict:
    """Plan one unit: find its inputs, decide whether to convert it, and if so create its HDF5 file.

    Returns the unit's plan (a dict, stored in tasks.json) with status "convert", "up_to_date", "absent" (an
    optional unit without input files) or "failed" (with a message). Never raises for a problem of the unit itself:
    other units are planned and converted regardless.
    """
    kind = unit["kind"]
    nx, ny, nz, nt = manifest["lattice_extents"]
    planned = {
        "id": index,
        "kind": kind,
        "label": h5_manifest.unit_label(unit),
        "output": unit["output"],
        "stub": unit["stub"],
        "required": unit["required"],
        "tsrc": unit.get("tsrc"),
        "tsnk": unit.get("tsnk"),
        "nev": manifest["nev"],
        "nt": nt,
        "dataset": DATASET_NAME[kind],
        "remove_gamma4": bool(manifest.get("remove_gamma4", True)),
        "status": "failed",
        "message": "",
        "inputs": [],
        "n_expected": 0,
        "n_missing": 0,
        "n_ignored": 0,
        "bytes_out": 0,
    }
    if kind == KIND_GEN_PERAMBULATORS:
        planned.update(ins_times=list(unit["ins_times"]), gammas=list(unit["gammas"]), n_gamma=len(unit["gammas"]))
        # The momenta of the current, from q^2max (0 for a unit of a version 1 or 2 manifest): the i_q axis.
        momenta = h5_manifest.unit_momenta(unit)
        planned.update(
            max_momentum_squared=h5_manifest.unit_max_momentum_squared(unit), momenta=momenta, n_mom=len(momenta)
        )
    try:
        # The scans get `planned`, which has everything of the unit plus the derived sizes (nev, nt, n_gamma, n_mom).
        if kind == KIND_EIGENVECTORS:
            scanned = scan_eigvec_inputs(planned, manifest)
        elif kind == KIND_EIGENVALUES:
            scanned = scan_eigval_inputs(planned, manifest)
        else:
            scanned = scan_vector_inputs(planned, manifest, scanner)
        planned["inputs"] = scanned["inputs"]
        if not scanned["inputs"]:
            if not unit["required"]:
                # A hand-edited manifest may mark another kind optional too: then the plain message.
                planned.update(status="absent", message=ABSENT_MESSAGE.get(kind, "no input files"))
                return planned
            raise ConversionError(f"no binary files of the {planned['label']} found for the stub {unit['stub']}")
        shape = h5_manifest.output_shape(unit, manifest)
        # How the data set is cut into tasks (split_tasks()) and written (FillWorker._write()). The data set is seen
        # as n_planes "planes" of lead_count "leads" of piece_bytes bytes each, plane after plane in the file; a
        # task fills a range of leads in every plane (for generalized perambulators: in the planes of a range of
        # Dirac matrices). lead_bytes is the size of one lead in all planes together.
        if kind == KIND_EIGENVECTORS:
            layout = scanned["layout"]
            planned.update(dtype=layout.dtype, slice_bytes=layout.slice_bytes, n_expected=manifest["nev"])
            planned["n_planes"] = 1
            planned["lead_count"] = nt * manifest["nev"]  # one lead per (t, n): one time slice of one eigenvector
            planned["piece_bytes"] = layout.slice_bytes
        elif kind == KIND_EIGENVALUES:
            # (T, Nev) float64: one plane, one lead per time slice t, i.e. one row eigenvalues[t, :] of nev doubles.
            # The binary file holds the columns (one record per level n, all t), so each task gathers its rows from
            # every record (FillWorker._run_eigenvalues()). n_expected counts the records: one per level, all on file
            # (scan_eigval_inputs() refuses a file without all of them), so nothing is missing.
            planned.update(dtype="<f8", n_expected=manifest["nev"], level_offsets=scanned["level_offsets"])
            planned["n_planes"] = 1
            planned["lead_count"] = nt
            planned["piece_bytes"] = manifest["nev"] * 8  # float64: 8 bytes
        else:
            planned["dtype"] = "<c16"
            # Perambulators (T, Nev, Nev, 4, 4): one plane, one lead per sink time. Generalized perambulators
            # (n_gamma, N_q, n_t, Nev, Nev, 4, 4): one plane per (Dirac matrix g, momentum i_q), plane number
            # g * N_q + i_q, one lead per insertion time - so a task takes a range of insertion times for EVERY Dirac
            # matrix and momentum. That is the order in which quda_laph writes the records (per source eigenvector:
            # insertion time, then Dirac matrix, then sink spin; each record holds all momenta), so each task reads
            # long contiguous runs of its files; a task of one Dirac matrix would read short runs scattered over the
            # whole file instead (split_tasks() makes such tasks only when one insertion time is too big for a task).
            if kind == KIND_PERAMBULATORS:
                planned["n_planes"], planned["lead_count"] = 1, shape[0]
                n_records_per_lead = 1  # one record per (sink time, source eigenvector, sink spin, source spin)
            else:
                planned["n_planes"], planned["lead_count"] = shape[0] * shape[1], shape[2]
                # One record per (insertion time, Dirac matrix, source eigenvector, sink spin, source spin), holding
                # all N_q momenta: the expected records count the Dirac matrices, NOT the planes.
                n_records_per_lead = planned["n_gamma"]
            planned["piece_bytes"] = manifest["nev"] * manifest["nev"] * NSPIN * NSPIN * 16  # complex128: 16 bytes
            planned["n_expected"] = n_records_per_lead * planned["lead_count"] * manifest["nev"] * NSPIN * NSPIN
            planned["n_missing"] = planned["n_expected"] - scanned["n_present"]
            planned["n_ignored"] = scanned["n_ignored"]
        planned["lead_bytes"] = planned["n_planes"] * planned["piece_bytes"]
        planned["shape"] = list(shape)
        planned["bytes_out"] = planned["lead_count"] * planned["lead_bytes"]
        planned["signature"] = unit_signature(unit, manifest, scanned["inputs"])
        state = existing_output_state(unit["output"], planned["signature"], unit["stub"], h5py)
        if state == "up_to_date" and not force:
            planned.update(status="up_to_date", message="same inputs as when it was converted")
            return planned
        if state == "other_stub" and not force:
            raise ConversionError(
                f"{unit['output']} exists and was converted from another stub than {unit['stub']}; it is not "
                "overwritten - move it away, or convert again by hand with --force"
            )
        create_output(planned, manifest, scanned, h5py, job_tag)
        planned["status"] = "convert"
    except (ConversionError, iomap.IOMapError, OSError) as err:
        planned.update(status="failed", message=str(err))
    except Exception as err:  # noqa: BLE001 - an unexpected error (a bug): this unit fails, the others go on
        traceback.print_exc(file=sys.stderr)
        planned.update(status="failed", message=f"internal error {type(err).__name__}: {err}")
    # A temporary file that create_output() made before the failure is of no use: remove it. planned["temp"] is set
    # as soon as create_output() has chosen the name, so this also covers a failure halfway through creating it.
    if planned["status"] == "failed" and planned.get("temp") and os.path.exists(planned["temp"]):
        os.remove(planned["temp"])
    return planned


def split_tasks(units: list, nworkers: int, max_task_bytes: int) -> list:
    """Cut the units to convert into tasks; return them as dicts {id, unit, lead_start, lead_stop, gamma_start,
    gamma_stop, bytes}.

    A task fills the leads [lead_start, lead_stop) of its unit's data set in every plane (see plan_unit()): the
    slice data[lead_start:lead_stop] of a perambulator (sink times) or of the flattened (t, n) axes of the
    eigenvectors - one contiguous block of the file -, and data[gamma_start:gamma_stop, :, lead_start:lead_stop] of a
    generalized perambulator (insertion times, for the Dirac matrices [gamma_start, gamma_stop) and every momentum) -
    one contiguous block per (Dirac matrix, momentum). gamma_start:gamma_stop is 0:1 for the other kinds, which have
    no Dirac-matrix axis.

    The task size aims at TASKS_PER_WORKER tasks per worker, but at least MIN_TASK_BYTES, and never more than
    max_task_bytes (the memory bound, which wins) - except that a task holds at least one lead (one time slice of one
    eigenvector, all Nev x Nev x 4 x 4 numbers of one sink time, or those of one insertion time for every Dirac matrix
    and momentum), so normally a task covers all the Dirac matrices (gamma_start:gamma_stop = 0:n_gamma).

    The one exception is a generalized perambulator whose single lead, 16 N_q Nev^2 x 256 bytes, is larger than
    max_task_bytes, which the momenta of the current make likely (N_q = 81 for q^2max 6: 1.4 GB per lead at Nev = 64).
    Such a unit is cut along the Dirac matrices too: one insertion time per task, and the matrices in even chunks
    small enough for max_task_bytes (at least one matrix: one matrix of one insertion time is the smallest piece).
    The records are keyed by the Dirac matrix, so each task asks only for its own records. In the file, quda_laph
    writes them per (source eigenvector, insertion time) matrix after matrix, so between two runs of a task lie the
    records of the other matrices: at least 4 records (one matrix, 4 sink spins) of 16 N_q Nev bytes each. That gap
    is usually longer than read_vector_records()'s max_gap (64 KiB) and skipped; when it is not (small records), the
    task reads through it, i.e. up to n_gamma / (its matrices) times the data - the price of the memory bound. This is
    why the split is made only when the memory bound demands it, never for a better balance.
    """
    to_convert = [unit for unit in units if unit["status"] == "convert"]
    total = sum(unit["bytes_out"] for unit in to_convert)
    target = min(max_task_bytes, max(MIN_TASK_BYTES, total // max(1, nworkers * TASKS_PER_WORKER)))
    tasks = []
    for unit in to_convert:
        # .get(): the units of the other kinds (and the bare units of the tests) have no Dirac-matrix axis.
        n_gamma = unit.get("n_gamma", 1)
        if unit["lead_bytes"] <= max_task_bytes or n_gamma == 1:
            # The normal case: ranges of leads, every plane.
            per_task = max(1, min(unit["lead_count"], target // unit["lead_bytes"]))
            for start in range(0, unit["lead_count"], per_task):
                stop = min(unit["lead_count"], start + per_task)
                tasks.append({"id": len(tasks), "unit": unit["id"], "lead_start": start, "lead_stop": stop,
                              "gamma_start": 0, "gamma_stop": n_gamma,
                              "bytes": (stop - start) * unit["lead_bytes"]})  # fmt: skip
        else:
            # One lead alone exceeds the memory bound: one lead per task, and the Dirac matrices in chunks.
            gamma_bytes = unit["lead_bytes"] // n_gamma  # one Dirac matrix of one lead, all momenta
            per_chunk = max(1, min(n_gamma, max_task_bytes // gamma_bytes))
            n_chunks = -(-n_gamma // per_chunk)  # ceil(n_gamma / per_chunk) with integers
            # Even chunks: the boundaries i * n_gamma // n_chunks make chunks of floor or ceil(n_gamma / n_chunks)
            # matrices, never more than per_chunk (since n_chunks >= n_gamma / per_chunk), so the tasks are of nearly
            # equal size, which the schedule balances best.
            bounds = [i * n_gamma // n_chunks for i in range(n_chunks + 1)]
            for lead in range(unit["lead_count"]):
                for gamma_start, gamma_stop in zip(bounds[:-1], bounds[1:]):
                    tasks.append({"id": len(tasks), "unit": unit["id"], "lead_start": lead, "lead_stop": lead + 1,
                                  "gamma_start": gamma_start, "gamma_stop": gamma_stop,
                                  "bytes": (gamma_stop - gamma_start) * gamma_bytes})  # fmt: skip
        # Every (lead, Dirac matrix) of the unit exactly once: the tasks are disjoint rectangles of the (lead, matrix)
        # grid, so they tile it when their areas add up to the grid's and none overlaps (they do not, by construction).
        covered = sum((task["lead_stop"] - task["lead_start"]) * (task["gamma_stop"] - task["gamma_start"])
                      for task in tasks if task["unit"] == unit["id"])  # fmt: skip
        assert covered == unit["lead_count"] * n_gamma, "the tasks must tile the data set exactly"
    return tasks


def schedule(tasks: list, nworkers: int) -> list:
    """Assign the tasks to `nworkers` workers; return one list of tasks per worker.

    Longest processing time first (LPT): the tasks, largest first, each go to the worker with the least work so far.
    The result depends only on the task list and nworkers (ties are broken by task id and worker number), so every
    worker computes the same schedule on its own and takes its share - no communication is needed.
    """
    heap = [(0, worker) for worker in range(nworkers)]  # (bytes assigned so far, worker); heapq pops the smallest
    assignment = [[] for _ in range(nworkers)]
    for task in sorted(tasks, key=lambda task: (-task["bytes"], task["id"])):
        load, worker = heapq.heappop(heap)
        assignment[worker].append(task)
        heapq.heappush(heap, (load + task["bytes"], worker))
    return assignment


def plan(
    manifest_path: str, work_dir: str, nworkers: int, force: bool = False, max_task_bytes: int = DEFAULT_MAX_TASK_BYTES
) -> int:
    """Phase 1: plan every unit of the manifest and write <work_dir>/tasks.json. Returns an exit code (0 or 2).

    Clears the files of an earlier attempt from the work directory first (tasks, reports, timings, summary); the
    manifest stays. `nworkers` is the number of fill workers that will run, for the task sizes.
    """
    started = time.monotonic()
    manifest = load_manifest(manifest_path)
    h5py = _import_h5py()
    os.makedirs(os.path.join(work_dir, REPORTS_DIR), exist_ok=True)
    for name in os.listdir(os.path.join(work_dir, REPORTS_DIR)):
        os.remove(os.path.join(work_dir, REPORTS_DIR, name))
    for name in (TASKS_FILE, PHASES_FILE, SUMMARY_FILE):
        if os.path.exists(os.path.join(work_dir, name)):
            os.remove(os.path.join(work_dir, name))
    # Tells the temporary HDF5 files of this conversion apart from those of another job (SLURM job id) or run.
    job_tag = os.environ.get("SLURM_JOB_ID") or f"pid{os.getpid()}"
    scanner = Scanner()
    units = [plan_unit(index, unit, manifest, scanner, h5py, force, job_tag)
             for index, unit in enumerate(manifest["units"])]  # fmt: skip
    tasks = split_tasks(units, nworkers, max_task_bytes)
    _write_json(os.path.join(work_dir, TASKS_FILE), {
        "converter_version": CONVERTER_VERSION,
        "manifest": os.path.abspath(manifest_path),
        "manifest_data": manifest,
        "nworkers": nworkers,
        "units": units,
        "tasks": tasks,
        "plan_seconds": time.monotonic() - started,
    })  # fmt: skip
    counts = {status: sum(unit["status"] == status for unit in units)
              for status in ("convert", "up_to_date", "absent", "failed")}  # fmt: skip
    print(
        f"h5 plan: {len(units)} HDF5 file(s): {counts['convert']} to convert, {counts['up_to_date']} up to date, "
        f"{counts['absent']} absent, {counts['failed']} failed; {len(tasks)} task(s) for {nworkers} worker(s), "
        f"{_size(sum(task['bytes'] for task in tasks))} to write",
        flush=True,
    )
    for unit in units:
        if unit["status"] == "failed":
            print(f"h5 plan: {unit['label']} FAILED: {unit['message']}", file=sys.stderr, flush=True)
    return EXIT_OK


# =================================================================================================================
# Phase 2: fill
# =================================================================================================================


class FillWorker:
    """Executes fill tasks, keeping the input files open and their decoded maps cached between tasks.

    Everything here is numpy and positioned I/O: no h5py.
    """

    def __init__(self, plan_data: dict):
        """Prepare a worker for `plan_data` (the plan of the plan phase): its units by id, and no file open yet.

        The input files, their decoded record maps and the temporary HDF5 files are opened on first use and kept;
        close() closes them.
        """
        self.units = {unit["id"]: unit for unit in plan_data["units"]}
        self._inputs = {}  # path -> (fd, IOMapFile)
        self._coordinates = {}  # (unit id, path) -> (lead, plane, k, a, positions)
        self._outputs = {}  # temp path -> fd

    def close(self) -> None:
        """Close every file this worker opened."""
        for fd, _ in self._inputs.values():
            os.close(fd)
        for fd in self._outputs.values():
            os.close(fd)
        self._inputs.clear()
        self._outputs.clear()

    def _input(self, path: str, file_id: str):
        """Return (fd, IOMapFile) of an input file, opening and checking it on first use."""
        if path not in self._inputs:
            fd = os.open(path, os.O_RDONLY)
            try:
                self._inputs[path] = (fd, iomap.open_iomap(fd, path, file_id))
            except Exception:
                os.close(fd)
                raise
        return self._inputs[path]

    def _output(self, path: str) -> int:
        """Return a write descriptor of a unit's temporary HDF5 file (opened without truncating it)."""
        if path not in self._outputs:
            self._outputs[path] = os.open(path, os.O_WRONLY)
        return self._outputs[path]

    def _record_places(self, unit: dict, path: str):
        """Return (lead, plane, k, a, positions) for the records of one input file of a unit (cached); see
        record_coordinates()."""
        key = (unit["id"], path)
        if key not in self._coordinates:
            fd, info = self._input(path, FILE_ID[unit["kind"]])
            keys, positions = iomap.read_map(fd, info)
            lead, plane, k, a = record_coordinates(unit, keys)
            self._coordinates[key] = (lead, plane, k, a, positions)
        return self._coordinates[key]

    def run(self, task: dict) -> dict:
        """Execute one task; return {"bytes_read": ..., "bytes_written": ...}."""
        unit = self.units[task["unit"]]
        if unit["kind"] == KIND_EIGENVECTORS:
            return self._run_eigenvectors(unit, task["lead_start"], task["lead_stop"])
        if unit["kind"] == KIND_EIGENVALUES:
            return self._run_eigenvalues(unit, task["lead_start"], task["lead_stop"])
        # The task's range of Dirac matrices (split_tasks()); .get() for a task list without it: all of them.
        gamma_start = task.get("gamma_start", 0)
        gamma_stop = task.get("gamma_stop", unit.get("n_gamma", 1))
        return self._run_vectors(unit, task["lead_start"], task["lead_stop"], gamma_start, gamma_stop)

    def _write(self, unit: dict, start: int, block: np.ndarray, first_plane: int = 0, n_block_planes: int = 1) -> int:
        """Write the filled block of leads [start, ...) at its place in the data set, then flush it to disk.

        `block` (C-contiguous) holds the task's leads in `n_block_planes` consecutive planes, starting at plane
        `first_plane` of the data set, plane after plane: shape (n_gamma_task, N_q, leads, ...) from _run_vectors()
        (its planes are first_plane = gamma_start * N_q onwards; N_q = n_gamma_task = 1 for perambulators),
        (leads, slice_bytes) from _run_eigenvectors() and (leads, nev) from _run_eigenvalues() (one plane each, the
        defaults). In the file, plane p of the data set starts lead_count * piece_bytes bytes after plane p - 1, so the
        task's leads of plane p are one contiguous block at dataset_offset + (p * lead_count + start) * piece_bytes:
        one positioned write per plane (just one for perambulators, eigenvectors and eigenvalues).
        """
        fd = self._output(unit["temp"])
        # reshape gives a view (no copy) with one row per plane, each row the plane's bytes of this task.
        planes = block.reshape(n_block_planes, -1)
        written = 0
        for index in range(n_block_planes):
            plane = first_plane + index  # the plane's number in the whole data set
            offset = unit["dataset_offset"] + (plane * unit["lead_count"] + start) * unit["piece_bytes"]
            written += iomap.pwrite_all(fd, planes[index], offset, unit["temp"])
        os.fsync(fd)  # on disk before the task is reported "ok"
        return written

    def _run_vectors(self, unit: dict, start: int, stop: int, gamma_start: int = 0, gamma_stop: int = 1) -> dict:
        """Fill leads [start, stop) of a perambulator or generalized-perambulator data set, in the planes of the Dirac
        matrices [gamma_start, gamma_stop) (all momenta of each).

        block[plane - gamma_start, i_q, lead - start, n, k, a, b] = record (a, t, k[, g]) of the file of source spin b,
        element i_q * nev + n (see record_coordinates() for lead and plane; a perambulator has one plane and one
        "momentum", N_q = 1) - minus that for b = 2, 3 when gamma_4 is removed (quda_laph stores [tau gamma_4], and
        gamma_4 = diag(1, 1, -1, -1) in the Dirac-Pauli basis, so tau = [tau gamma_4] on source spins 0, 1 and
        -[tau gamma_4] on 2, 3). Records that are not on file stay NaN (for every momentum). For perambulators the
        block is exactly data[start:stop], with two axes of length 1 in front.
        """
        nev = unit["nev"]
        n_mom = unit.get("n_mom", 1)  # the momenta of the current: 1 for perambulators, which have none
        n_gammas = gamma_stop - gamma_start
        block = np.empty((n_gammas, n_mom, stop - start, nev, nev, NSPIN, NSPIN), dtype=np.complex128)
        block.fill(complex(np.nan, np.nan))
        bytes_read = 0
        for item in unit["inputs"]:
            lead, plane, k, a, positions = self._record_places(unit, item["path"])
            # np.flatnonzero gives the indices of the records whose lead and Dirac matrix lie in this task's ranges.
            chosen = np.flatnonzero((lead >= start) & (lead < stop) & (plane >= gamma_start) & (plane < gamma_stop))
            if chosen.size == 0:
                continue
            fd, info = self._input(item["path"], FILE_ID[unit["kind"]])
            values, nread = iomap.read_vector_records(fd, info, positions[chosen], n_mom * nev)
            bytes_read += nread
            spin = item["spin"]
            if unit["remove_gamma4"] and spin >= 2:
                np.negative(values, out=values)  # exact: only the sign bits change
            # Advanced indexing: the index arrays (plane, lead, k, a) and the integer spin select one entry per record,
            # and the two ':' take the whole momentum and sink-eigenvector axes. Since the ':' separate the index
            # arrays, numpy puts the records' axis first, so the target has the shape (records, N_q, nev) - that of
            # each record reshaped to (N_q, nev), since quda_laph stores entry i_q * nev + n (a view, no copy).
            target = values.reshape(-1, n_mom, nev)
            block[plane[chosen] - gamma_start, :, lead[chosen] - start, :, k[chosen], a[chosen], spin] = target
        written = self._write(unit, start, block, first_plane=gamma_start * n_mom, n_block_planes=n_gammas * n_mom)
        return {"bytes_read": bytes_read, "bytes_written": written}

    def _run_eigenvectors(self, unit: dict, start: int, stop: int) -> dict:
        """Fill leads [start, stop) of an eigenvector data set: lead j is time slice t = j // nev of eigenvector
        n = j % nev, i.e. data[t, n] - a pure copy of bytes, since the binary field is stored time slice by time
        slice in the same (z, y, x, colour) order as the HDF5 data set.

        For each eigenvector n, the time slices of this range are consecutive in its level file, so they are read
        with one vectored read (os.preadv) straight into their rows of the block (rows n, n + nev, n + 2 nev, ...
        of the block: no intermediate copy); then the block is written with one os.pwrite.
        """
        nev, slice_bytes = unit["nev"], unit["slice_bytes"]
        block = np.empty((stop - start, slice_bytes), dtype=np.uint8)
        bytes_read = 0
        for item in unit["inputs"]:
            level = item["level"]
            # The time slices t with start <= t * nev + level < stop.
            t_first = max(0, -(-(start - level) // nev))  # ceil((start - level) / nev), at least 0
            t_last = (stop - 1 - level) // nev
            if t_first > t_last:
                continue
            fd, _ = self._input(item["path"], iomap.EIGVEC_FILE_ID)
            rows = [block[t * nev + level - start] for t in range(t_first, t_last + 1)]
            iomap.preadv_exact(fd, rows, item["data_offset"] + t_first * slice_bytes, item["path"])
            bytes_read += len(rows) * slice_bytes
        return {"bytes_read": bytes_read, "bytes_written": self._write(unit, start, block)}

    def _run_eigenvalues(self, unit: dict, start: int, stop: int) -> dict:
        """Fill leads [start, stop) of an eigenvalue data set: lead t is the row eigenvalues[t, :] of all nev levels.

        The binary file stores the TRANSPOSE: record k holds lambda_k(0), ..., lambda_k(T-1) as consecutive float64
        numbers starting at level_offsets[k] (scan_eigval_inputs()). So for each level k the task reads its stretch
        lambda_k(start .. stop-1) - stop - start doubles in one positioned read - into a column buffer and copies it
        into column k of the block, which then holds data[start:stop] in C order and is written with one os.pwrite
        (_write()). Little-endian float64 ("<f8") on both sides, as in the file and in the HDF5 data set: the bytes
        are copied unchanged, no rounding.
        """
        nev = unit["nev"]
        path = unit["inputs"][0]["path"]
        block = np.empty((stop - start, nev), dtype="<f8")
        column = np.empty(stop - start, dtype="<f8")
        fd, _ = self._input(path, iomap.EIGVAL_FILE_ID)  # opened and checked on first use, then kept open
        for level, offset in enumerate(unit["level_offsets"]):
            iomap.pread_into(fd, column, offset + start * 8, path)  # 8 bytes per float64
            block[:, level] = column
        bytes_read = nev * (stop - start) * 8
        return {"bytes_read": bytes_read, "bytes_written": self._write(unit, start, block)}


def ok_task_ids(work_dir: str) -> set:
    """Return the ids of the tasks that some report of the work directory marks "ok"."""
    ok = set()
    for record in read_reports(work_dir):
        if record.get("status") == "ok":
            ok.add(record["task"])
    return ok


def read_reports(work_dir: str) -> list:
    """Return every task report of the work directory (one dict per JSON line of reports/*.jsonl)."""
    records = []
    directory = os.path.join(work_dir, REPORTS_DIR)
    if not os.path.isdir(directory):
        return records
    for name in sorted(os.listdir(directory)):
        if not name.endswith(".jsonl"):
            continue
        with open(os.path.join(directory, name)) as handle:
            for line in handle:
                line = line.strip()
                if line:
                    try:
                        records.append(json.loads(line))
                    except ValueError:  # a line cut short by a killed worker
                        continue
    return records


def fill(work_dir: str, rank: Optional[int] = None, nworkers: Optional[int] = None, retry: bool = False) -> int:
    """Phase 2: execute this worker's share of the tasks (or, with retry, every task not yet reported "ok").

    `rank` and `nworkers` default to SLURM_PROCID and SLURM_NTASKS, which srun sets for each process it starts. A
    failing task is reported and the worker goes on with its next task; the exit code is 0 unless the work
    directory cannot be read, so that srun never stops the other workers because of one bad task.
    """
    plan_data = load_plan(work_dir)
    if rank is None:
        rank = int(os.environ.get("SLURM_PROCID", "0"))
    if nworkers is None:
        nworkers = int(os.environ.get("SLURM_NTASKS", "1"))
    if retry:
        done = ok_task_ids(work_dir)
        tasks = [task for task in plan_data["tasks"] if task["id"] not in done]
        report_path = os.path.join(work_dir, REPORTS_DIR, RETRY_REPORT)
    else:
        tasks = schedule(plan_data["tasks"], nworkers)[rank] if rank < nworkers else []
        report_path = os.path.join(work_dir, REPORTS_DIR, f"worker-{rank:05d}.jsonl")
    failing = {int(text) for text in os.environ.get(FAIL_TASKS_ENV, "").split(",") if text.strip()}
    if retry and os.environ.get(FAIL_TASKS_ONCE_ENV):
        failing = set()
    host = socket.gethostname()
    worker = FillWorker(plan_data)
    try:
        for task in tasks:
            started = time.monotonic()
            record = {"task": task["id"], "unit": task["unit"], "worker": "retry" if retry else rank, "host": host}
            try:
                if task["id"] in failing:
                    raise RuntimeError(f"test failure injected by {FAIL_TASKS_ENV}")
                record.update(worker.run(task), status="ok")
            except Exception as err:  # noqa: BLE001 - reported, and the worker goes on
                record.update(status="failed", error=f"{type(err).__name__}: {err}")
                label = worker.units[task["unit"]]["label"]
                print(f"h5 fill: task {task['id']} ({label}) FAILED: {record['error']}", file=sys.stderr, flush=True)
                traceback.print_exc(file=sys.stderr)
            record["seconds"] = round(time.monotonic() - started, 6)
            with open(report_path, "a") as handle:
                handle.write(json.dumps(record) + "\n")
    finally:
        worker.close()
    return EXIT_OK


# =================================================================================================================
# Phase 3: finalize
# =================================================================================================================

# One line of the eigenvalue table that quda_laph's SMEAR_QUARK_FIELD prints with <PrintEigenvalues/>, under
# "Eigenvalues of -Laplacian:", e.g. " eigenvalue[  3](t= 12) =    0.082498210655191".
_EIGENVALUE_RE = re.compile(r"eigenvalue\[\s*(\d+)\]\(t=\s*(\d+)\)\s*=\s*([-+0-9.eE]+)")


def parse_eigenvalues(log_path: str, nt: int, nev: int):
    """Return (eigenvalues, None) with a (nt, nev) array from the quda_laph log, or (None, reason) if it has none.

    The eigenvalues of the Laplacian are not stored in the eigenvector files: quda_laph prints them, when the
    yaml's smear_quark_field.print_eigenvalues is true (and only in the job that computed the eigenvectors). Since
    quda_laph commit 54bb727 it can also write them into a binary file of their own (laph_eigenvalues_file_name),
    which is converted as a unit of its own (kind eigenvalues, scan_eigval_inputs()); this log-based copy in the
    eigenvector file is kept as it was. A value printed twice counts with its last occurrence; all nt * nev must
    be there.
    """
    if not log_path or not os.path.exists(log_path):
        return None, f"no quda_laph log at {log_path}"
    values = np.full((nt, nev), np.nan)
    with open(log_path, errors="replace") as handle:
        for line in handle:
            if "eigenvalue[" not in line:  # cheap test first: the log can be large
                continue
            match = _EIGENVALUE_RE.search(line)
            if match:
                n, t = int(match.group(1)), int(match.group(2))
                if n < nev and t < nt:
                    values[t, n] = float(match.group(3))
    found = int(np.count_nonzero(~np.isnan(values)))
    if found == 0:
        return None, (
            "the quda_laph log prints no eigenvalues (smear_quark_field.print_eigenvalues off, or the eigenvectors "
            "were computed by an earlier job)"
        )
    if found < nt * nev:
        return None, f"the quda_laph log prints only {found} of the {nt * nev} eigenvalues"
    return values, None


def _spot_check_places(unit: dict, path: str):
    """Read the record map of one input file of the (generalized) perambulator `unit`, for spot_check().

    Returns (info, positions, lead, plane, k, a) of the file's records that belong to the output (lead >= 0, see
    record_coordinates()), in the order of the file's map: info is the file's IOMapFile (what its prefix and map
    header say), positions the absolute position of each record in the file, and lead, plane, k, a its place in the
    output. The whole map is read - up to ~10^6 records for generalized perambulators -, which is why spot_check()
    calls this only once per file.
    """
    fd = os.open(path, os.O_RDONLY)
    try:
        info = iomap.open_iomap(fd, path, FILE_ID[unit["kind"]])
        keys, positions = iomap.read_map(fd, info)
    finally:
        os.close(fd)
    lead, plane, k, a = record_coordinates(unit, keys)
    # np.flatnonzero(lead >= 0): the indices of the records inside the output. Indexing each array with them keeps
    # those records only, in the same order; the keys and the records outside the output are not kept.
    inside = np.flatnonzero(lead >= 0)
    return info, positions[inside], lead[inside], plane[inside], k[inside], a[inside]


def spot_check(unit: dict, dataset, rng) -> int:
    """Compare a few randomly chosen records of the HDF5 data set (read through h5py) with the binary files.

    This checks the whole chain end to end - offsets, byte order, axis order, the gamma_4 signs - on the real
    output. Returns the number of records compared; raises ConversionError at the first difference. The record map
    of a (generalized) perambulator input file is read at most once per call, when the file is first drawn.
    """
    checked = 0
    if unit["kind"] == KIND_EIGENVECTORS:
        nt, nev, slice_bytes = unit["nt"], unit["nev"], unit["slice_bytes"]
        for _ in range(min(SPOT_CHECKS, nt * nev)):
            t, n = int(rng.integers(nt)), int(rng.integers(nev))
            item = unit["inputs"][n]
            fd = os.open(item["path"], os.O_RDONLY)
            try:
                raw = iomap.pread_exact(fd, slice_bytes, item["data_offset"] + t * slice_bytes, item["path"])
            finally:
                os.close(fd)
            expected = np.frombuffer(raw, dtype=unit["dtype"])
            if not np.array_equal(dataset[t, n].reshape(-1), expected, equal_nan=True):
                raise ConversionError(f"spot check: eigenvector {n}, time slice {t} differs from {item['path']}")
            checked += 1
        return checked
    if unit["kind"] == KIND_EIGENVALUES:
        # The whole table is tiny (nev x T doubles), so instead of a few samples EVERY value is compared. The binary
        # file is decoded afresh - its record map, then each record through iomap.read_eigenvalue_records(), which
        # checks the size and count fields -, not through the level_offsets the fill workers used, so that this is
        # an independent check of the offsets and of the transposition.
        path = unit["inputs"][0]["path"]
        fd = os.open(path, os.O_RDONLY)
        try:
            info = iomap.open_iomap(fd, path, iomap.EIGVAL_FILE_ID)
            keys, positions = iomap.read_map(fd, info)
            values, _ = iomap.read_eigenvalue_records(fd, info, positions, unit["nt"])
        finally:
            os.close(fd)
        expected = np.empty((unit["nt"], unit["nev"]), dtype=np.float64)
        expected[:, keys[:, 0].astype(np.int64)] = values.T  # record i is level keys[i, 0]: column keys[i, 0]
        if not np.array_equal(dataset[...], expected, equal_nan=True):  # a NaN copied faithfully is no error
            raise ConversionError(f"spot check: the eigenvalues in the HDF5 file differ from {path}")
        return unit["nev"]  # every record (one per level) was compared
    # The record map of each input file is read when that file is first drawn, and kept for the later checks of
    # this call: at most one map read per input file (<= 4, one per source spin) instead of one per check.
    # It is filled lazily, inside the loop, for two reasons: filling it draws nothing from `rng`, so the
    # same records are checked as before; and a file that is never drawn is never read, as before. The cache only
    # lives during this call: five int64 arrays, ~40 MB per file of 10^6 records.
    places = {}  # input path -> _spot_check_places(unit, path)
    for _ in range(SPOT_CHECKS):
        item = unit["inputs"][int(rng.integers(len(unit["inputs"])))]
        if item["path"] not in places:
            places[item["path"]] = _spot_check_places(unit, item["path"])
        info, positions, lead, plane, k, a = places[item["path"]]
        if positions.size == 0:
            continue  # no record of this file belongs to the output: this check is skipped
        # One of the file's records inside the output, drawn uniformly. The arrays hold those records only, so this
        # is the same draw, and the same record, as drawing among their indices in the whole map.
        pick = int(rng.integers(positions.size))
        # info holds no file descriptor (only what the file's prefix and map header say), so it can be used with
        # this newly opened one. Only the one record is read.
        # A generalized-perambulator record holds all N_q momenta of the current (n_mom; 1 for a perambulator).
        n_mom = unit.get("n_mom", 1)
        fd = os.open(item["path"], os.O_RDONLY)
        try:
            values, _ = iomap.read_vector_records(fd, info, positions[pick : pick + 1], n_mom * unit["nev"])
        finally:
            os.close(fd)
        expected = values[0] * (-1 if unit["remove_gamma4"] and item["spin"] >= 2 else 1)
        spin, sink_spin, source_ev = item["spin"], int(a[pick]), int(k[pick])
        if unit["kind"] == KIND_PERAMBULATORS:
            stored = dataset[int(lead[pick]), :, source_ev, sink_spin, spin]
        else:
            # [Dirac matrix g, every momentum i_q, insertion-time position i_t, every sink eigenvector n, ...]: shape
            # (N_q, nev), compared with the record laid out the same way (entry i_q * nev + n).
            stored = dataset[int(plane[pick]), :, int(lead[pick]), :, source_ev, sink_spin, spin]
            expected = expected.reshape(n_mom, unit["nev"])
        if not np.array_equal(stored, expected, equal_nan=True):
            raise ConversionError(f"spot check: a record of {item['path']} differs in the HDF5 file")
        checked += 1
    return checked


def finalize_unit(unit: dict, manifest: dict, h5py) -> str:
    """Finish one unit whose tasks all succeeded: check it, complete its metadata, move it to its final name.

    Returns a note for the summary (e.g. about the eigenvalues). Raises ConversionError (or OSError) on failure;
    the caller then removes the temporary file.
    """
    temp, note = unit["temp"], ""
    rng = np.random.default_rng(1000 + unit["id"])  # seeded: the same records are checked every time
    with h5py.File(temp, "r+") as handle:
        dataset = handle[unit["dataset"]]
        if dataset.id.get_offset() != unit["dataset_offset"]:
            raise ConversionError(f"{temp}: the data set is no longer where it was written")
        handle.attrs["spot_checked_records"] = spot_check(unit, dataset, rng)
        if unit["kind"] == KIND_EIGENVECTORS:
            values, reason = parse_eigenvalues(manifest.get("quda_laph_log"), unit["nt"], unit["nev"])
            if values is not None:
                handle.create_dataset("eigenvalues", data=values)
                handle["eigenvalues"].attrs["axes"] = "t, n"
                handle["eigenvalues"].attrs["source"] = (
                    f"printed by quda_laph under 'Eigenvalues of -Laplacian:' in {manifest['quda_laph_log']}"
                )
                handle.attrs["eigenvalues_available"] = True
                note = "with eigenvalues"
            else:
                handle.attrs["eigenvalues_available"] = False
                handle.attrs["eigenvalues_note"] = reason
                note = f"no eigenvalues: {reason}"
        handle.attrs["converted_at"] = datetime.now().isoformat(timespec="seconds")
    _fsync_path(temp)
    # os.replace renames atomically: readers see either the old file (if any) or the complete new one.
    os.replace(temp, unit["output"])
    _fsync_path(os.path.dirname(unit["output"]), directory=True)
    return note


def _status_text(unit: dict) -> str:
    """The summary line's description of a unit's result."""
    if unit["status"] == "converted":
        missing = unit["n_missing"]
        details = "complete" if missing == 0 else f"{missing} of {unit['n_expected']} records missing -> NaN"
        if unit["kind"] == KIND_EIGENVECTORS:
            details = f"{unit['nev']} eigenvectors" + (f", {unit['note']}" if unit.get("note") else "")
        elif unit["kind"] == KIND_EIGENVALUES:
            details = f"{unit['nt']} x {unit['nev']} eigenvalues"
        return f"{_size(unit['bytes_out'])}, {details}"
    return unit["message"]


def summarize(plan_data: dict, units: list, reports: list, phases: dict, production: str = "") -> tuple:
    """Return (text, failed units) of the summary that finalize prints and appends to the run log.

    `production` is the line about the record of production files (record_production()), or "" for a job that is
    not a production job: it goes right before the Status line, as "Production : <production>".
    """
    labels = {"converted": "converted", "up_to_date": "up to date", "absent": "absent", "failed": "FAILED"}
    ok_reports = [record for record in reports if record.get("status") == "ok"]
    bytes_read = sum(record.get("bytes_read", 0) for record in ok_reports)
    bytes_written = sum(record.get("bytes_written", 0) for record in ok_reports)
    fill_seconds = phases.get("fill", 0.0) + phases.get("retry", 0.0)
    lines = ["", "--- H5 conversion (wiki/H5-conversion.md) ---"]
    if phases.get("started"):
        lines.append(f"Started    : {phases['started']}")
    lines.append(f"Manifest   : {plan_data['manifest']}")
    if phases.get("launcher"):
        lines.append(f"Launcher   : {phases['launcher']}")
    timing = ", ".join(f"{name} {phases[name]:.1f}s" for name in ("plan", "fill", "retry", "finalize")
                       if name in phases)  # fmt: skip
    total = sum(phases.get(name, 0.0) for name in ("plan", "fill", "retry", "finalize"))
    lines.append(f"Timings    : {timing}, total {total:.1f}s")
    rate = f", {bytes_written / fill_seconds / 1e9:.2f} GB/s" if fill_seconds > 0 and bytes_written else ""
    lines.append(f"Data       : {_size(bytes_read)} read, {_size(bytes_written)} written{rate}")
    # Per kind: how many files had which outcome, how much was written, and the time the workers spent on it.
    worker_seconds = {}
    for record in ok_reports:
        kind = plan_data["units"][record["unit"]]["kind"]
        worker_seconds[kind] = worker_seconds.get(kind, 0.0) + record.get("seconds", 0.0)
    lines.append(f"  {'kind':<18} {'converted':>9} {'up to date':>10} {'absent':>6} {'failed':>6} {'written':>10} "
                 f"{'worker time':>11}")  # fmt: skip
    for kind in h5_manifest.KINDS:
        of_kind = [unit for unit in units if unit["kind"] == kind]
        if not of_kind:
            continue
        count = {status: sum(unit["status"] == status for unit in of_kind) for status in labels}
        written = sum(unit["bytes_out"] for unit in of_kind if unit["status"] == "converted")
        lines.append(
            f"  {kind:<18} {count['converted']:>9} {count['up_to_date']:>10} {count['absent']:>6} "
            f"{count['failed']:>6} {_size(written):>10} {worker_seconds.get(kind, 0.0):>10.1f}s"
        )
    lines.append("Files      :")
    for unit in units:
        target = unit["output"] if unit["status"] != "absent" else f"{unit['label']} (optional)"
        lines.append(f"  {labels[unit['status']]:<10} {target}  ({_status_text(unit)})")
    failed = [unit for unit in units if unit["status"] == "failed"]
    if production:
        lines.append(f"Production : {production}")
    if failed:
        lines.append(f"Status     : FAILED - {len(failed)} of {len(units)} HDF5 file(s) could not be written; the "
                     "binary files are untouched")  # fmt: skip
        if phases.get("rerun"):
            lines.append(f"Rerun      : {phases['rerun']}")
    else:
        lines.append("Status     : ok")
    return "\n".join(lines) + "\n", failed


def append_to_run_log(run_log: str, text: str) -> None:
    """Append `text` to the job's run log, if there is one (best effort: a failure here is only printed)."""
    if not run_log:
        return
    try:
        with open(run_log, "a") as handle:
            handle.write(text)
    except OSError as err:
        print(f"h5: could not append to the run log {run_log}: {err}", file=sys.stderr)


# convert_to_h5.py, next to the scripts/ folder of this file: named in the command that records production files by
# hand (record_command()).
CONVERTER_SCRIPT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "convert_to_h5.py")


def record_command(manifest_path: str) -> str:
    """Return the command that records the HDF5 files of a manifest in the production log by hand (`record`)."""
    return f"{sys.executable} {CONVERTER_SCRIPT} record --manifest {manifest_path}"


def recordable(units: list) -> list:
    """Return (path, kind, data set) of the units whose HDF5 file is in place: converted now, or up to date."""
    return [(unit["output"], unit["kind"], DATASET_NAME[unit["kind"]]) for unit in units
            if unit["status"] in ("converted", "up_to_date")]  # fmt: skip


def record_production(manifest: dict, manifest_path: str, units: list, h5py) -> str:
    """Record the HDF5 files of a finished production conversion; return the summary's "Production :" text.

    Only for a manifest that names a production log (a production job); "" otherwise. The files are recorded only if
    no unit failed - the record lists what successful production runs produced. If some failed, nothing is recorded,
    and the text gives the command that records the good files by hand. Recording never fails the conversion: an
    error (the log locked for too long, a log of another format, a folder that cannot be written) only goes into the
    text, with the same command to record later.
    """
    log = manifest.get("production_log")
    if not log:
        return ""
    if any(unit["status"] == "failed" for unit in units):
        return (f"not recorded in {log} - some files failed (convert again, or record the good ones by hand: "
                f"{record_command(manifest_path)})")  # fmt: skip
    converted = [unit["output"] for unit in units if unit["status"] == "converted"]
    try:
        return production_data.record(log, recordable(units), h5py, converted=converted).summary()
    except (OSError, ValueError) as err:
        return f"NOT recorded in {log} ({err}) - record later: {record_command(manifest_path)}"


def record_manifest(manifest_path: str, production_log: Optional[str] = None) -> int:
    """Record the HDF5 files of a manifest in the production log, without converting anything (`convert_to_h5.py
    record`); return the exit status.

    The log is `production_log`, else the manifest's "production_log". A manifest without one (not a production job,
    or generated before the record existed) needs --production-log: then this is how its files are recorded later
    (backfill). Every HDF5 file of the manifest that exists is recorded with the rules of scripts/production_data.py,
    whatever its state: unlike the record at the end of a job, nothing is checked against the binary files, so this
    is for files known to be good - e.g. those a partly failed conversion did write. Files that do not exist are
    named and skipped. Returns EXIT_OK, or EXIT_UNITS_FAILED if a file could not be read; raises ConversionError (exit
    status 2 in convert_to_h5.py) if there is no log, or it cannot be written.
    """
    manifest = load_manifest(manifest_path)
    log = production_log or manifest.get("production_log")
    if not log:
        raise ConversionError(
            f"{manifest_path} names no production log (not a production job, or generated before the record of "
            "production files existed): pass --production-log <quda-laph-run>/production_data.csv"
        )
    h5py = _import_h5py()
    present = [(unit["output"], unit["kind"], DATASET_NAME[unit["kind"]]) for unit in manifest["units"]
               if os.path.exists(unit["output"])]  # fmt: skip
    for unit in manifest["units"]:
        if not os.path.exists(unit["output"]):
            print(f"not on disk, not recorded: {unit['output']}")
    try:
        result = production_data.record(log, present, h5py)
    except (OSError, ValueError) as err:
        raise ConversionError(f"cannot record in {log}: {err}") from err
    for row in result.rows:
        print(f"{row['status']:<9} {row['path']}")
    print(f"Production : {result.summary()}")
    return EXIT_UNITS_FAILED if result.unreadable else EXIT_OK


def finalize(work_dir: str, run_log: Optional[str] = None) -> int:
    """Phase 3: finish every unit whose tasks all succeeded, record a production job's files, then print and log the
    summary.

    Returns EXIT_OK if every unit is converted, up to date or optional-and-absent, else EXIT_UNITS_FAILED (whatever
    the record of production files did: see record_production()).
    """
    started = time.monotonic()
    plan_data = load_plan(work_dir)
    manifest = plan_data["manifest_data"]
    reports = read_reports(work_dir)
    ok = {record["task"] for record in reports if record.get("status") == "ok"}
    errors = {}
    for record in reports:
        if record.get("status") == "failed":
            errors.setdefault(record["unit"], record.get("error", "failed"))
    h5py = _import_h5py()
    units = []
    for unit in plan_data["units"]:
        unit = dict(unit)
        if unit["status"] == "convert":
            unit_tasks = [task for task in plan_data["tasks"] if task["unit"] == unit["id"]]
            try:
                if any(task["id"] not in ok for task in unit_tasks):
                    raise ConversionError(f"a fill task failed: {errors.get(unit['id'], 'it never reported back')}")
                unit["note"] = finalize_unit(unit, manifest, h5py)
                unit["status"] = "converted"
            except Exception as err:  # noqa: BLE001 - this unit failed; the others are finished regardless
                unit.update(status="failed", message=f"{err}")
                if os.path.exists(unit.get("temp", "")):
                    os.remove(unit["temp"])  # a partial file is of no use, and can be large
        units.append(unit)
    phases = {}
    if os.path.exists(os.path.join(work_dir, PHASES_FILE)):
        with open(os.path.join(work_dir, PHASES_FILE)) as handle:
            phases = json.load(handle)
    # The record of production files (a production job only): after every unit is finished, so that it sees the files
    # at their final names; before the summary, which reports it.
    production = record_production(manifest, plan_data["manifest"], units, h5py)
    phases.setdefault("plan", plan_data.get("plan_seconds", 0.0))
    phases["finalize"] = time.monotonic() - started
    text, failed = summarize(plan_data, units, reports, phases, production)
    print(text, end="", flush=True)
    with open(os.path.join(work_dir, SUMMARY_FILE), "w") as handle:
        handle.write(text)
    append_to_run_log(run_log, text)
    return EXIT_UNITS_FAILED if failed else EXIT_OK


# =================================================================================================================
# The orchestrator: all three phases, with srun or local processes
# =================================================================================================================


def _in_slurm_allocation() -> bool:
    """True inside a SLURM job (or allocation) with srun available: the phases then run as srun steps.

    shutil.which() looks the program up on PATH, like the shell does.
    """
    return bool(os.environ.get("SLURM_JOB_ID")) and shutil.which("srun") is not None


def orchestrate(
    manifest_path: str,
    script: str,
    work_dir: Optional[str] = None,
    launcher: str = "auto",
    tasks_per_node: int = 16,
    workers: Optional[int] = None,
    force: bool = False,
    max_task_bytes: int = DEFAULT_MAX_TASK_BYTES,
    run_log: Optional[str] = None,
) -> int:
    """Run the whole conversion of one manifest: plan, fill (with one retry of failed tasks), finalize.

    Args:
        manifest_path: the job's manifest (written by the job script from scripts/h5_manifest.py's JSON).
        script: quda-laph-run/convert_to_h5.py, which every phase is started with (as a new process).
        work_dir: the work directory; by default the manifest's folder.
        launcher: "srun" (phases as srun job steps: fill over every node of the allocation), "local" (processes
            on this machine) or "auto" (srun inside a SLURM job, else local).
        tasks_per_node: fill workers per node with srun.
        workers: fill workers with the local launcher (default: the number of CPUs, at most 8).
        force: convert even the units whose HDF5 file is up to date (or comes from another stub).
        max_task_bytes: the memory bound of one task.
        run_log: the job's run log, which finalize appends its summary to.

    This function itself imports neither h5py nor anything that starts MPI: inside a SLURM job, only the srun steps
    do. It returns the exit code of the conversion (see the module docstring).
    """
    started_wall = datetime.now()
    work_dir = os.path.abspath(work_dir or os.path.dirname(os.path.abspath(manifest_path)))
    os.makedirs(work_dir, exist_ok=True)
    if launcher == "auto":
        launcher = "srun" if _in_slurm_allocation() else "local"
    python = [sys.executable, "-B", script]  # -B: no __pycache__ folders written into the repository by the jobs
    if launcher == "srun":
        nodes = int(os.environ.get("SLURM_JOB_NUM_NODES", "1"))
        cpus = int(os.environ.get("SLURM_CPUS_ON_NODE", str(tasks_per_node)))
        per_node = max(1, min(tasks_per_node, cpus))
        nworkers = nodes * per_node
        # One srun step per phase. --wait=0: no time limit for the other tasks once one has ended (a worker with
        # no tasks ends at once). --kill-on-bad-exit=0: a failing worker does not stop the others.
        single = ["srun", "--nodes=1", "--ntasks=1", "--wait=0", "--kill-on-bad-exit=0"]
        fill_step = ["srun", f"--nodes={nodes}", f"--ntasks={nworkers}", f"--ntasks-per-node={per_node}",
                     f"--cpus-per-task={max(1, cpus // per_node)}", "--wait=0", "--kill-on-bad-exit=0"]  # fmt: skip
        description = f"srun - {nodes} node(s) x {per_node} worker(s) = {nworkers} fill worker(s)"
    else:
        nworkers = workers or min(8, os.cpu_count() or 1)
        single, fill_step = [], None
        description = f"local - {nworkers} fill worker process(es)"
    print(f"h5 conversion: {description}; work directory {work_dir}", flush=True)
    rerun = f"{sys.executable} {script} run --manifest {manifest_path}"
    phases = {"started": started_wall.strftime("%Y-%m-%d %H:%M:%S"), "launcher": description, "rerun": rerun}

    def timed(name: str, command: list) -> int:
        """Run one phase, `command`, as a new process and wait for it; return its exit code.

        Its wall-clock time is added to phases[name], the timings that are written into the work directory below.
        """
        begin = time.monotonic()
        code = subprocess.run(command).returncode
        phases[name] = phases.get(name, 0.0) + time.monotonic() - begin
        return code

    def give_up(message: str) -> int:
        """Report a conversion that stopped before finalize could write its summary; return EXIT_ERROR.

        The report is a short summary with status FAILED, `message` and the command that runs the conversion again
        (`rerun`), on stderr and appended to the job's run log. The binary files are never changed by a conversion.
        """
        text = (f"\n--- H5 conversion (wiki/H5-conversion.md) ---\nStatus     : FAILED - {message}; the binary files "
                f"are untouched\nRerun      : {rerun}\n")  # fmt: skip
        print(text, end="", file=sys.stderr, flush=True)
        append_to_run_log(run_log, text)
        return EXIT_ERROR

    plan_command = ["plan", "--manifest", os.path.abspath(manifest_path), "--work-dir", work_dir,
                    "--workers", str(nworkers), "--max-task-bytes", str(max_task_bytes)]  # fmt: skip
    if force:
        plan_command.append("--force")
    if timed("plan", single + python + plan_command) != EXIT_OK:
        return give_up("the plan phase failed (see the messages above)")
    tasks = load_plan(work_dir)["tasks"]
    if tasks:
        fill_command = python + ["fill", "--work-dir", work_dir]
        if fill_step is not None:
            timed("fill", fill_step + fill_command)
        else:
            begin = time.monotonic()
            processes = [subprocess.Popen(fill_command + ["--rank", str(rank), "--workers", str(nworkers)])
                         for rank in range(nworkers)]  # fmt: skip
            for process in processes:
                process.wait()
            phases["fill"] = time.monotonic() - begin
        # Tasks without an "ok" report (failed, or their worker died): one more try, in a single process.
        if len(ok_task_ids(work_dir)) < len(tasks):
            timed("retry", single + python + ["fill", "--work-dir", work_dir, "--retry"])
    _write_json(os.path.join(work_dir, PHASES_FILE), phases)
    finalize_command = ["finalize", "--work-dir", work_dir] + (["--run-log", run_log] if run_log else [])
    code = subprocess.run(single + python + finalize_command).returncode
    if code not in (EXIT_OK, EXIT_UNITS_FAILED):
        return give_up(f"the finalize phase failed (exit code {code})")
    return code

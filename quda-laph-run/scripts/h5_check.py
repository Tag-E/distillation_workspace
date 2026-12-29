"""Check the HDF5 files that one quda_laph job wrote, and record a production job's files.

This is the code behind quda-laph-run/check_h5_files.py, which every job runs right after
quda_laph (jinja_templates/slurm_job.sh.jinja, scripts/h5_check.sh). quda_laph (commit 3710ed8 or later of the fork)
writes all its output in HDF5 itself (wiki/HDF5-files.md), so nothing is converted any more: this module only reads
the files back. Which files the job writes comes from its manifest (scripts/h5_manifest.py): one "unit" per file.

What is checked, for every unit (check_unit()):
  - the file exists. A unit that is not required (the eigenvalues, which quda_laph writes only when it runs the
    eigensolve; the sink-leg perambulators of a gen_perams job, written only when the sink leg is inverted) may be
    missing: it is then "absent", not an error;
  - it can be opened with h5py, and is the kind of file the unit expects: its attribute layout_version is the one of
    its kind (EXPECTED_LAYOUT_VERSION, which quda_laph's LaphH5Layout::layoutVersion sets), its main data set has
    the expected name (DATASET_NAME) and shape (h5_manifest.output_shape()), and its attributes ensemble and cfg
    (and src_time, snk_time for the (generalized) perambulators) are those of the job;
  - for generalized perambulators: its datasets ins_times and gamma_names, and its attribute max_momentum_squared,
    are those the job computes (quda_laph refuses to open a file that has others, so a mismatch means that the file
    is not the job's);
  - it is complete: its attribute complete is true (n_missing_records is 0). Records that quda_laph did not compute
    are NaN in the file. In testing mode (the manifest's testing_mode) a job may compute a subset, and an incomplete
    file is reported but is not a failure; otherwise it is, since a job that ended well computes every record.

The summary (summarize()) lists every file with its status and its size on disk, then the total size per kind
("Data       :"), and is printed and appended to the job's run log. Sizes are decimal (1 GB = 1e9 bytes, from
devel_data.format_size()). quda_laph allocates its data sets in full when it creates a file, so an incomplete file
already has its final size: the size says nothing about completeness (the attribute complete does). Its
"Manifest   :" line is read by analyze_perambulators.py --jobid, which finds the job's perambulator files there.

The solves (scripts/solver_log.py): for a job that computes perambulators or generalized perambulators (a unit of
h5_manifest.COMPUTED_KINDS), run() also reads the job's quda_laph log (the manifest's quda_laph_log) and adds a
"Solves     :" line to the summary: how many solves the log shows and, as a WARNING, how many ended above the
requested tolerance. quda_laph saves such a solution all the same, and its file is complete, so the check of the files
cannot see it (wiki/HDF5-files.md#solves-above-the-tolerance). The warning is also printed on stderr. It never changes
the exit status: the files are what the check judges, and the verdict on the data is the user's. solve_report() scans
logs on request (`check_h5_files.py solves`), e.g. those of every production run before a merge.

The record of production files: the manifest of a production job (paths.production true) names the log
quda-laph-run/production_data.csv ("production_log"). When every unit is in order, run() appends a row per HDF5 file
to it (scripts/production_data.py: a file already recorded is not recorded again), and says so in the summary
("Production :"). record_manifest() does the same on request (`check_h5_files.py record`): e.g. for the good files of
a job whose check failed. Recording never changes the exit status of the check.

Exit codes of run() and record_manifest(): 0 = every file in order (an optional one may be absent; in testing mode one
may be incomplete), 1 = at least one file missing, incomplete or not the expected one, 2 = the check could not run (no
manifest, a manifest of another version, no h5py). Exit codes of solve_report(): 0 = no solve above the requested
tolerance, 1 = some solve above it, 2 = a log or manifest could not be read, or there was no log to read.

h5py is imported lazily (_import_h5py()), only when files are read, so that the module itself imports with the
standard library and the stdlib-only modules h5_manifest, production_data, production_runs, solver_log and devel_data
(for its format_size()). That is what lets the check run on a compute node with only the h5py modules loaded (no
pyyaml, no jinja2), and solve_report() with the system python3 of a login node.
"""

import json
import os
import sys
from dataclasses import dataclass

# Optional[X]: an X or None, for the type annotations (X | None needs Python 3.10; the job tools support 3.9).
# Tuple[X, Y]: a pair of an X and a Y.
from typing import Optional, Tuple

# devel_data only for format_size(), the one formatter of sizes of the job tools (clean_devel_data.py uses it too).
from . import devel_data, h5_manifest, production_data, production_runs, solver_log
from .h5_manifest import (
    KIND_EIGENVALUES,
    KIND_EIGENVECTORS,
    KIND_GEN_PERAMBULATORS,
    KIND_PERAMBULATORS,
    KIND_SMEARED_GAUGE_FIELD,
)

# The name of the main data set of each kind: LaphH5Layout::datasetName in quda_laph's tier3_io/laph_h5_layout.cc.
# They are the names of the files of the earlier conversion, so that analysis code reads both alike.
DATASET_NAME = {
    KIND_SMEARED_GAUGE_FIELD: "gauge",
    KIND_EIGENVECTORS: "eigvecs",
    KIND_EIGENVALUES: "eigenvalues",
    KIND_PERAMBULATORS: "peram",
    KIND_GEN_PERAMBULATORS: "genperamb",
}

# The layout version of each kind, the attribute layout_version of its files: LaphH5Layout::layoutVersion in quda_laph's
# tier3_io/laph_h5_layout.cc. They continue the numbers of the earlier conversion (its attribute converter_version): 2
# for the eigenvectors, eigenvalues and perambulators, 3 for the generalized perambulators (the momenta of the
# current), and 1 for the smeared gauge field, which had no converted form. A change of the layout of a kind in
# quda_laph raises its number there, and needs the same change here (and in the readers of the files).
EXPECTED_LAYOUT_VERSION = {
    KIND_SMEARED_GAUGE_FIELD: 1,
    KIND_EIGENVECTORS: 2,
    KIND_EIGENVALUES: 2,
    KIND_PERAMBULATORS: 2,
    KIND_GEN_PERAMBULATORS: 3,
}

# The statuses of a unit. OK, ABSENT and (in testing mode) INCOMPLETE are fine; MISSING, INCOMPLETE (outside testing
# mode) and INVALID fail the check.
STATUS_OK = "ok"
STATUS_ABSENT = "absent"
STATUS_INCOMPLETE = "incomplete"
STATUS_MISSING = "missing"
STATUS_INVALID = "invalid"

# Why an optional unit may be missing, for the summary line of an "absent" unit. build_manifest() makes only units of
# these two kinds optional.
ABSENT_MESSAGE = {
    KIND_PERAMBULATORS: "written only when quda_laph inverts the sink leg of a generalized perambulator",
    KIND_EIGENVALUES: (
        "quda_laph writes the eigenvalue file only when it computes the eigenvectors, and it skips that when the "
        "eigenvector file exists already (its log then has a WARNING about the eigenvalue file); the eigenvector "
        "file holds the same eigenvalues (data set eigenvalues)"
    ),
}

# The exit codes (see the module docstring). solve_report() uses EXIT_OK and EXIT_ERROR too.
EXIT_OK = 0
EXIT_UNITS_FAILED = 1
EXIT_ERROR = 2
EXIT_SOLVES_ABOVE = 1

# The job types whose jobs solve the Dirac equation, and so print residuals: the perambulator jobs of schema.JOB_TYPES
# (an eigvecs job runs the smearing only). schema is not imported here, since it needs pyyaml; a test keeps the two in
# step. solve_report() uses it to pick the production runs whose logs it reads.
SOLVING_JOB_TYPES = ("perams", "gen_perams")

# The states in production_runs.csv of the runs whose logs solve_report() reads: their data is merged or waits to be.
# A merged run keeps its scratch copies, quda_laph log included, until cleanup_production.py deletes them ("cleaned").
SCANNED_RUN_STATES = (production_runs.STATUS_SUCCESS, production_runs.STATUS_MERGED)


class CheckError(Exception):
    """The check cannot run at all (no manifest, a manifest of another version, no h5py). One-line message."""


def _import_h5py():
    """Return the h5py module, imported only now (it is not needed to import this module), or raise CheckError."""
    try:
        import h5py
    except ImportError as err:
        raise CheckError(f"python3 cannot import h5py ({err}) - load the modules of cluster.h5_modules") from None
    return h5py


def load_manifest(path: str) -> dict:
    """Return the manifest at `path`, or raise CheckError if it cannot be read or is not of MANIFEST_VERSION.

    A manifest of version 1 to 3 belongs to a job generated before quda_laph wrote HDF5 (workspace commit 6816368 or
    earlier): it describes a conversion of binary files, which this check does not do. Such a job's own script calls
    the conversion, not this check (scripts/h5_conversion.sh says what to do), so this only happens by hand.
    """
    try:
        with open(path) as handle:
            manifest = json.load(handle)
    except (OSError, ValueError) as err:
        raise CheckError(f"cannot read the manifest {path}: {err}") from None
    if not isinstance(manifest, dict) or not isinstance(manifest.get("units"), list):
        raise CheckError(f"{path} is not a manifest of a job's HDF5 files (no list of 'units')")
    version = manifest.get("manifest_version")
    if version != h5_manifest.MANIFEST_VERSION:
        raise CheckError(
            f"{path} is a manifest of version {version}, this check reads version {h5_manifest.MANIFEST_VERSION}: a "
            "manifest of version 1 to 3 describes the HDF5 conversion of quda_laph's binary files, which "
            "convert_to_h5.py of workspace commit 6816368 does - see wiki/HDF5-files.md"
        )
    return manifest


def _text(value) -> str:
    """Return an HDF5 attribute or a string of a data set as text: h5py may return str, bytes or numpy scalars."""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return str(value)


@dataclass
class UnitResult:
    """The outcome of the check of one unit.

    unit       the unit of the manifest
    status     STATUS_OK, STATUS_ABSENT, STATUS_INCOMPLETE, STATUS_MISSING or STATUS_INVALID
    message    what was found, for the summary ("" for a complete file)
    failed     True if the status fails the check (see the statuses above)
    size_bytes the size of the file on disk in bytes, for the summary: set for every file that exists, whatever its
               status (ok, incomplete, invalid); None for a file that does not exist (absent, missing), or whose
               size could not be read
    """

    unit: dict
    status: str
    message: str = ""
    failed: bool = False
    size_bytes: Optional[int] = None


def check_unit(unit: dict, manifest: dict, h5py) -> UnitResult:
    """Check the HDF5 file of one unit of `manifest` (see the module docstring); return its UnitResult.

    Never raises for a problem of the file itself (missing, unreadable, not the expected one): that is the unit's
    status. `h5py` is the h5py module (handed in, so that the caller imports it once). For a file that exists, the
    result also carries its size on disk (size_bytes), so that summarize() needs no file-system access of its own.
    """
    path = unit["output"]
    kind = unit["kind"]
    if not os.path.exists(path):
        if not unit["required"]:
            return UnitResult(unit, STATUS_ABSENT, ABSENT_MESSAGE.get(kind, "optional"))
        return UnitResult(unit, STATUS_MISSING, "the file does not exist", failed=True)
    result = _check_contents(unit, manifest, h5py, path)
    # The size is read after _check_contents() has closed the file (as production_data.record() does): the size of the
    # file as it is on disk. os.stat() follows a symbolic link, so a linked file counts with the size of its target.
    try:
        result.size_bytes = os.stat(path).st_size
    except OSError:
        pass  # deleted or unreadable since the check opened it: the summary then shows no size, nothing else changes
    return result


def _check_contents(unit: dict, manifest: dict, h5py, path: str) -> UnitResult:
    """Check the contents of the HDF5 file at `path`, which exists, against `unit` of `manifest`; return its
    UnitResult (without size_bytes, which check_unit() adds). Never raises for a problem of the file itself."""
    kind = unit["kind"]

    def invalid(message: str) -> UnitResult:
        """The file is there, but it is not the one the unit expects."""
        return UnitResult(unit, STATUS_INVALID, message, failed=True)

    try:
        with h5py.File(path, "r") as handle:
            attrs = handle.attrs
            version = attrs.get("layout_version")
            if version is None:
                # A file of the earlier conversion has converter_version instead: quda_laph reads and completes such
                # files (same layout), and writes layout_version when it writes them again.
                version = attrs.get("converter_version")
            expected_version = EXPECTED_LAYOUT_VERSION[kind]
            if version is None or int(version) != expected_version:
                return invalid(f"layout_version is {version}, a {kind} file has {expected_version}")
            dataset_name = DATASET_NAME[kind]
            if dataset_name not in handle:
                return invalid(f"it has no data set {dataset_name}")
            shape = tuple(int(n) for n in handle[dataset_name].shape)
            expected_shape = h5_manifest.output_shape(unit, manifest)
            if shape != tuple(expected_shape):
                return invalid(f"the data set {dataset_name} has the shape {shape}, expected {tuple(expected_shape)}")
            # The attributes that say whose file it is: the ensemble and config, and the times of the unit.
            expected_attrs = {"ensemble": str(manifest["ensemble"]), "cfg": str(manifest["cfg"])}
            if kind in (KIND_PERAMBULATORS, KIND_GEN_PERAMBULATORS):
                expected_attrs["src_time"] = str(unit["tsrc"])
            if kind == KIND_GEN_PERAMBULATORS:
                expected_attrs["snk_time"] = str(unit["tsnk"])
                expected_attrs["max_momentum_squared"] = str(h5_manifest.unit_max_momentum_squared(unit))
            for name, expected in expected_attrs.items():
                got = attrs.get(name)
                if got is None or _text(got) != expected:
                    return invalid(f"its attribute {name} is {None if got is None else _text(got)!r}, expected "
                                   f"{expected!r}")  # fmt: skip
            if kind == KIND_GEN_PERAMBULATORS:
                ins_times = [int(t) for t in handle["ins_times"][()]] if "ins_times" in handle else None
                if ins_times != list(unit["ins_times"]):
                    return invalid(f"its insertion times (data set ins_times) are {ins_times}, expected "
                                   f"{list(unit['ins_times'])}")  # fmt: skip
                gammas = [_text(g) for g in handle["gamma_names"][()]] if "gamma_names" in handle else None
                if gammas != list(unit["gammas"]):
                    return invalid(f"its Dirac matrices (data set gamma_names) are {gammas}, expected "
                                   f"{list(unit['gammas'])}")  # fmt: skip
            complete = attrs.get("complete")
            missing = attrs.get("n_missing_records")
            expected_records = attrs.get("n_expected_records")
    except Exception as err:  # noqa: BLE001 - a damaged or foreign file is the unit's status, not a crash
        return invalid(f"cannot read it: {type(err).__name__}: {err}")

    if complete is None:
        return invalid("it has no attribute complete (not a file of quda_laph's HDF5 output?)")
    if bool(complete):
        return UnitResult(unit, STATUS_OK)
    detail = f"{missing} of {expected_records} records missing (NaN in the file)"
    if manifest.get("testing_mode"):
        # A subset is what testing mode computes: reported, not a failure.
        return UnitResult(unit, STATUS_INCOMPLETE, detail + " - testing mode")
    return UnitResult(unit, STATUS_INCOMPLETE, detail + " - rerun the job to complete it", failed=True)


def _status_text(result: UnitResult) -> str:
    """The status column of a summary line: "ok", "absent", "incomplete" or "FAILED" (upper case for a failure)."""
    return "FAILED" if result.failed else result.status


def _data_text(results: list) -> str:
    """The text of the summary's "Data       :" line: the total size of the files of `results` that have a size (those
    that exist), their number and, in parentheses, the size per kind in the order of h5_manifest.KINDS, e.g.
    "4.49 GB in 2 file(s) (eigenvectors 3.22 GB, perambulators 1.27 GB)". "0 B in 0 file(s)" when no file exists."""
    sized = [result for result in results if result.size_bytes is not None]
    total = sum(result.size_bytes for result in sized)
    text = f"{devel_data.format_size(total)} in {len(sized)} file(s)"
    per_kind = {}
    for result in sized:
        per_kind[result.unit["kind"]] = per_kind.get(result.unit["kind"], 0) + result.size_bytes
    # A kind the manifest does not know (none today) would come after those of KINDS, not be dropped.
    kinds = [kind for kind in h5_manifest.KINDS if kind in per_kind]
    kinds += sorted(kind for kind in per_kind if kind not in h5_manifest.KINDS)
    if kinds:
        text += " (" + ", ".join(f"{kind} {devel_data.format_size(per_kind[kind])}" for kind in kinds) + ")"
    return text


def summarize(manifest_path: str, results: list, production: str = "", solves: str = "") -> str:
    """Return the summary of a check: a block of lines for stdout and the job's run log.

    It starts with a blank line and "--- H5 check (wiki/HDF5-files.md) ---", then "Manifest   :" (read by
    analyze_perambulators.py --jobid), the counts, and one line per file: its status, its label, its size on disk
    (right-aligned, blank for a file that does not exist), its path and, if any, " - " and the message. Then
    "Data       :", the total size of the files that exist and the size per kind (in the order of h5_manifest.KINDS),
    e.g. "Data       : 4.49 GB in 2 file(s) (eigenvectors 3.22 GB, perambulators 1.27 GB)"; for a job that solves the
    "Solves     :" line of its quda_laph log (`solves`, from job_solves()); for a production job the "Production :"
    line of the record (`production`); and last the "Status     :" of the whole check, which judges the files only. The
    sizes come from the results (UnitResult.size_bytes); this function reads no file.
    """
    failed = [result for result in results if result.failed]
    counts = {}
    for result in results:
        counts[_status_text(result)] = counts.get(_status_text(result), 0) + 1
    order = ("ok", "incomplete", "absent", "FAILED")
    lines = [
        "",
        "--- H5 check (wiki/HDF5-files.md) ---",
        f"Manifest   : {manifest_path}",
        "Files      : " + ", ".join(f"{counts[name]} {name}" for name in order if name in counts),
    ]
    width = max((len(h5_manifest.unit_label(result.unit)) for result in results), default=0)
    # The size column: "" for a file without a size (it does not exist), so that the paths stay aligned; as wide as
    # the widest size shown.
    sizes = ["" if r.size_bytes is None else devel_data.format_size(r.size_bytes) for r in results]
    size_width = max((len(size) for size in sizes), default=0)
    for result, size in zip(results, sizes):
        label = h5_manifest.unit_label(result.unit) + ("" if result.unit["required"] else " (optional)")
        line = f"  {_status_text(result):<10} {label:<{width + 11}} {size:>{size_width}}  {result.unit['output']}"
        if result.message:
            line += f" - {result.message}"
        lines.append(line)
    lines.append("Data       : " + _data_text(results))
    if solves:
        lines.append(f"Solves     : {solves}")
    if production:
        lines.append(f"Production : {production}")
    lines.append("Status     : " + (f"FAILED ({len(failed)} file(s))" if failed else "ok"))
    return "\n".join(lines) + "\n"


def append_to_run_log(run_log: Optional[str], text: str) -> None:
    """Append `text` to the job's run log, if one is given. A run log that cannot be written is only reported on
    stderr: the check's own outcome does not depend on it."""
    if not run_log:
        return
    try:
        with open(run_log, "a") as handle:
            handle.write(text)
    except OSError as err:
        print(f"Warning: could not append the summary to the run log {run_log}: {err}", file=sys.stderr)


def _written_by_this_job(paths: list, h5py) -> list:
    """Return the files of `paths` that this SLURM job wrote: their attribute slurm_job_id is $SLURM_JOB_ID.

    quda_laph writes the job id into every file it writes (from SLURM_JOB_ID). A file of another job (an eigenvector
    file computed earlier, say) or a check outside SLURM gives none, so those files are recorded as "existing".
    """
    job_id = os.environ.get("SLURM_JOB_ID", "")
    if not job_id:
        return []
    written = []
    for path in paths:
        try:
            with h5py.File(path, "r") as handle:
                if _text(handle.attrs.get("slurm_job_id", "")) == job_id:
                    written.append(path)
        except Exception:  # noqa: BLE001 - production_data.record() reports an unreadable file itself
            continue
    return written


def record_results(log: str, results: list, h5py) -> str:
    """Record the files of the checked units that are in order (status ok) in the production log `log`; return the
    "Production :" text of the summary. Errors of the log (locked too long, another format) are part of that text:
    recording never changes the exit status of the check."""
    items = [(r.unit["output"], r.unit["kind"], DATASET_NAME[r.unit["kind"]]) for r in results if r.status == STATUS_OK]
    if not items:
        return f"nothing to record in {log} (no file in order)"
    written = _written_by_this_job([path for path, _, _ in items], h5py)
    try:
        return production_data.record(log, items, h5py, written=written).summary()
    except (OSError, ValueError) as err:
        return f"NOT recorded in {log}: {err}"


def job_solves(manifest: dict) -> Tuple[str, Optional[solver_log.SolveScan]]:
    """Return the text of the summary's "Solves     :" line for the job of `manifest`, and the scan behind it.

    ("", None) for a job that solves nothing: no unit of h5_manifest.COMPUTED_KINDS (an eigvecs job), so no line. The
    log is the manifest's quda_laph_log, which every manifest of MANIFEST_VERSION names, so jobs generated before this
    scan existed, and still in the queue, get it too. A log that cannot be read gives "not checked - <why>" and None:
    the scan never fails the check.
    """
    if not any(unit.get("kind") in h5_manifest.COMPUTED_KINDS for unit in manifest["units"]):
        return "", None
    log = manifest.get("quda_laph_log")
    if not log:
        return "not checked - the manifest names no quda_laph log", None
    try:
        scan = solver_log.scan(log)
    except solver_log.SolverLogError as err:
        return f"not checked - {err}", None
    return scan.summary(), scan


def run(manifest_path: str, run_log: Optional[str] = None) -> int:
    """Check every unit of the manifest at `manifest_path`, print the summary and append it to `run_log`; record the
    files of a production job when every unit is in order. Return the exit code (see the module docstring).

    The summary also has the "Solves     :" line of job_solves(); solves above the requested tolerance are repeated
    as a warning on stderr (SLURM's output file), and change neither the record nor the exit code."""
    try:
        manifest = load_manifest(manifest_path)
        h5py = _import_h5py()
    except CheckError as err:
        text = f"\n--- H5 check (wiki/HDF5-files.md) ---\nStatus     : FAILED - {err}\n"
        print(text, end="", file=sys.stderr, flush=True)
        append_to_run_log(run_log, text)
        return EXIT_ERROR
    results = [check_unit(unit, manifest, h5py) for unit in manifest["units"]]
    failed = any(result.failed for result in results)
    production = ""
    log = manifest.get("production_log")
    if log:
        production = (f"not recorded in {log}: some files are not in order (`check_h5_files.py record` records the "
                      "good ones)") if failed else record_results(log, results, h5py)  # fmt: skip
    solves, scan = job_solves(manifest)
    text = summarize(os.path.abspath(manifest_path), results, production, solves)
    print(text, end="", flush=True)
    append_to_run_log(run_log, text)
    if scan is not None and scan.above:
        print(
            f"Warning: {scan.above} of {scan.solves} solves in the quda_laph log {scan.path} ended above the requested "
            f"tolerance - see the H5 check block of the run log and {solver_log.WIKI_SECTION}",
            file=sys.stderr,
        )
    return EXIT_UNITS_FAILED if failed else EXIT_OK


def record_manifest(manifest_path: str, production_log: Optional[str] = None) -> int:
    """Record the files of the manifest at `manifest_path` that are in order in the production log, checking them but
    writing no run log: `check_h5_files.py record`. The log is `production_log` if given, else the manifest's own
    (only a production job's manifest has one). Prints the "Production :" text. Returns EXIT_OK when the record was
    written (or had nothing to add), EXIT_UNITS_FAILED when some files are not in order (the good ones are recorded all
    the same) and EXIT_ERROR when nothing could be done."""
    try:
        manifest = load_manifest(manifest_path)
        h5py = _import_h5py()
    except CheckError as err:
        print(f"Error: {err}", file=sys.stderr)
        return EXIT_ERROR
    log = production_log or manifest.get("production_log")
    if not log:
        print(
            f"Error: {manifest_path} names no production log (not a production job): give one with --production-log",
            file=sys.stderr,
        )
        return EXIT_ERROR
    results = [check_unit(unit, manifest, h5py) for unit in manifest["units"]]
    text = record_results(log, results, h5py)
    print(f"Production : {text}")
    if text.startswith("NOT recorded"):
        return EXIT_ERROR
    return EXIT_UNITS_FAILED if any(result.failed for result in results) else EXIT_OK


# =================================================================================================================
# The solves of quda_laph logs, on request
# =================================================================================================================


def _logs_of_manifests(manifests: list) -> Tuple[list, int]:
    """Return the quda_laph logs that the manifests `manifests` name, and the number of manifests that could not be
    read (or name no log).

    Any version of manifest is read (load_manifest() reads only the current one): every version names the job's
    quda_laph log (quda_laph_log). A manifest that cannot be read is reported on stderr.
    """
    logs, unreadable = [], 0
    for path in manifests:
        try:
            with open(path) as handle:
                log = json.load(handle)["quda_laph_log"]
        except (OSError, ValueError, TypeError, KeyError) as err:
            print(f"Error: cannot read the quda_laph log of the manifest {path} ({err})", file=sys.stderr)
            unreadable += 1
            continue
        logs.append(log)
    return logs, unreadable


def _logs_of_production_runs(log: str) -> Optional[list]:
    """Return the quda_laph logs of the production runs in production_runs.csv `log` whose data is merged or waits to
    be (SCANNED_RUN_STATES) and that solve (SOLVING_JOB_TYPES); None if the record cannot be read (said on stderr).

    The current state of a run is its last row (production_runs.latest()). A failed run is left out: its data is
    computed again, and production_runs.py clean deletes its log.
    """
    try:
        state = production_runs.latest(production_runs.read_log(log))
    except production_runs.ProductionRunsError as err:
        print(f"Error: cannot read the record of production runs {log}: {err}", file=sys.stderr)
        return None
    runs = [row for row in state.values()
            if row["status"] in SCANNED_RUN_STATES and row["job_type"] in SOLVING_JOB_TYPES]  # fmt: skip
    print(f"Production : {len(runs)} run(s) of {' or '.join(SOLVING_JOB_TYPES)} jobs that succeeded or are merged, "
          f"in {log}")  # fmt: skip
    for row in runs:
        if not row["quda_laph_log"]:  # the submit script records every job file: a row cut short, or edited by hand
            print(f"Warning: the production run {row['slurm_job_id']} ({row['job_name']}) names no quda_laph log",
                  file=sys.stderr)  # fmt: skip
    return [row["quda_laph_log"] for row in runs if row["quda_laph_log"]]


def solve_report(manifests=(), logs=(), production_runs_log: Optional[str] = None) -> int:
    """Scan quda_laph logs for solves above the requested tolerance and print what each says: `check_h5_files.py
    solves`. Return its exit code (see the module docstring).

    The logs are those given (`logs`), those that the manifests `manifests` name, and, with `production_runs_log`
    (quda-laph-run/production_runs.csv), those of every production run that succeeded or is merged. Each log is read
    once (a rerun of the same generation writes the same log). For each one, its path and, below it, the
    "Solves     :" line of the HDF5 check (solver_log.SolveScan.summary()); last a "Logs       :" line with the counts:
    the logs, those with solves above the tolerance, and the logs or manifests that could not be read. Only the
    standard library is needed, so any python3 runs it, on a login node too.
    """
    paths, unreadable = _logs_of_manifests(list(manifests))
    paths = list(logs) + paths
    if production_runs_log:
        found = _logs_of_production_runs(production_runs_log)
        if found is None:
            return EXIT_ERROR
        paths += found
    # dict.fromkeys keeps the first occurrence of each path, in order: a list without repetitions.
    unique = list(dict.fromkeys(os.path.normpath(str(path)) for path in paths))
    if not unique:
        # Nothing named, every manifest unreadable (said above), or no production run to read.
        print("Error: no quda_laph log to read", file=sys.stderr)
        return EXIT_ERROR
    with_above = 0
    for path in unique:
        try:
            scan = solver_log.scan(path)
        except solver_log.SolverLogError as err:
            print(f"{path}\n  Solves     : not checked - {err}")
            unreadable += 1
            continue
        if scan.above:
            with_above += 1
        print(f"{path}\n  Solves     : {scan.summary()}")
    print(f"Logs       : {len(unique)}, {with_above} with solves above the requested tolerance, "
          f"{unreadable} not readable")  # fmt: skip
    if with_above:
        return EXIT_SOLVES_ABOVE
    return EXIT_ERROR if unreadable else EXIT_OK

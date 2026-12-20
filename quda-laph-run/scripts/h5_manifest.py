"""The manifest of a job's HDF5 files: which files quda_laph writes, and what the check at the end of the job expects.

quda_laph (commit 3710ed8 or later of the fork) writes all its output in HDF5 (wiki/HDF5-files.md). At the end of
every job, the job script runs quda-laph-run/check_h5_files.py (scripts/h5_check.py), which
checks those files: that each exists, has the expected layout, and is complete. Which files a job writes is decided
HERE, at generation time, from the resolved job, and written into the job script as a small JSON document - the
manifest - so that the check needs neither the yaml nor pyyaml on the compute node, and a job is always checked
against exactly what it was generated to compute. The perambulator analysis (analyze_perambulators.py) finds the
job's perambulator files in the same manifest.

A manifest is a JSON object:

    manifest_version   MANIFEST_VERSION (readers accept the versions of READABLE_MANIFEST_VERSIONS)
    job_name           e.g. "perams_cfg2000"; job_type "eigvecs", "perams" or "gen_perams"
    ensemble, cfg      ensemble.name and the config number
    lattice_extents    [X, Y, Z, T];  nev  the number of LapH eigenvectors
    cpu_precision      ensemble.cpu_precision: the precision of the smeared gauge field and the eigenvectors
    testing_mode       the yaml's testing_mode: only then may a (generalized) perambulator file be incomplete
    quda_laph_log      the job's quda_laph log (paths.quda_laph_log_file)
    run_dir            the job's run directory, against which relative paths were made absolute
    production_log     only in the manifest of a production job (paths.production true): the absolute path of
                       quda-laph-run/production_data.csv, where the check records the job's HDF5 files
                       (scripts/production_data.py)
    units              the HDF5 files, one "unit" each (below)

and every unit is an object with

    kind       "smeared_gauge_field", "eigenvectors", "eigenvalues", "perambulators" or "gen_perambulators" (KINDS)
    output     the absolute path of the HDF5 file, as quda_laph names it (path_policy.h5_file_name(): {tsrc}/{tsnk}
               replaced or "_tsrc<t>"... appended, ".h5" appended unless the name ends in .h5/.hdf5)
    required   false for a file that may legitimately be missing, which is then "absent", not an error: a
               perambulator source time that a gen_perams job writes only if it inverts the sink leg (its
               sink_time), and the eigenvalues (quda_laph writes them only when it runs the eigensolve, which it
               skips when the eigenvector file exists already)
    tsrc       perambulators and gen_perambulators: the source time
    tsnk       gen_perambulators: the sink time
    ins_times  gen_perambulators: the insertion times, sorted - the dataset ins_times of the file
    gammas     gen_perambulators: the canonical names of the inserted Dirac matrices, in gamma-index order (the
               dataset gamma_names of the file)
    max_momentum_squared
               gen_perambulators: q^2max, the task's insertion_momentum_squared_max (<InsertionMomentumSquaredMax>;
               0 when the yaml leaves it out). The momenta themselves are not listed: they follow from it
               (insertion_momentum_list(), unit_momenta())

The units of a job:
  - if it runs the smearing (path_policy.runs_smearing(): every eigvecs job, and a perams or gen_perams job unless
    its run_smearing is false):
      - smeared_gauge_field: one, the job's smeared_gauge_file_name - only if the yaml names it (left out, quda_laph
        keeps the field in memory and writes no file);
      - eigenvectors: one, the job's smeared_quark_file_stub (ONE file, holding their eigenvalues too);
      - eigenvalues: one, the job's laph_eigenvalues_file_name, not required (see `required`);
    a job without the smearing only reads the eigenvector file, which is not a unit of its own: the check covers what
    a job writes;
  - perams: one perambulator unit per source_time of its computations, from the task's file_list;
  - gen_perams: per computation, one generalized-perambulator unit for (source_time, sink_time) from the task's
    file_list, and two perambulator units from its perambulator_file_list: source_time (required) and sink_time
    (optional, see `required`).
Units of the same file (two computations of the same pair, two tasks of the same source time) are merged: a unit is
required if any of its listings is. A generalized pair listed with two different lists of Dirac matrices, two
different q^2max or two different sets of insertion times is an error: quda_laph writes them into the file (its
header and its datasets ins_times and gamma_names) and refuses to open a file that has others. So is one file
named by units of two different kinds.

The manifests of earlier versions (1 to 3) described the HDF5 conversion of quda_laph's earlier binary files
(workspace commit 6816368 and before). Their units have an "output" and a "kind" too, so the perambulator analysis
still finds the files of jobs of that time; the check reads version 4 only.

This module needs no third-party package at import time (generate_jobs.py, the check and the analysis import it);
the helpers of scripts/schema.py it uses are imported inside build_manifest(), which only generate_jobs.py calls.
"""

import json
import math
import os

# Optional[X]: an X or None, for the type annotations (X | None needs Python 3.10; the job tools support 3.9).
from typing import Optional

from . import path_policy

# The version of the manifest format that build_manifest() writes. Readers refuse a manifest of a version they
# cannot read rather than misreading it.
#   1  the HDF5 conversion of binary files: units of kind eigenvectors, perambulators and gen_perambulators
#   2  also units of kind eigenvalues (the LapH eigenvalue file of quda_laph commit 54bb727 or later)
#   3  gen_perambulators units also have max_momentum_squared (the momenta of the current, quda_laph commit 5bec64d)
#   4  the HDF5 files that quda_laph writes itself (commit 3710ed8 or later): units name the expected files (no
#      binary stub any more), the kind smeared_gauge_field is new, and the manifest has testing_mode. The check
#      (scripts/h5_check.py) reads this version only: the files of an older manifest are those of the conversion.
MANIFEST_VERSION = 4

# The manifest versions that the readers of the units' "kind" and "output" - the perambulator analysis - accept:
# every version names its HDF5 files in the same keys, so the analysis also reads the manifest of a job of the time of
# the conversion.
READABLE_MANIFEST_VERSIONS = (1, 2, 3, 4)

# The kinds of unit, in the order in which they are listed and checked.
KIND_SMEARED_GAUGE_FIELD = "smeared_gauge_field"
KIND_EIGENVECTORS = "eigenvectors"
KIND_EIGENVALUES = "eigenvalues"
KIND_PERAMBULATORS = "perambulators"
KIND_GEN_PERAMBULATORS = "gen_perambulators"
KINDS = (KIND_SMEARED_GAUGE_FIELD, KIND_EIGENVECTORS, KIND_EIGENVALUES, KIND_PERAMBULATORS, KIND_GEN_PERAMBULATORS)

# Spin components of the (generalized) perambulators: always 4 in this pipeline (the templates never ask quda_laph
# for <UpperSpinComponentsOnly/>).
NSPIN = 4

# The number of directions mu of the gauge links (x, y, z, t): the first axis of the smeared gauge field.
NDIM = 4


class H5ManifestError(ValueError):
    """The HDF5 files of a job cannot be described consistently. One-line message."""


def unit_label(unit: dict) -> str:
    """A short description of a unit for messages.

    E.g. "perambulators tsrc 12", "gen_perambulators tsrc 0 tsnk 12", "eigenvalues".
    """
    if unit["kind"] == KIND_PERAMBULATORS:
        return f"perambulators tsrc {unit['tsrc']}"
    if unit["kind"] == KIND_GEN_PERAMBULATORS:
        return f"gen_perambulators tsrc {unit['tsrc']} tsnk {unit['tsnk']}"
    return unit["kind"]


def insertion_momentum_list(max_momentum_squared: int) -> list:
    """Return the momenta of the current for q^2max = `max_momentum_squared`, in quda_laph's order.

    Since quda_laph commit 5bec64d, LAPH_GENER_PERAMBULATORS projects the inserted current onto every integer
    three-momentum n = (nx, ny, nz) with nx^2 + ny^2 + nz^2 <= q^2max (the momentum is q = 2 pi n / L, the phase
    exp(-i q.x)), and stores all of them in each record, momentum index iq first. This is a port of quda_laph's
    insertionMomentumList() (source/tier5_handlers/gen_perambulator_kernels.cc): every n of the cube [-nmax, nmax]^3,
    nmax = floor(sqrt(q^2max)), inside the sphere n^2 <= q^2max, sorted by n^2 and then lexicographically by
    (nx, ny, nz) with signed components (Momentum::operator<). So iq = 0 is always (0, 0, 0), and q^2max = 1 gives
    (0,0,0), (-1,0,0), (0,-1,0), (0,0,-1), (0,0,1), (0,1,0), (1,0,0). The number of momenta N_q is 1, 7, 19, 27, 33,
    57, 81 for q^2max = 0, 1, ..., 6.

    Each momentum is a list [nx, ny, nz] (not a tuple), so that the result survives a JSON round trip unchanged. The
    aliasing check of quda_laph (2 nmax < L in each direction) needs the lattice and is done by scripts/schema.py.
    Raises ValueError for anything but an integer >= 0 (a bool is refused too, although Python counts it as an int).
    """
    if isinstance(max_momentum_squared, bool) or not isinstance(max_momentum_squared, int) or max_momentum_squared < 0:
        raise ValueError(f"the maximum momentum squared must be an integer >= 0, got {max_momentum_squared!r}")
    nmax = math.isqrt(max_momentum_squared)  # the largest integer n with n * n <= q^2max (exact, no floating point)
    components = range(-nmax, nmax + 1)
    momenta = [
        [nx, ny, nz]
        for nx in components
        for ny in components
        for nz in components
        if nx * nx + ny * ny + nz * nz <= max_momentum_squared
    ]
    # sort() with a key: by n^2 first, then by the components themselves (Python compares the tuple element by
    # element, which is exactly the lexicographic order of quda_laph's Momentum::operator<).
    momenta.sort(key=lambda n: (n[0] * n[0] + n[1] * n[1] + n[2] * n[2], n[0], n[1], n[2]))
    return momenta


def unit_max_momentum_squared(unit: dict) -> int:
    """Return q^2max of a generalized-perambulator unit: its max_momentum_squared, or 0 for a unit of a manifest of
    version 1 or 2, which has no such key (zero momentum only, all that quda_laph computed before commit 5bec64d)."""
    return unit.get("max_momentum_squared", 0)


def unit_momenta(unit: dict) -> list:
    """Return the momenta of the current of a generalized-perambulator unit, as [nx, ny, nz] lists in quda_laph's
    order (insertion_momentum_list()): the i_q axis of its HDF5 data set and its data set "momenta"."""
    return insertion_momentum_list(unit_max_momentum_squared(unit))


def output_shape(unit: dict, manifest: dict) -> tuple:
    """Return the shape of the main data set of a unit's HDF5 file (see wiki/HDF5-files.md#the-files).

    smeared_gauge_field (4, T, Z, Y, X, 3, 3)                  [mu, t, z, y, x, row, col]
    eigenvectors       (T, Nev, Z, Y, X, 3)                    [t, n, z, y, x, color]
    eigenvalues        (T, Nev)                                [t, n]
    perambulators      (T, Nev, Nev, 4, 4)                     [t_snk, n_snk, k_src, s_snk, s_src]
    gen_perambulators  (n_gamma, N_q, n_t, Nev, Nev, 4, 4)     [g, i_q, i_t, n_snk, k_src, s_snk, s_src]

    These are the shapes of LaphH5Layout in quda_laph's tier3_io/laph_h5_layout.h. The eigenvalues have the two leading
    axes of the eigenvectors: eigenvalues[t, n] is the eigenvalue of the eigenvector eigvecs[t, n]. Both kinds of
    perambulator end in the same axes (times, Nev, Nev, 4, 4): the Dirac matrix and the momentum of the current of a
    generalized perambulator come first, so that gen[g, i_q] has the shape of a perambulator (with the n_t insertion
    times in place of the T sink times) - see wiki/HDF5-files.md#paths-and-axes. The N_q momenta (unit_momenta()) are
    all in one file, not in its path: they cost no inversion of their own (quda_laph applies the phase in the
    contraction and writes all of them into each record), so by the rule of the production layout
    (scripts/path_policy.py) they are an axis of the file.
    """
    nx, ny, nz, nt = manifest["lattice_extents"]
    nev = manifest["nev"]
    if unit["kind"] == KIND_SMEARED_GAUGE_FIELD:
        return (NDIM, nt, nz, ny, nx, 3, 3)
    if unit["kind"] == KIND_EIGENVECTORS:
        return (nt, nev, nz, ny, nx, 3)
    if unit["kind"] == KIND_EIGENVALUES:
        return (nt, nev)
    if unit["kind"] == KIND_PERAMBULATORS:
        return (nt, nev, nev, NSPIN, NSPIN)
    return (len(unit["gammas"]), len(unit_momenta(unit)), len(unit["ins_times"]), nev, nev, NSPIN, NSPIN)


def output_bytes(unit: dict, manifest: dict) -> int:
    """Return the size of a unit's main data set in bytes: complex128 (16 bytes per number), except for the smeared
    gauge field and the eigenvectors of a single-precision ensemble (complex64, 8 bytes), which quda_laph writes in
    the host precision of the run, and for the eigenvalues, which are real: float64 (8 bytes), whatever the
    precision."""
    count = 1
    for extent in output_shape(unit, manifest):
        count *= extent
    if unit["kind"] == KIND_EIGENVALUES:
        return count * 8
    lattice_field = unit["kind"] in (KIND_SMEARED_GAUGE_FIELD, KIND_EIGENVECTORS)
    single = lattice_field and manifest.get("cpu_precision") == "single"
    return count * (8 if single else 16)


def _absolute(path: str, run_dir: str) -> str:
    """Return `path` absolute and normalized: as it is if absolute, else relative to the job's run directory."""
    return os.path.normpath(path if os.path.isabs(path) else os.path.join(run_dir, path))


def build_manifest(resolved, name: str, run_dir, *, production_log: Optional[str] = None) -> dict:
    """Return the manifest of one job's HDF5 files, or None if the job is not checked.

    Args:
        resolved: path_policy.resolve_job()'s result for the job: its filled-in config and job (paths with every
            placeholder filled in, except {tsrc} and {tsnk}, which quda_laph fills in) and its job files (for the
            quda_laph log).
        name: the job's resolved name, e.g. "perams_cfg2000".
        run_dir: the job's run directory (its working directory): relative paths are made absolute against it.
        production_log: (keyword-only) the log of production files, quda-laph-run/production_data.csv
            (production_data.log_path()). It becomes the manifest's "production_log" only if the yaml's
            paths.production is true: then the check records the job's HDF5 files there. None: no record.

    None is returned when the job's type is not checked (path_policy.H5_CHECKED_JOB_TYPES: today every type). Raises
    H5ManifestError if one file would be written as two different kinds, or one generalized-perambulator pair is
    listed with two different lists of Dirac matrices, q^2max or sets of insertion times (see merge()). Only for a
    yaml that passed schema.validate_config().
    """
    # Imported here, not at the top: scripts/schema.py needs pyyaml, which the check on the compute nodes does not
    # have (and does not need: it only uses the constants of this module).
    from . import schema

    config, job = resolved.config, resolved.job
    if job["type"] not in path_policy.H5_CHECKED_JOB_TYPES:
        return None
    run_dir = os.path.abspath(str(run_dir))
    ensemble = config["ensemble"]

    def file_of(path: str, **times) -> str:
        """Return the absolute HDF5 file that quda_laph writes for the yaml's (filled-in) file name or stub `path`,
        with its `times` (tsrc, tsnk): path_policy.h5_file_name(), relative to the run directory if relative."""
        return _absolute(path_policy.h5_file_name(path, **times), run_dir)

    units = {}  # output -> unit; dict keeps the first listing's order, sorted at the end

    def add(unit: dict) -> None:
        """Add `unit` to `units`, or merge it into the unit already listed for the same file.

        Merged: required if either listing is. Raises H5ManifestError if the two listings name the file as two
        different kinds, or, for a generalized-perambulator pair, differ in their Dirac matrices, their q^2max or
        their insertion times: quda_laph writes all three into the file, and refuses to open a file that has others
        ("... cannot be used: ...") - so one file can never hold both.
        """
        known = units.get(unit["output"])
        if known is None:
            units[unit["output"]] = unit
            return
        if known["kind"] != unit["kind"]:
            raise H5ManifestError(
                f"{name}: the file {unit['output']} would be written both as {unit_label(known)} and as "
                f"{unit_label(unit)} - give the two file lists different stubs"
            )
        known["required"] = known["required"] or unit["required"]
        if unit["kind"] == KIND_GEN_PERAMBULATORS:
            for key, what in GEN_FILE_KEYS:
                if known[key] != unit[key]:
                    raise H5ManifestError(
                        f"{name}: the generalized perambulators {unit['tsrc']} -> {unit['tsnk']} of the file "
                        f"{unit['output']} are computed with two different {what} ({known[key]} and {unit[key]}); "
                        "quda_laph cannot write both into one file - give the second computation its own stub"
                    )

    if path_policy.runs_smearing(job):
        # The smeared gauge field, only if the yaml names a file for it (path_policy.FieldSpec.may_be_absent).
        if "smeared_gauge_file_name" in job:
            add({"kind": KIND_SMEARED_GAUGE_FIELD, "output": file_of(job["smeared_gauge_file_name"]), "required": True})
        add({"kind": KIND_EIGENVECTORS, "output": file_of(job["smeared_quark_file_stub"]), "required": True})
        # The LapH eigenvalues (resolve_job() has filled in the default of a left-out key). Not required: quda_laph
        # writes the file only when it runs the eigensolve, which it skips when the eigenvector file exists already
        # (e.g. computed by an earlier job) - the check then reports the unit "absent" instead of failing the job.
        add({"kind": KIND_EIGENVALUES, "output": file_of(job["laph_eigenvalues_file_name"]), "required": False})
    if job["type"] == "perams":
        for task in job["perambulator_tasks"]:
            stub = task["file_list"]["file_name_stub"]
            for computation in task["computation_set"]["computations"]:
                tsrc = computation["source_time"]
                add({"kind": KIND_PERAMBULATORS, "tsrc": tsrc, "output": file_of(stub, tsrc=tsrc), "required": True})
    elif job["type"] == "gen_perams":
        for task in job["gen_perambulator_tasks"]:
            gen_stub = task["file_list"]["file_name_stub"]
            peram_stub = task["perambulator_file_list"]["file_name_stub"]
            gammas = schema.insertion_gamma_names(task["computation_set"])
            # q^2max of the task (0 when the yaml leaves the key out, as quda_laph does): the momenta axis.
            max_momentum_squared = schema.insertion_momentum_squared_max(task["computation_set"])
            for computation in task["computation_set"]["computations"]:
                tsrc, tsnk = computation["source_time"], computation["sink_time"]
                add({
                    "kind": KIND_GEN_PERAMBULATORS,
                    "tsrc": tsrc,
                    "tsnk": tsnk,
                    "output": file_of(gen_stub, tsrc=tsrc, tsnk=tsnk),
                    "required": True,
                    "ins_times": sorted(schema.insertion_times_of(computation)),
                    "gammas": list(gammas),
                    "max_momentum_squared": max_momentum_squared,
                })  # fmt: skip
                # The ordinary perambulators the same inversions give: the source leg (always written) and the
                # sink leg (written only if quda_laph inverts it - see wiki/Generalized-perambulators.md).
                for time, required in ((tsrc, True), (tsnk, False)):
                    add({"kind": KIND_PERAMBULATORS, "tsrc": time, "output": file_of(peram_stub, tsrc=time),
                         "required": required})  # fmt: skip

    ordered = sorted(
        units.values(), key=lambda unit: (KINDS.index(unit["kind"]), unit.get("tsrc", -1), unit.get("tsnk", -1),
                                          unit["output"])  # fmt: skip
    )  # fmt: skip
    manifest = {
        "manifest_version": MANIFEST_VERSION,
        "job_name": name,
        "job_type": job["type"],
        "ensemble": str(ensemble["name"]),
        "cfg": resolved.cfg,
        "lattice_extents": list(ensemble["lattice_extents"]),
        "nev": ensemble["quark_laph_smearing"]["number_laph_eigvecs"],
        "cpu_precision": str(ensemble["cpu_precision"]),
        "testing_mode": schema.testing_mode(config),
        "quda_laph_log": os.path.normpath(resolved.job_files["quda_laph_log_file"]),
        "run_dir": run_dir,
        "units": ordered,
    }
    # A production job records its HDF5 files (scripts/production_data.py); any other job records nothing.
    if production_log and config["paths"]["production"]:
        manifest["production_log"] = os.path.abspath(str(production_log))
    return manifest


# The kinds of file that no two jobs of a batch should write: each perambulator and generalized-perambulator file is
# computed by the job that writes it. The smeared gauge field, the eigenvectors and the eigenvalues of a config are
# meant to be shared - the first job computes them, the others find them on disk and skip the work.
COMPUTED_KINDS = (KIND_PERAMBULATORS, KIND_GEN_PERAMBULATORS)


def shared_outputs(manifests: list) -> list:
    """Return the (generalized) perambulator files that two or more jobs of a batch write.

    Each entry is (output path, [job name, ...]), sorted by path. quda_laph holds such a file in memory while it
    computes it, and writes it whole at every checkpoint (after each source spin). Two jobs that compute the same file
    at the same time therefore each write their own copy over the other's, and the last write wins: in the full
    computation both copies end up complete (only the work is done twice), but in testing mode, where each job may
    compute other records, the records of the other job can be lost (a rerun computes them again). generate_jobs.py
    warns about these files, so that such jobs can be chained or given their own stubs. `manifests` are those of a
    batch (None entries, for jobs without a manifest, are skipped).
    """
    writers = {}  # output -> [job name, ...]
    for manifest in manifests:
        if manifest is None:
            continue
        for unit in manifest["units"]:
            if unit["kind"] in COMPUTED_KINDS:
                jobs = writers.setdefault(unit["output"], [])
                if manifest["job_name"] not in jobs:
                    jobs.append(manifest["job_name"])
    return [(output, jobs) for output, jobs in sorted(writers.items()) if len(jobs) > 1]


# The keys of a generalized-perambulator unit that quda_laph writes into its file (header and datasets): units of one
# file must agree on them.
GEN_FILE_KEYS = (
    ("gammas", "lists of Dirac matrices"),
    ("max_momentum_squared", "insertion_momentum_squared_max"),
    ("ins_times", "sets of insertion times"),
)


def conflicting_outputs(manifests: list) -> list:
    """Return the HDF5 files that two jobs of a batch would write with contents that cannot share one file.

    Each entry is (output path, message). A conflict is one file named by units of two different kinds, or a
    generalized-perambulator file whose units differ in a key of GEN_FILE_KEYS: quda_laph writes those into the file
    and refuses to open a file that has others, so the second job would stop after its queue wait. (Within one job,
    build_manifest() refuses the same; this is the check across the jobs of a batch, which generate_jobs.py makes.)
    `manifests` are those of a batch (None entries are skipped).
    """
    first = {}  # output -> (unit, job name) of its first listing
    conflicts = {}
    for manifest in manifests:
        if manifest is None:
            continue
        for unit in manifest["units"]:
            known = first.setdefault(unit["output"], (unit, manifest["job_name"]))
            known_unit, known_job = known
            if known_unit is unit or unit["output"] in conflicts:
                continue
            if known_unit["kind"] != unit["kind"]:
                conflicts[unit["output"]] = (
                    f"{unit_label(known_unit)} in {known_job}, {unit_label(unit)} in {manifest['job_name']}"
                )
            elif unit["kind"] == KIND_GEN_PERAMBULATORS:
                for key, what in GEN_FILE_KEYS:
                    if known_unit[key] != unit[key]:
                        conflicts[unit["output"]] = (
                            f"two different {what}: {known_unit[key]} in {known_job}, {unit[key]} in "
                            f"{manifest['job_name']}"
                        )
                        break
    return sorted(conflicts.items())


def total_output_bytes(manifests: list) -> tuple:
    """Return (number of HDF5 files, their total size in bytes) of a batch; a file shared by jobs counts once."""
    sizes = {}
    for manifest in manifests:
        if manifest is None:
            continue
        for unit in manifest["units"]:
            sizes[unit["output"]] = output_bytes(unit, manifest)
    return len(sizes), sum(sizes.values())


def to_json(manifest: dict) -> str:
    """Return the manifest as JSON text, as it is embedded in the job script. No trailing newline.

    One key per line, indented by one space per level, keys sorted (so the text depends only on the content); but a
    list of plain values (insertion times, Dirac matrices, lattice extents) stays on one line, so that a job with
    many generalized-perambulator pairs does not get hundreds of lines of single numbers. json.loads() reads it
    back like any JSON.
    """
    return _format_json(manifest, 0)


def _format_json(value, level: int) -> str:
    """Format `value` as JSON for to_json(): mappings and lists of mappings one item per line, the rest inline."""
    inner, outer = " " * (level + 1), " " * level
    if isinstance(value, dict) and value:
        items = [f"{inner}{json.dumps(key)}: {_format_json(value[key], level + 1)}" for key in sorted(value)]
        return "{\n" + ",\n".join(items) + "\n" + outer + "}"
    if isinstance(value, list) and any(isinstance(item, (dict, list)) for item in value):
        items = [inner + _format_json(item, level + 1) for item in value]
        return "[\n" + ",\n".join(items) + "\n" + outer + "]"
    # json.dumps() of a plain value or of a list of plain values: "[0, 1, 2]", "\"text\"", true, 12, ...
    return json.dumps(value)

"""The manifest of a job's HDF5 conversion: which binary files it converts, and into which HDF5 files.

At the end of every perams and gen_perams job (with the yaml's h5_conversion on, the default), the job script runs
quda-laph-run/convert_to_h5.py, which converts the binary files quda_laph just wrote into HDF5 files
(scripts/h5_convert.py, wiki/H5-conversion.md). What to convert is decided HERE, at generation time, from the
resolved job, and written into the job script as a small JSON document - the manifest - so that the converter needs
neither the yaml nor pyyaml on the compute node, and a job always converts exactly what it was generated to compute.

A manifest is a JSON object:

    manifest_version   MANIFEST_VERSION (the converter reads the versions of READABLE_MANIFEST_VERSIONS only)
    job_name           e.g. "perams_cfg2000"; job_type "perams" or "gen_perams"
    ensemble, cfg      ensemble.name and the config number
    lattice_extents    [X, Y, Z, T];  nev  the number of LapH eigenvectors
    cpu_precision      ensemble.cpu_precision (the precision of the eigenvector files)
    quda_laph_log      the job's quda_laph log (paths.quda_laph_log_file): the eigenvalues are read from it
    run_dir            the job's run directory, against which relative stubs were made absolute
    remove_gamma4      true: the HDF5 files hold tau and J themselves, not quda_laph's [tau gamma_4], [J gamma_4]
    production_log     only in the manifest of a production job (paths.production true): the absolute path of
                       quda-laph-run/production_data.csv, where the converter records the HDF5 files it wrote
                       (scripts/production_data.py). Optional, so MANIFEST_VERSION did not change: a manifest without
                       it - any other job, or one generated before the record existed - records nothing
    units              the HDF5 files to write, one "unit" each (below)

and every unit is an object with

    kind       "eigenvectors", "eigenvalues", "perambulators" or "gen_perambulators" (KINDS)
    stub       the absolute file stub of the binary files (smeared_quark_file_stub, a file_list's file_name_stub);
               for the eigenvalues the absolute path of their ONE file itself (laph_eigenvalues_file_name)
    output     the absolute path of the HDF5 file ({tsrc}/{tsnk} filled in)
    required   false for a unit whose input may legitimately be missing, which is then "absent", not an error:
               a perambulator source time that a gen_perams job writes only if it inverts the sink leg (its
               sink_time), and the eigenvalues (quda_laph writes them only when it runs the eigensolve, which it
               skips when the eigenvector files exist already)
    tsrc       perambulators and gen_perambulators: the source time
    tsnk       gen_perambulators: the sink time
    ins_times  gen_perambulators: the insertion times, sorted - the third axis of the HDF5 data set (after the
               Dirac matrices and the momenta)
    gammas     gen_perambulators: the canonical names of the inserted Dirac matrices, in gamma-index order
    max_momentum_squared
               gen_perambulators: q^2max, the task's insertion_momentum_squared_max (<InsertionMomentumSquaredMax>,
               quda_laph commit 5bec64d; 0 when the yaml leaves it out). The momenta themselves are not listed: they
               follow from it (insertion_momentum_list(), unit_momenta()) and would take one line each. A unit of a
               version 1 or 2 manifest has no such key and counts as 0, i.e. zero momentum only - which is exactly
               what quda_laph computed before the momenta existed

The units of a job:
  - eigenvectors: one, from the job's smeared_quark_file_stub (every perams/gen_perams job computes them, or finds
    them on file);
  - eigenvalues: one, from the job's laph_eigenvalues_file_name, not required (see `required`) - but only when the
    installed quda_laph writes them (build_manifest()'s write_eigenvalues: quda_laph commit 54bb727 or later);
  - perams: one perambulator unit per source_time of its computations, from the task's file_list;
  - gen_perams: per computation, one generalized-perambulator unit for (source_time, sink_time) from the task's
    file_list, and two perambulator units from its perambulator_file_list: source_time (required) and sink_time
    (optional, see `required`).
Units that are listed more than once (two computations of the same pair, two tasks of the same source time) are
merged: their insertion times are united, and a unit is required if any of its listings is. A generalized pair listed
with two different lists of Dirac matrices or two different q^2max is an error: quda_laph writes both into the header
of the files, so one file set cannot hold both.

This module needs no third-party package at import time (generate_jobs.py and the converter both import it); the
helpers of scripts/schema.py it uses are imported inside build_manifest(), which only generate_jobs.py calls.
"""

import json
import math
import os

# Optional[X]: an X or None, for the type annotations (X | None needs Python 3.10; the job tools support 3.9).
from typing import Optional

from . import path_policy

# The version of the manifest format that build_manifest() writes. scripts/h5_convert.py refuses a manifest of a
# version it cannot read (READABLE_MANIFEST_VERSIONS) rather than misreading it.
#   1  units of kind eigenvectors, perambulators and gen_perambulators
#   2  also units of kind eigenvalues (the LapH eigenvalue file of quda_laph commit 54bb727 or later). A converter
#      that only knows version 1 refuses such a manifest with a clear message instead of failing on the new kind.
#   3  gen_perambulators units also have max_momentum_squared (the momenta of the current, quda_laph commit
#      5bec64d). A converter that only knows version 2 would read such a unit as zero momentum and fail on the longer
#      records of a q^2max > 0 file: it refuses the manifest instead, with a clear message.
MANIFEST_VERSION = 3

# The manifest versions the converter reads. Each version is a subset of the next: version 1 has no eigenvalue unit,
# and the generalized-perambulator units of versions 1 and 2 have no max_momentum_squared, which then counts as 0
# (unit_momenta()). So a job generated before an update and still waiting in the queue converts as it always did.
READABLE_MANIFEST_VERSIONS = (1, 2, 3)

# The kinds of unit, in the order in which they are listed and converted.
KIND_EIGENVECTORS = "eigenvectors"
KIND_EIGENVALUES = "eigenvalues"
KIND_PERAMBULATORS = "perambulators"
KIND_GEN_PERAMBULATORS = "gen_perambulators"
KINDS = (KIND_EIGENVECTORS, KIND_EIGENVALUES, KIND_PERAMBULATORS, KIND_GEN_PERAMBULATORS)

# The key of `paths` whose (filled-in) value is the HDF5 path of each kind of unit (path_policy.H5_FIELDS).
H5_PATH_KEY = {
    KIND_EIGENVECTORS: "h5_eigenvectors_file",
    KIND_EIGENVALUES: "h5_eigenvalues_file",
    KIND_PERAMBULATORS: "h5_perambulators_file",
    KIND_GEN_PERAMBULATORS: "h5_gen_perambulators_file",
}

# Spin components of the (generalized) perambulators: always 4 in this pipeline (the templates never ask quda_laph
# for <UpperSpinComponentsOnly/>).
NSPIN = 4


class H5ManifestError(ValueError):
    """The HDF5 conversion of a job (or of a batch of jobs) cannot be described consistently. One-line message."""


def unit_label(unit: dict) -> str:
    """A short description of a unit for messages.

    E.g. "perambulators tsrc 12", "gen_perambulators tsrc 0 tsnk 12", "eigenvalues".
    """
    if unit["kind"] == KIND_PERAMBULATORS:
        return f"perambulators tsrc {unit['tsrc']}"
    if unit["kind"] == KIND_GEN_PERAMBULATORS:
        return f"gen_perambulators tsrc {unit['tsrc']} tsnk {unit['tsnk']}"
    if unit["kind"] == KIND_EIGENVALUES:
        return "eigenvalues"
    return "eigenvectors"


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
    """Return the shape of the main data set of a unit's HDF5 file (see wiki/H5-conversion.md#the-hdf5-files).

    eigenvectors       (T, Nev, Z, Y, X, 3)                    [t, n, z, y, x, color]
    eigenvalues        (T, Nev)                                [t, n]
    perambulators      (T, Nev, Nev, 4, 4)                     [t_snk, n_snk, k_src, s_snk, s_src]
    gen_perambulators  (n_gamma, N_q, n_t, Nev, Nev, 4, 4)     [g, i_q, i_t, n_snk, k_src, s_snk, s_src]

    The eigenvalues have the two leading axes of the eigenvectors: eigenvalues[t, n] is the eigenvalue of the
    eigenvector eigvecs[t, n] (quda_laph's binary file stores them the other way round, one record per n holding all
    t; the converter transposes them). Both kinds of perambulator end in the same axes (times, Nev, Nev, 4, 4): the
    Dirac matrix and the momentum of the current of a generalized perambulator come first, so that gen[g, i_q] has the
    shape of a perambulator (with the n_t insertion times in place of the T sink times) - see
    wiki/H5-conversion.md#paths-and-axes. The N_q momenta (unit_momenta()) are all in one file, not in its path: they
    cost no inversion of their own (quda_laph applies the phase in the contraction and writes all of them into each
    record), so by the rule of the production layout (scripts/path_policy.py) they are an axis of the file.
    """
    nx, ny, nz, nt = manifest["lattice_extents"]
    nev = manifest["nev"]
    if unit["kind"] == KIND_EIGENVECTORS:
        return (nt, nev, nz, ny, nx, 3)
    if unit["kind"] == KIND_EIGENVALUES:
        return (nt, nev)
    if unit["kind"] == KIND_PERAMBULATORS:
        return (nt, nev, nev, NSPIN, NSPIN)
    return (len(unit["gammas"]), len(unit_momenta(unit)), len(unit["ins_times"]), nev, nev, NSPIN, NSPIN)


def output_bytes(unit: dict, manifest: dict) -> int:
    """Return the size of a unit's main data set in bytes: complex128 (16 bytes per number), except for the
    eigenvectors of a single-precision ensemble (complex64, 8 bytes), which quda_laph writes in single precision, and
    for the eigenvalues, which are real: float64 (8 bytes), as quda_laph writes them, whatever the precision."""
    count = 1
    for extent in output_shape(unit, manifest):
        count *= extent
    if unit["kind"] == KIND_EIGENVALUES:
        return count * 8
    single = unit["kind"] == KIND_EIGENVECTORS and manifest.get("cpu_precision") == "single"
    return count * (8 if single else 16)


def _absolute(path: str, run_dir: str) -> str:
    """Return `path` absolute and normalized: as it is if absolute, else relative to the job's run directory."""
    return os.path.normpath(path if os.path.isabs(path) else os.path.join(run_dir, path))


def build_manifest(resolved, name: str, run_dir, *, write_eigenvalues: bool = True,
                   production_log: Optional[str] = None) -> dict:  # fmt: skip
    """Return the manifest of one job's HDF5 conversion, or None if the job converts nothing.

    Args:
        resolved: path_policy.resolve_job()'s result for the job: its filled-in config and job (stubs with every
            placeholder filled in), its job files (for the quda_laph log) and its HDF5 paths (h5_paths, with {tsrc}
            and {tsnk} still in them).
        name: the job's resolved name, e.g. "perams_cfg2000".
        run_dir: the job's run directory (its working directory): relative stubs are made absolute against it.
        write_eigenvalues: (keyword-only) whether the job's quda_laph writes the LapH eigenvalue file
            (laph_eigenvalues_file_name), i.e. whether its input XML has <LaphEigenvaluesFileName>: then the manifest
            gets an eigenvalue unit. generate_jobs.py passes the same value it renders the XML with
            (repo_paths.supports_laph_eigenvalues()); the default, True, is the current quda_laph.
        production_log: (keyword-only) the log of production files, quda-laph-run/production_data.csv
            (production_data.log_path()). It becomes the manifest's "production_log" only if the yaml's
            paths.production is true: then the converter records the job's HDF5 files there. None: no record.

    None is returned when h5_conversion is off or the job is not a perams or gen_perams job. Raises
    H5ManifestError if two different binary file sets of the job would go to the same HDF5 file (e.g. an HDF5
    path without {tsrc}, or two stubs computing the same source time), or if one generalized-perambulator pair is
    listed with two different lists of Dirac matrices or two different q^2max. Only for a yaml that passed
    schema.validate_config().
    """
    # Imported here, not at the top: scripts/schema.py needs pyyaml, which the converter on the compute nodes does
    # not have (and does not need: it only uses the constants of this module).
    from . import schema

    config, job = resolved.config, resolved.job
    if not path_policy.h5_conversion_on(config) or job["type"] not in path_policy.H5_CONVERTED_JOB_TYPES:
        return None
    run_dir = os.path.abspath(str(run_dir))
    ensemble = config["ensemble"]

    def output_of(kind: str, **times) -> str:
        """Return the absolute HDF5 path of a unit of `kind`, with its `times` ({tsrc}, {tsnk}) filled in.

        Format specs such as {tsrc:02d} are applied, as for {cfg}; a relative path is relative to the run directory.
        """
        return _absolute(path_policy.substitute(resolved.h5_paths[H5_PATH_KEY[kind]], times), run_dir)

    units = {}  # (kind, stub, tsrc, tsnk) -> unit; dict keeps the first listing's order, sorted at the end

    def add(unit: dict) -> None:
        """Add `unit` to `units`, or merge it into the unit already listed for the same files and times.

        A unit is the same when its kind, stub, tsrc and tsnk are. Merged: required if either listing is, and, for
        generalized perambulators, the union of the insertion times. Raises H5ManifestError if the two listings
        of a generalized-perambulator pair differ in their Dirac matrices or their q^2max.
        """
        key = (unit["kind"], unit["stub"], unit.get("tsrc"), unit.get("tsnk"))
        known = units.get(key)
        if known is None:
            units[key] = unit
            return
        # The same unit listed again: required if any listing requires it, the union of the insertion times.
        known["required"] = known["required"] or unit["required"]
        if unit["kind"] == KIND_GEN_PERAMBULATORS:
            if known["gammas"] != unit["gammas"]:
                raise H5ManifestError(
                    f"{name}: the generalized perambulators {unit['tsrc']} -> {unit['tsnk']} of {unit['stub']} are "
                    f"computed with two different lists of Dirac matrices ({known['gammas']} and {unit['gammas']}); "
                    "quda_laph cannot write both into one file set"
                )
            # The momenta of the current are part of the file header too (quda_laph commit 5bec64d): one file set
            # holds one q^2max. scripts/schema.py already refuses two values for one stub; this is the last guard.
            if known["max_momentum_squared"] != unit["max_momentum_squared"]:
                raise H5ManifestError(
                    f"{name}: the generalized perambulators {unit['tsrc']} -> {unit['tsnk']} of {unit['stub']} are "
                    "computed with two different insertion_momentum_squared_max "
                    f"({known['max_momentum_squared']} and {unit['max_momentum_squared']}); quda_laph cannot write "
                    "both into one file set"
                )
            known["ins_times"] = sorted(set(known["ins_times"]) | set(unit["ins_times"]))

    add({
        "kind": KIND_EIGENVECTORS,
        "stub": _absolute(job["smeared_quark_file_stub"], run_dir),
        "output": output_of(KIND_EIGENVECTORS),
        "required": True,
    })  # fmt: skip
    if write_eigenvalues:
        # The LapH eigenvalues, in ONE binary file (its full path, not a stub; resolve_job() has filled in the default
        # of a left-out key). Not required: quda_laph writes the file only when it runs the eigensolve, which it skips
        # when the eigenvector files exist already (e.g. computed by an earlier job, or before quda_laph could write
        # eigenvalues) - the conversion then reports the unit "absent" instead of failing the whole job.
        add({
            "kind": KIND_EIGENVALUES,
            "stub": _absolute(job["laph_eigenvalues_file_name"], run_dir),
            "output": output_of(KIND_EIGENVALUES),
            "required": False,
        })  # fmt: skip
    if job["type"] == "perams":
        for task in job["perambulator_tasks"]:
            stub = _absolute(task["file_list"]["file_name_stub"], run_dir)
            for computation in task["computation_set"]["computations"]:
                tsrc = computation["source_time"]
                add({"kind": KIND_PERAMBULATORS, "stub": stub, "tsrc": tsrc,
                     "output": output_of(KIND_PERAMBULATORS, tsrc=tsrc), "required": True})  # fmt: skip
    else:  # gen_perams
        for task in job["gen_perambulator_tasks"]:
            gen_stub = _absolute(task["file_list"]["file_name_stub"], run_dir)
            peram_stub = _absolute(task["perambulator_file_list"]["file_name_stub"], run_dir)
            gammas = schema.insertion_gamma_names(task["computation_set"])
            # q^2max of the task (0 when the yaml leaves the key out, as quda_laph does): the momenta axis.
            max_momentum_squared = schema.insertion_momentum_squared_max(task["computation_set"])
            for computation in task["computation_set"]["computations"]:
                tsrc, tsnk = computation["source_time"], computation["sink_time"]
                add({
                    "kind": KIND_GEN_PERAMBULATORS,
                    "stub": gen_stub,
                    "tsrc": tsrc,
                    "tsnk": tsnk,
                    "output": output_of(KIND_GEN_PERAMBULATORS, tsrc=tsrc, tsnk=tsnk),
                    "required": True,
                    "ins_times": schema.insertion_times_of(computation),
                    "gammas": list(gammas),
                    "max_momentum_squared": max_momentum_squared,
                })  # fmt: skip
                # The ordinary perambulators the same inversions give: the source leg (always written) and the
                # sink leg (written only if quda_laph inverts it - see wiki/Generalized-perambulators.md).
                for time, required in ((tsrc, True), (tsnk, False)):
                    add({"kind": KIND_PERAMBULATORS, "stub": peram_stub, "tsrc": time,
                         "output": output_of(KIND_PERAMBULATORS, tsrc=time), "required": required})  # fmt: skip

    ordered = sorted(
        units.values(), key=lambda unit: (KINDS.index(unit["kind"]), unit.get("tsrc", -1), unit.get("tsnk", -1),
                                          unit["stub"])  # fmt: skip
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
        "quda_laph_log": os.path.normpath(resolved.job_files["quda_laph_log_file"]),
        "run_dir": run_dir,
        "remove_gamma4": True,
        "units": ordered,
    }
    # A production job records the HDF5 files it writes (scripts/production_data.py); any other job records nothing.
    if production_log and config["paths"]["production"]:
        manifest["production_log"] = os.path.abspath(str(production_log))
    collisions = colliding_outputs([manifest])
    if collisions:
        output, users = collisions[0]
        raise H5ManifestError(
            f"{name}: {len(users)} different binary file sets would be converted into the same HDF5 file {output} "
            f"({'; '.join(users)}) - put the missing placeholder ({{tsrc}}, {{tsnk}} or {{job}}) into the HDF5 path "
            "of `paths`, or use one file list"
        )
    return manifest


def colliding_outputs(manifests: list) -> list:
    """Return the HDF5 files that two different binary file sets would be converted into.

    Each entry is (output path, [description, ...]), sorted by path. Two units with the same output are fine when
    they convert the same thing - the same kind, stub and times, e.g. the eigenvectors that the perams and the
    gen_perams job of a config share (the second job finds the file up to date and skips it). They collide when
    the source differs: then each conversion would overwrite the other's file. `manifests` are those of one job or
    of a whole batch (None entries, for jobs that convert nothing, are skipped).
    """
    sources = {}  # output -> {(kind, stub, tsrc, tsnk): description}
    for manifest in manifests:
        if manifest is None:
            continue
        for unit in manifest["units"]:
            source = (unit["kind"], unit["stub"], unit.get("tsrc"), unit.get("tsnk"))
            description = f"{unit_label(unit)} of {unit['stub']} ({manifest['job_name']})"
            sources.setdefault(unit["output"], {}).setdefault(source, description)
    return [(output, list(users.values())) for output, users in sorted(sources.items()) if len(users) > 1]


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

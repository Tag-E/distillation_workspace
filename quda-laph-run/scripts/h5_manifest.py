"""The manifest of a job's HDF5 conversion: which binary files it converts, and into which HDF5 files.

At the end of every perams and gen_perams job (with the yaml's h5_conversion on, the default), the job script runs
quda-laph-run/convert_to_h5.py, which converts the binary files quda_laph just wrote into HDF5 files
(scripts/h5_convert.py, docs/H5-conversion.md). What to convert is decided HERE, at generation time, from the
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
    ins_times  gen_perambulators: the insertion times, sorted - the second axis of the HDF5 data set (after the
               Dirac matrices)
    gammas     gen_perambulators: the canonical names of the inserted Dirac matrices, in gamma-index order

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
merged: their insertion times are united, and a unit is required if any of its listings is.

This module needs no third-party package at import time (generate_jobs.py and the converter both import it); the
helpers of scripts/schema.py it uses are imported inside build_manifest(), which only generate_jobs.py calls.
"""

import json
import os

from . import path_policy

# The version of the manifest format that build_manifest() writes. scripts/h5_convert.py refuses a manifest of a
# version it cannot read (READABLE_MANIFEST_VERSIONS) rather than misreading it.
#   1  units of kind eigenvectors, perambulators and gen_perambulators
#   2  also units of kind eigenvalues (the LapH eigenvalue file of quda_laph commit 54bb727 or later). A converter
#      that only knows version 1 refuses such a manifest with a clear message instead of failing on the new kind.
MANIFEST_VERSION = 2

# The manifest versions the converter reads. Version 1 is a subset of version 2 (it just has no eigenvalue unit),
# so a job generated before the update and still waiting in the queue converts as it always did.
READABLE_MANIFEST_VERSIONS = (1, 2)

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
    """A short description of a unit for messages, e.g. "perambulators tsrc 12" or "gen_perambulators 0 -> 12"."""
    if unit["kind"] == KIND_PERAMBULATORS:
        return f"perambulators tsrc {unit['tsrc']}"
    if unit["kind"] == KIND_GEN_PERAMBULATORS:
        return f"gen_perambulators tsrc {unit['tsrc']} tsnk {unit['tsnk']}"
    if unit["kind"] == KIND_EIGENVALUES:
        return "eigenvalues"
    return "eigenvectors"


def output_shape(unit: dict, manifest: dict) -> tuple:
    """Return the shape of the main data set of a unit's HDF5 file (see docs/H5-conversion.md#the-hdf5-files).

    eigenvectors       (T, Nev, Z, Y, X, 3)               [t, n, z, y, x, color]
    eigenvalues        (T, Nev)                           [t, n]
    perambulators      (T, Nev, Nev, 4, 4)                [t_snk, n_snk, k_src, s_snk, s_src]
    gen_perambulators  (n_gamma, n_t, Nev, Nev, 4, 4)     [g, i_t, n_snk, k_src, s_snk, s_src]

    The eigenvalues have the two leading axes of the eigenvectors: eigenvalues[t, n] is the eigenvalue of the
    eigenvector eigvecs[t, n] (quda_laph's binary file stores them the other way round, one record per n holding all
    t; the converter transposes them). Both kinds of perambulator end in the same axes (times, Nev, Nev, 4, 4): the
    Dirac matrix of a generalized perambulator comes first, so that gen[g] has the shape of a perambulator (with the
    n_t insertion times in place of the T sink times) - see docs/H5-conversion.md#paths-and-axes.
    """
    nx, ny, nz, nt = manifest["lattice_extents"]
    nev = manifest["nev"]
    if unit["kind"] == KIND_EIGENVECTORS:
        return (nt, nev, nz, ny, nx, 3)
    if unit["kind"] == KIND_EIGENVALUES:
        return (nt, nev)
    if unit["kind"] == KIND_PERAMBULATORS:
        return (nt, nev, nev, NSPIN, NSPIN)
    return (len(unit["gammas"]), len(unit["ins_times"]), nev, nev, NSPIN, NSPIN)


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


def build_manifest(resolved, name: str, run_dir, *, write_eigenvalues: bool = True) -> dict:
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

    None is returned when h5_conversion is off or the job is not a perams or gen_perams job. Raises
    H5ManifestError if two different binary file sets of the job would go to the same HDF5 file (e.g. an HDF5
    path without {tsrc}, or two stubs computing the same source time), or if one generalized-perambulator pair is
    listed with two different lists of Dirac matrices. Only for a yaml that passed schema.validate_config().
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
        # The HDF5 path of the kind, with this unit's {tsrc}/{tsnk} filled in (format specs such as {tsrc:02d} are
        # applied, as for {cfg}).
        return _absolute(path_policy.substitute(resolved.h5_paths[H5_PATH_KEY[kind]], times), run_dir)

    units = {}  # (kind, stub, tsrc, tsnk) -> unit; dict keeps the first listing's order, sorted at the end

    def add(unit: dict) -> None:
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
                })  # fmt: skip
                # The ordinary perambulators the same inversions give: the source leg (always written) and the
                # sink leg (written only if quda_laph inverts it - see docs/Generalized-perambulators.md).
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

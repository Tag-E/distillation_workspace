#!/usr/bin/env python3
# /// script
# requires-python = ">=3.9"
# dependencies = [
#     "pyyaml",
#     "jinja2",
# ]
# ///
"""Tests of the generation side of the HDF5 check: scripts/h5_manifest.py and the yaml rules around it.

What is tested
--------------
  - the manifest of each job (which HDF5 files quda_laph writes, and so which the check at the end of the job
    expects): the units of perams and gen_perams jobs (the smeared gauge field, the eigenvectors, the eigenvalues, the
    perambulators per source time, the generalized perambulators per pair), their file names as quda_laph forms them
    from the stubs ({tsrc}/{tsnk} replaced or "_tsrc<t>..." appended, ".h5" appended), required and optional source
    times, merged computations of one file, insertion times (default, subsets, backward pairs), Dirac matrices, the
    momenta of the current (q^2max, the port of quda_laph's momentum list, the 7-axis shape and size), relative paths
    made absolute;
  - conflicts: one file named as two kinds, or one generalized pair with two sets of Dirac matrices, q^2max or
    insertion times, within a job (refused by build_manifest()) and across the jobs of a batch
    (conflicting_outputs()); (generalized) perambulator files that two jobs write (shared_outputs(), a warning);
  - the yaml rules (schema.validate_config()): the keys of the earlier HDF5 conversion refused (h5_conversion,
    paths.h5_*_file) or only warned about (the file numbers, cluster.h5_tasks_per_node); {tsrc}/{tsnk} only in the
    (generalized) perambulator stubs, without format spec; the cluster keys h5_modules and analysis_modules;
  - the manifest's JSON text, and every rendered SLURM script is valid bash (bash -n) and ends with the check exactly
    when it should.

Usage (from the root of the repository; see wiki/Testing.md):
    ./run_checks.sh tests                                  # every test of the repository, in the test venv
    python3 -m unittest discover tests                     # the same, with any python3
    python3 tests/quda_laph_run/test_h5_manifest.py        # run this file's tests
"""

import contextlib
import copy
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

# This file is tests/quda_laph_run/test_h5_manifest.py: its folder holds the fixtures, and the root of the repository
# is two levels up. The code under test is in quda-laph-run/ at that root.
TESTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TESTS_DIR.parents[1]
RUN_PACKAGE_DIR = REPO_ROOT / "quda-laph-run"
sys.path.insert(0, str(RUN_PACKAGE_DIR))  # quda-laph-run/, for `from scripts import ...`

from scripts import h5_manifest, path_policy, render, repo_paths, schema  # noqa: E402

FIXTURES_DIR = TESTS_DIR / "fixtures"
YAML_PATH = Path("test.yaml")
GENERATED_AT = datetime(2026, 1, 1, 12, 30, 45)
RUN_DIR = Path("/runs/cfg0100")


def load_fixture(name: str) -> dict:
    """A fresh copy of tests/quda_laph_run/fixtures/<name>.yaml."""
    return schema.load_yaml(FIXTURES_DIR / f"{name}.yaml")


def set_at(config: dict, location: tuple, value) -> dict:
    """Set the value at `location` (a tuple of keys and list indices) in place, and return `config`."""
    node = config
    for part in location[:-1]:
        node = node[part]
    node[location[-1]] = value
    return config


def validation_error(config: dict):
    """None if `config` passes schema.validate_config(), else the message it prints."""
    stderr = io.StringIO()
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(stderr):
        try:
            schema.validate_config(config, YAML_PATH)
        except SystemExit:
            return stderr.getvalue().strip()
    return None


def manifest_for(config: dict, index: int, cfg: int, run_dir: Path = RUN_DIR, production_log=None):
    """The manifest of jobs[index] for config number cfg (the yaml must be valid). `production_log`: the log of
    production files (build_manifest()'s keyword of the same name)."""
    assert validation_error(config) is None, validation_error(config)
    job = config["jobs"][index]
    resolved = path_policy.resolve_job(config, job, cfg, GENERATED_AT, where=f"jobs[{index}]")
    return h5_manifest.build_manifest(resolved, schema.resolve_job_dir_name(job, cfg), run_dir,
                                      production_log=production_log)  # fmt: skip


def unchecked_manifest(config: dict, index: int, cfg: int) -> dict:
    """The manifest of jobs[index] for config number cfg WITHOUT validating the yaml first: for the last guards of
    build_manifest() and conflicting_outputs(), which schema.validate_config() keeps such yamls from reaching."""
    job = config["jobs"][index]
    resolved = path_policy.resolve_job(config, job, cfg, GENERATED_AT, where=f"jobs[{index}]")
    return h5_manifest.build_manifest(resolved, schema.resolve_job_dir_name(job, cfg), RUN_DIR)


def summary(manifest: dict) -> list:
    """The units as compact tuples: (kind, tsrc, tsnk, required)."""
    return [(unit["kind"], unit.get("tsrc"), unit.get("tsnk"), unit["required"]) for unit in manifest["units"]]


class ManifestTest(unittest.TestCase):
    """The units of a job's manifest."""

    def test_production_jobs(self):
        config = load_fixture("production")
        perams = manifest_for(config, 0, 100)
        # The smeared gauge field and the eigenvectors first; the eigenvalues after them, optional (quda_laph writes
        # them only when it runs the eigensolve).
        self.assertEqual(summary(perams), [("smeared_gauge_field", None, None, True),
                                           ("eigenvectors", None, None, True), ("eigenvalues", None, None, False),
                                           ("perambulators", 0, None, True),
                                           ("perambulators", 24, None, True)])  # fmt: skip
        home = "/p/scratch/testproj/doe1/production"
        gauge = f"{home}/h5_data/A653/smeared_gauge_field/cfg100/smeared_gauge_field_ensA653_cfg100.h5"
        self.assertEqual(perams["units"][0]["output"], gauge)
        self.assertEqual(
            perams["units"][1]["output"], f"{home}/h5_data/A653/eigenvectors/cfg100/eigenvector_ensA653_cfg100.h5"
        )
        # The eigenvalue file: the perams job leaves laph_eigenvalues_file_name out, so its default is used.
        self.assertEqual(
            perams["units"][2]["output"], f"{home}/h5_data/A653/eigenvalues/cfg100/eigenvalue_ensA653_cfg100.h5"
        )
        # One file per source time: quda_laph replaces {tsrc} (folder and name) by the time. The flavor
        # (ensemble.action.flavor, ud) is part of the perambulators' names.
        self.assertEqual(perams["units"][4]["output"],
                         f"{home}/h5_data/A653/perambulators/cfg100/tsrc24/perambulator_ud_tsrc24_ensA653_cfg100.h5")  # fmt: skip
        self.assertEqual((perams["ensemble"], perams["cfg"], perams["nev"], perams["lattice_extents"]),
                         ("A653", 100, 16, [24, 24, 24, 48]))  # fmt: skip
        # quda_laph's log is a job file: it carries the {timestamp} of its generation (GENERATED_AT), unlike the data
        # paths above, which are the same whichever run of generate_jobs.py computed them.
        self.assertEqual(perams["quda_laph_log"],
                         f"{home}/quda_laph_log/A653/cfg100_perams_timestamp20260101_123045_quda_laph_log.log")  # fmt: skip
        self.assertFalse(perams["testing_mode"])
        self.assertNotIn("stub", perams["units"][0])  # no binary files any more
        gen = manifest_for(config, 1, 100)
        # (0, 12) and the backward (20, 12): source times 0 and 20 required, the shared sink time 12 optional.
        self.assertEqual(summary(gen), [
            ("smeared_gauge_field", None, None, True),
            ("eigenvectors", None, None, True),
            ("eigenvalues", None, None, False),
            ("perambulators", 0, None, True),
            ("perambulators", 12, None, False),
            ("perambulators", 20, None, True),
            ("gen_perambulators", 0, 12, True),
            ("gen_perambulators", 20, 12, True),
        ])  # fmt: skip
        pairs = [unit for unit in gen["units"] if unit["kind"] == "gen_perambulators"]
        self.assertEqual(pairs[0]["ins_times"], list(range(0, 13)))  # 13 = |12 - 0| + 1
        self.assertEqual(pairs[1]["ins_times"], list(range(12, 21)))  # backward: 9 = |12 - 20| + 1
        self.assertEqual(pairs[0]["gammas"], list(schema.DEFAULT_INSERTION_GAMMAS))
        self.assertEqual(pairs[1]["output"], f"{home}/h5_data/A653/gen_perambulators/cfg100/tsrc20/tsnk12/"
                                             "gen_perambulator_ud_tsrc20_tsnk12_ensA653_cfg100.h5")  # fmt: skip
        # Both jobs share the smeared gauge field, the eigenvectors, the eigenvalue file (the gen_perams job spells its
        # path out in full, the perams job uses the default: the same file) and source time 0 of the perambulators:
        # no conflict, and only source time 0 is a perambulator file that both jobs write.
        self.assertEqual(
            [unit["output"] for unit in gen["units"][:3]], [unit["output"] for unit in perams["units"][:3]]
        )
        self.assertEqual(h5_manifest.conflicting_outputs([perams, gen]), [])
        self.assertEqual(h5_manifest.shared_outputs([perams, None, gen]),
                         [(perams["units"][3]["output"], ["perams_cfg0100", "gen_perams_cfg0100"])])  # fmt: skip

    def test_merged_computations_subsets_and_canonical_gammas(self):
        gen = manifest_for(load_fixture("edge"), 1, 7, run_dir=Path("/runs/cfg0007"))
        pairs = {(unit["tsrc"], unit["tsnk"]): unit for unit in gen["units"] if unit["kind"] == "gen_perambulators"}
        self.assertEqual(pairs[(3, 9)]["ins_times"], [4, 5, 6, 7, 8])  # a list and a range of the same times: one unit
        self.assertEqual(pairs[(9, 3)]["ins_times"], [3, 4, 5, 6, 7, 8, 9])  # backward, the default times
        self.assertEqual(pairs[(40, 2)]["ins_times"], [0])  # testing mode: a time outside 2..40 is allowed
        self.assertEqual(pairs[(3, 9)]["gammas"], ["1", "gamma4 gamma5", "gamma1"])  # canonical names
        self.assertEqual(pairs[(40, 2)]["gammas"], ["gamma5"])
        self.assertTrue(gen["testing_mode"])
        # The generalized stub ends in .hdf5: quda_laph appends no .h5, and replaces both placeholders.
        self.assertEqual(pairs[(3, 9)]["output"], '/runs/cfg0007/gen "x"/3-9/gp_7.hdf5')
        perambs = {unit["tsrc"]: unit for unit in gen["units"] if unit["kind"] == "perambulators"}
        self.assertTrue(perambs[9]["required"])  # the sink of (3, 9) but the source of (9, 3)
        self.assertFalse(perambs[2]["required"])  # only a sink time
        # {tsrc} in a folder of a relative stub, and a stub without placeholders (_tsrc<t> and .h5 appended).
        self.assertEqual(perambs[9]["output"], "/runs/cfg0007/peram 'q'/t9/pp_7.h5")
        self.assertEqual(perambs[40]["output"], "/runs/cfg0007/pp2_7_tsrc40.h5")
        # Without placeholders, a generalized stub gets _tsrc<t>_tsnk<t>.
        self.assertEqual(pairs[(40, 2)]["output"], "/runs/cfg0007/gp2_7_tsrc40_tsnk2.h5")

    def test_the_two_jobs_of_production(self):
        # production.yaml's eigvecs job (jobs[2]): the eigenvectors and the eigenvalues, and no smeared gauge field
        # (left out: not written). Its gen_perams job without smearing (jobs[3]): only what it computes - the
        # generalized and ordinary perambulators -, not the eigenvector file it reads.
        home = "/p/scratch/testproj/doe1/production/h5_data/A653"
        eigvecs = manifest_for(load_fixture("production"), 2, 100)
        self.assertEqual(eigvecs["job_type"], "eigvecs")
        self.assertEqual([(unit["kind"], unit["output"], unit["required"]) for unit in eigvecs["units"]], [
            ("eigenvectors", f"{home}/eigenvectors/cfg100/eigenvector_ensA653_cfg100.h5", True),
            ("eigenvalues", f"{home}/eigenvalues/cfg100/eigenvalue_ensA653_cfg100.h5", False),
        ])  # fmt: skip
        genper = manifest_for(load_fixture("production"), 3, 100)
        units = [(unit["kind"], unit.get("tsrc"), unit.get("tsnk")) for unit in genper["units"]]
        self.assertEqual(units, [("perambulators", 4, None), ("perambulators", 16, None), ("gen_perambulators", 4, 16)])
        # The production log is named by both, as by every production job.
        log = "repo/quda-laph-run/production_data.csv"
        for index in (2, 3):
            with self.subTest(job=index):
                self.assertIn(
                    "production_log", manifest_for(load_fixture("production"), index, 100, production_log=log)
                )

    def test_relative_paths_are_made_absolute(self):
        manifest = manifest_for(load_fixture("full"), 0, 2000, run_dir=Path("/scratch/full/cfg2000"))
        outputs = {unit["kind"]: unit["output"] for unit in manifest["units"]}
        self.assertEqual(outputs["smeared_gauge_field"], "/scratch/full/cfg2000/smeared_gauge_field_2000.h5")
        self.assertEqual(outputs["eigenvalues"], "/scratch/full/cfg2000/laph_eigenvalues_2000.h5")
        self.assertEqual(manifest["units"][3]["output"], "/scratch/full/cfg2000/quark_perambs_2000_tsrc8.h5")
        self.assertEqual(manifest["run_dir"], "/scratch/full/cfg2000")

    def test_the_production_log_is_named_by_production_manifests_only(self):
        # The check records the HDF5 files of a production job in the log its manifest names (made absolute); every
        # other job's manifest names none, whatever generate_jobs.py passes, and records nothing.
        log = "repo/quda-laph-run/production_data.csv"
        production = manifest_for(load_fixture("production"), 0, 100, production_log=log)
        self.assertEqual(production["production_log"], os.path.abspath(log))
        self.assertNotIn("production_log", manifest_for(load_fixture("full"), 0, 2000, production_log=log))
        self.assertNotIn("production_log", manifest_for(load_fixture("production"), 0, 100))

    def test_manifest_versions(self):
        # Version 4: the files that quda_laph writes itself. The analysis still reads versions 1 to 3 (the manifests of
        # the earlier conversion name their HDF5 files in the same keys).
        self.assertEqual(manifest_for(load_fixture("full"), 0, 2000)["manifest_version"], 4)
        self.assertEqual(h5_manifest.MANIFEST_VERSION, 4)
        self.assertEqual(h5_manifest.READABLE_MANIFEST_VERSIONS, (1, 2, 3, 4))
        self.assertEqual(h5_manifest.KINDS, ("smeared_gauge_field", "eigenvectors", "eigenvalues", "perambulators",
                                             "gen_perambulators"))  # fmt: skip

    def test_one_file_as_two_kinds_is_refused(self):
        # The eigenvalue file named like the eigenvector file once ".h5" is appended: schema.py refuses it before
        # (EigenvalueFileTest); this is the last guard of the manifest itself.
        config = load_fixture("full")
        resolved = path_policy.resolve_job(config, config["jobs"][0], 2000, GENERATED_AT, where="jobs[0]")
        resolved.job["laph_eigenvalues_file_name"] = resolved.job["smeared_quark_file_stub"] + ".h5"
        with self.assertRaisesRegex(h5_manifest.H5ManifestError, "written both as eigenvectors and as eigenvalues"):
            h5_manifest.build_manifest(resolved, "perams_cfg2000", RUN_DIR)

    def test_one_file_of_two_tasks_is_one_unit(self):
        # The perams job's second task computes source times 8 and 12 again, into the same file list: the same
        # files, listed once.
        config = load_fixture("full")
        tasks = config["jobs"][0]["perambulator_tasks"]
        tasks[1]["computation_set"]["computations"] = copy.deepcopy(tasks[0]["computation_set"]["computations"])
        perambs = [unit for unit in manifest_for(config, 0, 2000)["units"] if unit["kind"] == "perambulators"]
        self.assertEqual([unit["tsrc"] for unit in perambs], [8, 12])

    def test_momenta_of_the_current(self):
        # Every generalized-perambulator unit records the task's q^2max (insertion_momentum_squared_max): 3 in the
        # full fixture; left out (as in a yaml without the key), it is 0 - quda_laph's default, zero momentum only.
        config = load_fixture("full")
        gen_units = [unit for unit in manifest_for(config, 1, 2000)["units"] if unit["kind"] == "gen_perambulators"]
        self.assertTrue(gen_units)
        self.assertEqual({unit["max_momentum_squared"] for unit in gen_units}, {3})
        del config["jobs"][1]["gen_perambulator_tasks"][0]["computation_set"]["insertion_momentum_squared_max"]
        gen_units = [unit for unit in manifest_for(config, 1, 2000)["units"] if unit["kind"] == "gen_perambulators"]
        self.assertEqual({unit["max_momentum_squared"] for unit in gen_units}, {0})
        # Only the number is stored, not the list of momenta (it follows from the number); the other kinds of unit
        # have no such key.
        for unit in manifest_for(load_fixture("full"), 1, 2000)["units"]:
            self.assertNotIn("momenta", unit)
            self.assertEqual("max_momentum_squared" in unit, unit["kind"] == "gen_perambulators")

    def test_one_pair_with_two_q2max_is_refused(self):
        # The last guard (schema.py refuses two values for one stub before): one pair of one file computed by two
        # tasks with different q^2max cannot be one HDF5 file.
        config = load_fixture("full")
        task = copy.deepcopy(config["jobs"][1]["gen_perambulator_tasks"][0])
        task["computation_set"]["insertion_momentum_squared_max"] = 1
        config["jobs"][1]["gen_perambulator_tasks"].append(task)
        resolved = path_policy.resolve_job(config, config["jobs"][1], 2000, GENERATED_AT, where="jobs[1]")
        with self.assertRaisesRegex(h5_manifest.H5ManifestError, "two different insertion_momentum_squared_max"):
            h5_manifest.build_manifest(resolved, "gen_perams_cfg2000", RUN_DIR)

    def test_one_pair_with_two_sets_of_insertion_times_is_refused(self):
        # New with quda_laph's HDF5 files: the file of a pair holds ONE set of insertion times (its data set
        # ins_times), and quda_laph refuses to open it for a computation with another set.
        config = load_fixture("full")
        computations = config["jobs"][1]["gen_perambulator_tasks"][0]["computation_set"]["computations"]
        computations[1]["sink_time"] = 12  # the pair (0, 12) of the first computation, with other insertion times
        # schema.py refuses it (test_schema.py: GenPairsPerFileTest); this is the last guard.
        self.assertIn("with the insertion times", validation_error(config))
        with self.assertRaisesRegex(h5_manifest.H5ManifestError, "two different sets of insertion times"):
            unchecked_manifest(config, 1, 2000)

    def test_insertion_momentum_list(self):
        # The port of quda_laph's insertionMomentumList() (gen_perambulator_kernels.cc, commit 5bec64d): by n^2,
        # then lexicographically by the signed components (nx, ny, nz). q^2max 1, as quda_laph lists it:
        self.assertEqual(h5_manifest.insertion_momentum_list(1),
                         [[0, 0, 0], [-1, 0, 0], [0, -1, 0], [0, 0, -1], [0, 0, 1], [0, 1, 0], [1, 0, 0]])  # fmt: skip
        # The numbers of momenta that quda_laph documents (N_q = 1, 7, 19, 27, 33, 57, 81 for q^2max 0..6), and 7
        # (no integer vector has n^2 = 7) and 8.
        counts = [len(h5_manifest.insertion_momentum_list(q2max)) for q2max in range(9)]
        self.assertEqual(counts, [1, 7, 19, 27, 33, 57, 81, 81, 93])
        for q2max in range(9):
            momenta = h5_manifest.insertion_momentum_list(q2max)
            with self.subTest(q2max=q2max):
                self.assertEqual(momenta[0], [0, 0, 0])
                self.assertEqual(len({tuple(n) for n in momenta}), len(momenta))  # no momentum twice
                self.assertTrue(all(sum(c * c for c in n) <= q2max for n in momenta))
                # Closed under q -> -q (the phase convention gives p_snk = p_src - q; the record at -q gives + q).
                self.assertEqual({tuple(n) for n in momenta}, {tuple(-c for c in n) for n in momenta})
                squares = [sum(c * c for c in n) for n in momenta]
                self.assertEqual(squares, sorted(squares))
        # Units of a version 1 or 2 manifest have no q^2max: zero momentum only.
        self.assertEqual(h5_manifest.unit_momenta({"kind": "gen_perambulators"}), [[0, 0, 0]])
        for bad in (-1, True, 1.0, "2", None):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                h5_manifest.insertion_momentum_list(bad)

    def test_one_pair_with_two_lists_of_dirac_matrices_is_refused(self):
        config = load_fixture("full")
        task = copy.deepcopy(config["jobs"][1]["gen_perambulator_tasks"][0])
        task["computation_set"]["insertion_gammas"] = ["gamma5"]
        config["jobs"][1]["gen_perambulator_tasks"].append(task)
        with self.assertRaisesRegex(h5_manifest.H5ManifestError, "two different lists of Dirac matrices"):
            unchecked_manifest(config, 1, 2000)

    def test_conflicts_and_shared_files_across_jobs(self):
        config = load_fixture("full")
        # The gen_perams job writes its ordinary perambulators into the perams job's file list: source time 12 (the
        # sink of its first pair... and the perams job's second source time) is written by both jobs.
        set_at(config, ("jobs", 1, "gen_perambulator_tasks", 0, "perambulator_file_list", "file_name_stub"),
               "quark_perambs_{cfg}")  # fmt: skip
        perams, gen = manifest_for(config, 0, 2000), manifest_for(config, 1, 2000)
        shared = h5_manifest.shared_outputs([perams, None, gen])
        self.assertEqual([output for output, _ in shared], [f"{RUN_DIR}/quark_perambs_2000_tsrc12.h5"])
        self.assertEqual(shared[0][1], ["perams_cfg2000", "gen_perams_cfg2000"])
        self.assertEqual(h5_manifest.conflicting_outputs([perams, gen]), [])  # the same kind: no conflict
        # A second gen_perams job with the same stub and pair, but other Dirac matrices: quda_laph would refuse the
        # file in whichever job comes second. (schema.py refuses such a yaml; conflicting_outputs() is the guard of
        # generate_jobs.py for what the yaml rules cannot see.)
        other = copy.deepcopy(config["jobs"][1])
        other["name"] = "other"
        other["gen_perambulator_tasks"][0]["computation_set"]["insertion_gammas"] = ["gamma5"]
        config["jobs"].append(other)
        conflicts = h5_manifest.conflicting_outputs([gen, unchecked_manifest(config, len(config["jobs"]) - 1, 2000)])
        self.assertEqual(len(conflicts), 2)  # both pairs of the task
        self.assertIn("two different lists of Dirac matrices", conflicts[0][1])
        self.assertIn("in gen_perams_cfg2000", conflicts[0][1])
        self.assertIn("in other_cfg2000", conflicts[0][1])

    def test_shapes_sizes_and_json(self):
        manifest = manifest_for(load_fixture("production"), 1, 100)
        gauge, eigvecs, eigvals, gen = (manifest["units"][i] for i in (0, 1, 2, 6))
        self.assertEqual(h5_manifest.output_shape(gauge, manifest), (4, 48, 24, 24, 24, 3, 3))
        self.assertEqual(h5_manifest.output_shape(eigvecs, manifest), (48, 16, 24, 24, 24, 3))
        # The eigenvalues: (T, Nev), the leading axes of the eigenvectors; real float64, also for a single-precision
        # ensemble (quda_laph writes them as doubles).
        self.assertEqual(h5_manifest.output_shape(eigvals, manifest), (48, 16))
        self.assertEqual(h5_manifest.output_bytes(eigvals, manifest), 48 * 16 * 8)
        self.assertEqual(h5_manifest.output_bytes(eigvals, dict(manifest, cpu_precision="single")), 48 * 16 * 8)
        # (n_gamma, N_q, n_t, Nev, Nev, 4, 4): the 16 Dirac matrices first, then the 81 momenta of q^2max 6, then the
        # 13 insertion times 0..12.
        self.assertEqual(gen["max_momentum_squared"], 6)
        self.assertEqual(h5_manifest.output_shape(gen, manifest), (16, 81, 13, 16, 16, 4, 4))
        self.assertEqual(h5_manifest.output_bytes(gen, manifest), 16 * 81 * 13 * 16 * 16 * 16 * 16)
        # A unit without the key (version 1 or 2 manifest): one momentum.
        old = {key: value for key, value in gen.items() if key != "max_momentum_squared"}
        self.assertEqual(h5_manifest.output_shape(old, manifest), (16, 1, 13, 16, 16, 4, 4))
        # The lattice fields in the host precision of the run: complex64 in single precision.
        single = dict(manifest, cpu_precision="single")
        self.assertEqual(h5_manifest.output_bytes(eigvecs, single), 48 * 16 * 24**3 * 3 * 8)
        self.assertEqual(h5_manifest.output_bytes(gauge, single), 4 * 48 * 24**3 * 9 * 8)
        self.assertEqual(h5_manifest.output_bytes(gauge, manifest), 4 * 48 * 24**3 * 9 * 16)
        count, total = h5_manifest.total_output_bytes([manifest, manifest])  # shared files count once
        self.assertEqual(count, len(manifest["units"]))
        text = h5_manifest.to_json(manifest)
        self.assertEqual(json.loads(text), manifest)
        self.assertIn('"ins_times": [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12],', text)  # plain lists on one line
        self.assertFalse(text.endswith("\n"))


class H5ConfigRulesTest(unittest.TestCase):
    """The yaml rules around quda_laph's HDF5 files (schema.validate_config(), path_policy.py)."""

    def assert_refused(self, config, fragment):
        message = validation_error(config)
        self.assertIsNotNone(message, f"expected a refusal containing {fragment!r}")
        self.assertIn(fragment, message)

    def test_keys_of_the_conversion_are_refused(self):
        # h5_conversion and the four HDF5 paths of `paths` said whether and where the conversion wrote its files:
        # ignoring them would put data elsewhere without a word, so they are refused, whatever their value.
        for value in (True, False):
            with self.subTest(value=value):
                self.assert_refused(set_at(load_fixture("full"), ("h5_conversion",), value),
                                    "h5_conversion is no longer a key")  # fmt: skip
        for key, replacement in schema.OBSOLETE_H5_PATH_KEYS.items():
            with self.subTest(key=key):
                config = set_at(load_fixture("production"), ("paths", key), "{homefolder}/x_{cfg}.h5")
                self.assert_refused(config, f"paths.{key} is no longer a key: quda_laph writes its HDF5 files "
                                            f"itself, where {replacement} says")  # fmt: skip

    def test_file_numbers_and_tasks_per_node_are_only_warned_about(self):
        # The file numbers of the earlier binary files (quda_laph ignores them) and the converter processes per node:
        # accepted, with one warning that names them; edge.yaml has some of each.
        config = load_fixture("edge")
        self.assertIsNone(validation_error(config))
        self.assertEqual(schema.obsolete_key_locations(config), [
            "cluster.h5_tasks_per_node",
            "jobs[0].perambulator_tasks[0].file_list.min_file_number",
            "jobs[0].perambulator_tasks[0].file_list.max_file_number",
        ])  # fmt: skip
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            schema.warn_obsolete_keys(config)
        self.assertTrue(stderr.getvalue().startswith("Warning: ignored, since quda_laph writes HDF5 files"))
        self.assertIn("jobs[0].perambulator_tasks[0].file_list.min_file_number", stderr.getvalue())
        # A yaml without them gets no warning; every file list of every job type is looked at.
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            schema.warn_obsolete_keys(load_fixture("full"))
        self.assertEqual(stderr.getvalue(), "")
        config = load_fixture("full")
        set_at(config, ("jobs", 0, "perambulator_tasks", 1, "file_list", "max_file_number"), 3)
        set_at(config, ("jobs", 1, "gen_perambulator_tasks", 0, "perambulator_file_list", "min_file_number"), 0)
        self.assertEqual(schema.obsolete_key_locations(config), [
            "jobs[0].perambulator_tasks[1].file_list.max_file_number",
            "jobs[1].gen_perambulator_tasks[0].perambulator_file_list.min_file_number",
        ])  # fmt: skip

    def test_unit_placeholders_only_in_perambulator_stubs(self):
        cases = [
            (
                ("jobs", 0, "smeared_quark_file_stub"),
                "sq_{cfg}_{tsrc}",
                "may not use {tsrc}: it is the source time of one (generalized) perambulator file, filled in by "
                "quda_laph, only in the file_name_stub of (generalized) perambulator files",
            ),
            (
                ("jobs", 0, "perambulator_tasks", 0, "file_list", "file_name_stub"),
                "p_{tsrc}_{tsnk}",
                "may not use {tsnk}: it is the sink time of one generalized-perambulator file, filled in by quda_laph, "
                "only in the file_name_stub of generalized perambulator files",
            ),
            (
                ("jobs", 1, "gen_perambulator_tasks", 0, "perambulator_file_list", "file_name_stub"),
                "p_{tsnk}",
                "may not use {tsnk}",
            ),
            (("jobs", 0, "laph_eigenvalues_file_name"), "ev_{tsrc}", "may not use {tsrc}"),
            (("paths", "input_xml_file"), "/x/{tsrc}.xml", "may not use {tsrc}"),
            # quda_laph knows {tsrc} only in exactly this spelling (LaphH5Layout::checkStub).
            (
                ("jobs", 0, "perambulator_tasks", 0, "file_list", "file_name_stub"),
                "p_{tsrc:02d}",
                "write {tsrc} without a format spec: quda_laph fills it in itself",
            ),
        ]
        for location, value, fragment in cases:
            with self.subTest(location=location, value=value):
                self.assert_refused(set_at(load_fixture("full"), location, value), fragment)
        # Accepted: {tsrc} in every perambulator stub, {tsrc} and {tsnk} in a generalized one.
        config = load_fixture("full")
        for location in (("jobs", 0, "perambulator_tasks", 0, "file_list", "file_name_stub"),
                         ("jobs", 0, "perambulator_tasks", 1, "file_list", "file_name_stub")):  # fmt: skip
            set_at(config, location, "t{tsrc}/quark_perambs_{cfg}")
        set_at(config, ("jobs", 1, "gen_perambulator_tasks", 0, "file_list", "file_name_stub"), "g/{tsrc}/{tsnk}.h5")
        self.assertIsNone(validation_error(config))
        # resolve_job() leaves them for quda_laph, and fills in the rest.
        resolved = path_policy.resolve_job(config, config["jobs"][0], 2000, GENERATED_AT, where="jobs[0]")
        self.assertEqual(
            resolved.job["perambulator_tasks"][0]["file_list"]["file_name_stub"], "t{tsrc}/quark_perambs_2000"
        )

    def test_cluster_keys(self):
        cases = [
            ("h5_modules", [], "cluster.h5_modules must be a non-empty list"),
            ("h5_modules", "h5py", "cluster.h5_modules must be a non-empty list"),
            ("h5_modules", ["h5py", "bad;rm"], "cluster.h5_modules[1] must be a module name"),
            # The modules of the perambulator analysis: a list (unlike h5_modules it may be empty) of module names.
            ("analysis_modules", "matplotlib", "cluster.analysis_modules must be a list of module names"),
            ("analysis_modules", None, "cluster.analysis_modules must be a list of module names"),
            ("analysis_modules", ["matplotlib", "a b"], "cluster.analysis_modules[1] must be a module name"),
        ]
        for key, value, fragment in cases:
            with self.subTest(key=key, value=value):
                self.assert_refused(set_at(load_fixture("full"), ("cluster", key), value), fragment)
        config = load_fixture("full")
        config["cluster"].update(h5_modules=["Stages/2026", "Python/3.13.5", "h5py"],
                                 analysis_modules=["matplotlib/3.9.2"])  # fmt: skip
        self.assertIsNone(validation_error(config))
        self.assertEqual(schema.h5_modules(config["cluster"]), ["Stages/2026", "Python/3.13.5", "h5py"])
        self.assertEqual(schema.analysis_modules(config["cluster"]), ["matplotlib/3.9.2"])
        self.assertEqual(schema.h5_modules(load_fixture("full")["cluster"]), ["Python", "SciPy-bundle", "h5py"])
        self.assertEqual(schema.analysis_modules(load_fixture("full")["cluster"]), ["matplotlib"])  # the default
        config["cluster"]["analysis_modules"] = []  # matplotlib from h5_modules already: allowed
        self.assertIsNone(validation_error(config))


class RenderedScriptTest(unittest.TestCase):
    """Every rendered SLURM script is valid bash, and ends with the HDF5 check exactly when it should."""

    def test_bash_syntax_and_check_block(self):
        fake = Path("/fake/repo")
        for fixture in ("full", "edge", "production"):
            config = load_fixture(fixture)
            with contextlib.redirect_stdout(io.StringIO()):
                cfg = schema.resolve_cfg_list(config, YAML_PATH, None, None)[0]
            for index, job in enumerate(config["jobs"]):
                with self.subTest(fixture=fixture, job=job["type"]):
                    name = schema.resolve_job_dir_name(job, cfg)
                    resolved = path_policy.resolve_job(config, job, cfg, GENERATED_AT, where=f"jobs[{index}]")
                    manifest = h5_manifest.build_manifest(resolved, name, RUN_DIR)
                    job_folder = schema.job_folder_name(name, path_policy.clock_values(GENERATED_AT)["timestamp"])
                    script = render.render_slurm_script(
                        resolved.job, config["cluster"], name, cfg, fake,
                        repo_paths.quda_laph_exec_path(fake), RUN_DIR, Path("/fake/run.yaml"),
                        job_files=resolved.job_files, run_package_dir=fake / "quda-laph-run", h5_manifest=manifest,
                        job_folder=job_folder, production_runs=None,
                    )  # fmt: skip
                    with tempfile.NamedTemporaryFile("w", suffix=".sh") as handle:
                        handle.write(script)
                        handle.flush()
                        result = subprocess.run(["bash", "-n", handle.name], capture_output=True, text=True)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    # Every job type checks its HDF5 files; only the jobs that write perambulators get the analysis.
                    checks = job["type"] in path_policy.H5_CHECKED_JOB_TYPES
                    self.assertTrue(checks)
                    self.assertEqual("run_h5_check" in script, checks)
                    self.assertEqual("run_perambulator_analysis" in script, job["type"] != "eigvecs")
                    self.assertNotIn("run_h5_conversion", script)
                    self.assertTrue(script.rstrip().endswith("exit $JOB_EXIT" if checks else "exit $SRUN_EXIT"))
                    if checks:
                        # The manifest between the here-document markers is exactly the JSON of the manifest.
                        body = script.split("<<'END_OF_H5_MANIFEST'\n", 1)[1].split("\nEND_OF_H5_MANIFEST\n", 1)[0]
                        self.assertEqual(json.loads(body), manifest)


if __name__ == "__main__":
    unittest.main()

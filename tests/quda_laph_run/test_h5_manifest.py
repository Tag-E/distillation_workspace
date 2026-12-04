#!/usr/bin/env python3
# /// script
# requires-python = ">=3.9"
# dependencies = [
#     "pyyaml",
#     "jinja2",
# ]
# ///
"""Tests of the generation side of the HDF5 conversion: scripts/h5_manifest.py and the yaml rules around it.

What is tested
--------------
  - the manifest of each job (which HDF5 files it converts, from which binary file sets): the units of perams and
    gen_perams jobs, required and optional source times, merged computations, insertion times (default, subsets,
    backward pairs), Dirac matrices, the momenta of the current (q^2max, the port of quda_laph's momentum list, the
    7-axis shape and size), relative stubs made absolute, no manifest for checks/merge jobs or with h5_conversion
    false;
  - collisions: two binary file sets into one HDF5 file, within a job (refused by build_manifest()) and across the
    jobs of a batch (colliding_outputs()); shared files of the same source are fine;
  - the yaml rules (schema.validate_config()): h5_conversion a boolean and true in production; the HDF5 paths:
    required placeholders, {tsrc}/{tsnk} nowhere else, absolute, ".h5", the production layout, ignored while no
    job converts; the cluster keys h5_modules and h5_tasks_per_node;
  - the manifest's JSON text, and every rendered SLURM script is valid bash (bash -n);
  - the converter's own list of the 16 default Dirac matrices (h5_convert.default_gamma_names()) equals
    schema.DEFAULT_INSERTION_GAMMAS - skipped without numpy, which h5_convert.py needs.

Usage (from the root of the repository; see docs/Testing.md):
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

# scripts/h5_convert.py, the converter, imports numpy, which nothing else in this file needs (the conversion runs on
# the compute nodes, with numpy and h5py). So it is imported only if numpy is there; otherwise the one test that uses
# it is skipped, and this file still runs with just pyyaml and jinja2.
try:
    from scripts import h5_convert  # noqa: E402
except ImportError:
    h5_convert = None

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


def manifest_for(config: dict, index: int, cfg: int, run_dir: Path = RUN_DIR, write_eigenvalues: bool = True,
                 production_log=None):  # fmt: skip
    """The manifest of jobs[index] for config number cfg (the yaml must be valid). `write_eigenvalues`: whether
    the quda_laph build saves the LapH eigenvalues; `production_log`: the log of production files (build_manifest()'s
    keywords of the same names)."""
    assert validation_error(config) is None, validation_error(config)
    job = config["jobs"][index]
    resolved = path_policy.resolve_job(config, job, cfg, GENERATED_AT, where=f"jobs[{index}]")
    return h5_manifest.build_manifest(resolved, schema.resolve_job_dir_name(job, cfg), run_dir,
                                      write_eigenvalues=write_eigenvalues, production_log=production_log)  # fmt: skip


def summary(manifest: dict) -> list:
    """The units as compact tuples: (kind, tsrc, tsnk, required)."""
    return [(unit["kind"], unit.get("tsrc"), unit.get("tsnk"), unit["required"]) for unit in manifest["units"]]


class ManifestTest(unittest.TestCase):
    """The units of a job's manifest."""

    def test_production_jobs(self):
        config = load_fixture("production")
        perams = manifest_for(config, 0, 100)
        # The eigenvalues come right after the eigenvectors, and are optional (quda_laph writes them only when it
        # runs the eigensolve).
        self.assertEqual(summary(perams), [("eigenvectors", None, None, True), ("eigenvalues", None, None, False),
                                           ("perambulators", 0, None, True),
                                           ("perambulators", 24, None, True)])  # fmt: skip
        home = "/p/scratch/testproj/doe1/production"
        self.assertEqual(
            perams["units"][0]["stub"], f"{home}/binary_data/A653/eigenvectors/cfg100/eigenvector_ensA653_cfg100"
        )
        self.assertEqual(
            perams["units"][0]["output"], f"{home}/h5_data/A653/eigenvectors/cfg100/eigenvector_ensA653_cfg100.h5"
        )
        # The eigenvalue file: the perams job leaves laph_eigenvalues_file_name out, so its default is used; the
        # "stub" of an eigenvalue unit is the file itself.
        self.assertEqual(
            perams["units"][1]["stub"], f"{home}/binary_data/A653/eigenvalues/cfg100/eigenvalue_ensA653_cfg100"
        )
        self.assertEqual(
            perams["units"][1]["output"], f"{home}/h5_data/A653/eigenvalues/cfg100/eigenvalue_ensA653_cfg100.h5"
        )
        # The flavor (ensemble.action.flavor, ud) is part of the perambulators' names.
        self.assertEqual(perams["units"][2]["stub"],
                         f"{home}/binary_data/A653/perambulators/cfg100/perambulator_ud_ensA653_cfg100")  # fmt: skip
        self.assertEqual(perams["units"][3]["output"],
                         f"{home}/h5_data/A653/perambulators/cfg100/tsrc24/perambulator_ud_tsrc24_ensA653_cfg100.h5")  # fmt: skip
        self.assertEqual((perams["ensemble"], perams["cfg"], perams["nev"], perams["lattice_extents"]),
                         ("A653", 100, 16, [24, 24, 24, 48]))  # fmt: skip
        # quda_laph's log is a job file: it carries the {timestamp} of its generation (GENERATED_AT), unlike the data
        # paths above, which are the same whichever run of generate_jobs.py computed them.
        self.assertEqual(perams["quda_laph_log"],
                         f"{home}/quda_laph_log/A653/cfg100_perams_timestamp20260101_123045_quda_laph_log.log")  # fmt: skip
        self.assertTrue(perams["remove_gamma4"])
        gen = manifest_for(config, 1, 100)
        # (0, 12) and the backward (20, 12): source times 0 and 20 required, the shared sink time 12 optional.
        self.assertEqual(summary(gen), [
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
        # Both jobs share the eigenvectors, the eigenvalue file (the gen_perams job spells its path out in full, the
        # perams job uses the default: the same file) and source time 0: the same source, so no collision.
        self.assertEqual(gen["units"][1]["stub"], perams["units"][1]["stub"])
        self.assertEqual(h5_manifest.colliding_outputs([perams, gen]), [])

    @unittest.skipUnless(h5_convert, "needs numpy (scripts/h5_convert.py imports it)")
    def test_the_converter_has_the_same_default_dirac_matrices(self):
        # The manifest of a gen_perams job without insertion_gammas lists schema.DEFAULT_INSERTION_GAMMAS (see
        # test_production_jobs). The converter marks such an HDF5 file with default_gammas = True by comparing that
        # list with its own copy, h5_convert.default_gamma_names(), rebuilt there because schema.py needs pyyaml.
        # The two must stay equal, in the same order (DIS-Q34).
        self.assertEqual(h5_convert.default_gamma_names(), list(schema.DEFAULT_INSERTION_GAMMAS))

    def test_merged_computations_subsets_and_canonical_gammas(self):
        gen = manifest_for(load_fixture("edge"), 1, 7)
        pairs = {(unit["tsrc"], unit["tsnk"]): unit for unit in gen["units"] if unit["kind"] == "gen_perambulators"}
        self.assertEqual(pairs[(3, 9)]["ins_times"], [4, 5, 6, 7, 8])  # [4, 5, 8] and 4..8, united
        self.assertEqual(pairs[(9, 3)]["ins_times"], [3, 4, 5, 6, 7, 8, 9])  # backward, the default times
        self.assertEqual(pairs[(40, 2)]["ins_times"], [0])  # testing mode: a time outside 2..40 is allowed
        self.assertEqual(pairs[(3, 9)]["gammas"], ["1", "gamma4 gamma5", "gamma1"])  # canonical names
        self.assertEqual(pairs[(40, 2)]["gammas"], ["gamma5"])
        perambs = {unit["tsrc"]: unit for unit in gen["units"] if unit["kind"] == "perambulators"}
        self.assertTrue(perambs[9]["required"])  # the sink of (3, 9) but the source of (9, 3)
        self.assertFalse(perambs[2]["required"])  # only a sink time
        self.assertTrue(perambs[9]["stub"].endswith("/pp_7") and perambs[40]["stub"].endswith("/pp2_7"))
        # The {tsrc:02d} and {cfg:03d} format specs of edge.yaml.
        self.assertTrue(perambs[2]["output"].endswith("/peram_t02_cfg007.h5"))

    def test_relative_stubs_are_made_absolute(self):
        manifest = manifest_for(load_fixture("full"), 1, 2000, run_dir=Path("/scratch/full/cfg2000"))
        self.assertEqual(manifest["units"][1]["stub"], "/scratch/full/cfg2000/laph_eigenvalues_2000")
        self.assertEqual(manifest["units"][2]["stub"], "/scratch/full/cfg2000/quark_perambs_2000")
        self.assertEqual(manifest["run_dir"], "/scratch/full/cfg2000")

    def test_no_manifest_without_conversion(self):
        config = load_fixture("full")
        self.assertIsNone(manifest_for(config, 0, 2000))  # checks
        self.assertIsNone(manifest_for(config, 2, 2000))  # merge
        set_at(config, ("h5_conversion",), False)
        self.assertIsNone(manifest_for(config, 1, 2000))  # perams, but the conversion is off

    def test_no_eigenvalue_unit_when_the_build_does_not_save_them(self):
        # generate_jobs.py passes write_eigenvalues=False for a quda_laph build without <LaphEigenvaluesFileName>:
        # its jobs never write the file, so the manifest must not look for it. Everything else is unchanged.
        config = load_fixture("production")
        with_them, without = manifest_for(config, 0, 100), manifest_for(config, 0, 100, write_eigenvalues=False)
        self.assertNotIn("eigenvalues", [unit["kind"] for unit in without["units"]])
        self.assertEqual(without["units"], [unit for unit in with_them["units"] if unit["kind"] != "eigenvalues"])

    def test_the_production_log_is_named_by_production_manifests_only(self):
        # The converter records the HDF5 files of a production job in the log its manifest names (made absolute);
        # every other job's manifest names none, whatever generate_jobs.py passes, and records nothing.
        log = "repo/quda-laph-run/production_data.csv"
        production = manifest_for(load_fixture("production"), 0, 100, production_log=log)
        self.assertEqual(production["production_log"], os.path.abspath(log))
        self.assertNotIn("production_log", manifest_for(load_fixture("full"), 1, 2000, production_log=log))
        self.assertNotIn("production_log", manifest_for(load_fixture("production"), 0, 100))
        self.assertEqual(production["manifest_version"], 3)  # an optional key: the version did not change

    def test_manifest_versions(self):
        # Version 2 added the eigenvalue units, version 3 the momenta of the generalized perambulators; the converter
        # still reads versions 1 and 2 (jobs generated before).
        self.assertEqual(manifest_for(load_fixture("full"), 1, 2000)["manifest_version"], 3)
        self.assertEqual(h5_manifest.MANIFEST_VERSION, 3)
        self.assertEqual(h5_manifest.READABLE_MANIFEST_VERSIONS, (1, 2, 3))
        self.assertEqual(h5_manifest.KINDS, ("eigenvectors", "eigenvalues", "perambulators", "gen_perambulators"))

    def test_eigenvalue_files_into_one_hdf5_file_are_refused(self):
        # Two jobs with different eigenvalue files (allowed: they have different eigenvector stubs) whose HDF5 path
        # has no {job}: both would write the same HDF5 file from different binary files.
        config = load_fixture("full")
        set_at(config, ("jobs", 3, "smeared_quark_file_stub"), "other_eigenvectors_{cfg}")
        set_at(config, ("jobs", 3, "laph_eigenvalues_file_name"), "other_eigenvalues_{cfg}")
        collisions = h5_manifest.colliding_outputs([manifest_for(config, 1, 2000), manifest_for(config, 3, 2000)])
        self.assertEqual(len(collisions), 2)  # the eigenvectors and the eigenvalues
        (output, users) = next((output, users) for output, users in collisions if "/eigenvalues/" in output)
        self.assertTrue(output.endswith("/eigenvalue_ensens-name_cfg2000.h5"))
        self.assertIn("eigenvalues of", users[0])
        self.assertIn("other_eigenvalues_2000 (gen_perams_cfg2000)", users[1])

    def test_two_file_lists_into_one_file_are_refused(self):
        config = load_fixture("full")
        # The perams job's second task computes source times 8 and 12 again, into another file list.
        set_at(config, ("jobs", 1, "perambulator_tasks", 1, "file_list", "file_name_stub"), "other_{cfg}")
        with self.assertRaisesRegex(h5_manifest.H5ManifestError,
                                    "2 different binary file sets would be converted into the same HDF5 file"):  # fmt: skip
            manifest_for(config, 1, 2000)

    def test_momenta_of_the_current(self):
        # Every generalized-perambulator unit records the task's q^2max (insertion_momentum_squared_max): 3 in the
        # full fixture; left out (as in a yaml without the key), it is 0 - quda_laph's default, zero momentum only.
        config = load_fixture("full")
        gen_units = [unit for unit in manifest_for(config, 3, 2000)["units"] if unit["kind"] == "gen_perambulators"]
        self.assertTrue(gen_units)
        self.assertEqual({unit["max_momentum_squared"] for unit in gen_units}, {3})
        del config["jobs"][3]["gen_perambulator_tasks"][0]["computation_set"]["insertion_momentum_squared_max"]
        gen_units = [unit for unit in manifest_for(config, 3, 2000)["units"] if unit["kind"] == "gen_perambulators"]
        self.assertEqual({unit["max_momentum_squared"] for unit in gen_units}, {0})
        # Only the number is stored, not the list of momenta (it follows from the number); the other kinds of unit
        # have no such key.
        for unit in manifest_for(load_fixture("full"), 3, 2000)["units"]:
            self.assertNotIn("momenta", unit)
            self.assertEqual("max_momentum_squared" in unit, unit["kind"] == "gen_perambulators")

    def test_one_pair_with_two_q2max_is_refused(self):
        # The last guard (schema.py refuses two values for one stub before): one pair of one file set computed by two
        # tasks with different q^2max cannot be one HDF5 file - nor one binary file set.
        config = load_fixture("full")
        task = copy.deepcopy(config["jobs"][3]["gen_perambulator_tasks"][0])
        task["computation_set"]["insertion_momentum_squared_max"] = 1
        config["jobs"][3]["gen_perambulator_tasks"].append(task)
        resolved = path_policy.resolve_job(config, config["jobs"][3], 2000, GENERATED_AT, where="jobs[3]")
        with self.assertRaisesRegex(h5_manifest.H5ManifestError, "two different insertion_momentum_squared_max"):
            h5_manifest.build_manifest(resolved, "gen_perams_cfg2000", RUN_DIR)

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
        task = copy.deepcopy(config["jobs"][3]["gen_perambulator_tasks"][0])
        task["computation_set"]["insertion_gammas"] = ["gamma5"]
        config["jobs"][3]["gen_perambulator_tasks"].append(task)
        with self.assertRaisesRegex(h5_manifest.H5ManifestError, "two different lists of Dirac matrices"):
            manifest_for(config, 3, 2000)

    def test_collisions_across_jobs(self):
        config = load_fixture("full")
        del config["paths"]["h5_perambulators_file"]  # the default path, without {job}
        perams, gen = manifest_for(config, 1, 2000), manifest_for(config, 3, 2000)
        collisions = h5_manifest.colliding_outputs([perams, None, gen])
        self.assertEqual(len(collisions), 1)
        output, users = collisions[0]
        self.assertIn("/perambulators/cfg2000/tsrc12/", output)
        self.assertEqual(len(users), 2)
        self.assertIn("quark_perambs_2000 (perams_cfg2000)", users[0])
        self.assertIn("quark_perambs_from_gen_2000 (gen_perams_cfg2000)", users[1])

    def test_shapes_sizes_and_json(self):
        manifest = manifest_for(load_fixture("production"), 1, 100)
        eigvecs, eigvals, gen = manifest["units"][0], manifest["units"][1], manifest["units"][5]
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
        single = dict(manifest, cpu_precision="single")
        self.assertEqual(h5_manifest.output_bytes(eigvecs, single), 48 * 16 * 24**3 * 3 * 8)
        count, total = h5_manifest.total_output_bytes([manifest, manifest])  # shared files count once
        self.assertEqual(count, len(manifest["units"]))
        text = h5_manifest.to_json(manifest)
        self.assertEqual(json.loads(text), manifest)
        self.assertIn('"ins_times": [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12],', text)  # plain lists on one line
        self.assertFalse(text.endswith("\n"))


class H5ConfigRulesTest(unittest.TestCase):
    """The yaml rules of the HDF5 conversion (schema.validate_config(), path_policy.py)."""

    def assert_refused(self, config, fragment):
        message = validation_error(config)
        self.assertIsNotNone(message, f"expected a refusal containing {fragment!r}")
        self.assertIn(fragment, message)

    def test_h5_conversion_switch(self):
        for value in ("false", "yes", None, 1):
            with self.subTest(value=value):
                self.assert_refused(set_at(load_fixture("full"), ("h5_conversion",), value),
                                    f"h5_conversion must be a boolean (true/false), got {value!r}")  # fmt: skip
        self.assertIsNone(validation_error(set_at(load_fixture("full"), ("h5_conversion",), False)))
        self.assert_refused(set_at(load_fixture("production"), ("h5_conversion",), False),
                            "paths.production is true, so h5_conversion must be true")  # fmt: skip
        self.assertTrue(schema.h5_conversion(load_fixture("production")))  # left out: on

    def test_required_placeholders(self):
        cases = [
            ("h5_eigenvectors_file", "{homefolder}/e.h5", "must contain {cfg}"),
            ("h5_eigenvalues_file", "{homefolder}/ev.h5", "must contain {cfg}"),
            ("h5_eigenvalues_file", "{homefolder}/ev_{cfg}_{tsrc}.h5", "may not use {tsrc}"),
            ("h5_eigenvalues_file", "{homefolder}/ev_{cfg}", "must end in '.h5'"),
            ("h5_perambulators_file", "{homefolder}/p_{cfg}.h5", "must contain {tsrc}"),
            ("h5_gen_perambulators_file", "{homefolder}/g_{cfg}_{tsrc}.h5", "must contain {tsnk}"),
            ("h5_perambulators_file", "{homefolder}/p_{cfg}_{tsrc}_{tsnk}.h5", "may not use {tsnk}"),
            ("h5_eigenvectors_file", "{homefolder}/e_{cfg}_{tsrc}.h5", "may not use {tsrc}"),
            ("h5_perambulators_file", "h5/p_{cfg}_{tsrc}.h5", "must be an absolute path"),
            ("h5_perambulators_file", "{homefolder}/p_{cfg}_{tsrc}", "must end in '.h5'"),
            ("h5_perambulators_file", "{homefolder}/p_{cfg}_{tsrc:q}.h5", "invalid format spec 'q' for {tsrc}"),
        ]
        for key, value, fragment in cases:
            with self.subTest(key=key, value=value):
                self.assert_refused(set_at(load_fixture("full"), ("paths", key), value), fragment)
        accepted = set_at(load_fixture("full"), ("paths", "h5_perambulators_file"), "/h5/{job}/p_{tsrc:03d}_{cfg}.h5")
        self.assertIsNone(validation_error(accepted))

    def test_unit_placeholders_only_in_h5_paths(self):
        config = set_at(load_fixture("full"), ("jobs", 1, "smeared_quark_file_stub"), "sq_{cfg}_{tsrc}")
        self.assert_refused(config, "may not use {tsrc}: it is the source time of one HDF5 output file, filled in "
                                    "only in paths.h5_perambulators_file, paths.h5_gen_perambulators_file")  # fmt: skip

    def test_production_layout_of_the_h5_paths(self):
        config = set_at(load_fixture("production"), ("paths", "h5_eigenvectors_file"), "{homefolder}/e_{cfg}.h5")
        self.assert_refused(config, "paths.production is true, so paths.h5_eigenvectors_file must be "
                                    "'{homefolder}/h5_data/{ensemble_name}/eigenvectors/cfg{cfg}/"
                                    "eigenvector_ens{ensemble_name}_cfg{cfg}.h5'")  # fmt: skip
        config = set_at(load_fixture("production"), ("paths", "h5_eigenvalues_file"), "{homefolder}/ev_{cfg}.h5")
        self.assert_refused(config, "paths.production is true, so paths.h5_eigenvalues_file must be "
                                    "'{homefolder}/h5_data/{ensemble_name}/eigenvalues/cfg{cfg}/"
                                    "eigenvalue_ens{ensemble_name}_cfg{cfg}.h5'")  # fmt: skip

    def test_h5_paths_are_ignored_while_nothing_converts(self):
        bad = "relative/and/without/placeholders"
        config = set_at(load_fixture("full"), ("paths", "h5_perambulators_file"), bad)
        self.assert_refused(config, "paths.h5_perambulators_file 'relative/and/without/placeholders' must contain")
        self.assertIsNone(validation_error(set_at(copy.deepcopy(config), ("h5_conversion",), False)))
        # Only checks and merge jobs: no job converts, the keys are not path fields.
        only_checks = copy.deepcopy(config)
        only_checks["jobs"] = [job for job in only_checks["jobs"] if job["type"] in ("checks", "merge")]
        self.assertIsNone(validation_error(only_checks))
        resolved = path_policy.resolve_job(only_checks, only_checks["jobs"][0], 2000, GENERATED_AT)
        self.assertEqual(resolved.h5_paths, {})

    def test_cluster_keys(self):
        cases = [
            ("h5_modules", [], "cluster.h5_modules must be a non-empty list"),
            ("h5_modules", "h5py", "cluster.h5_modules must be a non-empty list"),
            ("h5_modules", ["h5py", "bad;rm"], "cluster.h5_modules[1] must be a module name"),
            ("h5_tasks_per_node", 0, "cluster.h5_tasks_per_node"),
            ("h5_tasks_per_node", "4", "cluster.h5_tasks_per_node"),
            # The modules of the perambulator analysis: a list (unlike h5_modules it may be empty) of module names.
            ("analysis_modules", "matplotlib", "cluster.analysis_modules must be a list of module names"),
            ("analysis_modules", None, "cluster.analysis_modules must be a list of module names"),
            ("analysis_modules", ["matplotlib", "a b"], "cluster.analysis_modules[1] must be a module name"),
        ]
        for key, value, fragment in cases:
            with self.subTest(key=key, value=value):
                self.assert_refused(set_at(load_fixture("full"), ("cluster", key), value), fragment)
        config = load_fixture("full")
        config["cluster"].update(h5_modules=["Stages/2026", "Python/3.13.5", "h5py"], h5_tasks_per_node=32,
                                 analysis_modules=["matplotlib/3.9.2"])  # fmt: skip
        self.assertIsNone(validation_error(config))
        self.assertEqual(schema.h5_modules(config["cluster"]), ["Stages/2026", "Python/3.13.5", "h5py"])
        self.assertEqual(schema.analysis_modules(config["cluster"]), ["matplotlib/3.9.2"])
        self.assertEqual(schema.h5_tasks_per_node(load_fixture("full")["cluster"]), 16)  # the default
        self.assertEqual(schema.analysis_modules(load_fixture("full")["cluster"]), ["matplotlib"])  # the default
        config["cluster"]["analysis_modules"] = []  # matplotlib from h5_modules already: allowed
        self.assertIsNone(validation_error(config))

    def test_defaults_are_the_production_layout(self):
        config = load_fixture("production")
        resolved = path_policy.resolve_job(config, config["jobs"][0], 100, GENERATED_AT)
        home = "/p/scratch/testproj/doe1/production"
        self.assertEqual(resolved.h5_paths, {
            "h5_eigenvectors_file": f"{home}/h5_data/A653/eigenvectors/cfg100/eigenvector_ensA653_cfg100.h5",
            "h5_eigenvalues_file": f"{home}/h5_data/A653/eigenvalues/cfg100/eigenvalue_ensA653_cfg100.h5",
            "h5_perambulators_file": f"{home}/h5_data/A653/perambulators/cfg100/tsrc{{tsrc}}/"
                                     "perambulator_ud_tsrc{tsrc}_ensA653_cfg100.h5",
            "h5_gen_perambulators_file": f"{home}/h5_data/A653/gen_perambulators/cfg100/tsrc{{tsrc}}/tsnk{{tsnk}}/"
                                         "gen_perambulator_ud_tsrc{tsrc}_tsnk{tsnk}_ensA653_cfg100.h5",
        })  # fmt: skip


class RenderedScriptTest(unittest.TestCase):
    """Every rendered SLURM script is valid bash, and ends with the conversion exactly when it should."""

    def test_bash_syntax_and_conversion_block(self):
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
                        resolved.job, config["cluster"], name, cfg, "develop", fake,
                        repo_paths.quda_laph_exec_path(fake), RUN_DIR, Path("/fake/run.yaml"),
                        job_files=resolved.job_files, run_package_dir=fake / "quda-laph-run", h5_manifest=manifest,
                        job_folder=job_folder,
                    )  # fmt: skip
                    with tempfile.NamedTemporaryFile("w", suffix=".sh") as handle:
                        handle.write(script)
                        handle.flush()
                        result = subprocess.run(["bash", "-n", handle.name], capture_output=True, text=True)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    converts = job["type"] in ("perams", "gen_perams")
                    self.assertEqual("run_h5_conversion" in script, converts)
                    self.assertTrue(script.rstrip().endswith("exit $JOB_EXIT" if converts else "exit $SRUN_EXIT"))
                    if converts:
                        # The manifest between the here-document markers is exactly the JSON of the manifest.
                        body = script.split("<<'END_OF_H5_MANIFEST'\n", 1)[1].split("\nEND_OF_H5_MANIFEST\n", 1)[0]
                        self.assertEqual(json.loads(body), manifest)


if __name__ == "__main__":
    unittest.main()

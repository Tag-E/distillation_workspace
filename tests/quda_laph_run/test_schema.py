#!/usr/bin/env python3
# /// script
# requires-python = ">=3.9"
# dependencies = [
#     "pyyaml",
#     "jinja2",
# ]
# ///
"""Tests of the yaml validation in scripts/schema.py, against what the templates need.

The central promise of schema.validate_config() is: a yaml that passes it renders, i.e. every
key that a template in jinja_templates/ reads without a default has already been checked. A
missing key then gives a one-line "<yaml>: missing required key '...'" message before anything
is written, instead of a template error halfway through generation.

EveryAcceptedYamlRendersTest checks that promise systematically: it deletes each key of the
fixture yamls in turn, and whenever validation still accepts the result, renders every file of
every job, which must work. The other tests pin down specific rules and their messages.

Usage (from the root of the repository; see wiki/Testing.md):
    ./run_checks.sh tests                                  # every test of the repository, in the test venv
    python3 -m unittest discover tests                     # the same, with any python3
    python3 tests/quda_laph_run/test_schema.py             # run this file's tests
"""

import contextlib
import copy
import io
import sys
import unittest
from datetime import datetime
from pathlib import Path

# This file is tests/quda_laph_run/test_schema.py: its folder holds the fixtures, and the root of the repository is
# two levels up. The code under test is in quda-laph-run/ at that root.
TESTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TESTS_DIR.parents[1]
RUN_PACKAGE_DIR = REPO_ROOT / "quda-laph-run"
# quda-laph-run/, put on sys.path so that `from scripts import ...` works however the test is
# started (the same trick generate_jobs.py and run_jobs.py use).
sys.path.insert(0, str(RUN_PACKAGE_DIR))

from scripts import h5_manifest, path_policy, render, schema  # noqa: E402  (import after the sys.path change above)

FIXTURES_DIR = TESTS_DIR / "fixtures"
FIXTURES = ["full", "edge", "production"]

# Stands in for the yaml's path; validate_config() only uses it in its error messages.
YAML_PATH = Path("test.yaml")


def load_fixture(name: str) -> dict:
    """Return a fresh copy of tests/quda_laph_run/fixtures/<name>.yaml, safe to modify."""
    return schema.load_yaml(FIXTURES_DIR / f"{name}.yaml")


def validation_error(config: dict):
    """Validate `config` like generate_jobs.py does; return None if it passes, else the message.

    schema reports a problem by printing "<yaml>: <message>" to stderr and calling sys.exit(1),
    which raises SystemExit; that is caught here and the printed message returned. The config
    numbers are resolved too (resolve_cfg_list()), since generate_jobs.py needs both to pass.
    """
    stderr = io.StringIO()
    # Silence the "Resolved config numbers" line on stdout and capture stderr.
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(stderr):
        try:
            schema.validate_config(config, YAML_PATH)
            schema.resolve_cfg_list(config, YAML_PATH, None, None)
        except SystemExit:
            return stderr.getvalue().strip()
    return None


def render_every_file(config: dict) -> None:
    """Render every generated file of every job of `config`.

    Raises whatever rendering raises (e.g. jinja2's UndefinedError for a key a template needs
    but the yaml lacks, or a KeyError for a path placeholder without a value). The paths are
    fake: only rendering is tested, nothing is written. As in generate_jobs.py, the paths are
    filled in first (path_policy.resolve_job()) and the files rendered from the filled copies.
    """
    with contextlib.redirect_stdout(io.StringIO()):
        cfg = schema.resolve_cfg_list(config, YAML_PATH, None, None)[0]
    fake = Path("/fake")
    for job in config["jobs"]:
        name = schema.resolve_job_dir_name(job, cfg)
        resolved = path_policy.resolve_job(config, job, cfg, datetime(2026, 1, 1))
        render.render_input_xml(resolved.config, resolved.job, cfg)
        # The manifest of the HDF5 files is built from the yaml too (h5_manifest.build_manifest()), so an accepted
        # yaml must also give a manifest without error.
        # The job's folder in jobs/ for this generation (it also names the HDF5 check's work directory).
        job_folder = schema.job_folder_name(name, path_policy.clock_values(datetime(2026, 1, 1))["timestamp"])
        render.render_slurm_script(
            resolved.job, config["cluster"], name, cfg, fake, fake, fake, fake,
            job_files=resolved.job_files, run_package_dir=fake,
            h5_manifest=h5_manifest.build_manifest(resolved, name, fake), job_folder=job_folder,
            production_runs=None,
        )  # fmt: skip
        # The submit script also renders the run-log header part of run_log_info.log.jinja.
        render.render_submit_script(
            resolved=resolved, name=name, cluster=config["cluster"], yaml_path=fake,
            generated_at=datetime(2026, 1, 1), run_dir=fake, run_package_dir=fake, job_folder=job_folder,
            production_runs=None,
        )  # fmt: skip
        render.render_run_log_header(
            jobid="1",
            name=name,
            job=job,
            cluster=config["cluster"],
            cfg=cfg,
            yaml_path=fake,
            run_dir=fake,
            xml_path=fake,
            sh_path=fake,
            out_path=fake,
            log_path=fake,
            sbatch_cmd=["submit_job.sh"],
            submitted_at=datetime(2026, 1, 1),
            hostname="host",
            user="user",
        )


def mapping_key_paths(node, prefix=()):
    """Yield the path of every mapping key in a yaml tree, as a tuple of keys and list indices.

    E.g. ("ensemble", "action", "kappa") or ("jobs", 1, "slurm", "time").
    """
    if isinstance(node, dict):
        for key, value in node.items():
            yield prefix + (key,)
            yield from mapping_key_paths(value, prefix + (key,))
    elif isinstance(node, list):
        for index, value in enumerate(node):
            yield from mapping_key_paths(value, prefix + (index,))


def without(config: dict, path: tuple) -> dict:
    """Return a deep copy of `config` with the key at `path` (see mapping_key_paths()) deleted."""
    config = copy.deepcopy(config)
    parent = config
    for part in path[:-1]:
        parent = parent[part]
    del parent[path[-1]]
    return config


class EveryAcceptedYamlRendersTest(unittest.TestCase):
    """Deleting any single key either fails validation or still renders: never a template error."""

    def test_each_key_deleted(self):
        for fixture in FIXTURES:
            base = load_fixture(fixture)
            self.assertIsNone(validation_error(base), f"fixture {fixture}.yaml must be valid")
            for path in mapping_key_paths(base):
                config = without(base, path)
                if validation_error(config) is not None:
                    continue  # rejected up front: exactly what should happen to a needed key
                where = ".".join(str(part) for part in path)
                with self.subTest(fixture=fixture, deleted=where):
                    try:
                        render_every_file(config)
                    except Exception as err:  # noqa: BLE001 - any error here is the failure
                        self.fail(
                            f"validate_config() accepts {fixture}.yaml without '{where}', but "
                            f"rendering then fails with {type(err).__name__}: {err} - make "
                            "schema.py require that key, or give the template a default"
                        )


class EnsembleBlockKeysTest(unittest.TestCase):
    """The keys inside gluon_stout_smearing, quark_laph_smearing and action are required."""

    def test_each_block_key_is_required(self):
        base = load_fixture("full")
        for block, keys in schema.REQUIRED_ENSEMBLE_BLOCK_KEYS.items():
            for key in keys:
                with self.subTest(key=f"ensemble.{block}.{key}"):
                    message = validation_error(without(base, ("ensemble", block, key)))
                    self.assertEqual(message, f"{YAML_PATH}: missing required key 'ensemble.{block}.{key}'")

    def test_optional_exponential_clover_may_be_left_out(self):
        self.assertIsNone(validation_error(without(load_fixture("full"), ("ensemble", "action", "exponential_clover"))))


class JobTypesTest(unittest.TestCase):
    """The job types: perams and gen_perams; the removed checks and merge get a message of their own."""

    def test_removed_job_types_name_the_commits(self):
        # quda_laph removed LAPH_CHECK_PERAMBULATORS and LAPH_MERGE_PERAMBULATORS after its commit 73138ba; workspace
        # commit 5f70b9d is the last that generated such jobs. An old yaml is told so, not just "unknown type".
        for job_type, task in (("checks", "LAPH_CHECK_PERAMBULATORS"), ("merge", "LAPH_MERGE_PERAMBULATORS")):
            with self.subTest(job_type=job_type):
                config = load_fixture("full")
                config["jobs"].append({"type": job_type, "slurm": {"nodes": 1, "gpus_per_node": 1,
                                                                    "npartitions": [1, 1, 1, 1]}})  # fmt: skip
                message = validation_error(config)
                self.assertIsNotNone(message)
                self.assertIn(f"jobs[{len(config['jobs']) - 1}]: 'type: {job_type}' is no longer a job type: "
                              f"quda_laph removed {task} after "
                              "its commit 73138ba, and workspace commit 5f70b9d", message)  # fmt: skip
                self.assertIn("wiki/Job-types.md#removed-job-types", message)

    def test_unknown_job_types_list_the_known_ones(self):
        config = load_fixture("full")
        config["jobs"][0]["type"] = "peram"
        self.assertEqual(
            validation_error(config), f"{YAML_PATH}: jobs[0]: 'type' must be one of 'eigvecs', 'perams', 'gen_perams'"
        )


class SmearingTest(unittest.TestCase):
    """The smearing of a job (path_policy.runs_smearing()): an eigvecs job always runs it; a perams or gen_perams job
    unless run_smearing is false, and then it may not have the keys of the smearing. full.yaml's jobs[2] is an
    eigvecs job, jobs[3] a perams job with run_smearing false."""

    def assert_refused(self, config: dict, *fragments: str) -> None:
        message = validation_error(config)
        self.assertIsNotNone(message, "the yaml was accepted")
        for fragment in fragments:
            self.assertIn(fragment, message)

    def test_the_fixtures_with_both_jobs_are_accepted(self):
        for fixture in ("full", "production"):
            with self.subTest(fixture=fixture):
                self.assertIsNone(validation_error(load_fixture(fixture)))

    def test_run_smearing_must_be_a_boolean(self):
        for value in ("false", 0, None):
            with self.subTest(value=value):
                config = load_fixture("full")
                config["jobs"][3]["run_smearing"] = value
                self.assert_refused(config, "jobs[3].run_smearing must be a boolean (true/false)", repr(value))

    def test_an_eigvecs_job_has_no_run_smearing(self):
        for value in (True, False):
            with self.subTest(value=value):
                config = load_fixture("full")
                config["jobs"][2]["run_smearing"] = value
                self.assert_refused(config, "jobs[2]: an eigvecs job has no 'run_smearing'")

    def test_a_job_without_smearing_has_no_smearing_keys(self):
        values = {
            "smeared_gauge_file_name": "sg_{cfg}",
            "laph_eigenvalues_file_name": "ev_{cfg}",
            "smear_gauge_field": {"remove_unsmeared_gauge_field": True},
            "smear_quark_field": {"verbosity": "low"},
        }
        for key in schema.SMEARING_ONLY_KEYS:
            with self.subTest(key=key):
                config = load_fixture("full")
                config["jobs"][3][key] = values[key]
                self.assert_refused(config, f"jobs[3].{key}: the job has run_smearing false",
                                    "wiki/Job-types.md#the-two-jobs-of-production")  # fmt: skip
                # The same key is fine where the job runs the smearing (with the eigenvalue file of the eigvecs job,
                # whose eigenvector file it then shares: one eigenvalue file per eigenvector file).
                config["jobs"][3]["run_smearing"] = True
                config["jobs"][3]["laph_eigenvalues_file_name"] = config["jobs"][2]["laph_eigenvalues_file_name"]
                self.assertIsNone(validation_error(config))

    def test_every_job_needs_its_eigenvector_file(self):
        for index in (2, 3):
            with self.subTest(job=index):
                config = without(load_fixture("full"), ("jobs", index, "smeared_quark_file_stub"))
                self.assert_refused(config, f"missing required key 'jobs[{index}].smeared_quark_file_stub'")

    def test_the_smeared_gauge_file_is_optional(self):
        # Left out in every job that runs the smearing: accepted (no file is written).
        config = load_fixture("full")
        for job in config["jobs"]:
            job.pop("smeared_gauge_file_name", None)
        self.assertIsNone(validation_error(config))
        render_every_file(config)
        # Given, it must be a path like any other.
        config["jobs"][2]["smeared_gauge_file_name"] = ""
        self.assert_refused(config, "jobs[2].smeared_gauge_file_name must be a non-empty path")

    def test_the_eigensolver_is_needed_only_with_the_smearing(self):
        # Only the jobs without smearing: no eigensolve runs, the block may be left out.
        config = load_fixture("full")
        config["jobs"] = [config["jobs"][3]]
        del config["ensemble"]["eigensolver"]
        self.assertIsNone(validation_error(config))
        render_every_file(config)
        # An eigvecs job needs it.
        config = load_fixture("full")
        config["jobs"] = [config["jobs"][2]]
        del config["ensemble"]["eigensolver"]
        self.assert_refused(config, "missing required key 'ensemble.eigensolver' - needed by jobs[0] (eigvecs job)")


class EigensolverTest(unittest.TestCase):
    """ensemble.eigensolver is required exactly when a perams or gen_perams job needs it."""

    def test_each_key_is_required_by_perams_job(self):
        # full.yaml's jobs: [0] perams, [1] gen_perams. The first job that needs the eigensolver is
        # jobs[0], so that is the one the message names.
        base = load_fixture("full")
        for key in schema.REQUIRED_EIGENSOLVER_KEYS:
            with self.subTest(key=key):
                message = validation_error(without(base, ("ensemble", "eigensolver", key)))
                self.assertIsNotNone(message)
                self.assertIn(f"missing required key 'ensemble.eigensolver.{key}'", message)
                self.assertIn("needed by jobs[0] (perams job)", message)

    def test_whole_block_required_by_gen_perams_job(self):
        config = load_fixture("full")
        config["jobs"] = [job for job in config["jobs"] if job["type"] == "gen_perams"]
        del config["ensemble"]["eigensolver"]
        message = validation_error(config)
        self.assertIsNotNone(message)
        # The closing quote matters: the message names the block itself, not one of its keys.
        self.assertIn("missing required key 'ensemble.eigensolver' - needed by jobs[0] (gen_perams job)", message)

    def test_empty_block_is_reported_as_missing(self):
        config = load_fixture("full")
        config["ensemble"]["eigensolver"] = None  # what yaml makes of `eigensolver:` with no value
        message = validation_error(config)
        self.assertIsNotNone(message)
        self.assertIn("missing required key 'ensemble.eigensolver' - needed by jobs[0] (perams job)", message)

    def test_non_mapping_block_is_rejected(self):
        for value in (5, "low", [1, 2]):
            with self.subTest(eigensolver=value):
                config = load_fixture("full")
                config["ensemble"]["eigensolver"] = value
                message = validation_error(config)
                self.assertIsNotNone(message)
                self.assertIn("ensemble.eigensolver must be a mapping with the keys residual_tolerance, ", message)
                self.assertIn(f"got {value!r}", message)


# ---------------------------------------------------------------------------
# testing_mode and the full-set rule (quda_laph commit 5a27c74)
# ---------------------------------------------------------------------------

# yaml locations in tests/quda_laph_run/fixtures/production.yaml (16 LapH eigenvectors, T = 48), whose jobs are
# [0] perams and [1] gen_perams. Its first perams computation is {source_time: 0, index_min: 0, index_max: 15};
# its first gen computation is {source_time: 0, sink_time: 12} with no selection keys (default insertion times
# 0..12).
PROD_PERAMS_COMP = ("jobs", 0, "perambulator_tasks", 0, "computation_set", "computations", 0)
PROD_GEN_CS = ("jobs", 1, "gen_perambulator_tasks", 0, "computation_set")
PROD_GEN_COMP = PROD_GEN_CS + ("computations", 0)

# The yaml labels of those locations, as the messages print them.
PERAMS_COMP_LABEL = "jobs[0].perambulator_tasks[0].computation_set.computations[0]"
GEN_CS_LABEL = "jobs[1].gen_perambulator_tasks[0].computation_set"
GEN_COMP_LABEL = GEN_CS_LABEL + ".computations[0]"

# Part of every message about a selection that needs testing mode (schema._require_full_unless_testing()).
SUBSET_HINT = "only allowed with the top-level 'testing_mode: true'"

# Every selection key of a perams or gen_perams computation.
SELECTION_KEYS = ("indices", "index_min", "index_max", "insertion_times", "insertion_time_min", "insertion_time_max")


def node_at(config: dict, path: tuple):
    """Return the value at `path` (a tuple of keys and list indices) inside `config`."""
    for part in path:
        config = config[part]
    return config


def gen_computation_sets(config: dict) -> list:
    """Return the computation_set of every gen_perams task of `config`. production.yaml's two gen_perams jobs write one
    generalized-perambulator stub, which holds one q^2max: a test that changes it changes it in all of them."""
    return [task["computation_set"] for job in config["jobs"] if job["type"] == "gen_perams"
            for task in job["gen_perambulator_tasks"]]  # fmt: skip


def set_momentum(config: dict, value) -> dict:
    """Set insertion_momentum_squared_max to `value` in every gen_perams task of `config` (see gen_computation_sets());
    return `config`."""
    for computation_set in gen_computation_sets(config):
        computation_set[MOMENTUM_KEY] = value
    return config


def production_off(testing=None) -> dict:
    """Return production.yaml with production mode off, and testing_mode set to `testing` unless it is None.

    production.yaml selects nothing but full sets, so the result is valid with any testing_mode; production mode is
    switched off so that testing_mode true is allowed at all.
    """
    config = load_fixture("production")
    config["paths"]["production"] = False
    if testing is not None:
        config["testing_mode"] = testing
    return config


def with_perams_selection(testing, **selection) -> dict:
    """production_off(testing) whose first perams computation is source time 0 plus the keys of `selection`."""
    config = production_off(testing)
    computations = node_at(config, PROD_PERAMS_COMP[:-1])
    computations[0] = {"source_time": 0, **selection}
    return config


def with_gen_computation(testing, source_time=0, sink_time=12, **selection) -> dict:
    """production_off(testing) whose first gen computation is (source_time -> sink_time) plus `selection`."""
    config = production_off(testing)
    computations = node_at(config, PROD_GEN_COMP[:-1])
    computations[0] = {"source_time": source_time, "sink_time": sink_time, **selection}
    return config


class TestingModeTest(unittest.TestCase):
    """The top-level testing_mode, and the rule that only it lets perams/gen_perams tasks select a subset."""

    def assert_valid(self, config: dict) -> None:
        self.assertIsNone(validation_error(config))

    def assert_refused(self, config: dict, *fragments: str) -> None:
        """Fail unless validation refuses `config` with a message containing every one of `fragments`."""
        message = validation_error(config)
        self.assertIsNotNone(message, "the yaml was accepted")
        for fragment in fragments:
            self.assertIn(fragment, message)

    # --- the switch itself ------------------------------------------------------------------------------------

    def test_default_is_false(self):
        self.assertIs(schema.testing_mode({}), False)
        self.assertIs(schema.testing_mode({"testing_mode": True}), True)
        # full.yaml selects subsets, which it may only because of its testing_mode: true.
        self.assert_refused(without(load_fixture("full"), ("testing_mode",)), SUBSET_HINT)

    def test_must_be_a_boolean(self):
        # A quoted "false" is a non-empty string (true for Python), and `testing_mode:` alone is None.
        for value in ("true", "false", 1, 0, None):
            with self.subTest(testing_mode=value):
                config = production_off()
                config["testing_mode"] = value  # set here: production_off(None) would leave the key out
                self.assert_refused(config, f"testing_mode must be a boolean (true/false), got {value!r}")

    def test_refused_in_production(self):
        config = load_fixture("production")
        config["testing_mode"] = True
        self.assert_refused(
            config,
            "paths.production is true, so testing_mode must be false",
            "wiki/The-run_details-yaml.md#production-mode",
        )
        config["testing_mode"] = False  # explicitly false: fine
        self.assert_valid(config)
        self.assert_valid(production_off(True))  # true without production: fine

    # --- perams -----------------------------------------------------------------------------------------------

    def test_perams_subsets_need_testing_mode(self):
        cases = [
            ({"indices": [0, 1, 2]}, "selects 3 of the 16 source LapH eigenvectors"),
            ({"index_min": 0, "index_max": 7}, "selects 8 of the 16 source LapH eigenvectors"),
            # index_max is clamped to 15, but the range still misses 0..2.
            ({"index_min": 3, "index_max": 99}, "selects 13 of the 16 source LapH eigenvectors"),
        ]
        for selection, problem in cases:
            with self.subTest(selection=selection):
                self.assert_refused(
                    with_perams_selection(None, **selection), f"{PERAMS_COMP_LABEL}: {problem}", SUBSET_HINT
                )
                self.assert_refused(with_perams_selection(False, **selection), SUBSET_HINT)
                self.assert_valid(with_perams_selection(True, **selection))

    def test_perams_full_set_accepted_without_testing_mode(self):
        # Like quda_laph, which accepts selection tags that give exactly all eigenvectors.
        for selection in (
            {},  # no selection keys: the default
            {"indices": list(range(16))},
            {"indices": list(reversed(range(16)))},  # the order of a list does not matter (a set)
            {"index_min": 0, "index_max": 15},
            {"index_min": -4, "index_max": 99},  # clamped to 0..15 by quda_laph
        ):
            with self.subTest(selection=selection):
                self.assert_valid(with_perams_selection(False, **selection))

    def test_index_min_beyond_the_last_eigenvector_is_refused(self):
        # quda_laph aborts on such an index_min (there is no eigenvector 16), even in testing mode. Checked for every
        # job type that has eigenvector ranges.
        bad = {"index_min": 16, "index_max": 20}
        message = ".index_min (16) must be below number_laph_eigvecs (16)"
        self.assert_refused(with_perams_selection(True, **bad), PERAMS_COMP_LABEL + message)
        self.assert_refused(with_gen_computation(True, **bad), GEN_COMP_LABEL + message)

    # --- gen_perams -------------------------------------------------------------------------------------------

    def test_default_insertion_gammas(self):
        # quda_laph's defaultInsertionGammas(): gamma1^i gamma2^j gamma3^k gamma4^l at gamma index g = i+2j+4k+8l.
        expected = (
            "1", "gamma1", "gamma2", "gamma1 gamma2",
            "gamma3", "gamma1 gamma3", "gamma2 gamma3", "gamma1 gamma2 gamma3",
            "gamma4", "gamma1 gamma4", "gamma2 gamma4", "gamma1 gamma2 gamma4",
            "gamma3 gamma4", "gamma1 gamma3 gamma4", "gamma2 gamma3 gamma4", "gamma1 gamma2 gamma3 gamma4",
        )  # fmt: skip
        self.assertEqual(schema.DEFAULT_INSERTION_GAMMAS, expected)

    def test_gen_gammas_other_than_the_defaults_need_testing_mode(self):
        defaults = list(schema.DEFAULT_INSERTION_GAMMAS)
        reordered = [defaults[1], defaults[0]] + defaults[2:]  # the right 16, but gamma index 0 and 1 swapped
        for gammas, problem in (
            (["gamma4"], "lists 1 Dirac matrix, not the 16 default ones"),
            (["gamma4", "gamma3 gamma5", "1"], "lists 3 Dirac matrices, not the 16 default ones"),
            (reordered, "lists 16 Dirac matrices, not the 16 default ones"),
        ):
            with self.subTest(gammas=gammas):
                config = production_off(False)
                node_at(config, PROD_GEN_CS)["insertion_gammas"] = gammas
                self.assert_refused(config, f"{GEN_CS_LABEL}.insertion_gammas: {problem}", SUBSET_HINT)
                config["testing_mode"] = True
                self.assert_valid(config)

    def test_gen_default_gammas_accepted_without_testing_mode(self):
        defaults = list(schema.DEFAULT_INSERTION_GAMMAS)
        # The same 16 matrices written with aliases (gammax..gammat, gamma0, identity) and an unquoted integer 1:
        # the comparison is made on the canonical names, as in quda_laph.
        alias = {"gamma1": "gammax", "gamma2": "gammay", "gamma3": "gammaz", "gamma4": "gammat"}
        aliased = [1] + [" ".join(alias[factor] for factor in name.split()) for name in defaults[1:]]
        aliased[8] = "identity gamma0"  # gamma4
        for gammas in (defaults, aliased):
            with self.subTest(gammas=gammas):
                config = production_off(False)
                node_at(config, PROD_GEN_CS)["insertion_gammas"] = gammas
                self.assert_valid(config)

    def test_gen_insertion_time_subsets_need_testing_mode(self):
        for selection, problem in (
            ({"insertion_times": [2, 4]}, "selects 2 insertion times, not exactly the 13 times from 0 to 12"),
            ({"insertion_times": [5]}, "selects 1 insertion time, not exactly the 13 times from 0 to 12"),
            ({"insertion_time_min": 2, "insertion_time_max": 10}, "selects 9 insertion times"),
            # More times than the default is not the default either, nor as many but shifted.
            ({"insertion_time_min": 0, "insertion_time_max": 13}, "selects 14 insertion times"),
            ({"insertion_time_min": 1, "insertion_time_max": 13}, "selects 13 insertion times, not exactly the 13"),
        ):
            with self.subTest(selection=selection):
                self.assert_refused(
                    with_gen_computation(False, **selection), f"{GEN_COMP_LABEL}: {problem}", SUBSET_HINT
                )
                self.assert_valid(with_gen_computation(True, **selection))
        # Backward (source 20 -> sink 12): the default is 12..20, so 0..12 is wrong.
        self.assert_refused(
            with_gen_computation(False, 20, 12, insertion_time_min=0, insertion_time_max=12),
            "not exactly the 9 times from 12 to 20",
        )
        # In testing mode any times in [0, T) are allowed, also outside source..sink.
        self.assert_valid(with_gen_computation(True, insertion_times=[30, 40]))

    def test_gen_default_insertion_times_accepted_without_testing_mode(self):
        for source_time, sink_time, selection in (
            (0, 12, {}),
            (0, 12, {"insertion_times": list(range(12, -1, -1))}),  # all 13, in any order
            (0, 12, {"insertion_time_min": 0, "insertion_time_max": 12}),
            (20, 12, {"insertion_time_min": 12, "insertion_time_max": 20}),  # backward
            (7, 7, {"insertion_times": [7]}),  # source = sink: the one time slice
        ):
            with self.subTest(source_time=source_time, sink_time=sink_time, selection=selection):
                self.assert_valid(with_gen_computation(False, source_time, sink_time, **selection))

    def test_gen_source_eigvec_subsets_need_testing_mode(self):
        self.assert_refused(
            with_gen_computation(False, indices=[1, 2]),
            f"{GEN_COMP_LABEL}: selects 2 of the 16 source LapH eigenvectors",
            SUBSET_HINT,
        )
        self.assert_valid(with_gen_computation(True, indices=[1, 2]))
        self.assert_valid(with_gen_computation(False, index_min=0, index_max=15))


# ---------------------------------------------------------------------------
# The momenta of the current: insertion_momentum_squared_max (quda_laph commit 5bec64d)
# ---------------------------------------------------------------------------

MOMENTUM_KEY = "insertion_momentum_squared_max"


class InsertionMomentumTest(TestingModeTest):
    """computation_set.insertion_momentum_squared_max of gen_perams tasks: q^2max of the momenta of the current.

    Required in production, optional elsewhere (default 0: quda_laph's own), an integer >= 0 without aliasing on the
    lattice, allowed in every mode, and one value per generalized-perambulator stub. production.yaml (24^3 x 48) has
    6, quda_laph's sample value; its gen_perams computation set is PROD_GEN_CS. (A subclass of TestingModeTest for its
    assert_valid()/assert_refused(); its own tests run here a second time, which does no harm.)
    """

    def test_required_in_production_only(self):
        self.assert_valid(load_fixture("production"))
        config = without(load_fixture("production"), PROD_GEN_CS + (MOMENTUM_KEY,))
        self.assert_refused(
            config,
            f"{GEN_CS_LABEL}: missing required key '{MOMENTUM_KEY}' - it is required in production mode",
            "wiki/Generalized-perambulators.md#momenta-of-the-current",
        )
        # Outside production it may be left out: quda_laph's default, 0 (zero momentum only) - in every task of the
        # stub, since a left-out key counts as 0.
        config["paths"]["production"] = False
        for computation_set in gen_computation_sets(config):
            computation_set.pop(MOMENTUM_KEY, None)
        self.assert_valid(config)
        self.assertEqual(schema.insertion_momentum_squared_max(node_at(config, PROD_GEN_CS)), 0)
        self.assertEqual(schema.insertion_momentum_squared_max(node_at(load_fixture("production"), PROD_GEN_CS)), 6)

    def test_allowed_in_testing_mode_and_zero_is_fine(self):
        # Not a subset of anything: testing mode neither needs nor restricts it.
        for testing in (False, True):
            for value in (0, 1, 6):
                with self.subTest(testing=testing, value=value):
                    self.assert_valid(set_momentum(production_off(testing), value))

    def test_wrong_values_are_refused(self):
        # A yaml bool is refused although Python counts True as 1; so are negative numbers, floats and strings.
        for value in (-1, True, False, 2.0, "6", None, [6]):
            with self.subTest(value=value):
                config = load_fixture("production")
                node_at(config, PROD_GEN_CS)[MOMENTUM_KEY] = value
                self.assert_refused(config, f"{GEN_CS_LABEL}.{MOMENTUM_KEY} must be an integer >= 0", repr(value))

    def test_aliasing_is_refused_per_direction(self):
        # The components run up to nmax = floor(sqrt(q^2max)), and quda_laph needs 2 nmax < L in X, Y and Z: on the
        # 24^3 lattice nmax <= 11, i.e. q^2max <= 143 (= 12^2 - 1).
        self.assert_valid(set_momentum(load_fixture("production"), 143))
        config = set_momentum(load_fixture("production"), 144)
        self.assert_refused(config, "= 144 is too large for the lattice", "direction X of extent 24",
                            "quda_laph needs 2 * 12 < 24")  # fmt: skip
        # Each spatial direction on its own (the time extent does not matter): Z of extent 8 allows nmax <= 3.
        for extents, direction in (([24, 24, 8, 48], "Z"), ([24, 8, 24, 48], "Y")):
            with self.subTest(extents=extents):
                config = load_fixture("production")
                config["ensemble"]["lattice_extents"] = extents  # the jobs' npartitions still divide them
                self.assert_valid(set_momentum(config, 15))  # nmax 3: fine
                self.assert_refused(set_momentum(config, 16), f"direction {direction} of extent 8")  # 2 * 4 >= 8

    def test_one_value_per_generalized_stub(self):
        # Two tasks writing the same stub with different q^2max: the momenta are part of the headers, so quda_laph
        # would abort on the second. Refused, also when one of them leaves the key out (which counts as 0).
        config = production_off()
        tasks = node_at(config, ("jobs", 1, "gen_perambulator_tasks"))
        tasks.append(copy.deepcopy(tasks[0]))
        self.assert_valid(config)  # the same value twice
        tasks[1]["computation_set"][MOMENTUM_KEY] = 2
        self.assert_refused(
            config,
            f"jobs[1].gen_perambulator_tasks[1].computation_set.{MOMENTUM_KEY} is 2, but "
            "jobs[1].gen_perambulator_tasks[0] writes the same generalized-perambulator stub",
            "with 6",
        )
        del tasks[1]["computation_set"][MOMENTUM_KEY]
        self.assert_refused(config, f"{MOMENTUM_KEY} is 0, but", "(a left-out key counts as 0)")
        # With its own stub, the second task may use any value.
        tasks[1]["file_list"]["file_name_stub"] = "/elsewhere/gen_{cfg}"
        self.assert_valid(config)

    def test_template_writes_the_tag_only_when_given(self):
        # <InsertionMomentumSquaredMax> right after <NumEigsInProjectBatch>, as in quda_laph's sample input; no tag
        # when the key is left out, so that quda_laph's default (0) applies.
        config = load_fixture("production")
        resolved = path_policy.resolve_job(config, config["jobs"][1], 100, datetime(2026, 1, 1))
        xml = render.render_input_xml(resolved.config, resolved.job, 100)
        # \s* allows the indentation between the two lines.
        self.assertRegex(
            xml,
            r"<NumEigsInProjectBatch>8</NumEigsInProjectBatch>\s*<InsertionMomentumSquaredMax>6</InsertionMomentumSquaredMax>\s*<Computation>",
        )
        self.assertEqual(xml.count("<InsertionMomentumSquaredMax>"), 1)
        config = without(production_off(), PROD_GEN_CS + (MOMENTUM_KEY,))
        resolved = path_policy.resolve_job(config, config["jobs"][1], 100, datetime(2026, 1, 1))
        self.assertNotIn("InsertionMomentumSquaredMax", render.render_input_xml(resolved.config, resolved.job, 100))


# ---------------------------------------------------------------------------
# Values of the wrong yaml type (a number, string or list where a mapping or list belongs)
# ---------------------------------------------------------------------------

# yaml locations in tests/quda_laph_run/fixtures/full.yaml, whose jobs are [0] perams, [1] gen_perams. The second
# task of the perams job is the one with an inverter.mg_preconditioner block (2 levels, 1 entry in `levels`).
FULL_PERAMS_TASK = ("jobs", 0, "perambulator_tasks", 1)
FULL_PERAMS_CS = FULL_PERAMS_TASK + ("computation_set",)
FULL_MG = FULL_PERAMS_TASK + ("inverter", "mg_preconditioner")
FULL_GEN_INVERTER = ("jobs", 1, "gen_perambulator_tasks", 0, "inverter")

# The yaml labels of those locations, as the messages print them.
PERAMS_TASK_LABEL = "jobs[0].perambulator_tasks[1]"
MG_LABEL = PERAMS_TASK_LABEL + ".inverter.mg_preconditioner"


class WrongTypesTest(unittest.TestCase):
    """A value of the wrong yaml type gets a one-line message, never a Python traceback.

    validation_error() only catches the SystemExit raised by schema._fail(). Any other exception
    (the TypeError or AttributeError these values used to cause) therefore makes the test error
    out, so each assert_refused() below also checks that no such exception is raised.
    """

    def assert_refused(self, config: dict, *fragments: str) -> None:
        """Fail unless validation refuses `config` with a message containing every one of `fragments`."""
        message = validation_error(config)
        self.assertIsNotNone(message, "the yaml was accepted")
        for fragment in fragments:
            self.assertIn(fragment, message)

    # --- jobs -------------------------------------------------------------------------------------------------

    def test_jobs_must_be_a_list(self):
        # A mapping of jobs (keyed by name, without the "-" of a list), a single job type written as a string,
        # and a number. The first two used to raise AttributeError ("'str' object has no attribute 'get'").
        for value in ({"perams": {"type": "perams"}}, "perams", 3):
            with self.subTest(jobs=value):
                config = load_fixture("full")
                config["jobs"] = value
                self.assertEqual(validation_error(config), f"{YAML_PATH}: 'jobs' must be a non-empty list")

    def test_each_job_must_be_a_mapping(self):
        # A bare "- perams" entry (a string), an empty "- " entry (None) and a nested list "- - type: perams".
        for value in ("perams", None, [{"type": "perams"}]):
            with self.subTest(job=value):
                config = load_fixture("full")
                config["jobs"][1] = value
                self.assert_refused(
                    config, "jobs[1] must be a mapping of the job's keys", "(e.g. '- type: perams')", f"got {value!r}"
                )

    # --- the computation_set of a perams task -----------------------------------------------------------------

    def test_perams_computation_set_must_be_a_mapping(self):
        # A number used to raise TypeError ("argument of type 'int' is not iterable"); a string or a list gave a
        # misleading "missing required key 'num_sinks_before_project'".
        for value in (4, "four", [4, 4, 4]):
            with self.subTest(computation_set=value):
                config = load_fixture("full")
                node_at(config, FULL_PERAMS_TASK)["computation_set"] = value
                self.assert_refused(config, f"{PERAMS_TASK_LABEL}.computation_set must be a mapping", f"got {value!r}")

    def test_perams_computations_must_be_a_list(self):
        # A number used to raise TypeError in enumerate(); a single computation written without the "-" (a mapping)
        # or a string was walked key by key or character by character.
        for value in (4, {"source_time": 8}, "source_time: 8"):
            with self.subTest(computations=value):
                config = load_fixture("full")
                node_at(config, FULL_PERAMS_CS)["computations"] = value
                self.assertEqual(
                    validation_error(config),
                    f"{YAML_PATH}: {PERAMS_TASK_LABEL}.computation_set: 'computations' must be a non-empty list",
                )

    # --- inverter.mg_preconditioner ---------------------------------------------------------------------------

    def test_mg_preconditioner_must_be_a_mapping(self):
        # A number used to raise TypeError at `"num_levels" not in mg`.
        for value in (2, "two levels", [2, [{"xyzt_block_extents": [4, 4, 4, 4]}]]):
            with self.subTest(mg_preconditioner=value):
                config = load_fixture("full")
                node_at(config, FULL_MG[:-1])["mg_preconditioner"] = value
                self.assert_refused(
                    config, f"{MG_LABEL} must be a mapping with the keys 'num_levels' and 'levels'", f"got {value!r}"
                )

    def test_num_levels_must_be_a_positive_integer(self):
        # "2" (quoted) used to raise TypeError at `len(levels) > num_levels`. A float, 0, a negative number and a yaml
        # bool (unquoted yes/true) are not a number of levels either.
        for value in ("2", 2.0, 0, -1, True):
            with self.subTest(num_levels=value):
                config = load_fixture("full")
                node_at(config, FULL_MG)["num_levels"] = value
                self.assertEqual(
                    validation_error(config),
                    f"{YAML_PATH}: {MG_LABEL}.num_levels must be a positive integer, got {value!r}",
                )

    def test_levels_must_be_a_list(self):
        # A number used to raise TypeError in len(); `levels:` with no value is None; a single level written without
        # the "-" is a mapping.
        for value in (5, None, {"xyzt_block_extents": [4, 4, 4, 4]}):
            with self.subTest(levels=value):
                config = load_fixture("full")
                node_at(config, FULL_MG)["levels"] = value
                self.assert_refused(
                    config, f"{MG_LABEL}.levels must be a list with one entry per multigrid level", f"got {value!r}"
                )

    def test_each_level_must_be_a_mapping(self):
        # A number or None made the template's `"xyzt_block_extents" in level` raise TypeError; a string silently
        # gave an empty <Level1> block.
        for value in (4, None, "xyzt_block_extents: [4, 4, 4, 4]"):
            with self.subTest(level=value):
                config = load_fixture("full")
                node_at(config, FULL_MG)["levels"].append(value)  # levels[1], after the fixture's valid levels[0]
                self.assert_refused(
                    config, f"{MG_LABEL}.levels[1] must be a mapping of that level's settings", f"got {value!r}"
                )

    def test_valid_mg_preconditioners_still_pass(self):
        # Fewer entries than num_levels (here none, or one empty level) is allowed: the other levels use quda_laph's
        # defaults. Both are rendered too, as generate_jobs.py would.
        for levels in ([], [{}], [{"xyzt_block_extents": [4, 4, 4, 4]}, {"null_space_dim": 24}]):
            with self.subTest(levels=levels):
                config = load_fixture("full")
                node_at(config, FULL_MG)["levels"] = levels
                self.assertIsNone(validation_error(config))
                render_every_file(config)

    def test_too_many_levels_still_refused(self):
        # The count check that existed before the type checks: 2 entries, but num_levels 1.
        config = load_fixture("full")
        node_at(config, FULL_MG)["num_levels"] = 1
        node_at(config, FULL_MG)["levels"].append({})
        self.assert_refused(config, f"{MG_LABEL}: mg_preconditioner.levels has 2 entries but num_levels=1")

    def test_gen_perams_mg_preconditioner_is_checked_too(self):
        # gen_perams tasks share _validate_mg_preconditioner() with perams tasks.
        config = load_fixture("full")
        node_at(config, FULL_GEN_INVERTER)["mg_preconditioner"] = {"num_levels": "2", "levels": []}
        self.assert_refused(
            config,
            "jobs[1].gen_perambulator_tasks[0].inverter.mg_preconditioner.num_levels must be a positive integer",
        )


class EigenvalueFileTest(unittest.TestCase):
    """The LapH eigenvalue file of perams and gen_perams jobs (laph_eigenvalues_file_name, quda_laph commit 54bb727).

    The key is optional (its default is the production layout's path), and schema._check_eigenvalue_files() refuses
    what quda_laph would refuse only after the queue wait (a clash with the smeared gauge file or the eigenvector
    file, compared as the HDF5 files quda_laph writes, with ".h5" appended where it appends it), and two eigenvalue
    files for one eigenvector file (the second would never be written).
    full.yaml's perams job is jobs[0] and its gen_perams job jobs[1]; they share the eigenvector stub
    smeared_quark_field_{cfg} and the eigenvalue file laph_eigenvalues_{cfg}, and have 32 LapH eigenvectors.
    """

    PERAMS, GEN = 0, 1

    def assert_valid(self, config: dict) -> None:
        self.assertIsNone(validation_error(config))

    def assert_refused(self, config: dict, *fragments: str) -> None:
        """Fail unless validation refuses `config` with a message containing every one of `fragments`."""
        message = validation_error(config)
        self.assertIsNotNone(message, "the yaml was accepted")
        for fragment in fragments:
            self.assertIn(fragment, message)

    def set_eigenvalue_files(self, config: dict, value) -> dict:
        """Give both jobs of full.yaml the eigenvalue file `value` (they share the stub, so they must share it)."""
        for job in (self.PERAMS, self.GEN):
            config["jobs"][job]["laph_eigenvalues_file_name"] = value
        return config

    def test_the_key_is_optional(self):
        # Left out in both jobs: the default (the production layout under the home folder) is used, and accepted.
        config = load_fixture("full")
        for job in (self.PERAMS, self.GEN):
            del config["jobs"][job]["laph_eigenvalues_file_name"]
        self.assert_valid(config)

    def test_must_be_a_non_empty_path(self):
        # Through path_policy.check_field(), like every path: yaml's None (an empty value), a number, a blank string.
        for value in (None, 12, "  "):
            with self.subTest(value=value):
                config = self.set_eigenvalue_files(load_fixture("full"), value)
                self.assert_refused(config, "jobs[0].laph_eigenvalues_file_name must be a non-empty path")

    def test_may_not_be_the_smeared_gauge_file(self):
        config = self.set_eigenvalue_files(load_fixture("full"), "smeared_gauge_field_{cfg}")
        self.assert_refused(
            config, "jobs[0].laph_eigenvalues_file_name ('smeared_gauge_field_{cfg}') is the same file as "
            "jobs[0].smeared_gauge_file_name", "quda_laph aborts"
        )  # fmt: skip
        # Spelled differently but the same file (path_policy.comparable() normalizes "./", and quda_laph appends
        # ".h5" to both names): refused too.
        for value in ("./smeared_gauge_field_{cfg}", "smeared_gauge_field_{cfg}.h5"):
            with self.subTest(value=value):
                config = self.set_eigenvalue_files(load_fixture("full"), value)
                self.assert_refused(config, "is the same file as jobs[0].smeared_gauge_file_name")

    def test_may_not_be_the_eigenvector_file(self):
        # The eigenvector file is smeared_quark_field_<cfg>.h5 (ONE file, quda_laph appends ".h5"): an eigenvalue file
        # of that name, with or without ".h5", is refused.
        for value in ("smeared_quark_field_{cfg}", "smeared_quark_field_{cfg}.h5"):
            with self.subTest(value=value):
                config = self.set_eigenvalue_files(load_fixture("full"), value)
                self.assert_refused(
                    config, "is the same file as the eigenvector file of jobs[0].smeared_quark_file_stub",
                    "quda_laph aborts"
                )  # fmt: skip
        # Names next to it are fine (".hdf5" is a name of its own: quda_laph appends nothing to it, nor ".h5" to it).
        for value in ("smeared_quark_field_{cfg}_eigvals", "smeared_quark_field_{cfg}.hdf5",
                      "smeared_quark_field_{cfg}_level.0"):  # fmt: skip
            with self.subTest(value=value):
                self.assert_valid(self.set_eigenvalue_files(load_fixture("full"), value))

    def test_jobs_sharing_the_eigenvector_stub_share_the_eigenvalue_file(self):
        # Different eigenvalue files for one eigenvector stub: refused (only the first job runs the eigensolve).
        config = load_fixture("full")
        config["jobs"][self.GEN]["laph_eigenvalues_file_name"] = "other_eigenvalues_{cfg}"
        self.assert_refused(
            config, "jobs[1].laph_eigenvalues_file_name ('other_eigenvalues_{cfg}') differs from "
            "jobs[0].laph_eigenvalues_file_name", "share the eigenvector file"
        )  # fmt: skip
        # One of them left out: its default differs from the other's written path - refused just the same.
        config = load_fixture("full")
        del config["jobs"][self.GEN]["laph_eigenvalues_file_name"]
        self.assert_refused(config, "jobs[1].laph_eigenvalues_file_name (its default)", "share the eigenvector file")
        # With different eigenvector stubs, the jobs may have different eigenvalue files ...
        config["jobs"][self.GEN]["smeared_quark_file_stub"] = "other_eigenvectors_{cfg}"
        self.assert_valid(config)
        # ... or the same one: quda_laph then writes it once and leaves it alone in the other job (same config and
        # smearing, so the same eigenvalues).
        self.assert_valid(self.set_eigenvalue_files(config, "laph_eigenvalues_{cfg}"))

    def test_the_rules_compare_the_spelled_out_production_paths(self):
        # production.yaml: the perams job leaves the eigenvalue file out (the layout's default, with {homefolder}),
        # the gen_perams job spells it out in full; the two are recognized as one file.
        self.assert_valid(load_fixture("production"))


class GenPairsPerFileTest(unittest.TestCase):
    """One generalized-perambulator file per pair of a stub: every computation of a pair selects the same insertion
    times and Dirac matrices (schema._check_gen_pairs_per_file()). quda_laph writes them into the file and refuses a
    second set. full.yaml (testing mode) has a gen_perams job jobs[1] with the pairs (0, 12) and (0, 14)."""

    def test_the_fixtures_are_accepted(self):
        for fixture in ("full", "edge", "production"):
            with self.subTest(fixture=fixture):
                self.assertIsNone(validation_error(load_fixture(fixture)))

    def test_one_pair_with_two_sets_of_insertion_times_is_refused(self):
        config = load_fixture("full")
        computations = config["jobs"][1]["gen_perambulator_tasks"][0]["computation_set"]["computations"]
        computations[1]["sink_time"] = 12  # the pair of computations[0], with other insertion times
        message = validation_error(config)
        self.assertIsNotNone(message)
        computations_of = "jobs[1].gen_perambulator_tasks[0].computation_set.computations"
        self.assertIn(f"{computations_of}[1] computes the pair 0 -> 12 of the generalized-perambulator stub "
                      "'quark_gen_perambs_{cfg}' with the insertion times [2, 4, 6, 8, 10], but "
                      f"{computations_of}[0] computes it with [2, 3, 4, 5, 6, 7, 8, 9, 10]", message)  # fmt: skip
        # The same insertion times (as a list instead of the range): one file, accepted.
        computations[1]["insertion_times"] = list(range(2, 11))
        self.assertIsNone(validation_error(config))

    def test_one_pair_with_two_lists_of_dirac_matrices_is_refused_across_jobs(self):
        config = load_fixture("full")
        other = copy.deepcopy(config["jobs"][1])
        other["name"] = "other"
        other["gen_perambulator_tasks"][0]["computation_set"]["insertion_gammas"] = ["gamma5"]
        config["jobs"].append(other)
        message = validation_error(config)
        self.assertIsNotNone(message)
        self.assertIn(f"jobs[{len(config['jobs']) - 1}].gen_perambulator_tasks[0].computation_set.computations[0] "
                      "computes the pair 0 -> 12",
                      message)  # fmt: skip
        self.assertIn("with the Dirac matrices ['gamma5']", message)
        # With its own stub, the second job writes other files: accepted.
        other["gen_perambulator_tasks"][0]["file_list"]["file_name_stub"] = "other_gen_{cfg}"
        self.assertIsNone(validation_error(config))


class JobFolderNameTest(unittest.TestCase):
    """The folders of jobs/: one per job and generation, jobs/<name>_timestamp<timestamp>/ (schema.job_folder_name())."""

    def test_name_and_timestamp(self):
        self.assertEqual(schema.job_folder_name("perams_cfg2000", "20261203_101010"),
                         "perams_cfg2000_timestamp20261203_101010")  # fmt: skip

    def test_the_timestamp_is_read_back(self):
        folder = schema.job_folder_name("perams_cfg2000", "20261203_101010")
        self.assertEqual(schema.job_folder_timestamp(folder, "perams_cfg2000"), "20261203_101010")

    def test_other_folders_have_no_timestamp_of_the_job(self):
        for folder in (
            "perams_cfg2000",  # a folder of the time before the timestamp
            "perams_cfg20000_timestamp20261203_101010",  # another config, whose name starts the same
            "gen_perams_cfg2000_timestamp20261203_101010",  # another job
            "perams_cfg2000_timestamp20261203",  # no time
            "perams_cfg2000_timestamp20261203_101010_x",  # something after the timestamp
            "perams_cfg2000_timestamp",  # no timestamp at all
        ):  # fmt: skip
            with self.subTest(folder=folder):
                self.assertIsNone(schema.job_folder_timestamp(folder, "perams_cfg2000"))

    def test_names_are_taken_literally(self):
        # Characters that mean something in a glob or a regular expression are compared as they are.
        self.assertEqual(schema.job_folder_timestamp("a[1].b_cfg0001_timestamp20260101_000000", "a[1].b_cfg0001"),
                         "20260101_000000")  # fmt: skip
        self.assertIsNone(schema.job_folder_timestamp("a1Xb_cfg0001_timestamp20260101_000000", "a[1].b_cfg0001"))

    def test_the_timestamp_pattern_matches_the_clock(self):
        # path_policy.TIMESTAMP_RE must recognize every {timestamp} path_policy.clock_values() writes.
        for moment in (datetime(2026, 1, 1), datetime(1999, 12, 31, 23, 59, 59), datetime(2026, 12, 3, 10, 10, 10)):
            with self.subTest(moment=moment):
                timestamp = path_policy.clock_values(moment)["timestamp"]
                self.assertTrue(path_policy.TIMESTAMP_RE.fullmatch(timestamp), timestamp)


if __name__ == "__main__":
    unittest.main()

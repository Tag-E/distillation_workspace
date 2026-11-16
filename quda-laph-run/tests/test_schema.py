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

Usage (from quda-laph-run/):
    python3 -m unittest discover tests        # run every test
    python3 tests/test_schema.py              # run this file's tests
"""
import contextlib
import copy
import io
import sys
import unittest
from datetime import datetime
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
# quda-laph-run/, put on sys.path so that `from scripts import ...` works however the test is
# started (the same trick generate_jobs.py and run_jobs.py use).
sys.path.insert(0, str(TESTS_DIR.parent))

from scripts import path_policy, render, schema  # noqa: E402  (import after the sys.path change above)

FIXTURES_DIR = TESTS_DIR / "fixtures"
FIXTURES = ["full", "edge", "production"]

# Stands in for the yaml's path; validate_config() only uses it in its error messages.
YAML_PATH = Path("test.yaml")


def load_fixture(name: str) -> dict:
    """Return a fresh copy of tests/fixtures/<name>.yaml, safe to modify."""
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
    """Render every generated file of every job of `config`, for every variant that runs it.

    Raises whatever rendering raises (e.g. jinja2's UndefinedError for a key a template needs
    but the yaml lacks, or a KeyError for a path placeholder without a value). The paths are
    fake: only rendering is tested, nothing is written. As in generate_jobs.py, the paths are
    filled in first (path_policy.resolve_job()) and the files rendered from the filled copies.
    """
    with contextlib.redirect_stdout(io.StringIO()):
        cfg = schema.resolve_cfg_list(config, YAML_PATH, None, None)[0]
    fake = Path("/fake")
    for variant in ("develop", "ccmake_compat"):
        for job in config["jobs"]:
            # generate_jobs.py refuses checks/merge jobs on non-develop builds.
            if variant != "develop" and job["type"] in ("checks", "merge"):
                continue
            name = schema.resolve_job_dir_name(job, cfg)
            resolved = path_policy.resolve_job(config, job, cfg, datetime(2026, 1, 1))
            # The XML renderer may print ccmake_compat warnings; they don't matter here.
            with contextlib.redirect_stderr(io.StringIO()):
                render.render_input_xml(resolved.config, resolved.job, cfg, variant)
            render.render_slurm_script(
                resolved.job, config["cluster"], name, cfg, variant, fake, fake, fake, fake,
                job_files=resolved.job_files, run_package_dir=fake,
            )  # fmt: skip
            # The submit script also renders the run-log header part of run_log_info.log.jinja.
            render.render_submit_script(
                resolved=resolved, name=name, cluster=config["cluster"], yaml_path=fake,
                generated_at=datetime(2026, 1, 1), run_dir=fake, run_package_dir=fake,
            )  # fmt: skip
            render.render_run_log_header(
                jobid="1", name=name, job=job, cluster=config["cluster"], cfg=cfg,
                yaml_path=fake, run_dir=fake, xml_path=fake, sh_path=fake, out_path=fake,
                log_path=fake, sbatch_cmd=["submit_job.sh"], submitted_at=datetime(2026, 1, 1),
                hostname="host", user="user",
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


class EigensolverTest(unittest.TestCase):
    """ensemble.eigensolver is required exactly when a perams or gen_perams job needs it."""

    def test_each_key_is_required_by_perams_job(self):
        # full.yaml's jobs: [0] checks, [1] perams, [2] merge, [3] gen_perams. The first job that
        # needs the eigensolver is jobs[1], so that is the one the message names.
        base = load_fixture("full")
        for key in schema.REQUIRED_EIGENSOLVER_KEYS:
            with self.subTest(key=key):
                message = validation_error(without(base, ("ensemble", "eigensolver", key)))
                self.assertIsNotNone(message)
                self.assertIn(f"missing required key 'ensemble.eigensolver.{key}'", message)
                self.assertIn("needed by jobs[1] (perams job)", message)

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
        self.assertIn("missing required key 'ensemble.eigensolver' - needed by jobs[1] (perams job)", message)

    def test_non_mapping_block_is_rejected(self):
        for value in (5, "low", [1, 2]):
            with self.subTest(eigensolver=value):
                config = load_fixture("full")
                config["ensemble"]["eigensolver"] = value
                message = validation_error(config)
                self.assertIsNotNone(message)
                self.assertIn("ensemble.eigensolver must be a mapping with the keys residual_tolerance, ", message)
                self.assertIn(f"got {value!r}", message)

    def test_not_needed_without_perams_or_gen_perams_jobs(self):
        # checks and merge jobs read perambulators already on disk: no eigensolver involved.
        config = load_fixture("full")
        config["jobs"] = [job for job in config["jobs"] if job["type"] in ("checks", "merge")]
        del config["ensemble"]["eigensolver"]
        self.assertIsNone(validation_error(config))
        render_every_file(config)  # and it renders


# ---------------------------------------------------------------------------
# testing_mode and the full-set rule (quda_laph commit 5a27c74)
# ---------------------------------------------------------------------------

# yaml locations in tests/fixtures/production.yaml (16 LapH eigenvectors, T = 48), whose jobs are [0] perams and
# [1] gen_perams. Its first perams computation is {source_time: 0, index_min: 0, index_max: 15}; its first gen
# computation is {source_time: 0, sink_time: 12} with no selection keys (default insertion times 0..12).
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
            "docs/The-run_details-yaml.md#production-mode",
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
        config = production_off(True)
        config["jobs"].append({
            "type": "checks",
            "slurm": {"nodes": 1, "gpus_per_node": 1, "npartitions": [1, 1, 1, 1]},
            "check_tasks": [{
                "file_list": {"file_name_stub": "p_{cfg}", "min_file_number": 0, "max_file_number": 1},
                "log_file_stub": "log_{cfg}",
                "checks": [dict(source_time=0, **bad)],
            }],
        })  # fmt: skip
        self.assert_refused(config, "jobs[2].check_tasks[0].checks[0]" + message)

    def test_checks_subsets_need_no_testing_mode(self):
        # full.yaml without its testing mode, and without the subsets of its perams/gen_perams jobs: its checks jobs
        # still check subsets, which LAPH_CHECK_PERAMBULATORS allows without testing mode (it only reads files).
        config = load_fixture("full")
        config["testing_mode"] = False
        for job in config["jobs"]:
            for task in job.get("perambulator_tasks", []) + job.get("gen_perambulator_tasks", []):
                task["computation_set"].pop("insertion_gammas", None)
                for computation in task["computation_set"]["computations"]:
                    for key in SELECTION_KEYS:
                        computation.pop(key, None)
        self.assert_valid(config)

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


if __name__ == "__main__":
    unittest.main()

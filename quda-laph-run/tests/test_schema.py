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
            render.render_slurm_script(resolved.job, config["cluster"], name, cfg, variant, fake, fake, fake, fake)
            render.render_submit_script(
                fake, fake, schema.xml_filename(job, cfg), name, resolved.written_relative_dirs
            )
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


if __name__ == "__main__":
    unittest.main()

#!/usr/bin/env python3
# /// script
# requires-python = ">=3.9"
# dependencies = [
#     "pyyaml",
#     "jinja2",
# ]
# ///
"""Tests of the path rules of scripts/path_policy.py, and of how the scripts apply them.

What is tested
--------------
  - the yaml checks (through schema.validate_config(), as the scripts call them): the new required keys
    cluster.userid, paths.homefolder and paths.production; the syntax of placeholders; where each placeholder may
    be used; the production layout and job types; the comparison of generalized and ordinary perambulator stubs;
  - the six job files of `paths` (input XML, submit script, SLURM job script, .out, .log, run-log stub): their
    defaults, {job}, the absolute-path rule, the characters of slurm_out_file, the production layout, collisions;
  - filling in the placeholders (path_policy.resolve_job()) and the folders it derives;
  - the file-system helpers (folders to create, missing gauge configurations, read-only folders), in a temporary
    folder;
  - submit_job.sh: the shell quoting of the folders it creates, and the RUN_DIR line run_jobs.py reads;
  - generate_jobs.py from end to end (main(), with the quda_laph build detection replaced by mocks, so no build
    is needed): the files written at their yaml paths and linked from jobs/<name>/, the overwrite question,
    followed by a real run of a generated submit script with a fake `sbatch`, which writes the run log;
  - guards: no template fills in placeholders itself, every string of the fixtures that holds a placeholder is a
    path field that path_policy.py knows, and the production layout is listed in full at the top of
    run_details/example.yaml and in wiki/The-run_details-yaml.md.

Usage (from the root of the repository; see wiki/Testing.md):
    ./run_checks.sh tests                                  # every test of the repository, in the test venv
    python3 -m unittest discover tests                     # the same, with any python3
    python3 tests/quda_laph_run/test_path_policy.py        # run this file's tests
"""

import contextlib
import copy
import io
import itertools
import json
import os
import shlex
import stat
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

# Optional[X]: an X or None, for the type annotations (X | None needs Python 3.10; the tests support 3.9).
from typing import Optional

from unittest import mock

import yaml

# This file is tests/quda_laph_run/test_path_policy.py: its folder holds the fixtures, and the root of the repository
# is two levels up. The code under test is in quda-laph-run/ at that root.
TESTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TESTS_DIR.parents[1]
RUN_PACKAGE_DIR = REPO_ROOT / "quda-laph-run"
# quda-laph-run/, put on sys.path so that `from scripts import ...`, `import generate_jobs` and `import run_jobs`
# work however the test is started (the same trick generate_jobs.py and run_jobs.py use).
sys.path.insert(0, str(RUN_PACKAGE_DIR))

import clean_devel_data  # noqa: E402  (imports after the sys.path change above)
import generate_jobs  # noqa: E402
import run_jobs  # noqa: E402
from scripts import devel_data, path_policy, render, schema  # noqa: E402

FIXTURES_DIR = TESTS_DIR / "fixtures"
FIXTURES = ["full", "edge", "production"]
# The documented example yaml that people copy (it lives with the scripts, not with the tests); some guards below
# check it like one more fixture.
EXAMPLE_YAML = RUN_PACKAGE_DIR / "run_details" / "example.yaml"

# Stands in for the yaml's path; the checks only use it in their error messages.
YAML_PATH = Path("test.yaml")

# The fixed moment of "generation": {date} = 20260101, {timestamp} = 20260101_123045.
GENERATED_AT = datetime(2026, 1, 1, 12, 30, 45)

# The byte strings of the fake quda_laph binary of the end-to-end tests, as an optimized build holds them (see
# tests/quda_laph_run/test_repo_paths.py): a current build has the task of gen_perams jobs, the attribute of its HDF5
# files (n_missing_records) and the literal of the minimum version 5deb7e3 (default_ins_times, 16 bytes of it).
FAKE_CURRENT_BUILD = (b"LAPH_GENER_PERAM", b"n_missing_record", b"default_ins_time")
# The piece of the error message that only a build against a QUDA without the exponentiated clover term holds
# (repo_paths.EXPONENTIAL_CLOVER_REFUSAL).
FAKE_EXPONENTIAL_CLOVER_REFUSAL = b"<ExponentialClover> needs a QUDA with the exponentiated clover term (the field"

# The yaml locations of some paths of the fixtures, used by several tests.
# full.yaml's jobs: [0] checks, [1] perams, [2] merge, [3] gen_perams.
FULL_PERAMS_EIGVECS = ("jobs", 0, "smeared_quark_file_stub")
FULL_PERAMS_STUB = ("jobs", 0, "perambulator_tasks", 0, "file_list", "file_name_stub")
FULL_GEN_STUB = ("jobs", 1, "gen_perambulator_tasks", 0, "file_list", "file_name_stub")
# The eigvecs job of full.yaml (jobs[2]) writes this eigenvector file; its perams job without smearing (jobs[3],
# run_smearing false) only READS it.
FULL_EIGVECS_JOB_STUB = ("jobs", 2, "smeared_quark_file_stub")
FULL_READ_EIGVECS = ("jobs", 3, "smeared_quark_file_stub")
# production.yaml's jobs: [0] perams, [1] gen_perams.
PROD_SMEARED_GAUGE = ("jobs", 0, "smeared_gauge_file_name")
PROD_EIGVECS = ("jobs", 0, "smeared_quark_file_stub")
PROD_EIGVALS = ("jobs", 0, "laph_eigenvalues_file_name")  # left out in production.yaml: its default is used
PROD_PERAMS_STUB = ("jobs", 0, "perambulator_tasks", 0, "file_list", "file_name_stub")
PROD_GEN_STUB = ("jobs", 1, "gen_perambulator_tasks", 0, "file_list", "file_name_stub")
PROD_GEN_ORDINARY_STUB = ("jobs", 1, "gen_perambulator_tasks", 0, "perambulator_file_list", "file_name_stub")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def load_fixture(name: str) -> dict:
    """Return a fresh copy of tests/quda_laph_run/fixtures/<name>.yaml, safe to modify."""
    return schema.load_yaml(FIXTURES_DIR / f"{name}.yaml")


def get_at(config: dict, location: tuple):
    """Return the value at `location` (a tuple of keys and list indices) in `config`."""
    node = config
    for part in location:
        node = node[part]
    return node


def set_at(config: dict, location: tuple, value) -> dict:
    """Set the value at `location` in `config` (in place) and return `config`, for one-line test set-ups."""
    get_at(config, location[:-1])[location[-1]] = value
    return config


def with_default_job_files(config: dict) -> dict:
    """Remove the six job-file keys from `paths` (in place) and return `config`: they then take their defaults,
    the production layout under paths.homefolder (full.yaml and edge.yaml give them explicitly)."""
    for spec in path_policy.JOB_FILE_FIELDS:
        config["paths"].pop(spec.key, None)
    return config


# The file-name endings of the job files whose default path is <home>/<kind>/<ensemble>/cfg<cfg>_<job>_timestamp<ts>_
# <kind><extension> (path_policy.PRODUCTION_LAYOUT), by kind.
JOB_FILE_EXTENSIONS = {"input_xml": ".xml", "submit_script": ".sh", "slurm_job": ".sh", "slurm_out": ".out",
                       "quda_laph_log": ".log"}  # fmt: skip


def default_job_file(home: Path, kind: str, cfg: int, job: str, ensemble: str = "ens-name",
                     generated_at: datetime = GENERATED_AT) -> Path:  # fmt: skip
    """Return the default path of one file of a job, generated at `generated_at`, under the home folder `home`.

    E.g. default_job_file(home, "input_xml", 2000, "perams") is
    <home>/input_xml/ens-name/cfg2000_perams_timestamp20260101_123045_input_xml.xml: the file's kind, the ensemble,
    the config number, the job and the {timestamp} of its generation, as path_policy.PRODUCTION_LAYOUT spells it.
    Written out here rather than taken from the table, so that the tests check the table too.
    """
    timestamp = path_policy.clock_values(generated_at)["timestamp"]
    return home / kind / ensemble / f"cfg{cfg}_{job}_timestamp{timestamp}_{kind}{JOB_FILE_EXTENSIONS[kind]}"


def job_folder(jobs_root: Path, name: str, generated_at: datetime = GENERATED_AT) -> Path:
    """Return the folder of one generation of the job `name` in jobs/: <jobs_root>/<name>_timestamp<timestamp>."""
    return jobs_root / f"{name}_timestamp{path_policy.clock_values(generated_at)['timestamp']}"


def label_of(location: tuple) -> str:
    """Return the yaml label of `location` as the messages write it, e.g. "jobs[1].perambulator_tasks[0].file"."""
    label = ""
    for part in location:
        label += f"[{part}]" if isinstance(part, int) else (f".{part}" if label else part)
    return label


def validation_error(config: dict):
    """Validate `config` like generate_jobs.py does; return None if it passes, else the printed message.

    schema reports a problem by printing "<yaml>: <message>" to stderr and calling sys.exit(1), which raises
    SystemExit; that is caught here and the message returned (without the "<yaml>: " prefix).
    """
    stderr = io.StringIO()
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(stderr):
        try:
            schema.validate_config(config, YAML_PATH)
            schema.resolve_cfg_list(config, YAML_PATH, None, None)
        except SystemExit:
            return stderr.getvalue().strip()[len(f"{YAML_PATH}: ") :]
    return None


class CheckMixin:
    """Assertions shared by the test classes below."""

    def assert_valid(self, config: dict):
        self.assertIsNone(validation_error(config))

    def assert_refused(self, config: dict, *fragments: str):
        """Assert that validation fails, with a message that contains every one of `fragments`."""
        message = validation_error(config)
        self.assertIsNotNone(message, "the yaml was accepted, but should have been refused")
        for fragment in fragments:
            self.assertIn(fragment, message)


# ---------------------------------------------------------------------------
# The yaml checks
# ---------------------------------------------------------------------------


class FixturesTest(unittest.TestCase, CheckMixin):
    """Every fixture is valid, so the other tests can start from them."""

    def test_fixtures_are_valid(self):
        for fixture in FIXTURES:
            with self.subTest(fixture=fixture):
                self.assert_valid(load_fixture(fixture))


class RequiredKeysTest(unittest.TestCase, CheckMixin):
    """cluster.userid, paths.homefolder and paths.production are required, with sensible values."""

    def test_each_new_key_is_required(self):
        for section, key in (("cluster", "userid"), ("paths", "homefolder"), ("paths", "production")):
            with self.subTest(key=f"{section}.{key}"):
                config = load_fixture("full")
                del config[section][key]
                self.assertEqual(validation_error(config), f"missing required key '{section}.{key}'")

    def test_production_must_be_a_boolean(self):
        # A quoted "false" is a non-empty string, which Python treats as true: it must not slip through.
        for value in ("false", "no", 0, 1, None):
            with self.subTest(production=value):
                config = set_at(load_fixture("full"), ("paths", "production"), value)
                self.assert_refused(config, "paths.production must be a boolean (true/false)")

    def test_userid_must_be_a_login_name(self):
        cases = [
            (123, "cluster.userid must be your login name"),  # unquoted digits: an int
            (True, "cluster.userid must be your login name"),  # unquoted yes/true: a bool
            ("", "cluster.userid must be your login name"),
            ("doe 1", "must be a login name"),
            ("../x", "must be a login name"),
            ("..", "must be a login name"),
        ]
        for value, fragment in cases:
            with self.subTest(userid=value):
                self.assert_refused(set_at(load_fixture("full"), ("cluster", "userid"), value), fragment)


class PlaceholderSyntaxTest(unittest.TestCase, CheckMixin):
    """Only {name} placeholders of path_policy.PLACEHOLDERS, written plainly, are accepted in a path."""

    def test_malformed_paths_are_refused(self):
        label = label_of(FULL_PERAMS_EIGVECS)
        cases = [
            ("sq_{nope}", "unknown placeholder {nope}"),
            ("sq_{}", "unknown placeholder {}"),  # positional
            ("sq_{0}", "unknown placeholder {0}"),  # positional
            ("sq_{cfg.real}", "unknown placeholder {cfg.real}"),  # attribute access
            ("sq_{cfg[0]}", "unknown placeholder {cfg[0]}"),  # index access
            ("sq_{cfg!r}", "without '!r'"),  # conversion
            ("sq_{cfg:{w}}", "nested placeholders"),
            ("sq_{cfg:s}", "invalid format spec 's'"),  # not a spec an integer accepts
            ("sq_{date:>9}", "only {cfg} may have a format spec"),
            ("sq{{x}}", "literal curly braces"),
            ("sq_{cfg", "unbalanced curly braces"),
            ("sq_}cfg", "unbalanced curly braces"),
            ("eigvecs/{cfg}/", "ends in '/'"),
            ("", "must be a non-empty path"),
            ("   ", "must be a non-empty path"),
            (5, "must be a non-empty path"),
            (None, "must be a non-empty path"),
        ]
        for value, fragment in cases:
            with self.subTest(value=value):
                config = set_at(load_fixture("full"), FULL_PERAMS_EIGVECS, value)
                self.assert_refused(config, label, fragment)

    def test_every_placeholder_is_accepted_in_a_written_path(self):
        # {job} is only for the job files (see JobFilesTest), {tsrc} and {tsnk} only for the stubs of the (generalized)
        # perambulators (see test_h5_manifest.py: H5ConfigRulesTest); every other placeholder is fine in a written stub.
        job_level = [name for name in path_policy.PLACEHOLDERS if name not in path_policy.UNIT_PLACEHOLDERS]
        every = "/".join("{" + name + "}" for name in job_level if name != "job")
        self.assert_valid(set_at(load_fixture("full"), FULL_PERAMS_EIGVECS, every + "/eigenvector"))
        # In a job file, every job-level placeholder is accepted, {job} included ({homefolder} first: absolute).
        others = "/".join("{" + name + "}" for name in job_level if name != "homefolder")
        self.assert_valid(set_at(load_fixture("full"), ("paths", "input_xml_file"), f"{{homefolder}}/{others}/in.xml"))
        # In the generalized perambulators' stub, every placeholder but {job} is accepted: {tsrc} and {tsnk} too.
        everything = "/".join("{" + name + "}" for name in path_policy.PLACEHOLDERS if name != "job")
        config = set_at(load_fixture("full"), FULL_GEN_STUB, f"{everything}.h5")
        self.assert_valid(config)

    def test_cfg_format_spec_still_works(self):
        # {cfg:05d} worked in stubs before these rules (str.format()), and still does.
        config = set_at(load_fixture("full"), FULL_PERAMS_EIGVECS, "sq_{cfg:05d}")
        self.assert_valid(config)
        resolved = path_policy.resolve_job(config, config["jobs"][0], 42, GENERATED_AT)
        self.assertEqual(resolved.job["smeared_quark_file_stub"], "sq_00042")

    def test_gauge_config_file_still_needs_a_literal_cfg(self):
        for value in ("/data/cfg.lime", "/data/cfg_{cfg:04d}.lime"):
            with self.subTest(value=value):
                config = set_at(load_fixture("full"), ("paths", "gauge_config_file"), value)
                self.assertEqual(validation_error(config), "paths.gauge_config_file must contain a '{cfg}' placeholder")

    def test_homefolder_rules(self):
        cases = [
            ("/h/{cfg}", "may not use {cfg}: the home folder is the same for every config number"),
            ("/h/{homefolder}", "may not use {homefolder}: it would refer to itself"),
            ("relative/home", "paths.homefolder must be an absolute path"),
            ("{userid}/home", "paths.homefolder must be an absolute path"),
        ]
        for value, fragment in cases:
            with self.subTest(homefolder=value):
                self.assert_refused(set_at(load_fixture("full"), ("paths", "homefolder"), value), fragment)
        # The clock and the names from the yaml are fine in the home folder.
        self.assert_valid(set_at(load_fixture("full"), ("paths", "homefolder"), "/h/{account}/{userid}/{date}"))

    def test_clock_placeholders_are_refused_in_paths_that_are_only_read(self):
        # Another run of generate_jobs.py wrote those files, at another time: {date}/{timestamp} can't find them.
        for location in (("paths", "gauge_config_file"), FULL_READ_EIGVECS):
            for name in path_policy.CLOCK_PLACEHOLDERS:
                with self.subTest(location=label_of(location), placeholder=name):
                    config = set_at(load_fixture("full"), location, f"/data/{{{name}}}/x_{{cfg}}")
                    self.assert_refused(config, label_of(location), f"may not use {{{name}}}: this path is only read")

    def test_clock_placeholders_are_fine_where_jobs_write(self):
        config = load_fixture("full")
        set_at(config, ("paths", "output_dir"), "/scratch/runs/{date}")
        set_at(config, FULL_PERAMS_EIGVECS, "eig_{timestamp}/{cfg}/eigenvector")
        self.assert_valid(config)


class ComponentValuesTest(unittest.TestCase, CheckMixin):
    """{account}, {userid}, {ensemble_name}, {flavor} and {job} must be plain folder names - but only if a path uses
    them."""

    def test_ensemble_name_used_in_a_path_must_be_a_folder_name(self):
        config = load_fixture("full")  # its six job files and its data paths are given, without {ensemble_name}
        set_at(config, ("ensemble", "name"), "ens/one")
        # No path uses {ensemble_name}: the name only goes into the XML ...
        self.assert_valid(config)
        # ... until one does.
        set_at(config, FULL_PERAMS_EIGVECS, "/eig/{ensemble_name}/{cfg}/eigenvector")
        self.assert_refused(
            config,
            f"ensemble.name 'ens/one' is used in a path ({{ensemble_name}}, e.g. by {label_of(FULL_PERAMS_EIGVECS)})",
        )

    def test_the_default_eigenvalue_file_uses_the_ensemble_name(self):
        # edge.yaml's ensemble name is no folder name, so it gives every path that would use it - the job files, the
        # HDF5 paths and the LapH eigenvalue file of both jobs. Left out, the eigenvalue file takes its default,
        # which uses {ensemble_name}: refused, with a message naming the default as the user.
        config = load_fixture("edge")
        self.assert_valid(copy.deepcopy(config))
        for job in (0, 1):
            del config["jobs"][job]["laph_eigenvalues_file_name"]
        name = config["ensemble"]["name"]
        self.assert_refused(
            config,
            f"ensemble.name {name!r} is used in a path ({{ensemble_name}}, e.g. by "
            "jobs[0].laph_eigenvalues_file_name (its default))",
        )

    def test_flavor_used_in_a_path_must_be_a_folder_name(self):
        # {flavor} is ensemble.action.flavor. No path of full.yaml uses it, so a flavor "u/d" only goes into the XML's
        # <Flavor> ...
        config = set_at(load_fixture("full"), ("ensemble", "action", "flavor"), "u/d")
        self.assert_valid(config)
        # ... but in a perambulator stub it would add a folder level, so it is refused there.
        set_at(config, FULL_GEN_STUB, "gen_{flavor}_{cfg}")
        self.assert_refused(
            config, f"ensemble.action.flavor 'u/d' is used in a path ({{flavor}}, e.g. by {label_of(FULL_GEN_STUB)})"
        )

    def test_the_default_job_files_use_the_ensemble_name(self):
        # Left out, the job files take their defaults, {homefolder}/<kind>/{ensemble_name}/...: the message says so.
        config = with_default_job_files(set_at(load_fixture("full"), ("ensemble", "name"), "ens/one"))
        self.assert_refused(
            config,
            "ensemble.name 'ens/one' is used in a path ({ensemble_name}, e.g. by paths.input_xml_file (its default))",
        )

    def test_account_used_in_a_path_must_be_a_folder_name(self):
        # ".." passes the Slurm account check, but would climb out of a folder.
        config = set_at(load_fixture("full"), ("cluster", "account"), "..")
        self.assert_valid(config)
        set_at(config, ("paths", "output_dir"), "/scratch/{account}/runs")
        self.assert_refused(config, "cluster.account '..' is used in a path ({account}, e.g. by paths.output_dir)")

    def test_production_counts_as_using_every_name_of_the_layout(self):
        config = set_at(load_fixture("production"), ("ensemble", "name"), "A 653")
        self.assert_refused(config, "ensemble.name 'A 653' is used in a path ({ensemble_name}, e.g. by")

    def test_job_names_used_in_a_path_must_be_folder_names(self):
        # full.yaml's job files use {job}; a job `name` with a space would put the space into those paths.
        config = set_at(load_fixture("full"), ("jobs", 0, "name"), "my perams")
        self.assert_refused(
            config,
            "jobs[0]: the job's name 'my perams' is used in a path ({job}, e.g. by paths.input_xml_file), so it must "
            "be a plain folder name",
        )
        # Without {job} in any path (all six job files given without it), the name is free again.
        for spec in path_policy.JOB_FILE_FIELDS:
            set_at(config, ("paths", spec.key), f"/jobfiles/{spec.key}_{{cfg}}")
        self.assert_valid(config)


class ProductionTest(unittest.TestCase, CheckMixin):
    """With paths.production true, the layout of path_policy.PRODUCTION_LAYOUT and its job types are enforced."""

    def test_each_constrained_path_must_follow_the_layout(self):
        data = "{homefolder}/h5_data/{ensemble_name}"  # the folder of an ensemble's data in the layout
        tag = "_ens{ensemble_name}_cfg{cfg}.h5"  # the end of each data file name in the layout
        cases = [
            (("paths", "homefolder"), "/p/scratch/{account}/{userid}/prod", "homefolder"),
            # The run directories: one folder per ensemble, and never relative (that would be relative to wherever
            # generate_jobs.py happens to be started).
            (("paths", "output_dir"), "{homefolder}/runs", "run_dirs"),
            (("paths", "output_dir"), "run_folders/{ensemble_name}", "run_dirs"),
            (PROD_SMEARED_GAUGE, "sg_{cfg}", "smeared_gauge"),  # relative: into the run directory
            (PROD_SMEARED_GAUGE, f"{data}/smeared_gauge_field/cfg{{cfg}}/sg", "smeared_gauge"),
            (PROD_EIGVECS, f"{data}/eigvecs/cfg{{cfg}}/eigenvector{tag}", "eigenvectors"),
            # The folder of the layout, with a file name that does not hold the ensemble and config.
            (PROD_EIGVECS, f"{data}/eigenvectors/cfg{{cfg}}/eigenvector.h5", "eigenvectors"),
            # The layout of the earlier binary files (and the same name without ".h5", which quda_laph would append:
            # production wants the name exactly as in the layout).
            (PROD_EIGVECS, "{homefolder}/binary_data/{ensemble_name}/eigenvectors/cfg{cfg}/eigenvector"
             "_ens{ensemble_name}_cfg{cfg}", "eigenvectors"),
            (PROD_EIGVECS, f"{data}/eigenvectors/cfg{{cfg}}/eigenvector_ens{{ensemble_name}}_cfg{{cfg}}",
             "eigenvectors"),
            # The perambulators without the source-time folder, without {tsrc} (quda_laph would append _tsrc<t>) and
            # without the flavor in their name.
            (PROD_PERAMS_STUB, f"{data}/perambulators/cfg{{cfg}}/perambulator_{{flavor}}_tsrc{{tsrc}}{tag}",
             "perambulators"),
            (PROD_PERAMS_STUB, f"{data}/perambulators/cfg{{cfg}}/perambulator_{{flavor}}{tag}", "perambulators"),
            (PROD_PERAMS_STUB, f"{data}/perambulators/cfg{{cfg}}/tsrc{{tsrc}}/perambulator_tsrc{{tsrc}}{tag}",
             "perambulators"),
            (PROD_GEN_STUB, f"{data}/gen/cfg{{cfg}}/tsrc{{tsrc}}/tsnk{{tsnk}}/gen_perambulator_{{flavor}}_tsrc{{tsrc}}"
             f"_tsnk{{tsnk}}{tag}", "gen_perambulators"),
            (PROD_GEN_ORDINARY_STUB, "perambs_{cfg}", "perambulators"),
            # Same path, but {cfg} written with a format spec: production wants {cfg} exactly as in the layout.
            (PROD_EIGVECS, f"{data}/eigenvectors/cfg{{cfg:04d}}/eigenvector{tag}", "eigenvectors"),
            # The LapH eigenvalue file (optional key, but fixed in production like the others): in the eigenvector
            # folder, relative, and named like the eigenvectors.
            (PROD_EIGVALS, f"{data}/eigenvectors/cfg{{cfg}}/eigenvalue{tag}", "eigenvalues"),
            (PROD_EIGVALS, "eigenvalues_{cfg}", "eigenvalues"),
            (PROD_EIGVALS, f"{data}/eigenvalues/cfg{{cfg}}/eigenvector{tag}", "eigenvalues"),
        ]  # fmt: skip
        for location, value, content in cases:
            with self.subTest(location=label_of(location), value=value):
                config = set_at(load_fixture("production"), location, value)
                template = path_policy.PRODUCTION_LAYOUT[content]
                self.assert_refused(
                    config,
                    f"paths.production is true, so {label_of(location)} must be {template!r}",
                    f"got {value!r}",
                    "wiki/The-run_details-yaml.md#production-mode",
                )

    def test_the_message_shows_the_paths_spelled_out(self):
        config = set_at(load_fixture("production"), PROD_EIGVECS, "{homefolder}/eig/{cfg}/e")
        message = validation_error(config)
        home = "/p/scratch/testproj/doe1/production"
        self.assertIn(
            f"(here '{home}/h5_data/A653/eigenvectors/cfg{{cfg}}/eigenvector_ensA653_cfg{{cfg}}.h5')", message
        )
        self.assertIn(f"(= '{home}/eig/{{cfg}}/e')", message)

    def test_equivalent_spellings_are_accepted(self):
        config = load_fixture("production")
        # Written out in full, with a trailing "/" on the home folder and a doubled "/" in a stub: same paths.
        set_at(config, ("paths", "homefolder"), "/p/scratch/testproj/doe1/production/")
        doubled = "/p/scratch/testproj/doe1/production//h5_data/A653/eigenvectors/cfg{cfg}/eigenvector_ensA653_cfg"
        set_at(config, PROD_EIGVECS, doubled + "{cfg}.h5")
        set_at(config, ("paths", "output_dir"), "/p/scratch/testproj/doe1/production/run_folders/A653")
        self.assert_valid(config)

    def test_the_home_folder_may_carry_a_suffix(self):
        # production_<anything without "/"> next to production itself: several production trees side by side
        # (path_policy.PRODUCTION_HOMEFOLDER_SUFFIX_RE). The rest of the layout follows the home folder, so the
        # fixture's other paths ({homefolder}/...) stay valid.
        # The fixture also spells some paths out in full (/p/scratch/.../production/...): they move along, through a
        # JSON round trip of the whole yaml.
        for base in ("production", "production_A653", "production_test_2", "production_campaign.1"):
            with self.subTest(base=base):
                text = json.dumps(load_fixture("production")).replace("/production/", f"/{base}/")
                config = json.loads(text)
                for home in (f"/p/scratch/{{account}}/{{userid}}/{base}", f"/p/scratch/testproj/doe1/{base}/"):
                    self.assert_valid(set_at(config, ("paths", "homefolder"), home))

    def test_the_home_folder_suffix_is_one_folder_of_the_right_name(self):
        for home in (
            "/p/scratch/{account}/{userid}/prod",
            "/p/scratch/{account}/{userid}/production_",  # "_" with nothing after it
            "/p/scratch/{account}/{userid}/productionA653",  # no "_"
            "/p/scratch/{account}/{userid}/production/x",  # a sub-folder
            "/p/scratch/{account}/{userid}/production_a/x",
            "/p/scratch/{account}/other/production_A653",  # another parent folder
        ):
            with self.subTest(home=home):
                config = set_at(load_fixture("production"), ("paths", "homefolder"), home)
                self.assert_refused(config, "paths.homefolder must be", "production_*", f"got {home!r}")

    def test_the_home_folder_may_not_use_the_clock(self):
        # One tree per batch would hide the partial HDF5 files a rerun has to complete.
        for name in ("date", "timestamp"):
            with self.subTest(name=name):
                home = f"/p/scratch/{{account}}/{{userid}}/production_{{{name}}}"
                config = set_at(load_fixture("production"), ("paths", "homefolder"), home)
                self.assert_refused(config, f"paths.homefolder may not use {{{name}}}")

    def test_the_flavor_is_filled_in_before_comparing(self):
        # production.yaml spells out a perambulator stub in full, with the flavor "ud" written out (the
        # perambulator_file_list of its gen_perams task): accepted while ensemble.action.flavor is ud, as {flavor} is
        # filled in before the paths are compared - and refused for another flavor, whose perambulators have other
        # names.
        config = load_fixture("production")
        self.assert_valid(config)
        set_at(config, ("ensemble", "action", "flavor"), "s")
        self.assert_refused(
            config,
            f"paths.production is true, so {label_of(PROD_GEN_ORDINARY_STUB)} must be",
            "/perambulator_s_tsrc{tsrc}_ensA653_cfg{cfg}.h5')",
        )

    def test_only_the_gauge_config_is_free(self):
        # The gauge configuration is the one input of a production job (it only reads it), so it may be anywhere.
        # Every path the jobs write is fixed: see test_each_constrained_path_must_follow_the_layout above, and
        # GuardTest.test_every_written_path_is_fixed_in_production for the rule itself.
        config = load_fixture("production")
        set_at(config, ("paths", "gauge_config_file"), "/other/cfg_{cfg}.lime")
        self.assert_valid(config)

    def test_production_off_allows_any_layout(self):
        config = set_at(load_fixture("production"), ("paths", "production"), False)
        set_at(config, ("paths", "homefolder"), "/somewhere/else")
        set_at(config, PROD_EIGVECS, "eigvecs_{cfg}")
        self.assert_valid(config)

    def test_the_eigenvector_file_a_job_reads_follows_the_layout_too(self):
        # production.yaml's gen_perams job without smearing (jobs[3]) READS the eigenvector file; in production it must
        # still be the layout's, so that it is the file of the config's eigvecs job.
        location = ("jobs", 3, "smeared_quark_file_stub")
        config = set_at(load_fixture("production"), location, "/somewhere/else/eig_{cfg}.h5")
        self.assert_refused(config, f"paths.production is true, so {label_of(location)} must be",
                            path_policy.PRODUCTION_LAYOUT["eigenvectors"])  # fmt: skip
        self.assert_valid(set_at(config, ("paths", "production"), False))
        # The smeared gauge field may be left out (production.yaml's eigvecs job does); given, it must follow the
        # layout like every other path a job writes.
        config = set_at(load_fixture("production"), ("jobs", 2, "smeared_gauge_file_name"), "/somewhere/sg_{cfg}.h5")
        self.assert_refused(config, "paths.production is true, so jobs[2].smeared_gauge_file_name must be")

    def test_the_layout_table_is_the_only_source_of_the_rules(self):
        # Changing PRODUCTION_LAYOUT is all it takes to change the production structure.
        new_template = "{homefolder}/eigvecs/{ensemble_name}/{cfg}/ev"
        with mock.patch.dict(path_policy.PRODUCTION_LAYOUT, {"eigenvectors": new_template}):
            self.assert_refused(load_fixture("production"), label_of(PROD_EIGVECS), repr(new_template))
            config = load_fixture("production")
            for index in range(len(config["jobs"])):  # every job names the eigenvector file, written or read
                set_at(config, ("jobs", index, "smeared_quark_file_stub"), new_template)
            self.assert_valid(config)


class GenPeramsStubsTest(unittest.TestCase, CheckMixin):
    """A generalized stub may not be an ordinary one, however the two are spelled."""

    def test_same_stub_spelled_differently_is_caught(self):
        # full.yaml's home folder is /fake/scratch/home. Neither spelling is the normalized form of the other
        # as written, so only comparing both in path_policy.comparable() form finds the clash.
        config = load_fixture("full")
        set_at(config, FULL_PERAMS_STUB, "{homefolder}/pp_{cfg}")
        set_at(config, FULL_GEN_STUB, "/fake/scratch/home/./pp_{cfg}")
        self.assert_refused(
            config,
            f"{label_of(FULL_GEN_STUB)} ('/fake/scratch/home/./pp_{{cfg}}') is also used by "
            f"{label_of(FULL_PERAMS_STUB)}",
            "generalized perambulators need their own stub",
        )

    def test_a_task_whose_two_stubs_are_equal_is_caught(self):
        config = load_fixture("full")
        ordinary = ("jobs", 1, "gen_perambulator_tasks", 0, "perambulator_file_list", "file_name_stub")
        set_at(config, FULL_GEN_STUB, get_at(config, ordinary))
        self.assert_refused(config, f"is also used by {label_of(ordinary)}")


class JobFilesTest(unittest.TestCase, CheckMixin):
    """The six job-file keys of `paths`: optional with the production layout as default, absolute, {job}."""

    def test_defaults_are_the_production_layout(self):
        config = with_default_job_files(load_fixture("full"))
        self.assert_valid(config)
        resolved = path_policy.resolve_job(config, config["jobs"][0], 2000, GENERATED_AT, where="jobs[0]")
        home = "/fake/scratch/home"
        # Every job file but the run-log stub carries the {timestamp} of GENERATED_AT (2026-01-01 12:30:45), so that
        # generating the same job again later gives new files instead of overwriting these.
        self.assertEqual(
            resolved.job_files,
            {
                "input_xml_file": f"{home}/input_xml/ens-name/cfg2000_perams_timestamp20260101_123045_input_xml.xml",
                "submit_script_file": (
                    f"{home}/submit_script/ens-name/cfg2000_perams_timestamp20260101_123045_submit_script.sh"
                ),
                "slurm_job_file": f"{home}/slurm_job/ens-name/cfg2000_perams_timestamp20260101_123045_slurm_job.sh",
                "slurm_out_file": f"{home}/slurm_out/ens-name/cfg2000_perams_timestamp20260101_123045_slurm_out.out",
                "quda_laph_log_file": (
                    f"{home}/quda_laph_log/ens-name/cfg2000_perams_timestamp20260101_123045_quda_laph_log.log"
                ),
                "run_log_stub": f"{home}/run_logs/ens-name/cfg2000",
            },
        )
        # Another generation of the same job, a second later: every job file is a new one; the run-log stub stays
        # (the run logs' names hold their submission time and job id, so they never collide anyway).
        later = path_policy.resolve_job(config, config["jobs"][0], 2000, datetime(2026, 1, 1, 12, 30, 46))
        for key, path in resolved.job_files.items():
            with self.subTest(key=key):
                if key == "run_log_stub":
                    self.assertEqual(later.job_files[key], path)
                else:
                    self.assertNotEqual(later.job_files[key], path)
                    self.assertEqual(later.job_files[key], path.replace("20260101_123045", "20260101_123046"))
        # The resolved copy of the yaml holds them too (the templates read them there); the yaml itself does not.
        self.assertEqual(resolved.config["paths"]["input_xml_file"], resolved.job_files["input_xml_file"])
        self.assertNotIn("input_xml_file", config["paths"])
        self.assertEqual(resolved.job_file_dirs, sorted(os.path.dirname(p) for p in resolved.job_files.values()))
        # {job} is the job's `name` when it has one.
        config["jobs"][0]["name"] = "part1"
        resolved = path_policy.resolve_job(config, config["jobs"][0], 2000, GENERATED_AT)
        self.assertEqual(resolved.job_files["input_xml_file"],
                         f"{home}/input_xml/ens-name/cfg2000_part1_timestamp20260101_123045_input_xml.xml")  # fmt: skip

    def test_job_files_must_be_absolute(self):
        for value in ("input/cfg{cfg}_{job}.xml", "{account}/cfg{cfg}_{job}.xml", "~/cfg{cfg}_{job}.xml"):
            with self.subTest(value=value):
                config = set_at(load_fixture("full"), ("paths", "input_xml_file"), value)
                self.assert_refused(
                    config, "paths.input_xml_file must be an absolute path (starting with '/' or '{homefolder}')",
                    "before the run directory exists",
                )  # fmt: skip
        for value in ("/abs/cfg{cfg}_{job}.xml", "{homefolder}/x/cfg{cfg}_{job}.xml"):
            with self.subTest(value=value):
                self.assert_valid(set_at(load_fixture("full"), ("paths", "input_xml_file"), value))

    def test_job_placeholder_only_in_job_files(self):
        for location in (FULL_PERAMS_EIGVECS, ("paths", "output_dir"), ("paths", "homefolder")):
            with self.subTest(location=label_of(location)):
                config = set_at(load_fixture("full"), location, "/x/{job}/y")
                self.assert_refused(config, label_of(location), "may not use {job}: only the paths of the job files")

    def test_control_characters_are_refused_in_every_path(self):
        for location in (("paths", "slurm_job_file"), ("paths", "output_dir"), FULL_PERAMS_EIGVECS):
            with self.subTest(location=label_of(location)):
                config = set_at(load_fixture("full"), location, "/x/a\nb_{cfg}")
                self.assert_refused(config, label_of(location), "contains a control character")

    def test_slurm_out_file_characters(self):
        # The path goes unquoted into "#SBATCH --output=": no whitespace, no % (SLURM's patterns), no backslash.
        # Each case: the value, and the character the message names (repr() writes it as the message does).
        cases = [("/o/{cfg} {job}.out", " "), ("/o/%j_{job}.out", "%"), ("/o" + "\\" + "x/{job}.out", "\\"),
                 ("/o/{cfg:>8}_{job}.out", " ")]  # fmt: skip
        for value, char in cases:
            with self.subTest(value=value):
                config = set_at(load_fixture("full"), ("paths", "slurm_out_file"), value)
                self.assert_refused(config, "paths.slurm_out_file", f"contains {char!r}", "#SBATCH --output=")
        # A space in the home folder reaches the default: the message names the default and shows the filled path.
        config = with_default_job_files(set_at(load_fixture("full"), ("paths", "homefolder"), "/my home"))
        self.assert_refused(
            config, "paths.slurm_out_file (its default) '{homefolder}/slurm_out/",
            # check_job_files() fills {timestamp} with the sample time 2026-01-01 00:00:00.
            "(here '/my home/slurm_out/ens-name/cfg1_job_timestamp20260101_000000_slurm_out.out')",
        )  # fmt: skip
        # The other job files may hold any character (they are quoted in the scripts): see
        # tests/quda_laph_run/fixtures/edge.yaml.
        self.assert_valid(set_at(load_fixture("full"), ("paths", "quda_laph_log_file"), "/my logs/%j {job}_{cfg}.log"))

    def test_production_enforces_the_job_files(self):
        for spec in path_policy.JOB_FILE_FIELDS:
            with self.subTest(key=spec.key):
                value = "{homefolder}/elsewhere/cfg{cfg}_{job}.x"
                config = set_at(load_fixture("production"), ("paths", spec.key), value)
                template = path_policy.PRODUCTION_LAYOUT[spec.content]
                self.assert_refused(config, f"so paths.{spec.key} must be {template!r}", f"got {value!r}")
        # Left out, written as the layout, or spelled out in full: all accepted (production.yaml has each form).
        self.assert_valid(load_fixture("production"))
        self.assert_valid(with_default_job_files(load_fixture("production")))
        # The job files of the layout before the {timestamp} (as a production yaml written then spells them out) are
        # refused: in production, no run may overwrite the input XML, scripts or logs of an earlier run.
        for key, old in (("input_xml_file", "{homefolder}/input_xml/{ensemble_name}/cfg{cfg}_{job}_input_xml.xml"),
                         ("slurm_out_file", "{homefolder}/slurm_out/{ensemble_name}/cfg{cfg}_{job}_slurm_out.out")):  # fmt: skip
            with self.subTest(key=key):
                config = set_at(load_fixture("production"), ("paths", key), old)
                self.assert_refused(config, f"so paths.{key} must be", "_timestamp{timestamp}_", f"got {old!r}")

    def test_colliding_job_files_are_found(self):
        # full.yaml's job files contain {cfg:04d} and {job}: no two jobs share one.
        config = load_fixture("full")
        resolved = [path_policy.resolve_job(config, job, cfg, GENERATED_AT, where=f"jobs[{index}]")
                    for cfg in (2000, 2004) for index, job in enumerate(config["jobs"])]  # fmt: skip
        self.assertEqual(path_policy.colliding_job_files(resolved), [])
        # Without {job}, the input XMLs of the jobs of one config collide; .out == .log collide within a job. The
        # run-log stub may be shared (the job id is in the run log's name), so it is never reported.
        set_at(config, ("paths", "input_xml_file"), "/x/cfg{cfg}.xml")
        set_at(config, ("paths", "quda_laph_log_file"), get_at(config, ("paths", "slurm_out_file")))
        set_at(config, ("paths", "run_log_stub"), "/x/run_logs/cfg{cfg}")
        resolved = [path_policy.resolve_job(config, job, 2000, GENERATED_AT, where=f"jobs[{index}]")
                    for index, job in enumerate(config["jobs"])]  # fmt: skip
        collisions = dict(path_policy.colliding_job_files(resolved))
        self.assertEqual(
            collisions["/x/cfg2000.xml"],
            [f"paths.input_xml_file of jobs[{index}] for cfg 2000" for index in range(len(config["jobs"]))],
        )
        self.assertEqual(
            collisions["/fake/scratch/full/cfg2000/perams_cfg2000.out"],
            ["paths.slurm_out_file of jobs[0] for cfg 2000", "paths.quda_laph_log_file of jobs[0] for cfg 2000"],
        )
        self.assertFalse(any("run_logs" in path for path in collisions))


# ---------------------------------------------------------------------------
# Filling in the placeholders
# ---------------------------------------------------------------------------


class ResolveTest(unittest.TestCase):
    """path_policy.resolve_job() fills in every placeholder and sorts the folders by what the job does there."""

    def test_values_of_the_placeholders(self):
        config = load_fixture("production")
        set_at(config, ("paths", "homefolder"), "/h/{userid}/{date}/")
        values = path_policy.placeholder_values(config, GENERATED_AT)
        self.assertEqual(
            values,
            {
                "account": "testproj",
                "userid": "doe1",
                "ensemble_name": "A653",
                "flavor": "ud",  # ensemble.action.flavor
                "date": "20260101",
                "timestamp": "20260101_123045",
                "homefolder": "/h/doe1/20260101",  # filled in first, trailing "/" dropped
            },
        )
        # Without a generation time (the yaml checks), the clock placeholders stay as written.
        self.assertEqual(path_policy.placeholder_values(config)["homefolder"], "/h/doe1/{date}")

    def test_the_eigenvalue_file_defaults_to_the_layout(self):
        # production.yaml's perams job leaves laph_eigenvalues_file_name out: the production layout's path is used,
        # written into the resolved copy only (so that the template finds it), and its folder is created.
        config = load_fixture("production")
        self.assertNotIn("laph_eigenvalues_file_name", config["jobs"][0])
        resolved = path_policy.resolve_job(config, config["jobs"][0], 100, GENERATED_AT, where="jobs[0]")
        expected = "/p/scratch/testproj/doe1/production/h5_data/A653/eigenvalues/cfg100/eigenvalue_ensA653_cfg100.h5"
        self.assertEqual(resolved.job["laph_eigenvalues_file_name"], expected)
        self.assertNotIn("laph_eigenvalues_file_name", config["jobs"][0])  # the loaded yaml is not changed
        self.assertIn(os.path.dirname(expected), resolved.written_absolute_dirs)
        # The field says it is the default, as a left-out job file does.
        (field,) = [f for f in path_policy.iter_job_path_fields(config["jobs"][0], "jobs[0]")
                    if f.spec.content == "eigenvalues"]  # fmt: skip
        self.assertTrue(field.is_default)
        self.assertEqual(field.description, "jobs[0].laph_eigenvalues_file_name (its default)")
        self.assertEqual(field.value, path_policy.PRODUCTION_LAYOUT["eigenvalues"])
        # Written out (as by the gen_perams job), it is not a default; relative, its folder goes into the run directory.
        edge = load_fixture("edge")
        resolved = path_policy.resolve_job(edge, edge["jobs"][0], 7, GENERATED_AT, where="jobs[0]")
        self.assertEqual(resolved.job["laph_eigenvalues_file_name"], "eig vals/ev_7&<>")
        self.assertIn("eig vals", resolved.written_relative_dirs)

    def test_resolve_job_fills_copies_and_sorts_the_folders(self):
        config = load_fixture("full")
        set_at(config, ("paths", "output_dir"), "{homefolder}/runs/{date}")
        set_at(config, FULL_PERAMS_EIGVECS, "{homefolder}/eig/{cfg}/eigenvector")  # absolute, written
        set_at(config, ("jobs", 0, "smeared_gauge_file_name"), "sg/{timestamp}/gauge")  # relative, written
        original = copy.deepcopy(config)

        perams = path_policy.resolve_job(config, config["jobs"][0], 2000, GENERATED_AT, where="jobs[0]")
        self.assertEqual(config, original, "resolve_job() must not modify the yaml")
        self.assertEqual(perams.output_dir, Path("/fake/scratch/home/runs/20260101"))
        self.assertEqual(perams.config["paths"]["gauge_config_file"], "/fake/cfgs/cfg_2000.lime")
        self.assertEqual(perams.job["smeared_quark_file_stub"], "/fake/scratch/home/eig/2000/eigenvector")
        self.assertEqual(perams.job["smeared_gauge_file_name"], "sg/20260101_123045/gauge")
        self.assertEqual(perams.written_absolute_dirs, ["/fake/scratch/home/eig/2000"])
        self.assertEqual(perams.written_relative_dirs, ["sg/20260101_123045"])
        self.assertEqual(perams.read_absolute_dirs, [])

    def test_a_job_without_smearing_only_reads_its_eigenvector_file(self):
        # full.yaml's perams job with run_smearing false: its eigenvector stub is a READ path - its folder is never
        # created, only checked -, and it has no smeared gauge field or eigenvalue path at all.
        config = load_fixture("full")
        set_at(config, FULL_READ_EIGVECS, "/data/eig/{cfg}/eigenvector")
        reader = path_policy.resolve_job(config, config["jobs"][3], 2000, GENERATED_AT, where="jobs[3]")
        self.assertEqual(reader.read_absolute_dirs, [(label_of(FULL_READ_EIGVECS), "/data/eig/2000")])
        self.assertEqual(reader.written_absolute_dirs, [])
        contents = {field.spec.content for field in path_policy.iter_job_path_fields(config["jobs"][3], "jobs[3]")}
        self.assertEqual(contents, {"eigenvectors", "perambulators"})
        # The eigvecs job (no smeared_gauge_file_name): its smeared gauge field is no path of the job (no file).
        writer = path_policy.resolve_job(config, config["jobs"][2], 2000, GENERATED_AT, where="jobs[2]")
        self.assertNotIn("smeared_gauge_file_name", writer.job)
        contents = {field.spec.content for field in path_policy.iter_job_path_fields(config["jobs"][2], "jobs[2]")}
        self.assertEqual(contents, {"eigenvectors", "eigenvalues"})

    def test_runs_smearing(self):
        # The one rule of the smearing: always for an eigvecs job, for the others unless run_smearing is false.
        self.assertTrue(path_policy.runs_smearing({"type": "eigvecs"}))
        for job_type in ("perams", "gen_perams"):
            with self.subTest(job_type=job_type):
                self.assertTrue(path_policy.runs_smearing({"type": job_type}))
                self.assertTrue(path_policy.runs_smearing({"type": job_type, "run_smearing": True}))
                self.assertFalse(path_policy.runs_smearing({"type": job_type, "run_smearing": False}))

    def test_output_dir_without_clock(self):
        # run_jobs.py's fallback for submit_job.sh files without a RUN_DIR line.
        config = load_fixture("full")
        self.assertEqual(path_policy.output_dir_without_clock(config, 7), Path("/fake/scratch/full"))
        set_at(config, ("paths", "output_dir"), "{homefolder}/runs/{cfg}")
        self.assertEqual(path_policy.output_dir_without_clock(config, 7), Path("/fake/scratch/home/runs/7"))
        set_at(config, ("paths", "output_dir"), "/scratch/{date}")
        self.assertIsNone(path_policy.output_dir_without_clock(config, 7))
        # The clock can also hide in the home folder.
        set_at(config, ("paths", "output_dir"), "{homefolder}/runs")
        set_at(config, ("paths", "homefolder"), "/h/{timestamp}")
        self.assertIsNone(path_policy.output_dir_without_clock(config, 7))


# ---------------------------------------------------------------------------
# The file system
# ---------------------------------------------------------------------------


class FileSystemTest(unittest.TestCase):
    """The helpers generate_jobs.py uses to check and create folders, on a temporary folder."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        # resolve(): the generated scripts hold resolved paths, so compare against the same spelling.
        self.tmp = Path(self._tmp.name).resolve()

    def tearDown(self):
        # Give back write permission first, in case a test removed it: cleanup() could fail otherwise.
        for folder, _, _ in os.walk(self.tmp):
            os.chmod(folder, stat.S_IRWXU)
        self._tmp.cleanup()

    def resolved_jobs(self, config: dict) -> list:
        """Resolve every (cfg, job) of `config`, as generate_jobs.py does."""
        with contextlib.redirect_stdout(io.StringIO()):
            cfg_list = schema.resolve_cfg_list(config, YAML_PATH, None, None)
        return [
            path_policy.resolve_job(config, job, cfg, GENERATED_AT, where=f"jobs[{index}]")
            for cfg in cfg_list
            for index, job in enumerate(config["jobs"])
        ]

    def config_in_tmp(self) -> dict:
        """full.yaml with its paths moved into the temporary folder (config numbers 2000 and 2004), and the
        default job files (under the home folder)."""
        config = with_default_job_files(load_fixture("full"))
        set_at(config, ("paths", "homefolder"), str(self.tmp / "home"))
        set_at(config, ("paths", "gauge_config_file"), str(self.tmp / "cfgs" / "cfg_{cfg}.lime"))
        set_at(config, ("paths", "output_dir"), "{homefolder}/runs")
        set_at(config, FULL_PERAMS_EIGVECS, "{homefolder}/eig/{cfg}/eigenvector")
        # The eigvecs job writes its eigenvectors, and the perams job without smearing reads them, outside the home
        # folder.
        for location in (FULL_EIGVECS_JOB_STUB, FULL_READ_EIGVECS):
            set_at(config, location, str(self.tmp / "elsewhere" / "{cfg}" / "eigenvector"))
        return config

    def test_directories_to_create(self):
        resolved = self.resolved_jobs(self.config_in_tmp())
        home = self.tmp / "home"
        # The folders of the job files (one per kind and ensemble, shared by all jobs), of the absolute stub the
        # perams job writes (one per config number), and output_dir.
        kinds = ("input_xml", "quda_laph_log", "run_logs", "slurm_job", "slurm_out", "submit_script")
        job_file_dirs = [str(home / kind / "ens-name") for kind in kinds]
        elsewhere = [str(self.tmp / "elsewhere" / "2000"), str(self.tmp / "elsewhere" / "2004")]  # the eigvecs job's
        expected = sorted([str(home / "eig" / "2000"), str(home / "eig" / "2004"), str(home / "runs")] + job_file_dirs
                          + elsewhere)  # fmt: skip
        self.assertEqual(path_policy.directories_to_create(resolved), expected)
        path_policy.create_directories(expected)
        for folder in expected:
            self.assertTrue(os.path.isdir(folder), folder)
        # Once they exist, nothing is left to create.
        self.assertEqual(path_policy.directories_to_create(resolved), [])

    def test_missing_read_dirs_are_reported(self):
        # The folder the perams job without smearing reads from: missing, and reported, unless it is about to be
        # created (here the eigvecs job of the same yaml writes there).
        config = self.config_in_tmp()
        set_at(config, FULL_EIGVECS_JOB_STUB, "eigvecs_{cfg}")  # the eigvecs job writes elsewhere now
        resolved = self.resolved_jobs(config)
        label = label_of(FULL_READ_EIGVECS)
        missing = path_policy.missing_read_dirs(resolved, set())
        self.assertEqual(
            missing, [(label, str(self.tmp / "elsewhere" / "2000")), (label, str(self.tmp / "elsewhere" / "2004"))]
        )
        will_exist = {str(self.tmp / "elsewhere" / "2000"), str(self.tmp / "elsewhere" / "2004")}
        self.assertEqual(path_policy.missing_read_dirs(resolved, will_exist), [])

    def test_missing_eigenvector_files(self):
        # The eigenvector file a job without smearing reads: as quda_laph names it (".h5" appended), once per file.
        config = self.config_in_tmp()
        resolved = self.resolved_jobs(config)
        label = f"{label_of(FULL_READ_EIGVECS)} for cfg"
        files = [str(self.tmp / "elsewhere" / str(cfg) / "eigenvector.h5") for cfg in (2000, 2004)]
        self.assertEqual(path_policy.missing_eigenvector_files(resolved),
                         [(f"{label} 2000", files[0]), (f"{label} 2004", files[1])])  # fmt: skip
        # Once the file of config 2000 exists, only config 2004 is reported.
        Path(files[0]).parent.mkdir(parents=True)
        Path(files[0]).touch()
        self.assertEqual(path_policy.missing_eigenvector_files(resolved), [(f"{label} 2004", files[1])])
        # A relative stub is relative to the run directory, which does not exist yet: not checked.
        set_at(config, FULL_READ_EIGVECS, "eigvecs_job_eigenvectors_{cfg}")
        self.assertEqual(path_policy.missing_eigenvector_files(self.resolved_jobs(config)), [])

    def test_missing_gauge_configs(self):
        config = self.config_in_tmp()
        (self.tmp / "cfgs").mkdir()
        (self.tmp / "cfgs" / "cfg_2000.lime").touch()
        resolved = self.resolved_jobs(config)
        # Every job of config 2004 reads the same file: it is listed once.
        self.assertEqual(path_policy.missing_gauge_configs(resolved), [str(self.tmp / "cfgs" / "cfg_2004.lime")])
        # A relative gauge configuration is relative to the run directory, which does not exist yet: not checked.
        set_at(config, ("paths", "gauge_config_file"), "cfg_{cfg}.lime")
        self.assertEqual(path_policy.missing_gauge_configs(self.resolved_jobs(config)), [])

    def test_a_file_in_the_way_is_reported(self):
        (self.tmp / "home").mkdir()
        (self.tmp / "home" / "runs").write_text("not a folder")
        with self.assertRaisesRegex(path_policy.PathPolicyError, "runs should be a folder, but it is a file"):
            path_policy.directories_to_create(self.resolved_jobs(self.config_in_tmp()))

    @unittest.skipIf(os.geteuid() == 0, "root may write into read-only folders")
    def test_a_folder_that_cannot_be_created_is_reported(self):
        locked = self.tmp / "locked"
        locked.mkdir()
        os.chmod(locked, stat.S_IRUSR | stat.S_IXUSR)  # r-x: no new entries
        with self.assertRaisesRegex(path_policy.PathPolicyError, r"cannot create the folder .*locked/a/b: Permission"):
            path_policy.create_directories([str(locked / "a" / "b")])


# ---------------------------------------------------------------------------
# submit_job.sh and run_jobs.py
# ---------------------------------------------------------------------------


class SubmitScriptTest(unittest.TestCase):
    """The submit script creates the run directory and the folders inside it, every path quoted for the shell."""

    def render_for(self, run_dir: Path, relative_dirs) -> str:
        """Render the submit script of full.yaml's perams job for config 42, with the relative folders given."""
        config = load_fixture("full")
        resolved = path_policy.resolve_job(config, config["jobs"][0], 42, GENERATED_AT, where="jobs[0]")
        resolved.written_relative_dirs = list(relative_dirs)
        return render.render_submit_script(
            resolved=resolved,
            name="perams_cfg0042",
            cluster=config["cluster"],
            yaml_path=Path("/fake/run.yaml"),
            generated_at=GENERATED_AT,
            run_dir=run_dir,
            run_package_dir=Path("/fake/repo/quda-laph-run"),
            job_folder=schema.job_folder_name("perams_cfg0042", path_policy.clock_values(GENERATED_AT)["timestamp"]),
            production_runs=None,
        )

    def test_folders_are_quoted_and_run_dir_printed(self):
        run_dir = Path("/scratch/my runs/cfg0042").resolve()  # render_submit_script() resolves it too
        tricky = ["a b/c", "x&y", "it's", "plain/dir"]
        script = self.render_for(run_dir, tricky)
        mkdir_lines = [line for line in script.splitlines() if line.startswith("mkdir -p")]
        # shlex.split() reads a line the way the shell does: each folder must come back as one word, unchanged.
        self.assertEqual(shlex.split(mkdir_lines[0]), ["mkdir", "-p", str(run_dir)])
        self.assertEqual(
            [shlex.split(line)[2] for line in mkdir_lines[1 : 1 + len(tricky)]], [f"{run_dir}/{d}" for d in tricky]
        )
        run_dir_line = next(line for line in script.splitlines() if line.startswith("echo RUN_DIR="))
        self.assertEqual(shlex.split(run_dir_line), ["echo", f"RUN_DIR={run_dir}"])
        # And bash itself finds no syntax error in the script.
        check = subprocess.run(["bash", "-n"], input=script, capture_output=True, text=True)
        self.assertEqual(check.returncode, 0, check.stderr)

    def test_folders_without_relative_paths(self):
        script = self.render_for(Path("/scratch/cfg1"), [])
        folders = [shlex.split(line)[2] for line in script.splitlines() if line.startswith("mkdir -p")]
        # The run directory, then the folders of the files the job writes while it runs (full.yaml keeps the .out
        # and the .log in /fake/scratch/full/cfg0042, and the run logs in /fake/scratch/full/run_logs).
        self.assertEqual(folders, ["/scratch/cfg1", "/fake/scratch/full/cfg0042", "/fake/scratch/full/run_logs"])
        # No copy of any file: the job reads its input XML and job script where generate_jobs.py wrote them.
        self.assertNotIn("\ncp ", script)
        self.assertIn("sbatch --parsable /fake/scratch/full/cfg0042/in_job_perams_cfg0042.sh)", script)


class RunJobsRunDirTest(unittest.TestCase):
    """run_jobs.py takes the run directory from submit_job.sh's output, never from a second look at the clock."""

    def test_run_dir_line_wins(self):
        config = set_at(load_fixture("full"), ("paths", "output_dir"), "/scratch/{date}")
        output = "sbatch x\nSubmitted batch job 5\nJOBID=5\nRUN_DIR=/scratch/20250101/cfg0042\n"
        self.assertEqual(run_jobs.run_dir_of_submission(output, config, 42), Path("/scratch/20250101/cfg0042"))

    def test_fallback_for_old_submit_scripts(self):
        old_output = "Submitted batch job 5\nJOBID=5\n"  # no RUN_DIR line
        config = load_fixture("full")
        self.assertEqual(run_jobs.run_dir_of_submission(old_output, config, 42), Path("/fake/scratch/full/cfg0042"))
        # With the clock in output_dir, the old run directory cannot be known.
        set_at(config, ("paths", "output_dir"), "/scratch/{timestamp}")
        self.assertIsNone(run_jobs.run_dir_of_submission(old_output, config, 42))


# ---------------------------------------------------------------------------
# generate_jobs.py from end to end
# ---------------------------------------------------------------------------


class GenerateJobsEndToEndTest(unittest.TestCase):
    """generate_jobs.main() on a yaml whose paths are in a temporary folder.

    The quda_laph build is replaced by mocks (no build is needed), and generate_jobs.HERE points into the
    temporary folder, so that jobs/, run_logs/ and most_recent_run_log.log are written there and not into the
    checkout.
    """

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        # resolve(): the generated scripts hold resolved paths, so compare against the same spelling.
        self.tmp = Path(self._tmp.name).resolve()
        self.home = self.tmp / "home"
        (self.tmp / "cfgs").mkdir()
        for cfg in (2000, 2004):  # full.yaml's config numbers
            (self.tmp / "cfgs" / f"cfg_{cfg}.lime").touch()

    def tearDown(self):
        self._tmp.cleanup()

    def write_yaml(self, config: dict) -> Path:
        path = self.tmp / "run.yaml"
        path.write_text(yaml.safe_dump(config))
        return path

    def config(self) -> dict:
        """full.yaml with the paths a real run would have: absolute ones in the temporary folder, clock, ...

        The job files take their defaults, the production layout under the home folder.
        """
        config = with_default_job_files(load_fixture("full"))
        set_at(config, ("paths", "homefolder"), str(self.home))
        set_at(config, ("paths", "gauge_config_file"), str(self.tmp / "cfgs" / "cfg_{cfg}.lime"))
        set_at(config, ("paths", "output_dir"), "{homefolder}/runs/{date}")
        set_at(config, FULL_PERAMS_EIGVECS, "{homefolder}/eig/{ensemble_name}/{cfg}/eigenvector")
        # The gen_perams job shares the eigenvectors (as real yamls do): both jobs convert them into one HDF5 file.
        set_at(config, ("jobs", 1, "smeared_quark_file_stub"), "{homefolder}/eig/{ensemble_name}/{cfg}/eigenvector")
        # The LapH eigenvalue file of both jobs (they share the eigenvector stub, so they must share it too):
        # absolute, with a folder that generate_jobs.py must create (quda_laph does not).
        for job in (0, 1):
            set_at(config, ("jobs", job, "laph_eigenvalues_file_name"), "{homefolder}/eigvals/{cfg}/eigenvalues")
        set_at(config, FULL_PERAMS_STUB, "{homefolder}/perambs/{cfg}/perambs_{timestamp}")
        # The perams job's second task computes the same source times (8, 12): it must write the same file list,
        # or the HDF5 conversion would have to write one HDF5 file per source time from two file lists, which
        # generate_jobs.py refuses (see H5ConversionGenerateTest).
        set_at(config, ("jobs", 0, "perambulator_tasks", 1, "file_list", "file_name_stub"),
               "{homefolder}/perambs/{cfg}/perambs_{timestamp}")  # fmt: skip
        set_at(config, ("jobs", 0, "smeared_gauge_file_name"), "smeared gauge/{cfg}/sg")  # relative, with a folder
        return config

    def run_main(self, yaml_path: Path, *options: str, login: str = "doe1", answer: Optional[str] = None,
                 build: tuple = FAKE_CURRENT_BUILD, exp_clover_refused: bool = False,
                 generated_at: datetime = GENERATED_AT):  # fmt: skip
        """Run generate_jobs.main(); return (stdout, stderr, exit status or None).

        `answer` is what the overwrite question gets typed in (None: the question must not be asked).
        The installed quda_laph is a fake binary in the temporary folder, holding the byte strings `build` (by default
        those of a current build, see FAKE_CURRENT_BUILD), so that the real probes of scripts/repo_paths.py run on it:
        require_supported_build() and refuses_exponential_clover(). With `exp_clover_refused` it also holds the error
        message of a build against a QUDA without the exponentiated clover term. `generated_at` is the moment the
        script believes it was started (datetime.now() is mocked): it fills {date} and {timestamp}, and so names the
        job files and folders.
        """
        quda_exec = self.tmp / "install" / "quda_laph"
        quda_exec.parent.mkdir(exist_ok=True)
        pieces = list(build) + ([FAKE_EXPONENTIAL_CLOVER_REFUSAL] if exp_clover_refused else [])
        # NUL bytes between the pieces, like the separators between string literals in a real binary.
        quda_exec.write_bytes(b"\x7fELF\x00" + b"\x00".join(pieces) + b"\x00")
        argv = ["generate_jobs.py", "--yaml", str(yaml_path), *options]
        stdout, stderr = io.StringIO(), io.StringIO()
        status = None

        def fake_input(prompt):
            if answer is None:
                raise AssertionError(f"unexpected question: {prompt}")
            return answer

        # mock.patch.object(module, "name", value) replaces module.name for the duration of the `with` block.
        with mock.patch.object(generate_jobs, "HERE", self.tmp), \
                mock.patch.object(generate_jobs.repo_paths, "find_repo_root", return_value=Path("/fake/repo")), \
                mock.patch.object(generate_jobs.repo_paths, "require_quda_laph_built", return_value=quda_exec), \
                mock.patch.object(generate_jobs, "datetime") as fake_datetime, \
                mock.patch("getpass.getuser", return_value=login), \
                mock.patch("builtins.input", side_effect=fake_input), \
                mock.patch.object(sys, "argv", argv), \
                contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):  # fmt: skip
            fake_datetime.now.return_value = generated_at
            try:
                generate_jobs.main()
            except SystemExit as exit_:
                status = exit_.code
        return stdout.getvalue(), stderr.getvalue(), status

    def run_jobs_main(self, yaml_path: Path, *options: str):
        """Run run_jobs.main() on the jobs/ folder of the temporary folder; return (stdout, stderr, exit status).

        Use it with --dry-run (which submits nothing), so that no sbatch is needed: it shows which submit_job.sh of
        which generation would be run.
        """
        argv = ["run_jobs.py", "--yaml", str(yaml_path), *options]
        stdout, stderr, status = io.StringIO(), io.StringIO(), None
        with mock.patch.object(run_jobs, "HERE", self.tmp), mock.patch.object(sys, "argv", argv), \
                contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):  # fmt: skip
            try:
                run_jobs.main()
            except SystemExit as exit_:
                status = exit_.code
        return stdout.getvalue(), stderr.getvalue(), status

    def fake_sbatch_env(self, jobid: str = "4242") -> dict:
        """Return an environment whose PATH starts with a fake `sbatch` that prints `jobid`, as --parsable does."""
        fake_bin = self.tmp / "bin"
        fake_bin.mkdir(exist_ok=True)
        (fake_bin / "sbatch").write_text(f"#!/bin/bash\necho {jobid}\n")
        os.chmod(fake_bin / "sbatch", 0o755)
        return dict(os.environ, PATH=f"{fake_bin}:{os.environ['PATH']}")

    def test_generates_jobs_and_creates_folders(self):
        config = self.config()
        # A stub with a folder per source time: only the folder before it is created here (quda_laph creates the
        # tsrc<t>/ folders when it writes the files), and the stub reaches the XML with {tsrc} in it.
        set_at(config, ("jobs", 1, "gen_perambulator_tasks", 0, "perambulator_file_list", "file_name_stub"),
               "{homefolder}/gperambs/{cfg}/tsrc{tsrc}/p_tsrc{tsrc}.h5")  # fmt: skip
        stdout, stderr, status = self.run_main(self.write_yaml(config))
        self.assertIsNone(status, stderr)
        self.assertIn("Generation time: {date} = 20260101, {timestamp} = 20260101_123045", stdout)

        # Folders of the job files (by default one per kind, under the home folder), of the absolute paths jobs
        # write to, and output_dir: created.
        folders = ["runs/20260101", "eig/ens-name/2000", "eig/ens-name/2004", "perambs/2000", "perambs/2004",
                   "eigvals/2000", "eigvals/2004", "gperambs/2000", "gperambs/2004"]  # fmt: skip
        folders += [f"{kind}/ens-name" for kind in
                    ("input_xml", "submit_script", "slurm_job", "slurm_out", "quda_laph_log", "run_logs")]  # fmt: skip
        for folder in folders:
            self.assertTrue((self.home / folder).is_dir(), folder)
            self.assertIn(f"Created folder {self.home / folder}", stdout)
        self.assertEqual(list((self.home / "gperambs" / "2000").iterdir()), [])  # no literal tsrc{tsrc} folder
        # The run directories are created by the submit script, at submit time.
        self.assertFalse((self.home / "runs" / "20260101" / "cfg2000").exists())

        # The three files are written once, at their yaml paths (by default with the {timestamp} of this run in their
        # names); jobs/<name>_timestamp<timestamp>/ holds links to them, with the names the files had in jobs/<name>/
        # before.
        xml = default_job_file(self.home, "input_xml", 2000, "perams")
        slurm_job = default_job_file(self.home, "slurm_job", 2000, "perams")
        submit = default_job_file(self.home, "submit_script", 2000, "perams")
        self.assertEqual(xml.name, "cfg2000_perams_timestamp20260101_123045_input_xml.xml")  # spelled out once
        job_dir = self.tmp / "jobs" / "perams_cfg2000_timestamp20260101_123045"
        self.assertEqual(sorted(p.name for p in (self.tmp / "jobs").iterdir()),
                         sorted(f"{job}_cfg{cfg}_timestamp20260101_123045"
                                for job in ("perams", "gen_perams", "eigvecs", "perams_from_eigvecs")
                                for cfg in (2000, 2004)))  # fmt: skip
        links = {"in_params_perams_cfg2000.xml": xml, "in_job_perams_cfg2000.sh": slurm_job, "submit_job.sh": submit}
        self.assertEqual(sorted(p.name for p in job_dir.iterdir()), sorted(links))
        for link_name, target in links.items():
            link = job_dir / link_name
            self.assertTrue(link.is_symlink(), link_name)
            self.assertEqual(Path(os.readlink(link)), target)
            self.assertFalse(target.is_symlink(), target)
        self.assertTrue(os.access(submit, os.X_OK) and os.access(slurm_job, os.X_OK))
        self.assertFalse(os.access(xml, os.X_OK))
        self.assertIn(f"  {xml}\n", stdout)
        # How to submit them: through the links of this run's folders, or with run_jobs.py pinned to this run.
        self.assertIn("  bash jobs/perams_cfg2000_timestamp20260101_123045/submit_job.sh\n", stdout)
        self.assertIn(f"  fyn run run_jobs.py --yaml {self.tmp / 'run.yaml'} --timestamp 20260101_123045\n", stdout)

        xml_text = xml.read_text()
        self.assertIn(f"<SmearedQuarkFileStub>{self.home}/eig/ens-name/2000/eigenvector</SmearedQuarkFileStub>",
                      xml_text)  # fmt: skip
        # The build reads <LaphEigenvaluesFileName> (the probe is mocked to say so): the tag is there.
        self.assertIn(f"<LaphEigenvaluesFileName>{self.home}/eigvals/2000/eigenvalues</LaphEigenvaluesFileName>",
                      xml_text)  # fmt: skip
        self.assertIn("LapH eigenvalues: saved by the SMEAR_QUARK_FIELD task", stdout)
        self.assertIn(f"<FileNameStub>{self.home}/perambs/2000/perambs_20260101_123045</FileNameStub>", xml_text)
        self.assertNotIn("{", xml_text)
        # quda_laph names its HDF5 files after the stub alone: no file numbers (full.yaml has none anyway).
        self.assertNotIn("FileNumber", xml_text)
        gen_xml = default_job_file(self.home, "input_xml", 2000, "gen_perams").read_text()
        self.assertIn(f"<FileNameStub>{self.home}/gperambs/2000/tsrc{{tsrc}}/p_tsrc{{tsrc}}.h5</FileNameStub>", gen_xml)
        slurm_text = slurm_job.read_text()
        self.assertIn(f"#SBATCH --output={default_job_file(self.home, 'slurm_out', 2000, 'perams')}\n", slurm_text)
        self.assertIn(f"INPUT_XML={xml}\n", slurm_text)
        self.assertIn(f">& {default_job_file(self.home, 'quda_laph_log', 2000, 'perams')}\n", slurm_text)
        # The script names its own submit link, in this run's folder, and the HDF5 check's work directory of this
        # generation (in the run directory, which has the {date} of the run: see config()).
        self.assertIn("#   bash jobs/perams_cfg2000_timestamp20260101_123045/submit_job.sh\n", slurm_text)
        h5_work_dir = self.home / "runs" / "20260101" / "cfg2000" / "h5_check" / job_dir.name
        self.assertIn(f"H5_WORK_DIR={shlex.quote(str(h5_work_dir))}\n", slurm_text)  # quoted as the template does
        self.assertIn("run_h5_check ", slurm_text)
        # Not a production run: its manifests name no log of production files (wiki/HDF5-files.md).
        self.assertNotIn("production_log", slurm_text)

        # Run the generated submit script for real, through its link, with a fake sbatch that prints a job id.
        result = subprocess.run(["bash", str(job_dir / "submit_job.sh")], capture_output=True, text=True,
                                env=self.fake_sbatch_env())  # fmt: skip
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        run_dir = self.home / "runs" / "20260101" / "cfg2000"
        self.assertTrue((run_dir / "smeared gauge" / "2000").is_dir())
        self.assertEqual(list(run_dir.glob("*.xml")), [])  # nothing is copied into the run directory any more
        self.assertIn("JOBID=4242\n", result.stdout)
        self.assertEqual(run_jobs.run_dir_of_submission(result.stdout, self.config(), 2000), run_dir)

        # The run log: one real file under the run-log stub, a real copy of it in run_logs/ (not a symbolic link: it
        # must be readable over sshfs, see wiki/Run-logs.md), and the most-recent copy.
        (run_log,) = (self.home / "run_logs" / "ens-name").glob("cfg2000_time_*_jobid_4242.log")
        self.assertFalse(run_log.is_symlink())
        self.assertIn(f"RUN_LOG={run_log}\n", result.stdout)
        local_copy = self.tmp / "run_logs" / run_log.name[len("cfg2000_") :]
        for copy_path in (local_copy, self.tmp / "most_recent_run_log.log"):
            self.assertFalse(copy_path.is_symlink(), copy_path)
            self.assertEqual(copy_path.read_text(), run_log.read_text())
        # It names the job and every one of its paths.
        content = run_log.read_text()
        self.assertTrue(content.startswith("=" * 70 + "\nRun log: perams_cfg2000  (job id 4242)\n"))
        self.assertTrue(content.endswith("=" * 70 + "\n"))
        for path in (xml, slurm_job, submit, run_dir, local_copy, self.tmp / "most_recent_run_log.log",
                     self.home / "eig" / "ens-name" / "2000" / "eigenvector", run_dir / "smeared gauge" / "2000" / "sg",
                     self.home / "eigvals" / "2000" / "eigenvalues",
                     self.tmp / "cfgs" / "cfg_2000.lime"):  # fmt: skip
            self.assertIn(f" : {path}", content)

        # A second job of the same config: most_recent_run_log.log is now a copy of its run log.
        result = subprocess.run(["bash", str(job_folder(self.tmp / "jobs", "gen_perams_cfg2000") / "submit_job.sh")],
                                capture_output=True, text=True, env=self.fake_sbatch_env("4243"))  # fmt: skip
        self.assertEqual(result.returncode, 0, result.stderr)
        (second,) = (self.home / "run_logs" / "ens-name").glob("cfg2000_time_*_jobid_4243.log")
        self.assertFalse((self.tmp / "most_recent_run_log.log").is_symlink())
        self.assertEqual((self.tmp / "most_recent_run_log.log").read_text(), second.read_text())

    def test_the_printed_run_jobs_command_quotes_the_yaml_path(self):
        # The run_jobs.py command printed at the end is meant to be copied into a shell. A yaml path with a space and
        # parentheses must come out as ONE shell word (shlex.quote()): split as a shell splits it (shlex.split()), the
        # line gives the path back unchanged.
        yaml_path = self.tmp / "my run (1).yaml"
        yaml_path.write_text(yaml.safe_dump(self.config()))
        stdout, stderr, status = self.run_main(yaml_path, "--cfg", "2000")
        self.assertIsNone(status, stderr)
        (line,) = [line for line in stdout.splitlines() if line.startswith("  fyn run run_jobs.py")]
        self.assertEqual(line, f"  fyn run run_jobs.py --yaml {shlex.quote(str(yaml_path))} --cfg 2000 "
                               "--timestamp 20260101_123045")  # fmt: skip
        self.assertEqual(shlex.split(line), ["fyn", "run", "run_jobs.py", "--yaml", str(yaml_path), "--cfg", "2000",
                                             "--timestamp", "20260101_123045"])  # fmt: skip

    def devel_records(self) -> list:
        """Return the records of the ledger devel_data/devel_data.log in the temporary folder (see run_main())."""
        records, warnings = devel_data.read_records(self.tmp)
        self.assertEqual(warnings, [])
        return records

    def clean(self, *argv: str):
        """Run clean_devel_data.main(argv) on the temporary folder (an empty queue, HOME in the temporary folder);
        return (exit status, stdout, stderr)."""
        stdout, stderr = io.StringIO(), io.StringIO()
        with mock.patch.object(clean_devel_data, "HERE", self.tmp), \
                mock.patch.object(devel_data, "queued_jobs", return_value=[]), \
                mock.patch.dict(os.environ, {"HOME": str(self.tmp / "user_home")}), \
                contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):  # fmt: skip
            status = clean_devel_data.main(list(argv))
        return status, stdout.getvalue(), stderr.getvalue()

    def test_a_development_run_is_recorded(self):
        yaml_path = self.write_yaml(self.config())
        # A dry run records nothing.
        self.assertIsNone(self.run_main(yaml_path, "--dry-run")[2])
        self.assertFalse((self.tmp / "devel_data").exists())
        stdout, stderr, status = self.run_main(yaml_path)
        self.assertIsNone(status, stderr)
        self.assertIn(f"Devel data: recorded in {self.tmp / 'devel_data' / 'devel_data.log'}", stdout)
        records = self.devel_records()
        self.assertEqual({r["generation"] for r in records}, {f"20260101_123045-{os.getpid()}"})
        self.assertEqual([r["kind"] for r in records][0], devel_data.KIND_GENERATION)
        self.assertEqual([r["kind"] for r in records][-1], devel_data.KIND_COMPLETE)
        self.assertEqual(records[0]["path"], str(yaml_path))
        # The home folder did not exist: it is the one root, created by generate_jobs.py.
        roots = [(r["path"], r["made_by"]) for r in records if r["kind"] == devel_data.KIND_ROOT]
        self.assertEqual(roots, [(str(self.home), devel_data.MADE_BY_GENERATE)])
        # Every job: its folder in jobs/, its job files (as written, for finding its run logs), its run-log stub.
        folders = {r["path"] for r in records if r["kind"] == devel_data.KIND_JOB_FOLDER}
        self.assertEqual(folders, {str(p) for p in (self.tmp / "jobs").iterdir()})
        slurm_job = default_job_file(self.home, "slurm_job", 2000, "perams")
        self.assertIn(str(slurm_job), {r.get("spelled") for r in records if r["kind"] == devel_data.KIND_JOB_FILE})
        self.assertIn(str(self.home / "run_logs" / "ens-name" / "cfg2000"),
                      {r["path"] for r in records if r["kind"] == devel_data.KIND_RUN_LOG_STUB})  # fmt: skip

    def test_two_generations_within_one_second_stay_apart(self):
        # Two runs with the same {timestamp} (the clock is mocked), as two processes within one second would be: the
        # process id in the generation's id keeps them apart.
        yaml_path = self.write_yaml(self.config())
        with mock.patch.object(devel_data.os, "getpid", return_value=111):
            self.assertIsNone(self.run_main(yaml_path)[2])
        with mock.patch.object(devel_data.os, "getpid", return_value=222):
            self.assertIsNone(self.run_main(yaml_path, "--overwrite")[2])
        generations = list(dict.fromkeys(r["generation"] for r in self.devel_records()))
        self.assertEqual(generations, ["20260101_123045-111", "20260101_123045-222"])

    def test_a_development_run_from_generation_to_cleanup(self):
        yaml_path = self.write_yaml(self.config())
        self.assertIsNone(self.run_main(yaml_path)[2])
        # Submit one job of the first generation for real (fake sbatch): it writes a run log and its two copies.
        result = subprocess.run(["bash", str(job_folder(self.tmp / "jobs", "perams_cfg2000") / "submit_job.sh")],
                                capture_output=True, text=True, env=self.fake_sbatch_env())  # fmt: skip
        self.assertEqual(result.returncode, 0, result.stderr)
        (run_log,) = (self.home / "run_logs" / "ens-name").glob("cfg2000_time_*_jobid_4242.log")
        copy = self.tmp / "run_logs" / run_log.name[len("cfg2000_") :]
        # A second generation, a minute later, into the same home folder (which now exists: it creates no root).
        later = datetime(2026, 1, 1, 12, 31, 45)
        self.assertIsNone(self.run_main(yaml_path, generated_at=later)[2])

        status, stdout, _ = self.clean("--list")
        self.assertEqual(status, 0)
        self.assertIn("[1] 20260101_123045  ", stdout)
        self.assertIn("8 job(s), 1 submitted", stdout)
        self.assertIn("[2] 20260101_123145  ", stdout)

        # The first generation alone: its own files go (job files, job folders, the run log and its copies), the home
        # folder it created stays, since the second one uses it.
        status, stdout, stderr = self.clean("--timestamp", "20260101_123045", "--yes")
        self.assertEqual(status, 0, stdout + stderr)
        self.assertIn(f"Kept: {self.home} (still used by other generations: 20260101_123145)", stdout)
        for path in (run_log, copy, self.tmp / "most_recent_run_log.log",
                     default_job_file(self.home, "input_xml", 2000, "perams"),
                     job_folder(self.tmp / "jobs", "perams_cfg2000")):  # fmt: skip
            self.assertFalse(path.exists(), path)
        self.assertTrue(default_job_file(self.home, "input_xml", 2000, "perams", generated_at=later).exists())
        self.assertTrue(job_folder(self.tmp / "jobs", "perams_cfg2000", generated_at=later).is_dir())

        # Everything: the home folder goes too; nothing is left to clean up, and two deletion logs tell what went.
        status, stdout, stderr = self.clean("--all", "--yes")
        self.assertEqual(status, 0, stdout + stderr)
        self.assertFalse(self.home.exists())
        self.assertEqual(list((self.tmp / "jobs").iterdir()), [])
        self.assertIn("Nothing to clean up", self.clean("--list")[1])
        logs = sorted((self.tmp / "devel_data" / "deletion_logs").iterdir())
        self.assertEqual(len(logs), 2)
        self.assertIn("deleted     run_log ", logs[0].read_text())
        self.assertRegex(logs[1].read_text(), rf"deleted +root +folder .*{self.home}")

    def test_existing_files_are_only_overwritten_when_confirmed(self):
        # Both runs below have the same generation time (run_main() mocks the clock), as two runs within one second
        # would: the default job files and folders, named after the {timestamp}, are then the same, and the question
        # protects them. (A later run gets files of its own: see test_a_later_run_keeps_the_files_of_an_earlier_one.)
        yaml_path = self.write_yaml(self.config())
        self.assertIsNone(self.run_main(yaml_path)[2])
        xml = default_job_file(self.home, "input_xml", 2000, "perams")
        xml.write_text("edited")

        # One question for the whole batch, listing the files; any answer but "y" stops before writing anything.
        # 8 jobs (2 configs x 4 templates), each with its jobs/<name>_timestamp<timestamp>/ folder and 3 generated
        # files (no .out or .log yet: the jobs never ran).
        stdout, stderr, status = self.run_main(yaml_path, answer="n")
        self.assertEqual(status, 1)
        self.assertEqual(stdout.count("Found 32 file(s) of jobs that were generated (or run) before:"), 1)
        self.assertIn(f"  - {xml}\n", stdout)
        self.assertIn("a job that is still waiting in the queue would start with the new input XML", stdout)
        self.assertEqual(xml.read_text(), "edited")

        # A link left at a job file's own path is replaced by the file, never written through.
        elsewhere = self.tmp / "elsewhere.txt"
        elsewhere.write_text("not mine")
        xml.unlink()
        xml.symlink_to(elsewhere)
        stdout, stderr, status = self.run_main(yaml_path, answer="y")
        self.assertIsNone(status, stderr)
        self.assertFalse(xml.is_symlink())
        self.assertIn("<QudaLaph>", xml.read_text())
        self.assertEqual(elsewhere.read_text(), "not mine")
        # With --overwrite, nothing is asked.
        self.assertIsNone(self.run_main(yaml_path, "--overwrite")[2])

    def test_old_job_folders_are_left_alone(self):
        # A jobs/<name>/ folder of the time before the folders got the timestamp (here one of the time before the job
        # files had their own paths, with a real file): a new run neither asks about it nor touches it - its links go
        # into jobs/<name>_timestamp<timestamp>/.
        old_dir = self.tmp / "jobs" / "perams_cfg2000"
        old_dir.mkdir(parents=True)
        (old_dir / "submit_job.sh").write_text("old")
        _, stderr, status = self.run_main(self.write_yaml(self.config()))  # answer=None: no question may be asked
        self.assertIsNone(status, stderr)
        self.assertFalse((old_dir / "submit_job.sh").is_symlink())
        self.assertEqual((old_dir / "submit_job.sh").read_text(), "old")
        self.assertTrue((job_folder(self.tmp / "jobs", "perams_cfg2000") / "submit_job.sh").is_symlink())

    def test_real_files_in_the_job_folder_get_links(self):
        # A real file already in this run's job folder (possible when two runs fall into the same second) is
        # replaced by the link, as every entry of the folder is (write_job_files()).
        job_dir = job_folder(self.tmp / "jobs", "perams_cfg2000")
        job_dir.mkdir(parents=True)
        (job_dir / "submit_job.sh").write_text("old")
        _, stderr, status = self.run_main(self.write_yaml(self.config()), "--overwrite")
        self.assertIsNone(status, stderr)
        self.assertTrue((job_dir / "submit_job.sh").is_symlink())

    def test_a_later_run_keeps_the_files_of_an_earlier_one(self):
        # The point of the {timestamp} in the job files and folders: generating the same jobs again later (e.g. to
        # compute more source times on a config) gives new files next to the old ones. No question is asked, and the
        # files of the earlier run - its record of what it ran - stay as they were.
        yaml_path = self.write_yaml(self.config())
        self.assertIsNone(self.run_main(yaml_path)[2])
        first_xml = default_job_file(self.home, "input_xml", 2000, "perams")
        first_text = first_xml.read_text()
        first_links = job_folder(self.tmp / "jobs", "perams_cfg2000")

        later = datetime(2026, 2, 3, 4, 5, 6)  # {timestamp} = 20260203_040506
        stdout, stderr, status = self.run_main(yaml_path, generated_at=later)  # answer=None: no question
        self.assertIsNone(status, stderr)
        self.assertNotIn("generated (or run) before", stdout)
        second_xml = default_job_file(self.home, "input_xml", 2000, "perams", generated_at=later)
        self.assertNotEqual(second_xml, first_xml)
        for kind in ("input_xml", "submit_script", "slurm_job"):
            for generated_at in (GENERATED_AT, later):
                with self.subTest(kind=kind, generated_at=generated_at):
                    self.assertTrue(default_job_file(self.home, kind, 2000, "perams", generated_at=generated_at)
                                    .is_file())  # fmt: skip
        self.assertEqual(first_xml.read_text(), first_text)
        # Both generations have their folder in jobs/, each linking to its own files.
        second_links = job_folder(self.tmp / "jobs", "perams_cfg2000", later)
        self.assertEqual(Path(os.readlink(first_links / "in_params_perams_cfg2000.xml")), first_xml)
        self.assertEqual(Path(os.readlink(second_links / "in_params_perams_cfg2000.xml")), second_xml)
        # The data paths have no timestamp: both runs write the eigenvectors into the same place (only this test's
        # perambulator stub has a {timestamp}, which config() puts there on purpose).
        self.assertIn(f"<SmearedQuarkFileStub>{self.home}/eig/ens-name/2000/eigenvector</SmearedQuarkFileStub>",
                      second_xml.read_text())  # fmt: skip

        # run_jobs.py submits the newest generation by default, and says that there is an older one; --timestamp
        # picks the earlier one.
        stdout, stderr, status = self.run_jobs_main(yaml_path, "--dry-run", "--cfg", "2000")
        self.assertIsNone(status, stderr)
        self.assertIn(f"  {second_links / 'submit_job.sh'}\n", stdout)
        self.assertNotIn(str(first_links), stdout)
        self.assertIn("Note: perams_cfg2000: submitting its newest generation, 20260203_040506; jobs/ also holds 1 "
                      "older one(s) (20260101_123045) - pick one with --timestamp", stdout)  # fmt: skip
        stdout, stderr, status = self.run_jobs_main(yaml_path, "--dry-run", "--cfg", "2000",
                                                    "--timestamp", "20260101_123045")  # fmt: skip
        self.assertIsNone(status, stderr)
        self.assertIn(f"  {first_links / 'submit_job.sh'}\n", stdout)
        self.assertNotIn(str(second_links), stdout)
        self.assertNotIn("Note:", stdout)

    def test_dry_run_creates_and_writes_nothing(self):
        stdout, stderr, status = self.run_main(self.write_yaml(self.config()), "--dry-run")
        self.assertIsNone(status, stderr)
        self.assertIn(f"Dry run: would create folder {self.home / 'runs' / '20260101'}", stdout)
        self.assertIn(f"Dry run: would write {default_job_file(self.home, 'input_xml', 2004, 'gen_perams')}", stdout)
        self.assertIn("Dry run OK - would generate 8 job(s)", stdout)
        # The folders of jobs/ it would link from.
        self.assertIn("'gen_perams_cfg2004_timestamp20260101_123045'", stdout)
        self.assertFalse(self.home.exists())
        self.assertFalse((self.tmp / "jobs").exists())

    def test_colliding_job_files_stop_before_anything(self):
        config = set_at(self.config(), ("paths", "input_xml_file"), "{homefolder}/in_{cfg}.xml")  # no {job}
        _, stderr, status = self.run_main(self.write_yaml(config), "--overwrite")
        self.assertEqual(status, 1)
        self.assertIn("job file(s) would be shared by several jobs or files:", stderr)
        self.assertIn(f"{self.home / 'in_2000.xml'}, used by: paths.input_xml_file of jobs[0] for cfg 2000", stderr)
        self.assertFalse(self.home.exists())

    def test_hdf5_files_of_several_jobs(self):
        # The gen_perams job writes its ordinary perambulators into the perams job's file list: source time 12 (the
        # perams job's, and the sink of the gen_perams job's first pair) is then written by both jobs - a warning,
        # since the jobs may well run one after the other.
        config = self.config()
        set_at(config, ("jobs", 1, "gen_perambulator_tasks", 0, "perambulator_file_list", "file_name_stub"),
               "{homefolder}/perambs/{cfg}/perambs_{timestamp}")  # fmt: skip
        stdout, stderr, status = self.run_main(self.write_yaml(config), "--dry-run")
        self.assertIsNone(status, stderr)
        self.assertIn("(generalized) perambulator file(s) would be written by more than one job:", stderr)
        self.assertIn(f"{self.home}/perambs/2000/perambs_20260101_123045_tsrc12.h5, written by: perams_cfg2000, "
                      "gen_perams_cfg2000", stderr)  # fmt: skip
        self.assertIn("the last write of each file wins", stderr)
        self.assertIn("HDF5 files: ", stdout)
        # A second gen_perams job with the same stubs and pairs but other Dirac matrices: quda_laph would refuse the
        # files in whichever job runs second, so generation stops before anything is written (the yaml rules see it
        # already: schema._check_gen_pairs_per_file(); h5_manifest.conflicting_outputs() is the last guard).
        other = copy.deepcopy(config["jobs"][1])
        other["name"] = "other"
        other["gen_perambulator_tasks"][0]["computation_set"]["insertion_gammas"] = ["gamma5"]
        config["jobs"].append(other)
        _, stderr, status = self.run_main(self.write_yaml(config), "--overwrite")
        self.assertEqual(status, 1)
        self.assertIn("with the Dirac matrices ['gamma5']", stderr)
        self.assertFalse(self.home.exists())

    def test_missing_gauge_configuration_stops_before_anything(self):
        (self.tmp / "cfgs" / "cfg_2004.lime").unlink()
        for options in ((), ("--dry-run",)):
            with self.subTest(options=options):
                _, stderr, status = self.run_main(self.write_yaml(self.config()), "--overwrite", *options)
                self.assertEqual(status, 1)
                self.assertIn("paths.gauge_config_file: 1 gauge configuration(s) do not exist:", stderr)
                self.assertIn(str(self.tmp / "cfgs" / "cfg_2004.lime"), stderr)
                self.assertFalse(self.home.exists())
                self.assertFalse((self.tmp / "jobs").exists())

    def test_warns_about_eigenvector_files_that_do_not_exist_yet(self):
        # A job without smearing whose (absolute) eigenvector file is missing: one warning that names the file, not a
        # second one about its folder; the jobs are generated all the same (the eigvecs job may still be queued).
        config = self.config()
        set_at(config, FULL_READ_EIGVECS, str(self.tmp / "eig" / "{cfg}" / "eigenvector"))
        stdout, stderr, status = self.run_main(self.write_yaml(config), "--dry-run")
        self.assertIsNone(status, stderr)
        self.assertIn("Warning: 2 eigenvector file(s) that jobs without smearing read do not exist yet:", stderr)
        self.assertIn(f"{self.tmp / 'eig' / '2000' / 'eigenvector.h5'} ({label_of(FULL_READ_EIGVECS)} for cfg 2000)",
                      stderr)  # fmt: skip
        self.assertNotIn("reads from", stderr)
        # Once the files exist, nothing is said.
        for cfg in (2000, 2004):
            (self.tmp / "eig" / str(cfg)).mkdir(parents=True)
            (self.tmp / "eig" / str(cfg) / "eigenvector.h5").touch()
        _, stderr, status = self.run_main(self.write_yaml(config), "--dry-run")
        self.assertIsNone(status, stderr)
        self.assertNotIn("eigenvector file(s)", stderr)

    def test_warns_about_another_users_id(self):
        _, stderr, status = self.run_main(self.write_yaml(self.config()), "--dry-run", login="someone")
        self.assertIsNone(status, stderr)
        self.assertNotIn("cluster.userid", stderr)  # no path uses {userid}: nothing to warn about
        config = set_at(self.config(), ("paths", "output_dir"), "{homefolder}/{userid}/runs")
        _, stderr, status = self.run_main(self.write_yaml(config), "--dry-run", login="someone")
        self.assertIn("Warning: cluster.userid is 'doe1', but you are logged in as 'someone'", stderr)

    def test_production_run(self):
        # The production layout with its home folder moved into the temporary folder (the real one, under
        # /p/scratch, can't be created here). Patching the table is exactly how the layout would be changed.
        layout_home = str(self.tmp / "scratch" / "{account}" / "{userid}" / "production")
        config = load_fixture("production")
        set_at(config, ("paths", "homefolder"), layout_home)
        set_at(config, ("paths", "gauge_config_file"), str(self.tmp / "cfgs" / "{ensemble_name}_{cfg}.lime"))
        # The paths production.yaml spells out in full (with /p/scratch/...) are written with {homefolder} here.
        for location, content in ((("jobs", 1, "smeared_gauge_file_name"), "smeared_gauge"),
                                  (("jobs", 1, "smeared_quark_file_stub"), "eigenvectors"),
                                  (("jobs", 1, "laph_eigenvalues_file_name"), "eigenvalues"),
                                  (PROD_GEN_ORDINARY_STUB, "perambulators"),
                                  (("paths", "input_xml_file"), "input_xml")):  # fmt: skip
            set_at(config, location, path_policy.PRODUCTION_LAYOUT[content])
        for cfg in (100, 104):
            (self.tmp / "cfgs" / f"A653_{cfg}.lime").touch()
        with mock.patch.dict(path_policy.PRODUCTION_LAYOUT, {"homefolder": layout_home}):
            stdout, stderr, status = self.run_main(self.write_yaml(config))
        self.assertIsNone(status, stderr)
        self.assertIn("Production mode: on", stdout)
        # Production runs are never recorded for clean_devel_data.py (wiki/Devel-data.md).
        self.assertFalse((self.tmp / "devel_data").exists())
        self.assertNotIn("Devel data", stdout)
        home = self.tmp / "scratch" / "testproj" / "doe1" / "production"
        # Every folder of the layout that the jobs write into exists before any job runs: the folder of the run
        # directories (the run directories themselves are made by the submit scripts) and the folders of the data,
        # one per ensemble, kind and config number - but not the folders of the source times (tsrc<t>/, tsnk<t>/),
        # which quda_laph creates when it writes the files.
        for folder in ("run_folders/A653", "h5_data/A653/smeared_gauge_field/cfg100",
                       "h5_data/A653/eigenvectors/cfg100", "h5_data/A653/perambulators/cfg104",
                       "h5_data/A653/eigenvalues/cfg100", "h5_data/A653/eigenvalues/cfg104",
                       "h5_data/A653/gen_perambulators/cfg100"):  # fmt: skip
            self.assertTrue((home / folder).is_dir(), folder)
        self.assertEqual(list((home / "h5_data/A653/perambulators/cfg104").iterdir()), [])
        # The job files follow the layout too, with the {timestamp} of this run in their names.
        for path in (default_job_file(home, "input_xml", 100, "perams", ensemble="A653"),
                     default_job_file(home, "submit_script", 104, "gen_perams", ensemble="A653"),
                     default_job_file(home, "slurm_job", 100, "gen_perams", ensemble="A653")):  # fmt: skip
            self.assertTrue(path.is_file(), path)
        for folder in ("slurm_out/A653", "quda_laph_log/A653", "run_logs/A653"):
            self.assertTrue((home / folder).is_dir(), folder)
        # The job script checks the HDF5 files at its end: it embeds the manifest, whose files follow the layout,
        # with the source and sink times filled in as quda_laph fills them in.
        script = default_job_file(home, "slurm_job", 100, "gen_perams", ensemble="A653").read_text()
        self.assertIn("run_h5_check", script)
        self.assertIn(f'"output": "{home}/h5_data/A653/gen_perambulators/cfg100/tsrc20/tsnk12/'
                      'gen_perambulator_ud_tsrc20_tsnk12_ensA653_cfg100.h5"', script)  # fmt: skip
        self.assertIn(f'"output": "{home}/h5_data/A653/perambulators/cfg100/tsrc12/'
                      'perambulator_ud_tsrc12_ensA653_cfg100.h5"', script)  # fmt: skip
        # The stubs in the input XML carry the flavor too, and {tsrc}/{tsnk} for quda_laph to fill in.
        xml = default_job_file(home, "input_xml", 100, "gen_perams", ensemble="A653").read_text()
        self.assertIn(f"<FileNameStub>{home}/h5_data/A653/gen_perambulators/cfg100/tsrc{{tsrc}}/tsnk{{tsnk}}/"
                      "gen_perambulator_ud_tsrc{tsrc}_tsnk{tsnk}_ensA653_cfg100.h5</FileNameStub>", xml)  # fmt: skip
        self.assertIn("HDF5 files: ", stdout)
        # The LapH eigenvalue file: the perams job leaves the key out, so the layout's default is used.
        xml = default_job_file(home, "input_xml", 100, "perams", ensemble="A653").read_text()
        self.assertIn(f"<LaphEigenvaluesFileName>{home}/h5_data/A653/eigenvalues/cfg100/eigenvalue_ensA653_cfg100.h5"
                      "</LaphEigenvaluesFileName>", xml)  # fmt: skip
        self.assertIn(f'"output": "{home}/h5_data/A653/eigenvalues/cfg100/eigenvalue_ensA653_cfg100.h5"', script)
        # A production job's manifest names the log where the check records its HDF5 files: production_data.csv in
        # quda-laph-run/ (here generate_jobs.HERE, the temporary folder).
        self.assertIn(f'"production_log": "{self.tmp / "production_data.csv"}"', script)
        self.assertIn(f"Production record: every job whose HDF5 files are in order records them in "
                      f"{self.tmp / 'production_data.csv'}", stdout)  # fmt: skip

    def run_production(self, **probes):
        """Run generate_jobs.main() on production.yaml, as in test_production_run (only the folders it may create are
        moved into the temporary folder), with the (mocked) build probes `probes` (see run_main()); return what
        run_main() returns."""
        layout_home = str(self.tmp / "scratch" / "{account}" / "{userid}" / "production")
        config = load_fixture("production")
        set_at(config, ("paths", "homefolder"), layout_home)
        set_at(config, ("paths", "gauge_config_file"), str(self.tmp / "cfgs" / "{ensemble_name}_{cfg}.lime"))
        for location, content in ((("jobs", 1, "smeared_gauge_file_name"), "smeared_gauge"),
                                  (("jobs", 1, "smeared_quark_file_stub"), "eigenvectors"),
                                  (("jobs", 1, "laph_eigenvalues_file_name"), "eigenvalues"),
                                  (PROD_GEN_ORDINARY_STUB, "perambulators"),
                                  (("paths", "input_xml_file"), "input_xml")):  # fmt: skip
            set_at(config, location, path_policy.PRODUCTION_LAYOUT[content])
        with mock.patch.dict(path_policy.PRODUCTION_LAYOUT, {"homefolder": layout_home}):
            return self.run_main(self.write_yaml(config), **probes)

    def test_an_older_build_is_refused_before_anything(self):
        # quda_laph 3710ed8 (HDF5 output, but binary generalized perambulators) and an upstream develop build: refused
        # before the yaml is read further, for every job (scripts/repo_paths.py:require_supported_build()).
        for build in ((b"LAPH_GENER_PERAM", b"n_missing_record"), (b"LAPH_CHECK_PERAM", b"PrintCoefficient")):
            with self.subTest(build=build):
                stdout, stderr, status = self.run_main(self.write_yaml(self.config()), build=build)
                self.assertEqual(status, 1)
                self.assertIn("This quda_laph build is older than commit 5deb7e3", stderr)
                self.assertFalse((self.tmp / "jobs").exists())
                self.assertFalse(self.home.exists())

    def test_momenta_are_printed_and_written(self):
        # One line with q^2max and the number of momenta, and the tag in the input XML of the gen_perams job (full.yaml
        # asks for q^2max 3: 27 momenta).
        stdout, stderr, status = self.run_main(self.write_yaml(self.config()))
        self.assertIsNone(status, stderr)
        self.assertIn("Momenta of the current (gen_perams): q^2max = 3 (27 momenta)", stdout)
        xml = default_job_file(self.home, "input_xml", 2000, "gen_perams").read_text()
        self.assertIn("<InsertionMomentumSquaredMax>3</InsertionMomentumSquaredMax>", xml)
        script = default_job_file(self.home, "slurm_job", 2000, "gen_perams").read_text()
        self.assertIn('"max_momentum_squared": 3', script)  # in the manifest of the HDF5 conversion

    def test_every_job_saves_the_eigenvalues(self):
        # Every accepted build reads <LaphEigenvaluesFileName>: the tag is in the input XML of the perams and gen_perams
        # jobs, and the eigenvalue file is a unit of their manifests.
        stdout, stderr, status = self.run_main(self.write_yaml(self.config()))
        self.assertIsNone(status, stderr)
        self.assertIn("LapH eigenvalues: saved by the SMEAR_QUARK_FIELD task", stdout)
        for job in ("perams", "gen_perams"):
            xml = default_job_file(self.home, "input_xml", 2000, job).read_text()
            self.assertIn("<LaphEigenvaluesFileName>", xml)
            script = default_job_file(self.home, "slurm_job", 2000, job).read_text()
            self.assertIn('"kind": "eigenvalues"', script)

    def exponential_clover_config(self) -> dict:
        """self.config() with the exponentiated clover term (full.yaml has exponential_clover: false)."""
        config = self.config()
        set_at(config, ("ensemble", "action", "exponential_clover"), True)
        return config

    def test_a_build_without_the_exponential_clover_term_is_refused_for_it(self):
        # A build against a QUDA without the term (quda_laph 94c6c4f or later) would stop the perams and gen_perams
        # jobs when their perambulator task starts: refused, before anything is written.
        stdout, stderr, status = self.run_main(self.write_yaml(self.exponential_clover_config()),
                                               exp_clover_refused=True)  # fmt: skip
        self.assertEqual(status, 1)
        self.assertIn("ensemble.action.exponential_clover is true, but this quda_laph build uses a QUDA without the "
                      "exponentiated clover term", stderr)  # fmt: skip
        self.assertIn("wiki/Build-variant-detection.md#the-exponential-clover-probe", stderr)
        self.assertFalse((self.tmp / "jobs").exists())
        self.assertFalse((self.home / "input_xml").exists())

    def test_a_build_with_the_exponential_clover_term_gets_its_jobs(self):
        stdout, stderr, status = self.run_main(self.write_yaml(self.exponential_clover_config()))
        self.assertIsNone(status, stderr)
        self.assertIn("Clover term: exponentiated", stdout)
        xml = default_job_file(self.home, "input_xml", 2000, "perams").read_text()
        self.assertIn("<ExponentialClover />", xml)  # the written XML spells an empty tag with a space

    def test_the_exponential_clover_probe_concerns_only_perambulator_jobs_of_that_action(self):
        # The linear term (full.yaml as it is): such a build runs everything, without a message.
        stdout, stderr, status = self.run_main(self.write_yaml(self.config()), exp_clover_refused=True)
        self.assertIsNone(status, stderr)
        self.assertNotIn("Clover term", stdout)


# ---------------------------------------------------------------------------
# Guards
# ---------------------------------------------------------------------------


class GuardTest(unittest.TestCase):
    """Keep every path going through path_policy.py."""

    def test_no_template_fills_in_placeholders_itself(self):
        # The templates receive filled-in paths (path_policy.resolve_job()); a .format() of their own would
        # bypass the checks and the placeholders other than {cfg}.
        for template in sorted(render.TEMPLATES_DIR.rglob("*.jinja")):
            with self.subTest(template=template.name):
                self.assertNotIn(".format(", template.read_text())

    def test_every_placeholder_in_the_fixtures_is_a_known_path_field(self):
        # A yaml string holding a placeholder that path_policy.py doesn't list would reach the XML unfilled.
        def strings_with_braces(node, location=()):
            if isinstance(node, dict):
                for key, value in node.items():
                    yield from strings_with_braces(value, location + (key,))
            elif isinstance(node, list):
                for index, value in enumerate(node):
                    yield from strings_with_braces(value, location + (index,))
            elif isinstance(node, str) and "{" in node:
                yield label_of(location)

        # (name shown in a failure, yaml file): the fixtures, then the example yamls of run_details/.
        yamls = [(fixture, FIXTURES_DIR / f"{fixture}.yaml") for fixture in FIXTURES]
        yamls += [(name, RUN_PACKAGE_DIR / "run_details" / name) for name in schema.EXAMPLE_YAMLS]
        for fixture, yaml_file in yamls:
            config = schema.load_yaml(yaml_file)
            known = {path_field.label for path_field in path_policy.iter_path_fields(config)}
            for label in strings_with_braces(config):
                with self.subTest(fixture=fixture, key=label):
                    self.assertIn(label, known)

    def test_every_written_path_is_fixed_in_production(self):
        # The rule of production mode: every path a production job writes (and the home folder they are all built
        # on) has its place in PRODUCTION_LAYOUT; so has the eigenvector file that a job without smearing only reads
        # (the file of the eigvecs job of its config). Only the gauge configuration, an input that no job writes, is
        # free. A new path key added to PATHS_FIELDS or to one of the job tables (every job type is allowed in
        # production) must therefore come with a layout entry for its content, or this test fails.
        specs = list(path_policy.PATHS_FIELDS) + list(path_policy.SMEARING_PATH_FIELDS)
        specs += list(path_policy.EIGENVECTOR_INPUT_PATH_FIELDS)
        for job_type in schema.JOB_TYPES:
            specs.extend(path_policy.TASK_PATH_FIELDS[job_type])
        free = []
        for spec in specs:
            if spec.access == path_policy.READ and spec.content not in path_policy.PRODUCTION_LAYOUT:
                free.append(spec.key)  # an input that no job writes: it must exist, wherever the user keeps it
                continue
            if spec.access == path_policy.ANCHOR:
                continue
            with self.subTest(key=spec.key, content=spec.content):
                # assertTrue with a message of its own: assertIn would print the whole table.
                self.assertTrue(spec.content in path_policy.PRODUCTION_LAYOUT,
                                f"{spec.key} is a path of production jobs, but PRODUCTION_LAYOUT has no "
                                f"{spec.content!r} entry for it")  # fmt: skip
        # And the free input really is just the gauge configuration: a new one would deserve a second look.
        self.assertEqual(free, ["gauge_config_file"])

    def test_example_follows_the_production_layout(self):
        # run_details/example.yaml is the template people copy. Every path its jobs write follows the production
        # layout, so a copy becomes a production yaml by switching production on and moving the home folder to the
        # production one - nothing else.
        config = schema.load_yaml(EXAMPLE_YAML)
        set_at(config, ("cluster", "account"), "testproj")  # the example ships CHANGE_ME, which is refused
        set_at(config, ("paths", "production"), True)
        set_at(config, ("paths", "homefolder"), path_policy.PRODUCTION_LAYOUT["homefolder"])
        self.assertEqual(sorted({job["type"] for job in config["jobs"]}), ["gen_perams", "perams"])
        self.assertIsNone(validation_error(config))

    def test_the_two_workflow_examples_are_production_yamls(self):
        # run_details/example_compute_eigvec.yaml and example_compute_genper.yaml are the two jobs of production: valid
        # production yamls as they are (once the account is filled in), with the same ensemble and config numbers, and
        # job 2 reads the eigenvector file that job 1 writes.
        configs = []
        for name in ("example_compute_eigvec.yaml", "example_compute_genper.yaml"):
            config = schema.load_yaml(RUN_PACKAGE_DIR / "run_details" / name)
            set_at(config, ("cluster", "account"), "testproj")
            with self.subTest(example=name):
                self.assertIs(config["paths"]["production"], True)
                self.assertIsNone(validation_error(config))
            configs.append(config)
        eigvec, genper = configs
        self.assertEqual([job["type"] for job in eigvec["jobs"]], ["eigvecs"])
        self.assertEqual([(job["type"], job["run_smearing"]) for job in genper["jobs"]], [("gen_perams", False)])
        self.assertNotIn("smeared_gauge_file_name", eigvec["jobs"][0])  # no smeared gauge field is written
        # The same ensemble (but for the eigensolver, which only job 1 needs), config numbers and home folder.
        self.assertEqual({k: v for k, v in eigvec["ensemble"].items() if k != "eigensolver"}, genper["ensemble"])
        for key in ("homefolder", "cfg", "gauge_config_file", "output_dir"):
            self.assertEqual(eigvec["paths"][key], genper["paths"][key], key)
        self.assertEqual(eigvec["jobs"][0]["smeared_quark_file_stub"], genper["jobs"][0]["smeared_quark_file_stub"])

    def test_the_production_layout_is_listed_in_full(self):
        # PRODUCTION_LAYOUT defines the layout (and the defaults of the job files); users read it in the comment at
        # the top of run_details/example.yaml and in the production table of the docs. Both must show every entry
        # exactly as defined, so that a change of the table cannot leave them behind.
        example = EXAMPLE_YAML.read_text()
        # The comment at the top: the lines up to the first line that is neither a comment nor blank.
        top_comment = "".join(
            itertools.takewhile(lambda line: line.startswith("#") or not line.strip(), example.splitlines(True))
        )
        docs = (REPO_ROOT / "wiki" / "The-run_details-yaml.md").read_text()
        production_section = docs[docs.index("\n## Production mode\n") : docs.index("\n## Testing mode\n")]
        for content, template in path_policy.PRODUCTION_LAYOUT.items():
            with self.subTest(content=content):
                # assertTrue with a message of its own: assertIn would print the whole (long) text it searched.
                self.assertTrue(
                    f"#     {template}\n" in top_comment,
                    f"{template!r} is missing from the comment at the top of run_details/example.yaml",
                )
                self.assertTrue(
                    f"`{template}`" in production_section,
                    f"{template!r} is missing from wiki/The-run_details-yaml.md#production-mode",
                )


if __name__ == "__main__":
    unittest.main()

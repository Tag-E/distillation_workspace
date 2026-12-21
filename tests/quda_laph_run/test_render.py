#!/usr/bin/env python3
# /// script
# requires-python = ">=3.9"
# dependencies = [
#     "pyyaml",
#     "jinja2",
# ]
# ///
"""Regression tests for every file quda-laph-run renders from a run_details yaml.

What is tested
--------------
For each fixture yaml in tests/quda_laph_run/fixtures/, the test renders, for every (config number, job) pair:
  - the quda_laph input XML           (jinja_templates/input_file.xml.jinja),
  - the SLURM batch script            (jinja_templates/slurm_job.sh.jinja),
  - the submit script                 (jinja_templates/submit_job.sh.jinja, with the
                                       run-log header part of run_log_info.log.jinja in it),
  - the run-log header that run_jobs.py writes for submit scripts of the old layout
                                      (jinja_templates/run_log_header.log.jinja),
  - and any warnings printed to stderr while rendering the XML.
All of it is concatenated into one text, under "===== <what> =====" separator lines, and
compared byte for byte with tests/quda_laph_run/golden/<fixture>.txt.

The golden files were first produced by the pre-Jinja code (ElementTree XML builders and
f-string shell scripts), so passing this test means the templates write exactly what that
code wrote. From now on they pin the current output: any template or rendering change that
alters a generated file shows up here as a diff.

Fixed fake paths (/fake/repo, /fake/scratch/...), a fixed generation time (for the {date} and
{timestamp} placeholders), and a fixed submission time, host, user and job ids make the output
independent of where and when the test runs. The paths of the fixtures are filled in exactly as
generate_jobs.py does it, with scripts/path_policy.py:resolve_job().

Usage (from the root of the repository; see wiki/Testing.md)
------------------------------------------------------------
    ./run_checks.sh tests                                  # every test of the repository, in the test venv
    python3 -m unittest discover tests                     # the same, with any python3
    python3 tests/quda_laph_run/test_render.py             # run this file's tests
    fyn run tests/quda_laph_run/test_render.py             # same, with fyn installing pyyaml + jinja2
    python3 tests/quda_laph_run/test_render.py --update    # rewrite tests/quda_laph_run/golden/ after an
                                                           # INTENTIONAL output change - then review `git diff`
"""

import contextlib
import difflib
import io
import shlex
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path
from unittest import mock

# This file is tests/quda_laph_run/test_render.py: its folder holds the fixtures and the golden files, and the root of
# the repository is two levels up. The code under test is in quda-laph-run/ at that root.
TESTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TESTS_DIR.parents[1]
# quda-laph-run/, put on sys.path so that `from scripts import ...` works however the test is
# started (the same trick generate_jobs.py and run_jobs.py use).
RUN_PACKAGE_DIR = REPO_ROOT / "quda-laph-run"
sys.path.insert(0, str(RUN_PACKAGE_DIR))

from scripts import h5_manifest, path_policy, production_data, repo_paths, schema  # noqa: E402  (after sys.path)

FIXTURES_DIR = TESTS_DIR / "fixtures"
GOLDEN_DIR = TESTS_DIR / "golden"

# The fixtures, each with one golden file. "production" has paths.production true and uses the placeholders of
# scripts/path_policy.py. (Until workspace commit 5f70b9d every fixture had a second golden file, for upstream's
# ccmake_compat input layout.)
FIXTURES = ["full", "edge", "production"]

# Deterministic stand-ins for everything that depends on the machine or the moment.
FAKE_REPO_ROOT = Path("/fake/repo")
# When generate_jobs.py "ran": {date} = 20260101, {timestamp} = 20260101_123045.
GENERATED_AT = datetime(2026, 1, 1, 12, 30, 45)
SUBMITTED_AT = datetime(2026, 1, 2, 3, 4, 5)
SUBMIT_HOSTNAME = "login01.fake"
SUBMIT_USER = "tester"
FIRST_JOBID = 1000001


def golden_path(fixture: str) -> Path:
    """Return the golden file holding the expected output of one fixture."""
    return GOLDEN_DIR / f"{fixture}.txt"


def render_case(fixture: str, backend) -> str:
    """Render every file of one fixture and return them as one text.

    Args:
        fixture: name of a yaml in tests/quda_laph_run/fixtures/ (without ".yaml").
        backend: object providing render_input_xml(), render_slurm_script(),
            render_submit_script() and render_run_log_header() with the signatures of
            scripts/render.py. In the tests this is the scripts.render module itself; passing
            another object lets the same harness drive a different implementation (that is
            how the golden files were first produced from the pre-Jinja code).

    The steps mirror generate_jobs.py (paths filled in by path_policy.resolve_job(), job and
    file names, run directory) and run_jobs.py (run-log header), but with the fixed fake paths,
    generation time and submission details defined above.
    """
    fixture_path = FIXTURES_DIR / f"{fixture}.yaml"
    config = schema.load_yaml(fixture_path)
    # validate_config() exits (SystemExit) on a bad fixture, which unittest reports as an error.
    # resolve_cfg_list() prints the resolved list; that chatter is swallowed here.
    with contextlib.redirect_stdout(io.StringIO()):
        schema.validate_config(config, fixture_path)
        cfg_list = schema.resolve_cfg_list(config, fixture_path, None, None)

    # Where the yaml, the binary and jobs/ would live in a checkout at FAKE_REPO_ROOT.
    run_package_dir = FAKE_REPO_ROOT / "quda-laph-run"
    yaml_path = run_package_dir / "run_details" / f"{fixture}.yaml"
    quda_exec = repo_paths.quda_laph_exec_path(FAKE_REPO_ROOT)
    jobs_root = run_package_dir / "jobs"

    sections = []  # (title, file content) pairs, in generation order
    jobid = FIRST_JOBID
    for cfg in cfg_list:
        for index, job in enumerate(config["jobs"]):
            # Every path of the job filled in for this config, as generate_jobs.py does; the files are
            # rendered from the filled-in copies.
            resolved = path_policy.resolve_job(config, job, cfg, GENERATED_AT, where=f"jobs[{index}]")
            # Shared by all jobs of this config, exactly as in generate_jobs.py.
            run_dir = resolved.output_dir / schema.run_dir_name(cfg)
            run_dir_abs = run_dir.resolve()
            name = schema.resolve_job_dir_name(job, cfg)
            # The job's folder in jobs/ for this generation, <name>_timestamp<{timestamp}>, as generate_jobs.py names
            # it; it also names the work directory of the job's HDF5 check in the SLURM script.
            job_folder = schema.job_folder_name(name, path_policy.clock_values(GENERATED_AT)["timestamp"])
            # The run-log header of the OLD layout (below) belongs to submit scripts of the time before the job
            # folders got the timestamp: run_jobs.py finds those in jobs/<name>/.
            old_job_dir = jobs_root / name
            xml_filename = schema.xml_filename(job, cfg)
            sh_filename = schema.sh_filename(name)

            # Anything the XML renderer prints to stderr is captured and pinned by the golden file too (today it
            # prints nothing, so a new warning shows up as a diff).
            warnings = io.StringIO()
            with contextlib.redirect_stderr(warnings):
                xml_text = backend.render_input_xml(resolved.config, resolved.job, cfg)

            # The manifest of the job's HDF5 files, built as generate_jobs.py does - with
            # the log of production files, which only the production fixture's manifests get; it ends up in the SLURM
            # script, so the golden files pin it too.
            manifest = h5_manifest.build_manifest(resolved, name, run_dir_abs,
                                                  production_log=str(production_data.log_path(run_package_dir)))  # fmt: skip
            # What the production fixture's scripts need to record the run in production_runs.csv, as
            # generate_jobs.py builds it (None for the other fixtures).
            record = backend.production_record(resolved=resolved, name=name, run_dir=run_dir,
                                               run_package_dir=run_package_dir, job_folder=job_folder,
                                               generated_at=GENERATED_AT, h5_manifest=manifest)  # fmt: skip
            slurm_text = backend.render_slurm_script(
                resolved.job,
                config["cluster"],
                name,
                cfg,
                FAKE_REPO_ROOT,
                quda_exec,
                run_dir,
                yaml_path,
                job_files=resolved.job_files,
                run_package_dir=run_package_dir,
                h5_manifest=manifest,
                job_folder=job_folder,
                production_runs=record,
            )
            submit_text = backend.render_submit_script(
                resolved=resolved,
                name=name,
                cluster=config["cluster"],
                yaml_path=yaml_path,
                generated_at=GENERATED_AT,
                run_dir=run_dir,
                run_package_dir=run_package_dir,
                job_folder=job_folder,
                production_runs=record,
            )
            # The header run_jobs.py writes for a submit script of the old layout (see scripts/run_log.py),
            # with the paths of that layout, in the run directory.
            header_text = backend.render_run_log_header(
                jobid=str(jobid),
                name=name,
                job=job,
                cluster=config["cluster"],
                cfg=cfg,
                yaml_path=yaml_path,
                run_dir=run_dir,
                xml_path=run_dir_abs / xml_filename,
                sh_path=run_dir_abs / sh_filename,
                out_path=run_dir_abs / schema.out_filename(name),
                log_path=run_dir_abs / schema.log_filename(name),
                sbatch_cmd=[str(old_job_dir / "submit_job.sh")],
                submitted_at=SUBMITTED_AT,
                hostname=SUBMIT_HOSTNAME,
                user=SUBMIT_USER,
            )

            # Each file is titled with the path it is written to, and the name of its link in the job's folder.
            files = resolved.job_files
            sections += [
                (f"{files['input_xml_file']} (jobs/{job_folder}/{xml_filename})", xml_text),
                (f"{files['slurm_job_file']} (jobs/{job_folder}/{sh_filename})", slurm_text),
                (f"{files['submit_script_file']} (jobs/{job_folder}/submit_job.sh)", submit_text),
                (f"run_logs/ header of {name} (job id {jobid}), old layout only", header_text),
            ]
            if warnings.getvalue():
                sections.append((f"stderr while rendering jobs/{job_folder}/{xml_filename}", warnings.getvalue()))
            jobid += 1

    # Each file's content is copied verbatim, so a missing or extra trailing newline shows up
    # as a separator line glued to (or pushed away from) the end of that file.
    return "".join(f"===== {title} =====\n{body}" for title, body in sections)


def _render_backend():
    """Return the module under test. Imported here, not at the top, so that importing this
    file (e.g. to reuse render_case()) works even before scripts/render.py exists."""
    from scripts import render

    return render


class GoldenOutputTest(unittest.TestCase):
    """Every rendered file must match tests/quda_laph_run/golden/ byte for byte."""

    def test_rendered_files_match_golden(self):
        backend = _render_backend()
        for fixture in FIXTURES:
            # subTest() reports each failing case separately instead of stopping at the first.
            with self.subTest(fixture=fixture):
                expected = golden_path(fixture).read_text()
                actual = render_case(fixture, backend)
                if actual != expected:
                    diff = "".join(
                        difflib.unified_diff(
                            expected.splitlines(keepends=True),
                            actual.splitlines(keepends=True),
                            fromfile=str(golden_path(fixture)),
                            tofile="rendered now",
                        )
                    )
                    self.fail(
                        "rendered output differs from the golden file (if the change is "
                        "intentional, run `python3 tests/quda_laph_run/test_render.py --update`):\n" + diff
                    )


class ExampleYamlTest(unittest.TestCase):
    """The example yamls of run_details/ (schema.EXAMPLE_YAMLS) are templates people copy, so they must always render.

    example.yaml documents every option of the perams and gen_perams jobs; example_compute_eigvec.yaml and
    example_compute_genper.yaml are the two jobs of the production workflow
    (wiki/Job-types.md#the-two-jobs-of-production).
    """

    def rendered_tasks(self, file_name: str) -> list:
        """Validate run_details/<file_name> and render the input XML of each of its jobs for config 2000; return
        (job, [the names of its tasks, in order], the XML text) per job."""
        backend = _render_backend()
        example_path = RUN_PACKAGE_DIR / "run_details" / file_name
        config = schema.load_yaml(example_path)
        # The examples ship with the CHANGE_ME placeholder, which validate_config() refuses on purpose; put a
        # real-looking account in, in memory only.
        config["cluster"]["account"] = "testproj"
        with contextlib.redirect_stdout(io.StringIO()):
            schema.validate_config(config, example_path)
        result = []
        for job in config["jobs"]:
            resolved = path_policy.resolve_job(config, job, 2000, GENERATED_AT)
            xml_text = backend.render_input_xml(resolved.config, resolved.job, 2000)
            root = ET.fromstring(xml_text.split("\n", 1)[1])  # without the <?xml ...?> line
            result.append((job, [task.findtext("Name") for task in root.findall("Task")], xml_text))
        return result

    def test_every_example_renders_for_every_job(self):
        for file_name in schema.EXAMPLE_YAMLS:
            for job, _, xml_text in self.rendered_tasks(file_name):
                with self.subTest(example=file_name, job_type=job["type"]):
                    self.assertTrue(xml_text.startswith('<?xml version="1.0" encoding="UTF-8"?>\n<QudaLaph>'))
                    # Every placeholder was filled in, except {tsrc} and {tsnk}, which quda_laph fills in itself (in
                    # the stubs of the (generalized) perambulators): no other "{" can be left in the XML.
                    self.assertNotIn("{", xml_text.replace("{tsrc}", "").replace("{tsnk}", ""))

    def test_the_two_jobs_of_production(self):
        # Job 1: the smearing alone, without a smeared gauge file. Job 2: the generalized perambulator task alone,
        # reading the eigenvector file that job 1 writes, with the smearing parameters job 1 used.
        ((eigvecs, eigvecs_tasks, eigvecs_xml),) = self.rendered_tasks("example_compute_eigvec.yaml")
        ((genper, genper_tasks, genper_xml),) = self.rendered_tasks("example_compute_genper.yaml")
        self.assertEqual(eigvecs["type"], "eigvecs")
        self.assertEqual(eigvecs_tasks, ["SMEAR_GAUGE_FIELD", "SMEAR_QUARK_FIELD"])
        self.assertNotIn("<SmearedGaugeFileName>", eigvecs_xml)
        self.assertEqual(genper_tasks, ["LAPH_GENER_PERAMBULATORS"])
        stub = "/p/scratch/testproj/doe1/production/h5_data/ens-name/eigenvectors/cfg2000/eigenvector_ensens-name_cfg2000.h5"
        for xml_text in (eigvecs_xml, genper_xml):
            self.assertIn(f"<SmearedQuarkFileStub>{stub}</SmearedQuarkFileStub>", xml_text)
        # The parts of the smearing and of the configuration that quda_laph compares with the eigenvector file are
        # the same in both jobs.
        roots = [ET.fromstring(xml_text.split("\n", 1)[1]) for xml_text in (eigvecs_xml, genper_xml)]
        for block in ("GluonStoutSmearingInfo", "QuarkLaphSmearingInfo", "GaugeConfigurationInfo/EnsembleName",
                      "GaugeConfigurationInfo/ConfigNumber"):  # fmt: skip
            with self.subTest(block=block):
                # The first such block of each input (iter() walks the whole tree), as (tag, text) of its contents.
                first = [next(root.iter(block.split("/")[0])) for root in roots]
                if "/" in block:
                    first = [element.find(block.split("/")[1]) for element in first]
                contents = [[(e.tag, (e.text or "").strip()) for e in element.iter()] for element in first]
                self.assertEqual(contents[0], contents[1])


class EigenvalueXmlTest(unittest.TestCase):
    """<LaphEigenvaluesFileName> in the SMEAR_QUARK_FIELD task (quda_laph commit 54bb727).

    The golden files pin the full output; this test states the rules on their own: the tag holds the job's
    (filled-in) laph_eigenvalues_file_name, right after <SmearedQuarkFileStub>, in SMEAR_QUARK_FIELD and in no other
    task.
    """

    def smear_quark_tasks(self):
        """Render production.yaml's two jobs for config 100; return (job, [task elements]) per job."""
        config = schema.load_yaml(FIXTURES_DIR / "production.yaml")
        result = []
        for index, job in enumerate(config["jobs"]):
            resolved = path_policy.resolve_job(config, job, 100, GENERATED_AT, where=f"jobs[{index}]")
            xml_text = _render_backend().render_input_xml(resolved.config, resolved.job, 100)
            root = ET.fromstring(xml_text.split("\n", 1)[1])  # without the <?xml ...?> line
            result.append((resolved.job, root.findall("Task")))
        return result

    def test_tag_after_the_eigenvector_stub(self):
        home = "/p/scratch/testproj/doe1/production"
        expected = f"{home}/h5_data/A653/eigenvalues/cfg100/eigenvalue_ensA653_cfg100.h5"
        for job, tasks in self.smear_quark_tasks():
            with self.subTest(job=job["type"]):
                for task in tasks:
                    tags = [child.tag for child in task]
                    if task.findtext("Name") != "SMEAR_QUARK_FIELD":
                        self.assertNotIn("LaphEigenvaluesFileName", tags)
                        continue
                    # Exactly once, directly after the eigenvector stub, and the same file for both jobs (the
                    # perams job takes the default, the gen_perams job spells it out).
                    self.assertEqual(tags.count("LaphEigenvaluesFileName"), 1)
                    self.assertEqual(tags[tags.index("SmearedQuarkFileStub") + 1], "LaphEigenvaluesFileName")
                    self.assertEqual(task.findtext("LaphEigenvaluesFileName"), expected)

    def test_xml_special_characters_are_escaped(self):
        # edge.yaml's eigenvalue file "eig vals/ev_{cfg}&<>": escaped in the XML, read back unchanged.
        config = schema.load_yaml(FIXTURES_DIR / "edge.yaml")
        resolved = path_policy.resolve_job(config, config["jobs"][0], 7, GENERATED_AT)
        xml_text = _render_backend().render_input_xml(resolved.config, resolved.job, 7)
        self.assertIn("<LaphEigenvaluesFileName>eig vals/ev_7&amp;&lt;&gt;</LaphEigenvaluesFileName>", xml_text)


class TestingModeXmlTest(unittest.TestCase):
    """<TestingMode> and the optional selection tags in the input XML (quda_laph commit 5a27c74).

    The golden files pin the full output; this test states the rules on their own:
      - with testing_mode true, every LAPH_QUARK_PERAMBULATORS and LAPH_GENER_PERAMBULATORS task, and no other task,
        has <TestingMode>true</TestingMode>, as a direct child of <Task> (the only place quda_laph looks for it);
      - with testing_mode false, no task has it, and a computation without selection keys gets no selection tags.
    """

    def render_xml_roots(self, config: dict) -> list:
        """Render the input XML of every job of `config` for its first config number; return the parsed roots."""
        roots = []
        with contextlib.redirect_stdout(io.StringIO()):
            schema.validate_config(config, Path("test.yaml"))  # exits (SystemExit) if the yaml is invalid
            cfg = schema.resolve_cfg_list(config, Path("test.yaml"), None, None)[0]
        for job in config["jobs"]:
            resolved = path_policy.resolve_job(config, job, cfg, GENERATED_AT)
            xml_text = _render_backend().render_input_xml(resolved.config, resolved.job, cfg)
            roots.append(ET.fromstring(xml_text.split("\n", 1)[1]))  # without the <?xml ...?> line
        return roots

    def test_testing_mode_tag_on_every_perambulator_task(self):
        config = schema.load_yaml(FIXTURES_DIR / "full.yaml")  # testing_mode: true
        for root in self.render_xml_roots(config):
            for task in root.findall("Task"):  # the <Task> children of <QudaLaph>
                name = task.findtext("Name")
                # findall("TestingMode") only looks at the DIRECT children of <Task>.
                flags = [flag.text for flag in task.findall("TestingMode")]
                if name in ("LAPH_QUARK_PERAMBULATORS", "LAPH_GENER_PERAMBULATORS"):
                    self.assertEqual(flags, ["true"], name)
                else:
                    self.assertEqual(flags, [], name)

    def test_no_testing_mode_and_no_selection_tags_by_default(self):
        config = schema.load_yaml(FIXTURES_DIR / "production.yaml")  # no testing_mode: false
        for root in self.render_xml_roots(config):
            # iter() walks the whole tree, so no <TestingMode> anywhere.
            self.assertEqual(list(root.iter("TestingMode")), [])
            for task in root.findall("Task"):
                # Each perambulator job of production.yaml has one computation without selection keys: the perams one
                # with source time 24, the gen_perams ones 0 -> 12 and (without smearing) 4 -> 16. It must hold the
                # tags of its times and nothing else.
                name = task.findtext("Name")
                source_times = [c.findtext("SourceTime") for c in task.findall("ComputationSet/Computation")]
                if name == "LAPH_QUARK_PERAMBULATORS":
                    bare_source_time, expected_tags = "24", ["SourceTime"]
                elif name == "LAPH_GENER_PERAMBULATORS":
                    bare_source_time = "0" if "0" in source_times else "4"
                    expected_tags = ["SinkTime", "SourceTime"]
                    # No insertion_gammas in the yaml: no <InsertionGammas>, quda_laph uses its 16 defaults.
                    self.assertIsNone(task.find("ComputationSet/InsertionGammas"))
                else:  # the smearing tasks
                    continue
                bare = [
                    computation
                    for computation in task.findall("ComputationSet/Computation")
                    if computation.findtext("SourceTime") == bare_source_time
                ]
                self.assertEqual(len(bare), 1, name)
                self.assertEqual(sorted(child.tag for child in bare[0]), expected_tags, name)


class RunLogHeaderFileTest(unittest.TestCase):
    """run_log.write_run_log_header() names the file as run_log.sh expects and fills it in."""

    def test_file_name_and_content(self):
        from scripts import run_log

        job = {"type": "perams", "slurm": {"gpu_monitor": True}}
        cluster = {"account": "testproj", "partition": "booster"}
        paths = {key: Path(f"/fake/scratch/cfg0042/{key}") for key in ("xml", "sh", "out", "log")}
        with tempfile.TemporaryDirectory() as tmp:
            # Replace the clock, host and user lookups with fixed values: mock.patch swaps
            # the named attribute for the duration of the `with` block.
            with (
                mock.patch.object(run_log, "datetime") as fake_datetime,
                mock.patch("socket.gethostname", return_value=SUBMIT_HOSTNAME),
                mock.patch("getpass.getuser", return_value=SUBMIT_USER),
            ):
                fake_datetime.now.return_value = SUBMITTED_AT
                header_path = run_log.write_run_log_header(
                    run_logs_dir=Path(tmp) / "run_logs",
                    jobid="777",
                    name="perams_cfg0042",
                    job=job,
                    cluster=cluster,
                    cfg=42,
                    yaml_path=Path("/fake/repo/quda-laph-run/run_details/x.yaml"),
                    run_dir=Path("/fake/scratch/cfg0042"),
                    xml_path=paths["xml"],
                    sh_path=paths["sh"],
                    out_path=paths["out"],
                    log_path=paths["log"],
                    sbatch_cmd=["/fake/repo/quda-laph-run/jobs/perams_cfg0042/submit_job.sh"],
                )
            # run_log.sh finds the file by globbing for "*_jobid_<jobid>.log".
            self.assertEqual(header_path.name, "time_20260102_030405_jobid_777.log")
            content = header_path.read_text()
        self.assertIn("Run log: perams_cfg0042  (job id 777)\n", content)
        self.assertIn("Submitted   : 2026-01-02 03:04:05\n", content)
        self.assertIn(f"Submitted from (login node) : {SUBMIT_HOSTNAME}\n", content)
        self.assertIn("GPU monitor : True\n", content)
        self.assertTrue(content.endswith("=" * 70 + "\n"))


class XmlTextTest(unittest.TestCase):
    """xml_text() turns yaml values into XML text the way quda_laph itself would write them."""

    def test_formatting(self):
        xml_text = _render_backend().xml_text
        cases = [
            (True, "true"),
            (False, "false"),
            (42, "42"),
            ("gamma4", "gamma4"),
            (200.0, "200"),  # %.12g drops a ".0" that carries no information
            (0.1, "0.1"),
            (0.1254075746175069, "0.125407574618"),  # rounded to 12 significant digits
            (2.0951078761080555, "2.09510787611"),
            (1.0e-12, "1.0e-12"),  # ".0" put back into a bare-integer mantissa
            (2.5e-12, "2.5e-12"),
            (1.0e20, "1.0e+20"),
        ]
        for value, expected in cases:
            with self.subTest(value=value):
                self.assertEqual(xml_text(value), expected)


class SlurmScriptPathsTest(unittest.TestCase):
    """render_slurm_script() makes its paths absolute in the three ways its docstring describes.

    The golden files cannot show this: their fake paths (/fake/repo, /fake/scratch) do not exist, so following
    symbolic links changes nothing there. Here every path is spelled through a real symbolic link, link -> real, in
    a temporary folder, so that the rendered script shows which paths were resolved and which were not:
      - run_dir and yaml_path are resolved (Path.resolve() follows the link): they appear as real/...;
      - the job files are only normalized (a doubled "/" is removed, but the link is kept): link/...;
      - repo_root, quda_exec and run_package_dir, and the paths built from them, are placed as given: link/....
    """

    def setUp(self):
        # A temporary folder, removed again after the test (addCleanup runs even when the test fails). resolve():
        # the temporary folder itself may be reached through a link (e.g. /tmp -> /private/tmp on macOS), which
        # would otherwise make "real" below differ from what Path.resolve() returns.
        tmp_handle = tempfile.TemporaryDirectory()
        self.addCleanup(tmp_handle.cleanup)
        tmp = Path(tmp_handle.name).resolve()
        # The real folder, and a symbolic link to it: link/x and real/x are the same file, spelled differently.
        self.real = tmp / "real"
        self.real.mkdir()
        self.link = tmp / "link"
        self.link.symlink_to(self.real, target_is_directory=True)

    def render(self) -> str:
        """Render full.yaml's perams job for config 2000, with every path spelled through the link."""
        from scripts import render

        config = schema.load_yaml(FIXTURES_DIR / "full.yaml")
        # The run directories, and the six job files, all under link/. path_policy.resolve_job() fills in the
        # placeholders, as generate_jobs.py does.
        config["paths"]["output_dir"] = str(self.link / "runs")
        job_file_names = {
            "input_xml_file": "in_{job}_{cfg}.xml",
            "submit_script_file": "submit_{job}_{cfg}.sh",
            "slurm_job_file": "job_{job}_{cfg}.sh",
            "slurm_out_file": "out/{job}_{cfg}.out",
            "quda_laph_log_file": "log/{job}_{cfg}.log",
            "run_log_stub": "run_logs/cfg{cfg}",
        }
        for key, file_name in job_file_names.items():
            config["paths"][key] = f"{self.link}/files/{file_name}"
        resolved = path_policy.resolve_job(config, config["jobs"][0], 2000, GENERATED_AT, where="jobs[0]")
        self.assertEqual(resolved.job["type"], "perams")  # the fixture's first job, as in test_run_log.py
        # One job file spelled with a doubled "/": the script must get it tidied up, and still through the link.
        job_files = dict(resolved.job_files)
        job_files["input_xml_file"] = job_files["input_xml_file"].replace("/files/", "/files//")
        run_dir = resolved.output_dir / schema.run_dir_name(2000)  # link/runs/cfg2000, not resolved yet
        repo_root = self.link / "repo"
        # With a manifest, the script also gets the HDF5 check and the analysis, whose paths are built from
        # run_dir (the work directory) and from repo_root (the check, the analysis and their helpers). The
        # manifest is built from the resolved run directory, as generate_jobs.py does.
        manifest = h5_manifest.build_manifest(resolved, "perams_cfg2000", run_dir.resolve())
        return render.render_slurm_script(
            resolved.job,
            resolved.config["cluster"],
            "perams_cfg2000",
            2000,
            repo_root,
            repo_paths.quda_laph_exec_path(repo_root),
            run_dir,
            self.link / "run.yaml",
            job_files=job_files,
            run_package_dir=repo_root / "quda-laph-run",
            h5_manifest=manifest,
            job_folder=schema.job_folder_name("perams_cfg2000", path_policy.clock_values(GENERATED_AT)["timestamp"]),
            production_runs=None,
        )

    def assert_line(self, script: str, line: str) -> None:
        """Check that `line` is one of the lines of `script`, exactly."""
        self.assertIn(line, script.splitlines(), f"line not in the script: {line}")

    def test_paths_resolved_normalized_or_placed_as_given(self):
        script = self.render()
        # shlex.quote() is what the template's shell_quote filter does (scripts/render.py); these paths contain
        # nothing the shell treats specially, so it returns them unchanged, but the test does not rely on that.
        q = shlex.quote
        real_run_dir = self.real / "runs" / "cfg2000"

        # 1. Resolved: run_dir (and the HDF5 work directory built from it) and yaml_path, through the link.
        self.assert_line(script, f"#SBATCH --chdir={real_run_dir}")
        self.assert_line(script, f"RUN_LOG_RUN_DIR={q(str(real_run_dir))}")
        self.assert_line(script, f"RUN_LOG_YAML_PATH={q(str(self.real / 'run.yaml'))}")
        # The work directory is one per job AND generation: the job's name followed by the {timestamp} of
        # GENERATED_AT (2026-01-01 12:30:45), as the job's folder in jobs/ is named.
        work_dir = real_run_dir / "h5_check" / "perams_cfg2000_timestamp20260101_123045"
        self.assert_line(script, f"H5_WORK_DIR={q(str(work_dir))}")
        self.assertNotIn(str(self.link / "runs"), script)
        self.assertNotIn(str(self.link / "run.yaml"), script)

        # 2. Normalized only: the job files keep the link, and lose the doubled "/".
        files = self.link / "files"
        self.assert_line(script, f"INPUT_XML={q(str(files / 'in_perams_2000.xml'))}")
        self.assert_line(script, f"RUN_LOG_STUB={q(str(files / 'run_logs' / 'cfg2000'))}")
        self.assertIn(f">& {q(str(files / 'log' / 'perams_2000.log'))}\n", script)  # quda_laph's own log
        self.assertNotIn(str(self.real / "files"), script)
        self.assertNotIn("//", script.replace("://", ""))  # no doubled "/" left (URLs aside)

        # 3. Placed as given: repo_root, quda_exec and run_package_dir, and what is built from them.
        repo = self.link / "repo"
        self.assert_line(script, f"source {q(str(repo))}/quda-laph-build/aux_scripts/config.sh")
        self.assert_line(script, f"EXEC={q(str(repo_paths.quda_laph_exec_path(repo)))}")
        self.assert_line(script, f"RUN_LOGS_DIR={q(str(repo / 'quda-laph-run' / 'run_logs'))}")
        self.assertIn(q(str(repo / "quda-laph-run" / "check_h5_files.py")), script)
        self.assertIn(q(str(repo / "quda-laph-run" / "analyze_perambulators.py")), script)
        self.assertNotIn(str(self.real / "repo"), script)


def update_golden_files() -> None:
    """Rewrite every golden file from the current templates (the --update option)."""
    backend = _render_backend()
    GOLDEN_DIR.mkdir(exist_ok=True)
    for fixture in FIXTURES:
        path = golden_path(fixture)
        path.write_text(render_case(fixture, backend))
        print(f"Wrote {path}")


if __name__ == "__main__":
    if "--update" in sys.argv[1:]:
        update_golden_files()
    else:
        unittest.main()

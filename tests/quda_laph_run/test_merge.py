"""Tests of the merge onto project storage and of the cleanup of scratch.

Covered: scripts/merge_layout.py (paths), scripts/merge.py (merge_production.py), scripts/production_cleanup.py
(cleanup_production.py), and the new statuses of production_data.csv and production_runs.csv. The scratch files are
the small fake quda_laph files of test_h5_check.write_unit() (X = Y = Z = 2, T = 4, Nev = 2), filled with numbers,
recorded as a production job would record them. The tests of the merge need numpy and h5py.
"""

import hashlib
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "quda-laph-run"))  # for `from scripts import ...`
sys.path.insert(0, str(Path(__file__).resolve().parent))  # for test_h5_check

from scripts import merge_layout, merged_data, production_cleanup, production_data, production_runs  # noqa: E402

try:
    import h5py
    import numpy as np

    from scripts import merge  # noqa: E402  (needs numpy)
    from test_h5_check import make_manifest, write_unit  # noqa: E402
except ImportError:  # the merge tests are skipped below
    h5py = np = merge = None

NOW = datetime(2026, 1, 2, 3, 4, 5)

INPUT_XML = """<?xml version="1.0" encoding="UTF-8"?>
<QudaLaph>
  <LatticeLayoutInfo><XYZTExtents>2 2 2 4</XYZTExtents></LatticeLayoutInfo>
  <Task>
    <Name>SMEAR_QUARK_FIELD</Name>
    <GaugeConfigurationInfo><EnsembleName>E1</EnsembleName><ConfigNumber>7</ConfigNumber></GaugeConfigurationInfo>
    <GluonStoutSmearingInfo><LinkIterations>36</LinkIterations><LinkStapleWeight>0.1</LinkStapleWeight></GluonStoutSmearingInfo>
    <QuarkLaphSmearingInfo><NumberLaphEigvecs>2</NumberLaphEigvecs></QuarkLaphSmearingInfo>
    <LaphEigenSolverInfo><ResidualTolerance>1e-12</ResidualTolerance><MaxIterations>200</MaxIterations>
      <KrylovDimension>48</KrylovDimension><ChebyshevOrder>8</ChebyshevOrder><MaxEigenvalue>15</MaxEigenvalue>
      <CutoffEigenvalue>0.5</CutoffEigenvalue></LaphEigenSolverInfo>
  </Task>
  <Task>
    <Name>LAPH_QUARK_PERAMBULATORS</Name>
    <GaugeConfigurationInfo><EnsembleName>E1</EnsembleName><ConfigNumber>7</ConfigNumber>
      <FermionTimeBC>antiperiodic</FermionTimeBC></GaugeConfigurationInfo>
    <QuarkActionInfo><Name>WILSON_CLOVER</Name><Flavor>ud</Flavor><Kappa>0.125</Kappa><clovCoeff>1.7</clovCoeff>
    </QuarkActionInfo>
    <InverterInfo><Name>GCR_MULTIGRID</Name><Tolerance>1e-10</Tolerance><MaxIterations>500</MaxIterations>
    </InverterInfo>
  </Task>
</QudaLaph>
"""  # noqa: E501


class LayoutTest(unittest.TestCase):
    def test_project_home(self):
        self.assertEqual(merge_layout.project_home("/p/scratch/myproj/doe1/production_A653/"),
                         Path("/p/project1/myproj/doe1/production_A653"))  # fmt: skip
        with self.assertRaises(merge_layout.MergeLayoutError):
            merge_layout.project_home("/home/doe1/production")

    def test_paths(self):
        project = Path("/p/project1/myproj/doe1/production")
        self.assertEqual(merge_layout.merged_file(project, "perambulators", "A653", 2000),
                         project / "h5_data/A653/perambulators/cfg2000/perambulator_ensA653_cfg2000.h5")  # fmt: skip
        self.assertEqual(merge_layout.dataset_path("perambulators", "ud", "3"), "/perambulators/tsrc3/perambulator_ud")
        self.assertEqual(merge_layout.dataset_path("gen_perambulators", "ud", 0, 12),
                         "/generalizedPerambulators/tsrc0/tsnk12/perambulator_ud")  # fmt: skip
        self.assertEqual(merge_layout.dataset_path("eigenvectors"), "/eigenvectors")
        self.assertEqual(merge_layout.homefolder_of("/p/scratch/a/b/production_x/h5_data/E1/eigenvectors/c/e.h5"),
                         "/p/scratch/a/b/production_x")  # fmt: skip


@unittest.skipUnless(h5py, "needs numpy and h5py")
class MergeTestCase(unittest.TestCase):
    """A production home on 'scratch' with one config's files, the records of the run, and an empty 'project'."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.package = self.tmp / "quda-laph-run"
        self.package.mkdir()
        self.home = self.tmp / "scratch" / "production"
        self.project = self.tmp / "project" / "production"
        work = self.home / "h5_data" / "E1"
        self.manifest = make_manifest(work)
        self.units = [unit for unit in self.manifest["units"] if unit["kind"] != "smeared_gauge_field"]
        self.data_log = production_data.log_path(self.package)
        self.runs_log = production_runs.log_path(self.package)
        self.merged_log = merged_data.log_path(self.package)

    def write(self, units=None, job_id="777", missing=0, seed=1):
        """Write the scratch files of `units` with numbers, and record them as the check of job `job_id` does."""
        rng = np.random.default_rng(seed)
        items = []
        for unit in units if units is not None else self.units:
            path = write_unit(unit, self.manifest, missing=missing, job_id=job_id)
            name = merge.DATASET_NAME[unit["kind"]]
            with h5py.File(path, "a") as handle:
                data = handle[name]
                values = rng.standard_normal(data.shape)
                data[...] = values if data.dtype.kind == "f" else values + 1j * rng.standard_normal(data.shape)
                if unit["kind"] == "eigenvectors":  # quda_laph's eigenvector files hold the eigenvalues too
                    handle.create_dataset("eigenvalues", data=rng.standard_normal((4, 2)))
                if unit["kind"] == "gen_perambulators":
                    handle.create_dataset("momenta", data=np.zeros((7, 3), dtype=np.int64))
                    handle.attrs["momentum_phase_convention"] = "exp(-i q x)"
            items.append((str(path), unit["kind"], name))
        production_data.record(self.data_log, items, h5py, written=[item[0] for item in items], now=NOW)
        return [item[0] for item in items]

    def run_success(self, job_id="777", status="success", h5_files=()):
        """Record a production run with its input XML and quda_laph log."""
        jobs = self.home / "input_xml"
        jobs.mkdir(parents=True, exist_ok=True)
        xml = jobs / f"cfg7_job{job_id}_input_xml.xml"
        xml.write_text(INPUT_XML)
        log = self.home / f"quda_laph_{job_id}.log"
        log.write_text("Computed mean plaquette = 0.5833\n")
        values = {"job_name": "gen_perams_cfg0007", "ensemble": "E1", "cfg": "7", "job_folder": f"f{job_id}",
                  "input_xml": str(xml), "quda_laph_log": str(log),
                  "h5_files": production_runs.H5_SEPARATOR.join(h5_files)}  # fmt: skip
        production_runs.mark(self.runs_log, "submitted", job_id, values, now=NOW)
        production_runs.mark(self.runs_log, status, job_id, now=NOW)

    def merge(self, **options):
        """merge.merge() into the test's project folder, quietly."""
        with redirect_stdout(io.StringIO()):
            return merge.merge(self.package, lambda path: self.project, h5py, np, now=NOW, **options)

    def merged(self, kind):
        """The merged file of `kind` of the config."""
        return merge_layout.merged_file(self.project, kind, "E1", 7)


class MergeTest(MergeTestCase):
    def test_one_config_is_merged(self):
        paths = self.write()
        self.run_success(h5_files=paths)
        result = self.merge()
        self.assertEqual(result.runs, ["777"])
        # The data sets: where the plan puts them, with the same numbers as on scratch.
        expected = {
            "eigenvectors": ("/eigenvectors", paths[0], "eigvecs"),
            "eigenvalues": ("/eigenvalues", paths[1], "eigenvalues"),
            "perambulators": ("/perambulators/tsrc0/perambulator_ud", paths[2], "peram"),
            "gen_perambulators": ("/generalizedPerambulators/tsrc0/tsnk3/perambulator_ud", paths[4], "genperamb"),
        }
        for kind, (dataset, source, name) in expected.items():
            with self.subTest(kind=kind), h5py.File(self.merged(kind), "r") as merged, h5py.File(source, "r") as src:
                np.testing.assert_array_equal(merged[dataset][()], src[name][()])
                self.assertTrue(merged[dataset].attrs["merge_complete"])
                self.assertIn("provenance", merged)
        with h5py.File(self.merged("perambulators"), "r") as merged:
            self.assertIn("/perambulators/tsrc3/perambulator_ud", merged)
            meta, prov = merged["metaData"], merged["provenance"]
            self.assertEqual(meta.attrs["kappa"], 0.125)
            self.assertAlmostEqual(meta["diracParameters"].attrs["mass"], 0.0)  # 1/(2*0.125) - 4
            self.assertEqual(list(meta.attrs["latticeSize"]), [2, 2, 2, 4])
            self.assertEqual(list(meta["completedSourceTimes"].attrs["ud"]), [0, 3])
            self.assertEqual(meta["gaugeSmearing"].attrs["steps"], 36)
            self.assertTrue(meta.attrs["eigenvectorFileHash"].startswith("sha256:"))
            self.assertEqual(prov.attrs["gaugePlaquette"], 0.5833)
            self.assertEqual(len(json.loads(prov["upstreamJson"][()])), 2)
            self.assertEqual(json.loads(prov["identityJson"][()])["flavours"]["ud"]["kappa"], 0.125)
            self.assertEqual(meta["flavours/ud"].attrs["kappa"], 0.125)
            self.assertIn("<Kappa>0.125</Kappa>", next(iter(meta["user"].values()))[()].decode())
        with h5py.File(self.merged("eigenvectors"), "r") as merged:
            self.assertEqual(merged["metaData/eigensolver"].attrs["nKr"], 48)
        with h5py.File(self.merged("gen_perambulators"), "r") as merged:
            dataset = merged["/generalizedPerambulators/tsrc0/tsnk3/perambulator_ud"]
            self.assertEqual(list(dataset.attrs["insertionTimes"]), [0, 1, 2, 3])
            self.assertEqual(dataset.attrs["momenta"].shape, (7, 3))
        # The records.
        rows = production_data.last_rows(self.data_log.read_text())
        self.assertEqual({rows[path]["status"] for path in paths}, {"merged"})
        self.assertEqual(production_runs.latest(production_runs.read_log(self.runs_log))["777"]["status"], "merged")
        copied = [row for row in merged_data.read(self.merged_log) if row["kind"] == "input_xml"]
        self.assertEqual(len(copied), 1)
        self.assertTrue(Path(copied[0]["project_file"]).is_file())
        self.assertIn("/input_xml/E1/cfg7/", copied[0]["project_file"])
        # A second merge has nothing to do.
        self.assertEqual(merge.collect(self.package).sources, [])

    def test_a_changed_source_is_refused_unless_overwrite(self):
        paths = self.write()
        self.run_success(h5_files=paths)
        self.merge()
        # A rerun writes perambulator tsrc0 again, with other numbers.
        self.write([self.units[2]], job_id="778", seed=2)
        self.run_success(job_id="778", h5_files=[paths[2]])
        result = self.merge()
        self.assertEqual(len(result.errors), 1)
        self.assertIn("other numbers", result.errors[0][1])
        self.merge(overwrite=True)
        with h5py.File(self.merged("perambulators"), "r") as merged:
            history = json.loads(merged["provenance/history"][()])
            self.assertEqual(sum(1 for entry in history if entry["scope"].endswith("tsrc0/perambulator_ud")), 2)
            self.assertTrue(history[-1]["oldHash"])

    def test_no_eigenvectors_incomplete_and_failed_are_left_out(self):
        paths = self.write(self.units[:3])  # eigvecs, eigvals, perambulators tsrc0
        self.run_success(h5_files=paths)
        bad = self.write([self.units[3]], job_id="779", missing=2)  # incomplete
        self.run_success(job_id="779", h5_files=bad)
        failed = self.write([self.units[4]], job_id="780")
        self.run_success(job_id="780", status="failure", h5_files=failed)
        plan = merge.collect(self.package, include_eigenvectors=False)
        self.assertEqual([source.kind for source in plan.sources], ["eigenvalues", "perambulators"])
        reasons = " ".join(why for _, why in plan.skipped)
        self.assertIn("--no-eigenvectors", reasons)
        self.assertIn("incomplete", reasons)
        self.assertIn("job 780, failure", reasons)
        result = self.merge(include_eigenvectors=False)
        self.assertFalse(self.merged("eigenvectors").exists())
        # The eigenvectors do not count without them: the run is merged, and its job files are on project.
        self.assertEqual(result.runs, ["777"])

    def test_a_file_completed_by_a_failed_run_is_merged_after_a_successful_rerun(self):
        # Run 100 completes perambulator tsrc0 and is then killed; quda_laph does not rewrite the unchanged file in
        # the rerun 101, so its attribute still names job 100, and the check of run 101 records it as existing.
        paths = self.write([self.units[2]], job_id="100")
        self.run_success(job_id="100", status="failure", h5_files=paths)
        self.run_success(job_id="101", h5_files=paths)
        plan = merge.collect(self.package)
        self.assertEqual([(s.path, s.run["slurm_job_id"]) for s in plan.sources], [(paths[0], "101")])
        result = self.merge()
        self.assertEqual(result.runs, ["101"])

    def test_a_second_flavour_goes_into_the_same_file(self):
        paths = self.write([self.units[2]])
        self.run_success(h5_files=paths)
        self.merge()
        # The strange quark: another kappa, same config. Its file name carries its flavour.
        unit = dict(self.units[2], output=str(Path(self.units[2]["output"]).with_name("perambulator_s_tsrc0.h5")))
        strange = self.write([unit], job_id="778")
        xml = INPUT_XML.replace("<Flavor>ud</Flavor><Kappa>0.125</Kappa>", "<Flavor>s</Flavor><Kappa>0.13</Kappa>")
        self.run_success(job_id="778", h5_files=strange)
        production_runs.mark(self.runs_log, "success", "778", {"input_xml": str(self.tmp / "s.xml")}, now=NOW)
        (self.tmp / "s.xml").write_text(xml)
        self.merge()
        with h5py.File(self.merged("perambulators"), "r") as merged:
            self.assertIn("/perambulators/tsrc0/perambulator_s", merged)
            self.assertEqual(merged["metaData/flavours/s"].attrs["kappa"], 0.13)
            self.assertEqual(merged["metaData/flavours/ud"].attrs["kappa"], 0.125)
            self.assertNotIn("kappa", merged["metaData"].attrs)  # two flavours: no file-wide kappa
            flavours = json.loads(merged["provenance/identityJson"][()])["flavours"]
            self.assertEqual(sorted(flavours), ["s", "ud"])

    def test_eigenvalues_from_the_eigenvector_file(self):
        paths = self.write([self.units[0]])  # eigenvectors only: no eigenvalue file
        self.run_success(h5_files=paths)
        self.merge()
        with h5py.File(self.merged("eigenvalues"), "r") as merged, h5py.File(paths[0], "r") as src:
            np.testing.assert_array_equal(merged["/eigenvalues"][()], src["eigenvalues"][()])
        kinds = {row["kind"] for row in merged_data.read(self.merged_log) if row["dataset"]}
        self.assertEqual(kinds, {"eigenvectors", "eigenvalues"})

    def test_job_files_of_the_same_name_are_both_kept(self):
        # Two runs of the same generation write the same SLURM output: the second copy gets its job id in its name.
        out = self.tmp / "cfg7_job_slurm_out.out"
        run = {"slurm_job_id": "1", "ensemble": "E1", "cfg": "7", "job_folder": "f", "slurm_out": str(out)}
        out.write_text("first run\n")
        first = merge.copy_job_files(run, self.project)[0]["project_file"]
        out.write_text("second run\n")
        second = merge.copy_job_files(dict(run, slurm_job_id="2"), self.project)[0]["project_file"]
        self.assertTrue(second.endswith("cfg7_job_slurm_out_jobid2.out"))
        self.assertEqual(Path(first).read_text(), "first run\n")
        self.assertEqual(Path(second).read_text(), "second run\n")

    def test_slabs_cover_the_array_in_c_order(self):
        # A tiny slab size forces cuts inside the inner axes: the hash must be that of the whole array.
        data = np.arange(2 * 3 * 5 * 4, dtype=np.complex128).reshape(2, 3, 5, 4)
        with mock.patch.object(merge, "SLAB_BYTES", 3 * 4 * 16):
            with h5py.File(self.tmp / "a.h5", "w") as handle:
                source = handle.create_dataset("x", data=data)
                target = handle.create_dataset("y", shape=data.shape, dtype=data.dtype)
                content_hash = merge._hash_and_copy(source, target, np)
                np.testing.assert_array_equal(target[()], data)
        self.assertEqual(content_hash, "sha256:" + hashlib.sha256(data.tobytes()).hexdigest())

    def test_an_interrupted_copy_is_redone(self):
        with h5py.File(self.tmp / "src.h5", "w") as src, h5py.File(self.tmp / "dst.h5", "w") as dst:
            source = src.create_dataset("x", data=np.arange(12.0).reshape(3, 4))
            dst.create_dataset("/y", data=np.zeros((3, 4))).attrs["merge_complete"] = False
            copied = merge.copy_dataset(source, dst, "/y", overwrite=False, np=np)
            self.assertEqual(copied.status, "copied")
            np.testing.assert_array_equal(dst["/y"][()], source[()])
            # merge_source() marks the data set complete once its attributes are written too.
            dst["/y"].attrs["merge_complete"] = True
            self.assertEqual(merge.copy_dataset(source, dst, "/y", overwrite=False, np=np).status, "identical")


class CleanupTest(MergeTestCase):
    def cleanup(self, **options):
        """production_cleanup.cleanup() quietly."""
        with redirect_stdout(io.StringIO()):
            options.setdefault("sacct", None)
            return production_cleanup.cleanup(self.package, h5py, now=NOW, **options)

    def test_merged_copies_are_deleted(self):
        paths = self.write()
        self.run_success(h5_files=paths)
        self.merge()
        result = self.cleanup(dry_run=True)
        self.assertTrue(all(Path(path).exists() for path in paths))
        self.assertNotIn(paths[0], result.deleted)  # the eigenvectors are kept by default
        result = self.cleanup()
        self.assertTrue(Path(paths[0]).exists())
        self.assertFalse(Path(paths[2]).exists())
        run = production_runs.latest(production_runs.read_log(self.runs_log))["777"]
        self.assertEqual(run["status"], "cleaned")
        self.assertFalse(Path(run["input_xml"]).exists())
        # The data stays on project.
        self.assertTrue(self.merged("perambulators").exists())
        rows = production_data.last_rows(self.data_log.read_text())
        self.assertEqual(rows[paths[2]]["status"], "deleted")
        self.assertEqual(rows[paths[0]]["status"], "merged")

    def test_eigenvectors_only_on_request_and_a_bad_project_copy_keeps_the_scratch_file(self):
        paths = self.write()
        self.run_success(h5_files=paths)
        self.merge()
        # The merged perambulator data set is damaged on project (e.g. an interrupted rewrite).
        with h5py.File(self.merged("perambulators"), "a") as merged:
            merged["/perambulators/tsrc0/perambulator_ud"].attrs["merge_complete"] = False
        self.cleanup(delete_eigenvectors=True)
        self.assertFalse(Path(paths[0]).exists())  # the eigenvectors, on request
        self.assertTrue(Path(paths[2]).exists())  # tsrc0: its copy on project is not complete
        self.assertFalse(Path(paths[3]).exists())  # tsrc3: verified

    def test_a_run_whose_file_is_still_named_stays_merged(self):
        paths = self.write()
        self.run_success(h5_files=paths)
        self.merge()
        run = production_runs.latest(production_runs.read_log(self.runs_log))["777"]
        # A failed rerun of the same generation names the same input XML.
        production_runs.mark(self.runs_log, "failure", "901", {"ensemble": "E1", "cfg": "8",
                                                                "input_xml": run["input_xml"]}, now=NOW)  # fmt: skip
        self.cleanup()
        self.assertTrue(Path(run["input_xml"]).exists())
        self.assertEqual(production_runs.latest(production_runs.read_log(self.runs_log))["777"]["status"], "merged")

    def test_nothing_of_a_busy_config_is_deleted(self):
        paths = self.write()
        self.run_success(h5_files=paths)
        self.merge()
        production_runs.mark(self.runs_log, "submitted", "900", {"ensemble": "E1", "cfg": "7"}, now=NOW)
        result = self.cleanup()
        self.assertEqual(result.deleted, [])
        self.assertTrue(all(Path(path).exists() for path in paths))


if __name__ == "__main__":
    unittest.main()

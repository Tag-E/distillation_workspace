#!/usr/bin/env python3
# /// script
# requires-python = ">=3.9"
# dependencies = [
#     "numpy",
#     "h5py",
# ]
# ///
"""Tests of the binary -> HDF5 conversion: scripts/iomap.py, scripts/h5_convert.py, convert_to_h5.py and
scripts/h5_conversion.sh (with scripts/run_log.sh).

What is tested
--------------
  - the IOMap reader, on files written byte by byte by tests/quda_laph_run/fake_iomap.py (which does not use the
    reader): records in shuffled order, with gaps and checksums, unsorted maps; and every kind of broken file (no
    map, no end marker, wrong ID, big-endian, truncated) is refused with a message;
  - the conversion of perambulators, generalized perambulators (forward, backward, subsets of insertion times and
    Dirac matrices, records of other insertion times ignored) and eigenvectors (double and single precision): the
    HDF5 data sets must equal, bit for bit, what the fake files hold, with source spins 2 and 3 negated (gamma_4
    removed), NaN where a record is missing, and the right attributes;
  - one worker and many workers (with tiny tasks) give byte-identical files; the task split tiles every data set;
  - an up-to-date file is skipped, a changed input converts again, --force converts anyway, and a file converted
    from another stub is never overwritten;
  - a failing task: the unit fails (no final file, the old one untouched, exit status 1), and a task that fails
    only once is retried and the unit succeeds; a unit whose HDF5 file fails while the plan phase creates it leaves
    no temporary file behind;
  - finalize's spot check: each input file's record map is read only once, the same seed checks the same records,
    and data that differ from the binary files are found;
  - the eigenvalue table of the quda_laph log;
  - the job-script side: scripts/h5_conversion.sh with a fake `module` and a fake `srun` (which starts the
    requested number of processes with SLURM_PROCID/SLURM_NTASKS, like the real one), the run log's
    "--- H5 conversion ---" block and its Result lines, and the job's exit status;
  - the command scripts/h5_conversion.sh prints to convert again by hand, pasted into a new bash: python3 gets the
    converter and the manifest as single arguments (paths with spaces, quotes, $ and &), `module load` comes only
    with modules;
  - optionally, the real quda_laph files of ../quda_laph_conversion (when that folder is there), compared with the
    reference converters of that repository.

The tests need numpy and h5py; without them they are skipped (the rest of the suite needs neither) - except
RerunCommandTest, which needs only bash.

Usage (from the root of the repository; see docs/Testing.md):
    ./run_checks.sh tests                                  # every test of the repository, in the test venv
    python3 -m unittest discover tests                     # the same, with any python3
    python3 tests/quda_laph_run/test_h5_convert.py         # run this file's tests
    fyn run tests/quda_laph_run/test_h5_convert.py         # same, with fyn installing numpy + h5py
    # also compare the real 1.3 GB eigenvector set:
    H5_TEST_REAL_EIGENVECTORS=1 python3 tests/quda_laph_run/test_h5_convert.py
"""

import contextlib
import csv
import importlib.util
import io
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

# This file is tests/quda_laph_run/test_h5_convert.py: its folder holds the test helper fake_iomap.py, and the root of
# the repository is two levels up. The code under test is in quda-laph-run/ at that root.
TESTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TESTS_DIR.parents[1]
RUN_PACKAGE_DIR = REPO_ROOT / "quda-laph-run"
# quda-laph-run/ (for `from scripts import ...`) and tests/quda_laph_run/ (for fake_iomap), however the test is started.
sys.path.insert(0, str(RUN_PACKAGE_DIR))
sys.path.insert(0, str(TESTS_DIR))

try:
    import h5py
    import numpy as np

    HAVE_H5 = True
except ImportError:  # the conversion needs both; the other test files need neither
    HAVE_H5 = False

if HAVE_H5:
    import fake_iomap  # noqa: E402  (needs numpy)
    from scripts import h5_convert, h5_manifest, iomap, production_data  # noqa: E402

CONVERTER = RUN_PACKAGE_DIR / "convert_to_h5.py"
H5_CONVERSION_SH = RUN_PACKAGE_DIR / "scripts" / "h5_conversion.sh"
RUN_LOG_SH = RUN_PACKAGE_DIR / "scripts" / "run_log.sh"
# The sibling repository with the reference converters and real quda_laph output (not part of this repository).
REFERENCE_REPO = Path(os.environ.get("QUDA_LAPH_CONVERSION_DIR", REPO_ROOT.parent / "quda_laph_conversion"))

# The small lattice of the synthetic data: 2x2x2 sites, 6 time slices, 3 LapH eigenvectors.
EXTENTS = [2, 2, 2, 6]
NT, NEV = EXTENTS[3], 3
GAMMAS3 = ["1", "gamma4", "gamma3 gamma5"]
# The 7 momenta of the current of q^2max 1, in quda_laph's order (insertionMomentumList() of commit 5bec64d: by n^2,
# then lexicographically by (nx, ny, nz)), written out here so that the fake files do not depend on the converter.
MOMENTA_Q1 = [[0, 0, 0], [-1, 0, 0], [0, -1, 0], [0, 0, -1], [0, 0, 1], [0, 1, 0], [1, 0, 0]]


def manifest_of(units, log=""):
    """A manifest (scripts/h5_manifest.py) for the synthetic data, with the given units."""
    return {
        "manifest_version": h5_manifest.MANIFEST_VERSION,
        "job_name": "test_cfg0001",
        "job_type": "gen_perams",
        "ensemble": "test",
        "cfg": 1,
        "lattice_extents": EXTENTS,
        "nev": NEV,
        "cpu_precision": "double",
        "quda_laph_log": log,
        "run_dir": "/nowhere",
        "remove_gamma4": True,
        "units": units,
    }


@unittest.skipUnless(HAVE_H5, "needs numpy and h5py")
class ConversionTestCase(unittest.TestCase):
    """A temporary folder with binary files in bin/, HDF5 output in h5/, and helpers to run the conversion."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="h5 conversion ")  # a space in every path
        self.tmp = Path(self._tmp.name).resolve()
        (self.tmp / "bin").mkdir()
        self.rng = np.random.default_rng(12345)

    def tearDown(self):
        self._tmp.cleanup()

    def stub(self, name):
        return str(self.tmp / "bin" / name)

    def out(self, name):
        return str(self.tmp / "h5" / name)

    def convert(self, manifest, workers=2, force=False, max_task_bytes=None, run_log=None, quiet=True):
        """Write the manifest and run the whole conversion with local workers; return the exit status."""
        work = self.tmp / "work"
        work.mkdir(exist_ok=True)
        path = work / "manifest.json"
        path.write_text(h5_manifest.to_json(manifest))
        kwargs = {"max_task_bytes": max_task_bytes} if max_task_bytes else {}
        # The phases run as subprocesses (whose output goes to this process's stdout/stderr): silenced here.
        stream = open(os.devnull, "w") if quiet else None
        try:
            with mock.patch.object(subprocess, "run", _quiet(subprocess.run, stream)), \
                    mock.patch.object(subprocess, "Popen", _quiet(subprocess.Popen, stream)), \
                    contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):  # fmt: skip
                return h5_convert.orchestrate(str(path), str(CONVERTER), launcher="local", workers=workers,
                                              force=force, run_log=run_log, **kwargs)  # fmt: skip
        finally:
            if stream:
                stream.close()

    def summary(self):
        return (self.tmp / "work" / h5_convert.SUMMARY_FILE).read_text()


def _quiet(function, stream):
    """Wrap subprocess.run/Popen so that the child's stdout and stderr go to `stream` (None: unchanged)."""

    def wrapper(*args, **kwargs):
        if stream is not None:
            kwargs.setdefault("stdout", stream)
            kwargs.setdefault("stderr", stream)
        return function(*args, **kwargs)

    return wrapper


# ---------------------------------------------------------------------------------------------------------------
# The IOMap reader
# ---------------------------------------------------------------------------------------------------------------


class IOMapReaderTest(ConversionTestCase):
    """scripts/iomap.py on files written by tests/quda_laph_run/fake_iomap.py."""

    def write_records(self, **options):
        """Write a perambulator-like file of 20 records; return (path, {key: values})."""
        records, values = [], {}
        for k in range(5):
            for a in range(4):
                data = fake_iomap.random_complex(self.rng, NEV)
                key = fake_iomap.key_word(a, 3, k)
                values[key] = data
                records.append(((key,), fake_iomap.vector_value(data)))
        path = self.stub("f.0")
        fake_iomap.write_iomap(path, fake_iomap.PERAMB_ID, "<H><FileKey><SourceTime>3</SourceTime></FileKey></H>",
                               records, 4, rng=self.rng, **options)  # fmt: skip
        return path, values

    def read_all(self, path):
        fd = os.open(path, os.O_RDONLY)
        try:
            info = iomap.open_iomap(fd, path, iomap.PERAMB_FILE_ID)
            keys, positions = iomap.read_map(fd, info)
            values, nread = iomap.read_vector_records(fd, info, positions, NEV, max_gap=40, max_run=200)
        finally:
            os.close(fd)
        return info, keys, values, nread

    def test_records_in_any_order_with_gaps_and_checksums(self):
        for options in ({}, {"record_order": "shuffled", "map_order": "shuffled"}, {"checksums": True},
                        {"record_order": "shuffled", "gap_bytes": 7, "checksums": True},
                        {"gap_bytes": 100}):  # fmt: skip
            with self.subTest(**options):
                path, expected = self.write_records(**options)
                info, keys, values, nread = self.read_all(path)
                self.assertEqual(info.nrec, 20)
                self.assertEqual(info.has_checksums, options.get("checksums", False))
                for key, row in zip(keys[:, 0].tolist(), values):
                    self.assertTrue(np.array_equal(row, expected[key]))
                self.assertGreater(nread, 0)
                # The header's FileKey, parsed from the same file.
                self.assertEqual(iomap.xml_int(info.header_root(), "FileKey/SourceTime", path), 3)

    def test_key_decoding(self):
        a, t, k = iomap.decode_spin_time_ev(np.array([fake_iomap.key_word(3, 95, 767)], dtype=np.uint32))
        self.assertEqual((int(a[0]), int(t[0]), int(k[0])), (3, 95, 767))

    def test_broken_files_are_refused(self):
        cases = [
            ({"map_start_zero": True}, "map start 0"),
            ({"end_marker": b"X"}, "'E' marker"),
            ({"endian": b"B"}, "big-endian"),
            ({"endian": b"Q"}, "not an IOMap file"),
        ]
        for options, fragment in cases:
            with self.subTest(fragment=fragment):
                path, _ = self.write_records(**options)
                with self.assertRaisesRegex(iomap.IOMapError, fragment):
                    self.read_all(path)
        path, _ = self.write_records()
        with self.assertRaisesRegex(iomap.IOMapError, "expected 'Laph--QuarkGenPeramb'"):
            fd = os.open(path, os.O_RDONLY)
            try:
                iomap.open_iomap(fd, path, iomap.GEN_PERAMB_FILE_ID)
            finally:
                os.close(fd)
        # Truncated in the middle of the map.
        size = os.path.getsize(path)
        os.truncate(path, size - 30)
        with self.assertRaisesRegex(iomap.IOMapError, "past the end of the file"):
            self.read_all(path)

    def test_short_reads_are_completed(self):
        # os.preadv may return fewer bytes than asked for: the helpers must loop until everything is read.
        path, _ = self.write_records()
        real_preadv = os.preadv

        def one_byte_at_a_time(fd, buffers, offset):
            return real_preadv(fd, [buffers[0][:1]], offset)

        with mock.patch.object(os, "preadv", one_byte_at_a_time):
            _, keys, values, _ = self.read_all(path)
        self.assertEqual(values.shape, (20, NEV))

    def test_records_of_another_length_are_refused(self):
        # A record holds n_values complex numbers: nev for a perambulator, N_q * nev for a generalized perambulator.
        # Reading a record with the wrong count fails with a message naming both possible causes. (One record only:
        # read as longer than they are, several records would overlap, which is refused before.)
        path, _ = self.write_records()
        fd = os.open(path, os.O_RDONLY)
        try:
            info = iomap.open_iomap(fd, path, iomap.PERAMB_FILE_ID)
            _, positions = iomap.read_map(fd, info)
            with self.assertRaisesRegex(iomap.IOMapError, r"does not hold 21 complex numbers .* number of momenta"):
                iomap.read_vector_records(fd, info, positions[:1], 7 * NEV)
        finally:
            os.close(fd)

    def test_insertion_momenta_of_a_header(self):
        # The <InsertionMomenta> block of quda_laph commit 5bec64d, as fake_iomap writes it; a header without it is
        # read as zero momentum only (q^2max 0), as quda_laph itself reads such an older file.
        def root_of(block):
            return iomap.parse_header_xml(f"<GenPerambulatorHandlerDataFile>{block}</GenPerambulatorHandlerDataFile>",
                                          "header")  # fmt: skip

        self.assertEqual(iomap.insertion_momenta(root_of(""), "f"), (0, [[0, 0, 0]]))
        block = fake_iomap.momentum_block(1, MOMENTA_Q1)
        self.assertEqual(iomap.insertion_momenta(root_of(block), "f"), (1, MOMENTA_Q1))
        # Every kind of self-contradicting block is refused, naming the file.
        broken = [
            (block + block, "2 <InsertionMomenta> blocks"),
            (block.replace("<NumMomenta>7<", "<NumMomenta>6<"), "<NumMomenta> is 6, but the header lists 7"),
            (block.replace("<Index>3<", "<Index>4<"), "number 3 has <Index> 4"),
            (block.replace("<Components>0 0 -1<", "<Components>0 -1<"), "not three integers"),
            (block.replace("<Components>0 0 -1<", "<Components>0 0 x<"), "not three integers"),
            (block.replace("<MaxMomentumSquared>1<", "<MaxMomentumSquared>0<"), r"n\^2 > MaxMomentumSquared 0"),
            (block.replace("<MaxMomentumSquared>1</MaxMomentumSquared>", ""), "no <MaxMomentumSquared>"),
        ]
        for text, fragment in broken:
            with self.subTest(fragment=fragment), self.assertRaisesRegex(iomap.IOMapError, "^f: .*" + fragment):
                iomap.insertion_momenta(root_of(text), "f")


# ---------------------------------------------------------------------------------------------------------------
# Conversion results
# ---------------------------------------------------------------------------------------------------------------


class ConversionResultTest(ConversionTestCase):
    """The HDF5 files hold exactly the binary data, in the documented layout, with gamma_4 removed."""

    def test_perambulators(self):
        stub = self.stub("peram")
        # Source time 1: complete; source time 4: some records missing (as in testing mode), files in another order.
        raw1, number = fake_iomap.write_perambulators(stub, 1, NT, NEV, self.rng, record_order="shuffled",
                                                      checksums=True)  # fmt: skip
        raw4, _ = fake_iomap.write_perambulators(stub, 4, NT, NEV, self.rng, first_number=number,
                                                 keep=lambda a, t, k, b: k != 1, map_order="shuffled")  # fmt: skip
        units = [
            {"kind": "perambulators", "stub": stub, "tsrc": 1, "output": self.out("p1.h5"), "required": True},
            {"kind": "perambulators", "stub": stub, "tsrc": 4, "output": self.out("p4.h5"), "required": True},
            {"kind": "perambulators", "stub": stub, "tsrc": 5, "output": self.out("p5.h5"), "required": False},
        ]
        self.assertEqual(self.convert(manifest_of(units)), 0, self.summary())
        with h5py.File(self.out("p1.h5"), "r") as handle:
            data = handle["peram"]
            self.assertEqual(data.shape, (NT, NEV, NEV, 4, 4))
            self.assertEqual(data.dtype, np.complex128)
            self.assertIsNone(data.chunks)  # contiguous
            self.assertIsNone(data.compression)
            self.assertTrue(np.array_equal(data[()], fake_iomap.expected_without_gamma4(raw1)))
            attrs = handle.attrs
            self.assertEqual(attrs["src_time"], 1)
            self.assertTrue(attrs["complete"])
            self.assertTrue(attrs["gamma4_removed"])
            self.assertEqual(attrs["n_missing_records"], 0)
            self.assertEqual(attrs["axes"], "t_snk, n_snk, k_src, s_snk, s_src")
            self.assertEqual(attrs["ensemble"], "test")
            self.assertEqual(attrs["cfg"], 1)
            self.assertEqual(attrs["source_stub"], stub)
            self.assertEqual(attrs["spot_checked_records"], h5_convert.SPOT_CHECKS)
            self.assertEqual(len(attrs["source_files"]), 4)
        with h5py.File(self.out("p4.h5"), "r") as handle:
            expected = fake_iomap.expected_without_gamma4(raw4)
            self.assertTrue(np.array_equal(handle["peram"][()], expected, equal_nan=True))
            self.assertTrue(np.isnan(handle["peram"][:, :, 1]).all())  # source eigenvector 1 was not written
            self.assertFalse(handle.attrs["complete"])
            self.assertEqual(handle.attrs["n_missing_records"], NT * 4 * 4)  # (t, a, b) of k = 1
        # The optional source time without files is "absent", not an error, and writes nothing.
        self.assertFalse(os.path.exists(self.out("p5.h5")))
        self.assertRegex(self.summary(), r"absent +perambulators tsrc 5 \(optional\)")
        self.assertIn("Status     : ok", self.summary())
        # No temporary file is left behind.
        self.assertEqual(sorted(os.listdir(self.tmp / "h5")), ["p1.h5", "p4.h5"])

    def test_generalized_perambulators(self):
        stub = self.stub("gen")
        # Forward pair 1 -> 4 with the default times (1..4) and 3 Dirac matrices; records of time 5 (another job's
        # selection) are on file too and must be ignored. Backward pair 4 -> 2 with a subset of the times (2, 4).
        raw_fwd, number = fake_iomap.write_gen_perambulators(stub, 1, 4, [1, 2, 3, 4], GAMMAS3, NEV, self.rng,
                                                             extra_times=(5,), record_order="shuffled")  # fmt: skip
        raw_bwd, _ = fake_iomap.write_gen_perambulators(stub, 4, 2, [2, 4], GAMMAS3, NEV, self.rng,
                                                        first_number=number, map_order="shuffled",
                                                        keep=lambda a, t, k, g, b: not (g == 2 and b == 0))  # fmt: skip
        units = [
            {"kind": "gen_perambulators", "stub": stub, "tsrc": 1, "tsnk": 4, "ins_times": [1, 2, 3, 4],
             "gammas": GAMMAS3, "output": self.out("g14.h5"), "required": True},
            {"kind": "gen_perambulators", "stub": stub, "tsrc": 4, "tsnk": 2, "ins_times": [2, 4],
             "gammas": GAMMAS3, "output": self.out("g42.h5"), "required": True},
        ]  # fmt: skip
        # The files are as quda_laph wrote them before commit 5bec64d (no <InsertionMomenta>, records of nev numbers),
        # and the units have no max_momentum_squared, as in a manifest of version 1 or 2: both count as q^2max 0, so
        # the data set gets a momentum axis of length 1, the momentum (0, 0, 0).
        self.assertEqual(self.convert(manifest_of(units), workers=3, max_task_bytes=1), 0, self.summary())
        with h5py.File(self.out("g14.h5"), "r") as handle:
            data = handle["genperamb"]
            # (n_gamma, N_q, n_t, ...): the Dirac matrix first, then the momentum of the current
            self.assertEqual(data.shape, (3, 1, 4, NEV, NEV, 4, 4))
            self.assertEqual(handle.attrs["axes"], "g, i_q, i_t, n_snk, k_src, s_snk, s_src")
            self.assertTrue(np.array_equal(data[()], fake_iomap.expected_without_gamma4(raw_fwd)))
            self.assertEqual(handle["ins_times"][()].tolist(), [1, 2, 3, 4])
            self.assertEqual([name.decode() for name in handle["gamma_names"][()]], GAMMAS3)
            self.assertTrue(np.array_equal(handle["gamma_matrices"][()], fake_iomap.gamma_matrices(GAMMAS3)))
            self.assertEqual(handle["momenta"][()].tolist(), [[0, 0, 0]])
            self.assertEqual((handle.attrs["n_momenta"], handle.attrs["max_momentum_squared"]), (1, 0))
            self.assertEqual(handle.attrs["converter_version"], 3)  # the layout with the momentum axis
            self.assertEqual((handle.attrs["src_time"], handle.attrs["snk_time"]), (1, 4))
            self.assertTrue(handle.attrs["default_ins_times"])
            self.assertFalse(handle.attrs["default_gammas"])
            self.assertTrue(handle.attrs["complete"])
        with h5py.File(self.out("g42.h5"), "r") as handle:
            expected = fake_iomap.expected_without_gamma4(raw_bwd)
            self.assertTrue(np.array_equal(handle["genperamb"][()], expected, equal_nan=True))
            self.assertFalse(handle.attrs["default_ins_times"])  # 2, 4 instead of 2, 3, 4
            self.assertEqual(handle.attrs["n_missing_records"], 2 * NEV * 4)  # g = 2, b = 0: (i_t, k, a)
            # Dirac matrix 2, source spin 0: every momentum, insertion time, eigenvector and sink spin
            self.assertTrue(np.isnan(handle["genperamb"][2, :, :, :, :, :, 0]).all())

    def test_generalized_perambulators_with_momenta(self):
        # Files of quda_laph commit 5bec64d with q^2max 1: 7 momenta, every record holds 7 * nev numbers (entry
        # iq * nev + n). Forward pair 1 -> 3 complete; backward pair 3 -> 1 without the records of Dirac matrix 1 and
        # source spin 3 (as in testing mode). The data set must hold every momentum at its index i_q, and NaN for all
        # momenta of a missing record. (The converter does not look at aliasing: the tiny lattice of the fake files
        # would not allow these momenta in quda_laph, which is irrelevant for reading them.)
        stub = self.stub("genq")
        raw_fwd, number = fake_iomap.write_gen_perambulators(stub, 1, 3, [1, 2, 3], GAMMAS3, NEV, self.rng,
                                                             momenta=MOMENTA_Q1, record_order="shuffled",
                                                             checksums=True)  # fmt: skip
        raw_bwd, _ = fake_iomap.write_gen_perambulators(stub, 3, 1, [1, 2, 3], GAMMAS3, NEV, self.rng,
                                                        first_number=number, momenta=MOMENTA_Q1,
                                                        keep=lambda a, t, k, g, b: not (g == 1 and b == 3))  # fmt: skip
        units = [
            {"kind": "gen_perambulators", "stub": stub, "tsrc": 1, "tsnk": 3, "ins_times": [1, 2, 3],
             "gammas": GAMMAS3, "max_momentum_squared": 1, "output": self.out("g13.h5"), "required": True},
            {"kind": "gen_perambulators", "stub": stub, "tsrc": 3, "tsnk": 1, "ins_times": [1, 2, 3],
             "gammas": GAMMAS3, "max_momentum_squared": 1, "output": self.out("g31.h5"), "required": True},
        ]  # fmt: skip
        self.assertEqual(self.convert(manifest_of(units), workers=2), 0, self.summary())
        with h5py.File(self.out("g13.h5"), "r") as handle:
            data = handle["genperamb"]
            self.assertEqual(data.shape, (3, 7, 3, NEV, NEV, 4, 4))
            self.assertTrue(np.array_equal(data[()], fake_iomap.expected_without_gamma4(raw_fwd)))
            self.assertEqual(handle["momenta"][()].tolist(), MOMENTA_Q1)
            self.assertEqual(handle["momenta"].dtype, np.int64)
            self.assertEqual((handle.attrs["n_momenta"], handle.attrs["max_momentum_squared"]), (7, 1))
            self.assertIn("exp(-i q.x)", handle.attrs["momentum_phase_convention"])
            self.assertIn("momenta[i_q]", handle.attrs["stored_quantity"])
            self.assertEqual(handle.attrs["n_expected_records"], 3 * 3 * NEV * 4 * 4)  # records, not momenta
            self.assertTrue(handle.attrs["complete"])
            self.assertEqual(handle.attrs["spot_checked_records"], h5_convert.SPOT_CHECKS)
        with h5py.File(self.out("g31.h5"), "r") as handle:
            data = handle["genperamb"][()]
            self.assertTrue(np.array_equal(data, fake_iomap.expected_without_gamma4(raw_bwd), equal_nan=True))
            self.assertEqual(handle.attrs["n_missing_records"], 3 * NEV * 4)  # g = 1, b = 3: (i_t, k, a)
            self.assertTrue(np.isnan(data[1, :, :, :, :, :, 3]).all())  # every momentum of the missing records
            self.assertFalse(np.isnan(data[1, :, :, :, :, :, :3]).any())  # and nothing else of that matrix

    def test_wrong_momenta_fail_the_unit_only(self):
        # The momenta of the files must be those the job asks for: other files (another q^2max, or files from before
        # the momenta, which count as q^2max 0) are refused by the plan, for that unit only.
        old, new = self.stub("old"), self.stub("new")
        fake_iomap.write_gen_perambulators(old, 1, 2, [1, 2], GAMMAS3, NEV, self.rng)  # no <InsertionMomenta>
        fake_iomap.write_gen_perambulators(new, 1, 2, [1, 2], GAMMAS3, NEV, self.rng, momenta=MOMENTA_Q1)
        peram = self.stub("peram")
        fake_iomap.write_perambulators(peram, 1, NT, NEV, self.rng)
        units = [
            {"kind": "perambulators", "stub": peram, "tsrc": 1, "output": self.out("p.h5"), "required": True},
            {"kind": "gen_perambulators", "stub": old, "tsrc": 1, "tsnk": 2, "ins_times": [1, 2], "gammas": GAMMAS3,
             "max_momentum_squared": 1, "output": self.out("g_old.h5"), "required": True},
            {"kind": "gen_perambulators", "stub": new, "tsrc": 1, "tsnk": 2, "ins_times": [1, 2], "gammas": GAMMAS3,
             "max_momentum_squared": 0, "output": self.out("g_new.h5"), "required": True},
        ]  # fmt: skip
        self.assertEqual(self.convert(manifest_of(units)), h5_convert.EXIT_UNITS_FAILED)
        self.assertTrue(os.path.exists(self.out("p.h5")))
        self.assertFalse(os.path.exists(self.out("g_old.h5")))
        self.assertFalse(os.path.exists(self.out("g_new.h5")))
        summary = self.summary()
        self.assertIn("holds the momenta of q^2max 0 (1 momenta), but the job asks for", summary)
        self.assertIn("holds the momenta of q^2max 1 (7 momenta), but the job asks for", summary)
        self.assertIn("Status     : FAILED - 2 of 3 HDF5 file(s)", summary)
        # The same momenta under another q^2max in the header (a file that contradicts itself is not the job's) are
        # refused too: the header's q^2max is compared as well as the list.
        other = self.stub("other")
        fake_iomap.write_gen_perambulators(other, 1, 2, [1, 2], GAMMAS3, NEV, self.rng, momenta=MOMENTA_Q1, q2max=2)
        unit = dict(units[2], stub=other, max_momentum_squared=1, output=self.out("g_other.h5"))
        self.assertEqual(self.convert(manifest_of([unit])), h5_convert.EXIT_UNITS_FAILED)
        self.assertIn("holds the momenta of q^2max 2 (7 momenta)", self.summary())

    def test_wrong_dirac_matrices_fail_the_unit_only(self):
        stub = self.stub("gen")
        fake_iomap.write_gen_perambulators(stub, 1, 2, [1, 2], GAMMAS3, NEV, self.rng)
        peram = self.stub("peram")
        fake_iomap.write_perambulators(peram, 1, NT, NEV, self.rng)
        units = [
            {"kind": "perambulators", "stub": peram, "tsrc": 1, "output": self.out("p.h5"), "required": True},
            {"kind": "gen_perambulators", "stub": stub, "tsrc": 1, "tsnk": 2, "ins_times": [1, 2],
             "gammas": ["1", "gamma4", "gamma5"], "output": self.out("g.h5"), "required": True},
        ]  # fmt: skip
        self.assertEqual(self.convert(manifest_of(units)), h5_convert.EXIT_UNITS_FAILED)
        self.assertTrue(os.path.exists(self.out("p.h5")))
        self.assertFalse(os.path.exists(self.out("g.h5")))
        self.assertIn("differ from the job's", self.summary())
        self.assertIn("Status     : FAILED - 1 of 2 HDF5 file(s)", self.summary())

    def test_eigenvectors_double_and_single(self):
        for dtype in ("<c16", "<c8"):
            with self.subTest(dtype=dtype):
                stub = self.stub(f"eig{dtype[-1]}")
                fields = fake_iomap.write_eigenvectors(stub, EXTENTS, NEV, self.rng, dtype=dtype, checksums=True)
                log = self.tmp / "quda_laph.log"
                eigenvalues = self.rng.random((NT, NEV))
                lines = ["Eigenvalues of -Laplacian:"] + [
                    f" eigenvalue[{n:3d}](t={t:3d}) =    {float(eigenvalues[t, n])!r}"
                    for t in range(NT)
                    for n in range(NEV)
                ]
                log.write_text("some output\n" + "\n".join(lines) + "\nmore output\n")
                output = self.out(f"eig{dtype[-1]}.h5")
                units = [{"kind": "eigenvectors", "stub": stub, "output": output, "required": True}]
                self.assertEqual(self.convert(manifest_of(units, log=str(log)), workers=4, max_task_bytes=1), 0)
                with h5py.File(output, "r") as handle:
                    data = handle["eigvecs"]
                    self.assertEqual(data.shape, (NT, NEV, 2, 2, 2, 3))
                    self.assertEqual(data.dtype, np.dtype(dtype))
                    # HDF5 order (t, n, z, y, x, colour) is the binary (n, t, z, y, x, colour) with t and n swapped.
                    self.assertTrue(np.array_equal(data[()], fields.transpose(1, 0, 2, 3, 4, 5)))
                    self.assertTrue(np.array_equal(handle["eigenvalues"][()], eigenvalues))
                    self.assertTrue(handle.attrs["eigenvalues_available"])
                    self.assertEqual(handle.attrs["precision"], "double" if dtype == "<c16" else "single")

    def test_eigenvectors_without_eigenvalues_and_with_a_missing_level(self):
        stub = self.stub("eig")
        fake_iomap.write_eigenvectors(stub, EXTENTS, NEV, self.rng)
        units = [{"kind": "eigenvectors", "stub": stub, "output": self.out("e.h5"), "required": True}]
        self.assertEqual(self.convert(manifest_of(units, log=str(self.tmp / "no.log"))), 0)
        with h5py.File(self.out("e.h5"), "r") as handle:
            self.assertFalse(handle.attrs["eigenvalues_available"])
            self.assertIn("no quda_laph log", handle.attrs["eigenvalues_note"])
        os.remove(f"{stub}_level.2")
        units[0]["output"] = self.out("e2.h5")
        self.assertEqual(self.convert(manifest_of(units)), h5_convert.EXIT_UNITS_FAILED)
        self.assertIn("1 of the 3 level files are missing", self.summary())

    def test_unfinished_input_fails_its_unit(self):
        stub = self.stub("peram")
        fake_iomap.write_perambulators(stub, 1, NT, NEV, self.rng, map_start_zero=True)
        units = [{"kind": "perambulators", "stub": stub, "tsrc": 1, "output": self.out("p.h5"), "required": True}]
        self.assertEqual(self.convert(manifest_of(units)), h5_convert.EXIT_UNITS_FAILED)
        self.assertIn("map start 0", self.summary())
        self.assertFalse(os.path.exists(self.tmp / "h5"))  # nothing was created for it


class EigenvalueConversionTest(ConversionTestCase):
    """The LapH eigenvalue file of quda_laph commit 54bb727 (kind "eigenvalues"): one IOMap file, record k = the T
    doubles lambda_k(t), converted into the (T, Nev) data set "eigenvalues" - the transpose of the file's layout.

    The unit is optional, as build_manifest() writes it: quda_laph writes the file only when it computes the
    eigenvectors, so a missing file is "absent"; a file that is there but unusable fails the unit.
    """

    def unit(self, path, output="ev.h5"):
        """The eigenvalue unit of `path`, as h5_manifest.build_manifest() writes it (required: false)."""
        return {"kind": "eigenvalues", "stub": path, "output": self.out(output), "required": False}

    def test_eigenvalues_are_transposed_bit_for_bit(self):
        # Records and map in shuffled order, with checksums and junk between the records: the converter must find
        # every level through the map. Then one worker with one task, and many workers with one task per time slice.
        path = self.stub("eigenvalues_cfg1")
        lam = fake_iomap.write_eigenvalues(path, NT, NEV, self.rng, record_order="shuffled", map_order="shuffled",
                                           checksums=True, gap_bytes=5)  # fmt: skip
        contents = []
        for workers, task_bytes, name in ((1, None, "ev1.h5"), (4, 1, "ev4.h5")):
            self.assertEqual(self.convert(manifest_of([self.unit(path, name)]), workers=workers,
                                          max_task_bytes=task_bytes), 0, self.summary())  # fmt: skip
            plan = h5_convert.load_plan(str(self.tmp / "work"))
            # A task is a range of time slices (rows): tiny tasks give one task per time slice.
            self.assertEqual(len(plan["tasks"]), NT if task_bytes else 1)
            with h5py.File(self.out(name), "r") as handle:
                data = handle["eigenvalues"]
                self.assertEqual(data.shape, (NT, NEV))
                self.assertEqual(data.dtype, np.dtype("<f8"))
                # eigenvalues[t, n] = lambda_n(t): the file's lam[n, t], every bit the same (no rounding).
                self.assertEqual(data[()].tobytes(), np.ascontiguousarray(lam.T).astype("<f8").tobytes())
                attrs = handle.attrs
                self.assertEqual(attrs["axes"], "t, n")
                self.assertEqual(attrs["precision"], "double")
                self.assertEqual(attrs["source_stub"], path)
                self.assertEqual(list(attrs["source_files"]), [path])
                self.assertEqual(attrs["n_expected_records"], NEV)
                self.assertEqual(attrs["n_missing_records"], 0)
                self.assertTrue(attrs["complete"])
                self.assertEqual(attrs["spot_checked_records"], NEV)  # the whole table is compared
                # The layout version of the eigenvalue files, which version 3 (the momenta of the generalized
                # perambulators) did not change: 2, as before, so that existing files stay up to date.
                self.assertEqual(attrs["converter_version"], h5_convert.LAYOUT_VERSION["eigenvalues"])
                self.assertEqual(attrs["converter_version"], 2)
                self.assertIn("eigenvalue of -Laplacian", attrs["stored_quantity"])
                self.assertIn("<LaphEigenvalues>", attrs["header_xml"])
                contents.append(data[()].tobytes())
        self.assertEqual(contents[0], contents[1])
        self.assertIn(f"{NT} x {NEV} eigenvalues", self.summary())

    def test_converted_with_the_eigenvectors_and_then_up_to_date(self):
        # A job's two units of a config: both converted, and a second run finds both up to date (the second job of
        # a config sharing the eigenvectors and the eigenvalue file converts nothing again).
        eig, path = self.stub("eig"), self.stub("eigenvalues")
        fake_iomap.write_eigenvectors(eig, EXTENTS, NEV, self.rng)
        lam = fake_iomap.write_eigenvalues(path, NT, NEV, self.rng)
        units = [{"kind": "eigenvectors", "stub": eig, "output": self.out("e.h5"), "required": True},
                 self.unit(path)]  # fmt: skip
        self.assertEqual(self.convert(manifest_of(units)), 0, self.summary())
        with h5py.File(self.out("ev.h5"), "r") as handle:
            self.assertTrue(np.array_equal(handle["eigenvalues"][()], lam.T))
        mtime = os.stat(self.out("ev.h5")).st_mtime_ns
        self.assertEqual(self.convert(manifest_of(units)), 0, self.summary())
        statuses = [unit["status"] for unit in h5_convert.load_plan(str(self.tmp / "work"))["units"]]
        self.assertEqual(statuses, ["up_to_date", "up_to_date"])
        self.assertEqual(os.stat(self.out("ev.h5")).st_mtime_ns, mtime)  # not written again

    def test_missing_file_is_absent_and_the_job_succeeds(self):
        # quda_laph skipped the eigensolve (the eigenvector files existed): no eigenvalue file. The unit is "absent",
        # the summary says why and what to do, and the exit status stays 0.
        eig = self.stub("eig")
        fake_iomap.write_eigenvectors(eig, EXTENTS, NEV, self.rng)
        units = [{"kind": "eigenvectors", "stub": eig, "output": self.out("e.h5"), "required": True},
                 self.unit(self.stub("never_written"))]  # fmt: skip
        self.assertEqual(self.convert(manifest_of(units)), 0, self.summary())
        summary = self.summary()
        self.assertIn(
            "absent     eigenvalues (optional)  (no eigenvalue file: quda_laph writes it only when it", summary
        )
        self.assertIn("remove the eigenvector files and run the job again", summary)
        self.assertIn("Status     : ok", summary)
        self.assertTrue(os.path.exists(self.out("e.h5")))
        self.assertFalse(os.path.exists(self.out("ev.h5")))

    def test_unusable_files_fail_the_unit(self):
        # A file that is there must be complete and match the job: every other case fails the unit (exit status 1)
        # with a message naming the problem, and writes no HDF5 file.
        def other_id(path):
            header = "<LaphEigenvectors><Level>0</Level></LaphEigenvectors>"
            fake_iomap.write_iomap(path, fake_iomap.EIGVEC_ID, header, [((0,), b"\x00" * 8)], 4)

        cases = {
            "map start 0": lambda path: fake_iomap.write_eigenvalues(path, NT, NEV, self.rng, map_start_zero=True),
            "expected 'Laph--SmearedQuarkEigenvalues'": other_id,
            f"NumberLaphEigvecs is {NEV + 1}, but the job has {NEV}":
                lambda path: fake_iomap.write_eigenvalues(path, NT, NEV + 1, self.rng),
            "the eigenvalues of config 2, but the job is for config 1":
                lambda path: fake_iomap.write_eigenvalues(path, NT, NEV, self.rng, cfg=2),
            f"2 records, expected one per level 0 .. {NEV - 1}":
                lambda path: fake_iomap.write_eigenvalues(path, NT, NEV, self.rng, levels=[0, 2]),
            # Records of another time extent: longer ones fail on their size field, shorter ones overlap.
            f"holds {NT + 1} numbers (size field {4 + 8 * (NT + 1)}), not {NT}":
                lambda path: fake_iomap.write_eigenvalues(path, NT, NEV, self.rng, values_per_record=NT + 1),
            f"the records hold fewer than {NT} numbers":
                lambda path: fake_iomap.write_eigenvalues(path, NT, NEV, self.rng, values_per_record=NT - 1),
        }  # fmt: skip
        for index, (message, write) in enumerate(cases.items()):
            with self.subTest(message=message):
                path = self.stub(f"bad_{index}")
                write(path)
                output = f"bad_{index}.h5"
                self.assertEqual(self.convert(manifest_of([self.unit(path, output)])), h5_convert.EXIT_UNITS_FAILED)
                self.assertIn(message, self.summary())
                self.assertFalse(os.path.exists(self.out(output)))

    def test_eigenvalues_of_other_eigenvectors_fail_the_unit(self):
        # The eigenvector files exist (so quda_laph skipped the eigensolve, and only warned about the eigenvalue file),
        # but the eigenvalue file is of another ensemble: it must not be converted as this job's eigenvalues.
        eig, path = self.stub("eig"), self.stub("eigenvalues")
        fake_iomap.write_eigenvectors(eig, EXTENTS, NEV, self.rng)  # ensemble "test"
        fake_iomap.write_eigenvalues(path, NT, NEV, self.rng, ensemble="other")
        units = [{"kind": "eigenvectors", "stub": eig, "output": self.out("e.h5"), "required": True}, self.unit(path)]
        self.assertEqual(self.convert(manifest_of(units)), h5_convert.EXIT_UNITS_FAILED)
        summary = self.summary()
        self.assertIn(f"the eigenvalues of other eigenvectors than {eig}_level.*", summary)
        self.assertIn("GaugeConfigurationInfo/EnsembleName 'other' (eigenvectors: 'test')", summary)
        self.assertTrue(os.path.exists(self.out("e.h5")))  # the eigenvectors themselves are fine
        self.assertFalse(os.path.exists(self.out("ev.h5")))

    def test_header_comparison_with_the_eigenvectors(self):
        # check_eigenvalues_match_eigenvectors() compares what quda_laph compares: not the configuration's file name
        # and format, and numbers within quda_laph's 12 significant digits.
        eig = self.stub("eig")
        manifest = manifest_of([{"kind": "eigenvectors", "stub": eig, "output": self.out("e.h5"), "required": True}])
        gauge = ("<GaugeConfigurationInfo><EnsembleName>test</EnsembleName><FileName>{name}</FileName>"
                 "<ConfigNumber>1</ConfigNumber></GaugeConfigurationInfo>")  # fmt: skip
        smearing = "<GluonStoutSmearingInfo><LinkStapleWeight>{weight}</LinkStapleWeight></GluonStoutSmearingInfo>"
        eigvec_header = f"<LaphEigenvectors>{gauge.format(name='/a/cfg1')}{smearing.format(weight='0.1')}" \
                        "<Level>0</Level></LaphEigenvectors>"  # fmt: skip
        fake_iomap.write_iomap(f"{eig}_level.0", fake_iomap.EIGVEC_ID, eigvec_header, [((0,), b"\x00" * 8)], 4)

        def check(name, weight):
            root = iomap.parse_header_xml(
                f"<LaphEigenvalues>{gauge.format(name=name)}{smearing.format(weight=weight)}</LaphEigenvalues>", "x"
            )
            h5_convert.check_eigenvalues_match_eigenvectors("x", root, manifest)

        check("/moved/cfg1", "0.100000000000")  # another file name, the same number: accepted
        with self.assertRaisesRegex(h5_convert.ConversionError, "GluonStoutSmearingInfo/LinkStapleWeight '0.2'"):
            check("/a/cfg1", "0.2")
        # Without readable eigenvector files there is nothing to compare with: accepted.
        os.remove(f"{eig}_level.0")
        check("/a/cfg1", "0.2")

    def test_jobs_generated_before_the_eigenvalues_still_convert(self):
        # A manifest of version 1 (a job generated before the eigenvalue units, still waiting in the queue) is read
        # as before; a version this converter does not know is refused with a hint which side to update.
        eig = self.stub("eig")
        fake_iomap.write_eigenvectors(eig, EXTENTS, NEV, self.rng)
        manifest = manifest_of([{"kind": "eigenvectors", "stub": eig, "output": self.out("e.h5"), "required": True}])
        manifest["manifest_version"] = 1
        self.assertEqual(self.convert(manifest), 0)
        self.assertTrue(os.path.exists(self.out("e.h5")))
        path = self.tmp / "manifest.json"
        for version, hint in ((h5_manifest.MANIFEST_VERSION + 1, "update this repository"),
                              (0, "generate the job again")):  # fmt: skip
            with self.subTest(version=version):
                path.write_text(h5_manifest.to_json(dict(manifest, manifest_version=version)))
                with self.assertRaises(h5_convert.ConversionError) as raised:
                    h5_convert.load_manifest(str(path))
                self.assertIn(
                    f"manifest version {version}, but this converter reads versions 1, 2, 3", str(raised.exception)
                )
                self.assertIn(hint, str(raised.exception))


# ---------------------------------------------------------------------------------------------------------------
# Parallel execution, skipping, failures
# ---------------------------------------------------------------------------------------------------------------


class ParallelTest(ConversionTestCase):
    """Many workers and many small tasks give exactly the same files as one worker with big tasks."""

    def test_one_and_many_workers_give_identical_data(self):
        peram, gen, genq, eig = self.stub("peram"), self.stub("gen"), self.stub("genq"), self.stub("eig")
        fake_iomap.write_perambulators(peram, 2, NT, NEV, self.rng)
        fake_iomap.write_gen_perambulators(gen, 2, 5, [2, 3, 4, 5], GAMMAS3, NEV, self.rng)
        # With 7 momenta of the current, and some records missing (NaN for all their momenta).
        fake_iomap.write_gen_perambulators(genq, 4, 2, [2, 3, 4], GAMMAS3, NEV, self.rng, momenta=MOMENTA_Q1,
                                           keep=lambda a, t, k, g, b: (a + t + k + g + b) % 5 != 0)  # fmt: skip
        fake_iomap.write_eigenvectors(eig, EXTENTS, NEV, self.rng)
        datasets = {}
        for workers, task_bytes in ((1, None), (7, 1)):
            units = [
                {"kind": "eigenvectors", "stub": eig, "output": self.out(f"e{workers}.h5"), "required": True},
                {"kind": "perambulators", "stub": peram, "tsrc": 2, "output": self.out(f"p{workers}.h5"),
                 "required": True},
                {"kind": "gen_perambulators", "stub": gen, "tsrc": 2, "tsnk": 5, "ins_times": [2, 3, 4, 5],
                 "gammas": GAMMAS3, "output": self.out(f"g{workers}.h5"), "required": True},
                {"kind": "gen_perambulators", "stub": genq, "tsrc": 4, "tsnk": 2, "ins_times": [2, 3, 4],
                 "gammas": GAMMAS3, "max_momentum_squared": 1, "output": self.out(f"q{workers}.h5"),
                 "required": True},
            ]  # fmt: skip
            self.assertEqual(self.convert(manifest_of(units), workers=workers, max_task_bytes=task_bytes), 0)
            plan = h5_convert.load_plan(str(self.tmp / "work"))
            datasets[workers] = []
            for kind, name in (("e", "eigvecs"), ("p", "peram"), ("g", "genperamb"), ("q", "genperamb")):
                with h5py.File(self.out(f"{kind}{workers}.h5"), "r") as handle:
                    datasets[workers].append(handle[name][()])
            if workers == 1:
                # Big tasks: every generalized perambulator in one task, for all its Dirac matrices.
                gen_tasks = [task for task in plan["tasks"] if task["unit"] >= 2]
                self.assertEqual([(task["gamma_start"], task["gamma_stop"]) for task in gen_tasks], [(0, 3), (0, 3)])
            if workers == 7:
                # Tiny tasks: one task per lead (one time slice of one eigenvector, one sink time) - and since one
                # insertion time of all Dirac matrices is above the (1 byte) memory bound, one task per insertion
                # time and Dirac matrix for the generalized perambulators (see h5_convert.split_tasks()).
                self.assertEqual(len(plan["tasks"]), NT * NEV + NT + 4 * 3 + 3 * 3)
        for one, many in zip(datasets[1], datasets[7]):
            self.assertEqual(one.tobytes(), many.tobytes())
        self.assertTrue(np.isnan(datasets[1][3]).any())  # the missing records are there, as NaN

    def test_split_tasks_cuts_a_lead_along_the_dirac_matrices_only_for_memory(self):
        # A generalized perambulator whose one lead (insertion time) holds 16 Dirac matrices of 100 bytes each: with
        # max_task_bytes 1000 a lead (1600 bytes) does not fit, so it is cut into even chunks of Dirac matrices
        # (16 = 8 + 8: two chunks of at most 1000 // 100 = 10). With max_task_bytes 1600 it fits, and a task keeps
        # every matrix - even when the balance target is smaller, which would only multiply the data read.
        unit = {"id": 0, "status": "convert", "lead_count": 3, "lead_bytes": 1600, "bytes_out": 4800, "n_gamma": 16}
        with mock.patch.object(h5_convert, "MIN_TASK_BYTES", 1):
            split = h5_convert.split_tasks([unit], nworkers=8, max_task_bytes=1000)
            whole = h5_convert.split_tasks([unit], nworkers=8, max_task_bytes=1600)
        self.assertEqual(sorted((t["lead_start"], t["lead_stop"], t["gamma_start"], t["gamma_stop"]) for t in split),
                         [(lead, lead + 1, start, stop) for lead in range(3) for start, stop in ((0, 8), (8, 16))])  # fmt: skip
        self.assertTrue(all(t["bytes"] == 800 <= 1000 for t in split))
        self.assertEqual([(t["lead_start"], t["lead_stop"], t["gamma_start"], t["gamma_stop"], t["bytes"]) for t in whole],
                         [(lead, lead + 1, 0, 16, 1600) for lead in range(3)])  # fmt: skip
        # Uneven counts still give even chunks (never more than max_task_bytes allows): 16 matrices, at most 3 per
        # task -> 6 chunks of 2 or 3.
        with mock.patch.object(h5_convert, "MIN_TASK_BYTES", 1):
            uneven = h5_convert.split_tasks([unit], nworkers=1, max_task_bytes=300)
        sizes = [t["gamma_stop"] - t["gamma_start"] for t in uneven if t["lead_start"] == 0]
        self.assertEqual((sum(sizes), len(sizes), max(sizes) <= 3, min(sizes) >= 2), (16, 6, True, True))

    def test_split_tasks_tiles_and_schedule_balances(self):
        units = [
            {"id": 0, "status": "convert", "lead_count": 10, "lead_bytes": 100, "bytes_out": 1000},
            {"id": 1, "status": "up_to_date", "lead_count": 5, "lead_bytes": 100, "bytes_out": 500},
            {"id": 2, "status": "convert", "lead_count": 3, "lead_bytes": 1000, "bytes_out": 3000},
        ]
        with mock.patch.object(h5_convert, "MIN_TASK_BYTES", 1):
            tasks = h5_convert.split_tasks(units, nworkers=2, max_task_bytes=250)
        for unit in (units[0], units[2]):
            ranges = sorted((t["lead_start"], t["lead_stop"]) for t in tasks if t["unit"] == unit["id"])
            # Consecutive, without gaps or overlaps, from 0 to lead_count.
            self.assertEqual(ranges[0][0], 0)
            self.assertEqual(ranges[-1][1], unit["lead_count"])
            for (_, stop), (start, _) in zip(ranges, ranges[1:]):
                self.assertEqual(stop, start)
        # A unit without a Dirac-matrix axis is never cut along one, even when a lead is above the memory bound
        # (unit 2: 1000 bytes per lead, bound 250): its tasks are one lead each, with the one "matrix" 0:1.
        self.assertEqual({(t["gamma_start"], t["gamma_stop"]) for t in tasks}, {(0, 1)})
        self.assertEqual([t["bytes"] for t in tasks if t["unit"] == 2], [1000, 1000, 1000])
        self.assertFalse([t for t in tasks if t["unit"] == 1])
        shares = h5_convert.schedule(tasks, 3)
        self.assertEqual(sorted(t["id"] for share in shares for t in share), [t["id"] for t in tasks])
        loads = sorted(sum(t["bytes"] for t in share) for share in shares)
        self.assertLessEqual(loads[-1] - loads[0], max(t["bytes"] for t in tasks))
        self.assertEqual(h5_convert.schedule(tasks, 3), shares)  # deterministic: every worker computes the same


class SignatureTest(unittest.TestCase):
    """unit_signature() decides which existing HDF5 files are up to date: converter version 3 (the momenta of the
    generalized perambulators) must make the old generalized-perambulator files out of date, and nothing else."""

    MANIFEST = {"lattice_extents": [2, 2, 2, 6], "nev": 3}
    INPUTS = [{"path": "/b/x.1", "size": 100, "mtime_ns": 5}, {"path": "/b/x.0", "size": 90, "mtime_ns": 4}]
    GEN = {"kind": "gen_perambulators", "stub": "/b/g", "tsrc": 1, "tsnk": 4, "ins_times": [1, 2, 3, 4],
           "gammas": ["1", "gamma4"]}  # fmt: skip

    def signature(self, unit):
        return h5_convert.unit_signature(unit, self.MANIFEST, self.INPUTS)

    @unittest.skipUnless(HAVE_H5, "needs numpy and h5py")
    def test_the_other_kinds_keep_their_signatures(self):
        # Frozen: computed with the converter of version 2 (the one that added the LapH eigenvalues), for the same
        # units, manifest and inputs.
        # Equal hashes mean that every existing eigenvector, eigenvalue and perambulator file stays up to date.
        frozen = {
            ("eigenvectors", "/b/e", None): "bb7c007c03a3ba908e8b82a0edf1e130095bab2f7459c9c51436533f10d05dba",
            ("eigenvalues", "/b/ev", None): "4a1bac58798ace7a9bb1867564f3d42a0cf969dc301c4032e33eaf46b8864068",
            ("perambulators", "/b/p", 1): "946b260cc5d389b47d34f68e04a0cdfd7ca2b74d562b09e7f82af2de7b9fd946",
        }
        for (kind, stub, tsrc), expected in frozen.items():
            unit = {"kind": kind, "stub": stub} if tsrc is None else {"kind": kind, "stub": stub, "tsrc": tsrc}
            with self.subTest(kind=kind):
                self.assertEqual(self.signature(unit), expected)

    @unittest.skipUnless(HAVE_H5, "needs numpy and h5py")
    def test_generalized_perambulators_are_converted_again_once(self):
        # The same unit had this signature with converter version 2: its file must now count as out of date.
        version_2 = "837d83ca3ef9a11b491f551e4eb6ea614257efbab1a46762b710b19c18c6b9d5"
        self.assertNotEqual(self.signature(self.GEN), version_2)
        # A unit of a version 1/2 manifest (no max_momentum_squared) is the same as one with q^2max 0: a job generated
        # before the update converts into the same file as one generated after it, without converting it twice.
        self.assertEqual(self.signature(self.GEN), self.signature(dict(self.GEN, max_momentum_squared=0)))
        # Another q^2max is another file content.
        self.assertNotEqual(self.signature(self.GEN), self.signature(dict(self.GEN, max_momentum_squared=1)))


class SkipAndForceTest(ConversionTestCase):
    """Up-to-date files are skipped; changed inputs, --force and other stubs are handled."""

    def setUp(self):
        super().setUp()
        self.stub_a = self.stub("peram")
        fake_iomap.write_perambulators(self.stub_a, 1, NT, NEV, self.rng)
        self.units = [{"kind": "perambulators", "stub": self.stub_a, "tsrc": 1, "output": self.out("p.h5"),
                       "required": True}]  # fmt: skip

    def converted_at(self):
        with h5py.File(self.out("p.h5"), "r") as handle:
            return handle.attrs["source_signature"], os.stat(self.out("p.h5")).st_mtime_ns

    def test_skip_touch_force(self):
        self.assertEqual(self.convert(manifest_of(self.units)), 0)
        first = self.converted_at()
        self.assertEqual(self.convert(manifest_of(self.units)), 0)
        self.assertRegex(self.summary(), r"up to date +" + self.out("p.h5"))
        self.assertEqual(self.converted_at(), first)  # not rewritten
        # quda_laph adds records to an input file: its mtime changes, the HDF5 file is out of date.
        fake_iomap.touch_later(f"{self.stub_a}.2")
        self.assertEqual(self.convert(manifest_of(self.units)), 0)
        self.assertRegex(self.summary(), r"converted +" + self.out("p.h5"))
        second = self.converted_at()
        self.assertNotEqual(second[0], first[0])
        # --force converts an up-to-date file again.
        self.assertEqual(self.convert(manifest_of(self.units), force=True), 0)
        self.assertNotEqual(self.converted_at()[1], second[1])

    def test_file_of_another_stub_is_not_overwritten(self):
        self.assertEqual(self.convert(manifest_of(self.units)), 0)
        before = self.converted_at()
        other = self.stub("other_peram")
        fake_iomap.write_perambulators(other, 1, NT, NEV, self.rng)
        units = [dict(self.units[0], stub=other)]
        self.assertEqual(self.convert(manifest_of(units)), h5_convert.EXIT_UNITS_FAILED)
        self.assertIn("converted from another stub", self.summary())
        self.assertEqual(self.converted_at(), before)
        self.assertEqual(self.convert(manifest_of(units), force=True), 0)
        with h5py.File(self.out("p.h5"), "r") as handle:
            self.assertEqual(handle.attrs["source_stub"], other)


class ProductionDataTest(ConversionTestCase):
    """The record of production files (scripts/production_data.py): what a production conversion appends to its log,
    and when it does not - files up to date and already recorded, a conversion that partly failed, a manifest of
    another job - with real conversions of synthetic files, and the log in the temporary folder."""

    def setUp(self):
        super().setUp()
        self.stub_p = self.stub("peram")
        fake_iomap.write_perambulators(self.stub_p, 1, NT, NEV, self.rng)
        fake_iomap.write_perambulators(self.stub_p, 3, NT, NEV, self.rng, first_number=4)
        self.units = [
            {"kind": "perambulators", "stub": self.stub_p, "tsrc": 1, "output": self.out("p1.h5"), "required": True},
            {"kind": "perambulators", "stub": self.stub_p, "tsrc": 3, "output": self.out("p3.h5"), "required": True},
        ]
        self.log = self.tmp / "production_data.csv"

    def production(self, units=None) -> dict:
        """The manifest of a production job: one that names the log (h5_manifest.build_manifest() does that)."""
        return dict(manifest_of(units or self.units), production_log=str(self.log))

    def rows(self) -> list:
        """The rows of the log, as dicts (the "#" comment lines skipped, as pandas' comment="#" does)."""
        lines = [line for line in self.log.read_text().splitlines() if not line.startswith("#")]
        return list(csv.DictReader(lines))

    def attrs(self, name: str) -> dict:
        with h5py.File(self.out(name), "r") as handle:
            return {key: handle.attrs[key] for key in ("converted_at", "source_signature")}

    def test_the_files_of_a_production_conversion_are_recorded_once(self):
        self.assertEqual(self.convert(self.production()), 0)
        text = self.log.read_text()
        self.assertTrue(text.startswith("# production_data.csv - every HDF5 file written by a production run"))
        self.assertIn(f"# format: {production_data.FORMAT_VERSION}\n", text)
        self.assertNotIn("\r", text)  # plain "\n" line ends: no "\r" at the end of the paths
        rows = self.rows()
        self.assertEqual([row["file_name"] for row in rows], ["p1.h5", "p3.h5"])
        first = rows[0]
        self.assertEqual(tuple(first), production_data.COLUMNS)
        self.assertEqual(first["status"], "new")
        self.assertEqual(first["shape"], f"{NT}x{NEV}x{NEV}x4x4")
        self.assertEqual(first["size_bytes"], str(os.stat(self.out("p1.h5")).st_size))
        attrs = self.attrs("p1.h5")
        self.assertEqual(first["converted_at"], attrs["converted_at"])
        self.assertEqual(first["signature"], attrs["source_signature"][: production_data.SIGNATURE_LENGTH])
        self.assertEqual((first["kind"], first["dataset"], first["dtype"]), ("perambulators", "peram", "complex128"))
        self.assertEqual((first["complete"], first["n_missing_records"]), ("true", "0"))
        self.assertEqual((first["ensemble"], first["cfg"], first["tsrc"], first["tsnk"]), ("test", "1", "1", ""))
        self.assertEqual((first["job_name"], first["layout_version"]), ("test_cfg0001", "2"))
        self.assertEqual(first["path"], self.out("p1.h5"))
        self.assertIn(f"Production : recorded in {self.log}: 2 new, 0 replaced, 0 existing (0 already recorded)",
                      self.summary())  # fmt: skip
        # Run again: both files are up to date - skipped - and already recorded: no row.
        self.assertEqual(self.convert(self.production()), 0)
        self.assertEqual(len(self.rows()), 2)
        self.assertIn("0 new, 0 replaced, 0 existing (2 already recorded)", self.summary())
        # quda_laph adds records to an input of p1: it is converted again, and its new write replaces the old row.
        fake_iomap.touch_later(f"{self.stub_p}.2")
        self.assertEqual(self.convert(self.production()), 0)
        rows = self.rows()
        self.assertEqual([(row["file_name"], row["status"]) for row in rows[2:]], [("p1.h5", "replaced")])
        # The last row of a path describes the file on disk.
        last = {row["path"]: row for row in rows}
        self.assertEqual(last[self.out("p1.h5")]["converted_at"], self.attrs("p1.h5")["converted_at"])
        self.assertNotEqual(rows[0]["signature"], rows[2]["signature"])

    def test_up_to_date_files_not_yet_recorded_are_recorded_as_existing(self):
        # Converted by a job that records nothing (no log in its manifest: not a production job, or generated before
        # the record existed): no log at all.
        self.assertEqual(self.convert(manifest_of(self.units)), 0)
        self.assertFalse(self.log.exists())
        self.assertNotIn("Production :", self.summary())
        # A production job that finds them up to date records them, once.
        self.assertEqual(self.convert(self.production()), 0)
        self.assertEqual([row["status"] for row in self.rows()], ["existing", "existing"])
        self.assertEqual(self.convert(self.production()), 0)
        self.assertEqual(len(self.rows()), 2)

    def test_a_conversion_that_partly_failed_records_nothing_until_asked(self):
        # Task 0 (of p1) fails, also in the retry: p3 is converted, but the conversion failed, so nothing is recorded.
        with mock.patch.dict(os.environ, {h5_convert.FAIL_TASKS_ENV: "0"}):
            self.assertEqual(self.convert(self.production(), max_task_bytes=1), h5_convert.EXIT_UNITS_FAILED)
        self.assertFalse(self.log.exists())
        summary = self.summary()
        self.assertIn(f"Production : not recorded in {self.log} - some files failed", summary)
        self.assertIn(f"record --manifest {self.tmp / 'work' / 'manifest.json'}", summary)
        # `convert_to_h5.py record` records the good file on request (p1 is not on disk), converting nothing.
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            status = h5_convert.record_manifest(str(self.tmp / "work" / "manifest.json"))
        self.assertEqual(status, h5_convert.EXIT_OK)
        self.assertIn(f"not on disk, not recorded: {self.out('p1.h5')}", stdout.getvalue())
        self.assertEqual([(row["file_name"], row["status"]) for row in self.rows()], [("p3.h5", "existing")])

    def test_record_by_hand_needs_a_log(self):
        # The manifest of a job generated before the record existed names no log: `record` needs --production-log,
        # and then records its files (a backfill).
        self.assertEqual(self.convert(manifest_of(self.units)), 0)
        manifest = str(self.tmp / "work" / "manifest.json")
        with self.assertRaisesRegex(h5_convert.ConversionError, "names no production log"):
            h5_convert.record_manifest(manifest)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(h5_convert.record_manifest(manifest, production_log=str(self.log)), h5_convert.EXIT_OK)
        self.assertEqual([row["status"] for row in self.rows()], ["existing", "existing"])
        # Through the command line too: nothing new to record.
        result = subprocess.run([sys.executable, str(CONVERTER), "record", "--manifest", manifest,
                                 "--production-log", str(self.log)], capture_output=True, text=True)  # fmt: skip
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("0 new, 0 replaced, 0 existing (2 already recorded)", result.stdout)

    def test_a_log_of_another_format_is_left_alone_and_a_cut_line_is_skipped(self):
        self.log.write_text("# format: 99\nsomething,else\n")
        self.assertEqual(self.convert(self.production()), 0)  # recording never fails the conversion
        self.assertIn("NOT recorded", self.summary())
        self.assertIn("it is of format 99", self.summary())
        self.assertEqual(self.log.read_text(), "# format: 99\nsomething,else\n")
        # A log whose last line was cut short (a full disk): the line is skipped, the new rows start on a line of
        # their own.
        self.log.unlink()
        self.assertEqual(self.convert(self.production()), 0)
        with open(self.log, "a") as handle:
            handle.write("p9.h5,6x3")
        fake_iomap.touch_later(f"{self.stub_p}.2")
        self.assertEqual(self.convert(self.production()), 0)
        self.assertIn("1 malformed row(s) of the log skipped", self.summary())
        lines = self.log.read_text().splitlines()
        self.assertEqual(lines[-2], "p9.h5,6x3")
        self.assertTrue(lines[-1].startswith("p1.h5,") and ",replaced," in lines[-1])

    def test_odd_paths_round_trip(self):
        # A comma and a quote in a path are quoted by the csv module, and read back as they were.
        self.assertEqual(self.convert(manifest_of(self.units)), 0)
        odd = str(self.tmp / "h5" / 'odd, "name".h5')
        os.link(self.out("p1.h5"), odd)
        result = production_data.record(self.log, [(odd, "perambulators", "peram")], h5py)
        self.assertEqual([row["status"] for row in result.rows], ["existing"])
        self.assertEqual(self.rows()[0]["path"], odd)
        self.assertEqual(production_data.record(self.log, [(odd, "perambulators", "peram")], h5py).already, 1)

    def test_a_locked_log_is_given_up_on_without_failing(self):
        self.assertEqual(self.convert(manifest_of(self.units)), 0)
        # Another process holds the lock (and keeps it until its input is closed).
        code = ("import fcntl, os, sys\nfd = os.open(sys.argv[1], os.O_RDWR | os.O_CREAT)\n"
                "fcntl.lockf(fd, fcntl.LOCK_EX)\nprint('held', flush=True)\nsys.stdin.read()")  # fmt: skip
        holder = subprocess.Popen([sys.executable, "-c", code, str(self.log)], stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, text=True)  # fmt: skip
        try:
            self.assertEqual(holder.stdout.readline().strip(), "held")
            with self.assertRaisesRegex(production_data.LogBusyError, "stayed locked"):
                production_data.record(self.log, [(self.out("p1.h5"), "perambulators", "peram")], h5py,
                                       lock_timeout=0.3, poll=0.1)  # fmt: skip
        finally:
            holder.stdin.close()
            holder.wait(timeout=30)
        # In a job, that ends as a line of the summary, never as a failed conversion.
        units = [dict(unit, status="up_to_date") for unit in self.units]
        busy = production_data.LogBusyError("it stayed locked by another program for more than 60s")
        with mock.patch.object(production_data, "record", side_effect=busy):
            line = h5_convert.record_production(self.production(), "/x/manifest.json", units, h5py)
        self.assertIn(f"NOT recorded in {self.log} (it stayed locked", line)
        self.assertIn("record --manifest /x/manifest.json", line)

    def test_every_kind_has_its_shape_and_times(self):
        eig, gen = self.stub("eig"), self.stub("gen")
        fake_iomap.write_eigenvectors(eig, EXTENTS, NEV, self.rng, dtype="<c8")
        fake_iomap.write_gen_perambulators(gen, 1, 4, [1, 2, 3, 4], GAMMAS3, NEV, self.rng)
        units = [
            {"kind": "eigenvectors", "stub": eig, "output": self.out("eig.h5"), "required": True},
            {"kind": "gen_perambulators", "stub": gen, "tsrc": 1, "tsnk": 4, "ins_times": [1, 2, 3, 4],
             "gammas": GAMMAS3, "output": self.out("g14.h5"), "required": True},
        ]  # fmt: skip
        self.assertEqual(self.convert(self.production(units)), 0)
        rows = {row["kind"]: row for row in self.rows()}
        self.assertEqual((rows["eigenvectors"]["shape"], rows["eigenvectors"]["dtype"]),
                         (f"{NT}x{NEV}x2x2x2x3", "complex64"))  # fmt: skip
        self.assertEqual((rows["eigenvectors"]["tsrc"], rows["eigenvectors"]["dataset"]), ("", "eigvecs"))
        gen_row = rows["gen_perambulators"]
        # (n_gamma, N_q, n_t, Nev, Nev, 4, 4): 3 Dirac matrices, zero momentum only, 4 insertion times.
        self.assertEqual(gen_row["shape"], f"3x1x4x{NEV}x{NEV}x4x4")
        self.assertEqual((gen_row["tsrc"], gen_row["tsnk"], gen_row["layout_version"]), ("1", "4", "3"))


class FailureTest(ConversionTestCase):
    """A failing task never leaves a broken HDF5 file; a task that fails once is retried; a unit that fails while its
    temporary file is created leaves no temporary file."""

    def setUp(self):
        super().setUp()
        stub = self.stub("peram")
        fake_iomap.write_perambulators(stub, 1, NT, NEV, self.rng)
        fake_iomap.write_perambulators(stub, 3, NT, NEV, self.rng, first_number=4)
        self.units = [
            {"kind": "perambulators", "stub": stub, "tsrc": 1, "output": self.out("p1.h5"), "required": True},
            {"kind": "perambulators", "stub": stub, "tsrc": 3, "output": self.out("p3.h5"), "required": True},
        ]

    def test_failing_task_fails_its_unit_only(self):
        os.makedirs(self.tmp / "h5")
        Path(self.out("p1.h5")).write_text("an older file, which must survive")
        # Task 0 belongs to the first unit (tasks are numbered unit by unit); it fails in the retry too.
        with mock.patch.dict(os.environ, {h5_convert.FAIL_TASKS_ENV: "0"}):
            status = self.convert(manifest_of(self.units), max_task_bytes=1)
        self.assertEqual(status, h5_convert.EXIT_UNITS_FAILED)
        self.assertEqual(Path(self.out("p1.h5")).read_text(), "an older file, which must survive")
        self.assertTrue(os.path.exists(self.out("p3.h5")))
        self.assertEqual(sorted(os.listdir(self.tmp / "h5")), ["p1.h5", "p3.h5"])  # no temporary file left
        summary = self.summary()
        self.assertIn("a fill task failed: RuntimeError: test failure injected", summary)
        self.assertIn("retry", summary)  # the timings show the retry
        self.assertIn("Rerun      : ", summary)

    def test_failure_after_the_temporary_file_exists_removes_it(self):
        # create_output() first creates the unit's temporary HDF5 file, then its data set, attributes and the
        # read-back check. A failure in between must not leave that file behind: in production it is already as big
        # as a whole perambulator, and it would stay on scratch. plan_unit() is called directly, in this
        # process, because convert() runs the plan phase as a subprocess, which mock.patch cannot reach.
        injected = h5_convert.ConversionError("injected failure: the data set cannot be created")
        # mock.patch.object() replaces h5_convert.create_contiguous_dataset for the duration of the `with` block;
        # side_effect makes every call raise `injected` instead of returning. The temporary file exists by then.
        with mock.patch.object(h5_convert, "create_contiguous_dataset", side_effect=injected):
            planned = h5_convert.plan_unit(0, self.units[0], manifest_of(self.units), h5_convert.Scanner(), h5py,
                                           force=False, job_tag="test")  # fmt: skip
        self.assertEqual(planned["status"], "failed")
        self.assertIn("injected failure", planned["message"])
        # create_output() made the output folder h5/; the temporary file ".p1.h5.tmp-test" must be gone from it.
        self.assertEqual(os.listdir(self.tmp / "h5"), [])

    def test_task_failing_once_is_retried(self):
        with mock.patch.dict(os.environ, {h5_convert.FAIL_TASKS_ENV: "0,1", h5_convert.FAIL_TASKS_ONCE_ENV: "1"}):
            status = self.convert(manifest_of(self.units), max_task_bytes=1)
        self.assertEqual(status, 0, self.summary())
        self.assertIn("Status     : ok", self.summary())

    def test_bad_manifest_version(self):
        manifest = manifest_of(self.units)
        manifest["manifest_version"] = 999
        run_log = self.tmp / "run.log"
        self.assertEqual(self.convert(manifest, run_log=str(run_log)), h5_convert.EXIT_ERROR)
        self.assertIn("FAILED - the plan phase failed", run_log.read_text())


class SpotCheckTest(ConversionTestCase):
    """finalize's spot check, h5_convert.spot_check(), called directly on a converted generalized perambulator."""

    def setUp(self):
        super().setUp()
        stub = self.stub("gen")
        # The pair 1 -> 4 with its default insertion times 1..4 and 3 Dirac matrices: 4 files, one per source spin.
        # The records of time 5 belong to no output: record_coordinates() marks them as outside.
        fake_iomap.write_gen_perambulators(stub, 1, 4, [1, 2, 3, 4], GAMMAS3, NEV, self.rng, extra_times=(5,))
        units = [{"kind": "gen_perambulators", "stub": stub, "tsrc": 1, "tsnk": 4, "ins_times": [1, 2, 3, 4],
                  "gammas": GAMMAS3, "output": self.out("g.h5"), "required": True}]  # fmt: skip
        self.assertEqual(self.convert(manifest_of(units)), 0, self.summary())
        # The unit's plan, as the plan phase wrote it into <work dir>/tasks.json: its input files, sizes, the
        # gamma_4 convention - everything spot_check() reads.
        (self.unit,) = h5_convert.load_plan(str(self.tmp / "work"))["units"]

    def spot_check(self, seed: int):
        """Run spot_check() on the converted file with the random generator seeded with `seed`, watching two readers.

        Returns (records checked, the files whose record map was read - one entry per read, the (file, position)
        of every record compared). mock.patch.object(..., wraps=f) replaces f by a mock that calls f and records
        each call: call.args are the arguments it was given (here fd, info, ...; info.path is the file).
        """
        with h5py.File(self.out("g.h5"), "r") as handle, \
                mock.patch.object(iomap, "read_map", wraps=iomap.read_map) as read_map, \
                mock.patch.object(iomap, "read_vector_records", wraps=iomap.read_vector_records) as read_records:  # fmt: skip
            checked = h5_convert.spot_check(self.unit, handle[self.unit["dataset"]], np.random.default_rng(seed))
        maps_read = [call.args[1].path for call in read_map.call_args_list]
        records = [(call.args[1].path, int(call.args[2][0])) for call in read_records.call_args_list]
        return checked, maps_read, records

    def test_each_record_map_is_read_once(self):
        # SPOT_CHECKS (6) draws from the 4 input files must draw some file more than once; its record map (up to
        # 10^6 records in production) is read the first time only.
        self.assertLess(len(self.unit["inputs"]), h5_convert.SPOT_CHECKS)
        checked, maps_read, records = self.spot_check(seed=1000)
        self.assertEqual(checked, h5_convert.SPOT_CHECKS)  # every file has records of the output: none is skipped
        self.assertEqual(len(records), h5_convert.SPOT_CHECKS)
        self.assertEqual(len(maps_read), len(set(maps_read)), maps_read)  # no file's map read twice

    def test_the_same_seed_checks_the_same_records(self):
        # finalize_unit() seeds the generator with the unit's id, so that every run checks the same records.
        self.assertEqual(self.spot_check(seed=7)[2], self.spot_check(seed=7)[2])

    def test_a_wrong_value_is_found(self):
        # The comparison still works: data that differ from the binary files (here all zero) fail the first check.
        with h5py.File(self.out("g.h5"), "r") as handle:
            wrong = np.zeros_like(handle[self.unit["dataset"]][()])  # [()] reads the whole data set into numpy
        with self.assertRaisesRegex(h5_convert.ConversionError, "spot check"):
            h5_convert.spot_check(self.unit, wrong, np.random.default_rng(1000))

    def test_every_momentum_of_a_record_is_compared(self):
        # Since quda_laph commit 5bec64d a record holds every momentum of the current: the spot check reads it whole
        # (7 * nev numbers) and compares it with all momenta of its place in the data set. A difference in the LAST
        # momentum only must be found, and the unchanged data must pass.
        stub = self.stub("genq")
        fake_iomap.write_gen_perambulators(stub, 2, 3, [2, 3], GAMMAS3, NEV, self.rng, momenta=MOMENTA_Q1)
        units = [{"kind": "gen_perambulators", "stub": stub, "tsrc": 2, "tsnk": 3, "ins_times": [2, 3],
                  "gammas": GAMMAS3, "max_momentum_squared": 1, "output": self.out("q.h5"), "required": True}]  # fmt: skip
        self.assertEqual(self.convert(manifest_of(units)), 0, self.summary())
        (unit,) = h5_convert.load_plan(str(self.tmp / "work"))["units"]
        self.assertEqual(unit["n_mom"], 7)
        with h5py.File(self.out("q.h5"), "r") as handle:
            data = handle["genperamb"][()]
        self.assertEqual(h5_convert.spot_check(unit, data, np.random.default_rng(5)), h5_convert.SPOT_CHECKS)
        data[:, 6] += 1.0  # momentum index 6, (1, 0, 0), of every record
        with self.assertRaisesRegex(h5_convert.ConversionError, "spot check"):
            h5_convert.spot_check(unit, data, np.random.default_rng(5))


class EigenvalueParserTest(ConversionTestCase):
    def test_parse(self):
        log = self.tmp / "log"
        log.write_text("eigenvalue[  0](t=  0) =    0.5\neigenvalue[  1](t=  0) =    1e-3\n"
                       "eigenvalue[  0](t=  1) = 2.5\neigenvalue[  1](t=  1) = 3.0\neigenvalue[  1](t=  1) = 4.0\n")  # fmt: skip
        values, reason = h5_convert.parse_eigenvalues(str(log), 2, 2)
        self.assertIsNone(reason)
        self.assertEqual(values.tolist(), [[0.5, 1e-3], [2.5, 4.0]])  # the last of two values counts
        values, reason = h5_convert.parse_eigenvalues(str(log), 3, 2)
        self.assertIsNone(values)
        self.assertIn("only 4 of the 6", reason)
        log.write_text("nothing here\n")
        self.assertIn("prints no eigenvalues", h5_convert.parse_eigenvalues(str(log), 2, 2)[1])


# ---------------------------------------------------------------------------------------------------------------
# The job script's side: scripts/h5_conversion.sh and scripts/run_log.sh
# ---------------------------------------------------------------------------------------------------------------


class RerunCommandTest(unittest.TestCase):
    """The command that scripts/h5_conversion.sh prints to convert again by hand ("Convert again with:"), pasted into
    a new bash: it must run python3 with exactly the converter and the manifest as single arguments, however odd
    their paths, and load modules only when there are some.

    Needs only bash (not numpy or h5py), so unlike the rest of this file it also runs without them.
    """

    # Stand-ins for Lmod's `module` and for python3, as bash functions: a function wins over a program of the same
    # name on PATH, and over a `module` function exported by Lmod into the environment (it is defined later). Each
    # call is recorded in the file $CALLS: the command name, its arguments one per line, then a "--" line. python3
    # fails for `python3 -c ...`, so the helper's import check of numpy and h5py fails and it prints the command.
    FAKES = """\
module() { printf '%s\\n' module "$@" -- >> "$CALLS"; }
python3() {
    if [[ $1 == -c ]]; then return 1; fi
    printf '%s\\n' python3 "$@" -- >> "$CALLS"
}
"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="h5 rerun ")
        self.tmp = Path(self._tmp.name).resolve()
        # Paths that break an unquoted command: a space, single and double quotes, $ and &. Neither file has to
        # exist: python3 is a stand-in.
        self.converter = str(self.tmp / "repo 'q'" / "convert_to_h5.py")
        self.manifest = str(self.tmp / 'run dir "d" $HOME & x' / "manifest.json")

    def tearDown(self):
        self._tmp.cleanup()

    def calls(self, path: Path) -> list:
        """The calls recorded in `path`: one list [command, argument, ...] per call."""
        calls, current = [], []
        for line in path.read_text().splitlines():
            if line == "--":
                calls.append(current)
                current = []
            else:
                current.append(line)
        return calls

    def printed_rerun_command(self, modules: list) -> str:
        """Run run_h5_conversion with `modules` (the import check fails) and return the command it printed."""
        script = self.FAKES + 'source "$1"; shift; run_h5_conversion "$@"\n'
        result = subprocess.run(
            ["bash", "-c", script, "bash", str(H5_CONVERSION_SH), self.converter, self.manifest, "2", *modules],
            capture_output=True, text=True, env=dict(os.environ, CALLS=str(self.tmp / "calls_job")),
        )  # fmt: skip
        lines = result.stderr.splitlines()
        # The command is the line after "... Convert again with:", indented by two spaces.
        index = next(i for i, line in enumerate(lines) if line.endswith("Convert again with:"))
        self.assertTrue(lines[index + 1].startswith("  "), lines)
        return lines[index + 1][2:]

    def replay(self, command: str) -> list:
        """Paste `command` into a new bash (with the stand-ins defined) and return the calls it made."""
        calls_file = self.tmp / "calls_rerun"
        result = subprocess.run(["bash", "-c", self.FAKES + command + "\n"], capture_output=True, text=True,
                                env=dict(os.environ, CALLS=str(calls_file)))  # fmt: skip
        self.assertEqual(result.returncode, 0, f"{command!r}: {result.stderr}")
        return self.calls(calls_file)

    def test_with_modules(self):
        command = self.printed_rerun_command(["Python", "SciPy-bundle", "h5py"])
        # Plain module names are written as they are (also what JobScriptTest checks in the run log).
        self.assertTrue(command.startswith("module load Python SciPy-bundle h5py && python3 "), command)
        self.assertEqual(self.replay(command), [
            ["module", "load", "Python", "SciPy-bundle", "h5py"],
            ["python3", self.converter, "run", "--manifest", self.manifest],
        ])  # fmt: skip

    def test_without_modules(self):
        # run_h5_conversion's modules are optional: then there is no `module load` at all (not "module load  && ").
        command = self.printed_rerun_command([])
        self.assertTrue(command.startswith("python3 "), command)
        self.assertEqual(self.replay(command), [["python3", self.converter, "run", "--manifest", self.manifest]])


class JobScriptTest(ConversionTestCase):
    """scripts/h5_conversion.sh, sourced like the generated SLURM script does, with a fake `module` and `srun`."""

    # A fake srun: runs the command --ntasks times (default 1) at once, each copy with SLURM_PROCID and SLURM_NTASKS
    # set, like the real srun does across the nodes of an allocation; it ignores every other option.
    FAKE_SRUN = """#!/bin/bash
echo "$*" >> "$(dirname "$0")/srun_calls"
n=1
while [[ $1 == --* ]]; do
    case $1 in --ntasks=*) n=${1#--ntasks=} ;; esac
    shift
done
pids=()
for ((r = 0; r < n; r++)); do
    SLURM_PROCID=$r SLURM_NTASKS=$n "$@" &
    pids+=($!)
done
status=0
for pid in "${pids[@]}"; do wait "$pid" || status=$?; done
exit $status
"""

    def setUp(self):
        super().setUp()
        self.bin = self.tmp / "fake bin"
        self.bin.mkdir()
        (self.bin / "srun").write_text(self.FAKE_SRUN)
        # python3 = this test's interpreter (which has numpy and h5py), as `module load` would provide it.
        (self.bin / "python3").write_text(f'#!/bin/bash\nexec "{sys.executable}" "$@"\n')
        (self.bin / "sacct").write_text("#!/bin/bash\necho 'fake sacct output'\n")
        for name in ("srun", "python3", "sacct"):
            os.chmod(self.bin / name, 0o755)
        stub = self.stub("peram")
        fake_iomap.write_perambulators(stub, 1, NT, NEV, self.rng)
        units = [{"kind": "perambulators", "stub": stub, "tsrc": 1, "output": self.out("p.h5"), "required": True}]
        self.work = self.tmp / "work"
        self.work.mkdir()
        (self.work / "manifest.json").write_text(h5_manifest.to_json(manifest_of(units)))
        self.run_log_stub = self.tmp / "logs" / "cfg1"

    def run_job(self, srun_exit=0, module_status=0, extra=""):
        """Run the end of a generated SLURM script (run log, quda_laph's timing, conversion, exit status)."""
        lines = [
            # The module function of Lmod, replaced by one that prints its arguments and returns module_status.
            f'module() {{ echo "module $*" >> "{self.bin}/module_calls"; return {module_status}; }}',
            f"RUN_LOGS_DIR='{self.tmp / 'run_logs'}'",
            f"RUN_LOG_STUB='{self.run_log_stub}'",
            f"source '{RUN_LOG_SH}'",
            'init_run_log "$RUN_LOGS_DIR"',
            "QUDA_LAPH_START_EPOCH=$(date +%s)",
            f"SRUN_EXIT={srun_exit}",
            "QUDA_LAPH_SECONDS=7",
            "H5_MODULES=(Python SciPy-bundle h5py)",
            f"source '{H5_CONVERSION_SH}'",
            extra,
            "if [[ $SRUN_EXIT -eq 0 ]]; then",
            f"    run_h5_conversion '{CONVERTER}' '{self.work / 'manifest.json'}' 2 \"${{H5_MODULES[@]}}\"",
            "else",
            '    skip_h5_conversion "$SRUN_EXIT"',
            "fi",
            "JOB_EXIT=$SRUN_EXIT",
            "if [[ $JOB_EXIT -eq 0 && $H5_STATUS != ok ]]; then JOB_EXIT=$H5_EXIT; fi",
            "exit $JOB_EXIT",
        ]
        env = dict(os.environ, PATH=f"{self.bin}:{os.environ['PATH']}", SLURM_JOB_ID="777",
                   SLURM_JOB_NUM_NODES="2", SLURM_CPUS_ON_NODE="4")  # fmt: skip
        result = subprocess.run(["bash", "-c", "\n".join(lines)], capture_output=True, text=True, env=env)
        (run_log,) = self.run_log_stub.parent.glob("cfg1_time_*_jobid_777.log")
        return result, run_log.read_text()

    def test_conversion_on_two_fake_nodes(self):
        result, run_log = self.run_job()
        self.assertEqual(result.returncode, 0, result.stderr + run_log)
        self.assertTrue(os.path.exists(self.out("p.h5")))
        self.assertIn("module load Python SciPy-bundle h5py", (self.bin / "module_calls").read_text())
        # plan, fill (2 nodes x 2 workers), finalize: three srun steps.
        calls = (self.bin / "srun_calls").read_text().splitlines()
        self.assertEqual(len(calls), 3)
        self.assertIn("--nodes=2 --ntasks=4 --ntasks-per-node=2 --cpus-per-task=2", calls[1])
        self.assertTrue(all("--wait=0 --kill-on-bad-exit=0" in call for call in calls))
        self.assertEqual(len(list((self.work / "reports").glob("worker-*.jsonl"))), 1)  # one task: one worker
        self.assertIn("--- H5 conversion (docs/H5-conversion.md) ---", run_log)
        self.assertIn("Launcher   : srun - 2 node(s) x 2 worker(s) = 4 fill worker(s)", run_log)
        self.assertIn("Status     : ok", run_log)
        self.assertIn("  quda_laph     : 7s (srun exit code 0)\n", run_log)
        self.assertRegex(run_log, r"  H5 conversion : \d+s \(ok\)\n")
        self.assertIn("Status    : success (exit code 0)", run_log)
        self.assertIn("H5 CONVERSION START", result.stdout)

    def test_failed_module_load_fails_the_job(self):
        result, run_log = self.run_job(module_status=1)
        self.assertEqual(result.returncode, 3)
        self.assertIn("could not load the modules 'Python SciPy-bundle h5py'", run_log)
        self.assertIn("Rerun      : module load Python SciPy-bundle h5py && python3 ", run_log)
        self.assertIn("H5 conversion : ", run_log)
        self.assertIn("FAILED, exit code 3", run_log)
        self.assertIn("Status    : failed (exit code 3)", run_log)
        self.assertFalse(os.path.exists(self.out("p.h5")))

    def test_failed_quda_laph_skips_the_conversion(self):
        result, run_log = self.run_job(srun_exit=5)
        self.assertEqual(result.returncode, 5)
        self.assertIn("  H5 conversion : skipped (quda_laph failed)\n", run_log)
        self.assertFalse((self.bin / "module_calls").exists())

    def test_failed_unit_fails_the_job(self):
        result, run_log = self.run_job(extra=f"export {h5_convert.FAIL_TASKS_ENV}=0")
        self.assertEqual(result.returncode, h5_convert.EXIT_UNITS_FAILED, result.stderr)
        self.assertIn("Status     : FAILED - 1 of 1 HDF5 file(s)", run_log)
        self.assertIn("Status    : failed (exit code 1)", run_log)

    def test_interrupted_conversion(self):
        # The walltime ends the job during the conversion: H5_STATUS is still "running" when the EXIT trap fires.
        lines = [f"RUN_LOGS_DIR='{self.tmp / 'run_logs'}'", f"RUN_LOG_STUB='{self.run_log_stub}'",
                 f"source '{RUN_LOG_SH}'", 'init_run_log "$RUN_LOGS_DIR"', "H5_STATUS=running",
                 "H5_START_EPOCH=$(date +%s)", "exit 143"]  # fmt: skip
        env = dict(os.environ, PATH=f"{self.bin}:{os.environ['PATH']}", SLURM_JOB_ID="777")
        subprocess.run(["bash", "-c", "\n".join(lines)], capture_output=True, text=True, env=env)
        (run_log,) = self.run_log_stub.parent.glob("cfg1_time_*_jobid_777.log")
        self.assertRegex(run_log.read_text(), r"H5 conversion : interrupted after \d+s \(the job ended during")


# ---------------------------------------------------------------------------------------------------------------
# Real quda_laph output (optional)
# ---------------------------------------------------------------------------------------------------------------


def _load_reference(name, relative):
    """Import one of the reference converters of the quda_laph_conversion repository by its file path."""
    spec = importlib.util.spec_from_file_location(name, REFERENCE_REPO / relative)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@unittest.skipUnless(HAVE_H5 and (REFERENCE_REPO / "data_20261116_01").is_dir(),
                     "needs ../quda_laph_conversion with its real data (set QUDA_LAPH_CONVERSION_DIR)")  # fmt: skip
class RealDataTest(ConversionTestCase):
    """The real files of a 24^3x96 run with 20 eigenvectors, compared with the reference converters."""

    ENSEMBLE, CFG = "openlat-l24t96", 1000

    def real_manifest(self, units, log=""):
        manifest = manifest_of(units, log)
        manifest.update(ensemble=self.ENSEMBLE, cfg=self.CFG, lattice_extents=[24, 24, 24, 96], nev=20)
        return manifest

    def test_perambulators_and_generalized_perambulators(self):
        data = REFERENCE_REPO / "data_20261116_01"
        peram_stub = str(data / "per" / "1000" / "perambulator_ensopenlat-l24t96_cfg1000")
        gen_stub = str(data / "gen_per" / "1000" / "gen_perambulator_ensopenlat-l24t96_cfg1000")
        units = [
            {"kind": "perambulators", "stub": peram_stub, "tsrc": 0, "output": self.out("p0.h5"), "required": True},
            {"kind": "perambulators", "stub": peram_stub, "tsrc": 12, "output": self.out("p12.h5"), "required": False},
            {"kind": "gen_perambulators", "stub": gen_stub, "tsrc": 0, "tsnk": 12, "ins_times": list(range(13)),
             "gammas": h5_convert.default_gamma_names(), "output": self.out("g.h5"), "required": True},
        ]  # fmt: skip
        self.assertEqual(self.convert(self.real_manifest(units), workers=4), 0, self.summary())
        reference = _load_reference("read_perambulators", "peramb_reader/read_perambulators.py")
        scan = reference.scan_perambulators(str(data / "per" / "1000"), verbose=False)
        for t0, name in ((0, "p0.h5"), (12, "p12.h5")):
            block = reference.load_source_time_block(t0, scan["sources"][t0], scan["nt"], scan["nspin"], scan["nev"],
                                                     remove_gamma4=True, verbose=False)  # fmt: skip
            with h5py.File(self.out(name), "r") as handle:
                self.assertTrue(np.array_equal(handle["peram"][()], block["peram"]), name)
        gen_reference = _load_reference("read_generalized_perambulators",
                                        "genperamb_reader/read_generalized_perambulators.py")  # fmt: skip
        gscan = gen_reference.scan_generalized_perambulators(str(data / "gen_per" / "1000"), verbose=False)
        block = gen_reference.load_pair_block((0, 12), gscan["pairs"][(0, 12)], gscan["nev"],
                                              len(gscan["gamma_names"]), remove_gamma4=True, verbose=False,
                                              time_first=True)  # fmt: skip
        with h5py.File(self.out("g.h5"), "r") as handle:
            # The reference gives (i_t, g, ...) with time_first=True; the HDF5 files are (g, i_t, ...) since
            # converter version 2: np.swapaxes exchanges the first two axes. Since version 3 they have the momentum
            # of the current as their second axis, of length 1 for these files (written before quda_laph commit
            # 5bec64d, so zero momentum only): [:, 0] takes that one momentum.
            self.assertEqual(handle["genperamb"].shape[1], 1)
            self.assertTrue(np.array_equal(handle["genperamb"][:, 0], np.swapaxes(block["genperamb"], 0, 1)))
            self.assertTrue(np.array_equal(handle["gamma_matrices"][()], gscan["gamma_matrices"]))

    @unittest.skipUnless(os.environ.get("H5_TEST_REAL_EIGENVECTORS"), "set H5_TEST_REAL_EIGENVECTORS=1 (1.3 GB)")
    def test_eigenvectors_and_eigenvalues(self):
        stub = str(REFERENCE_REPO / "data_20261005_1" / "smeared_quark_field_1000")
        log = str(REFERENCE_REPO / "data_20261103_1" / "perams_cfg1000.log")  # the same run, with eigenvalues
        units = [{"kind": "eigenvectors", "stub": stub, "output": self.out("e.h5"), "required": True}]
        self.assertEqual(self.convert(self.real_manifest(units, log), workers=4), 0, self.summary())
        reference = _load_reference("read_binary", "eigvec_reader/read_binary.py")
        with h5py.File(self.out("e.h5"), "r") as handle:
            data = handle["eigvecs"]
            for level in range(20):
                field = reference.read_laph_level_file(f"{stub}_level.{level}")["records"][0]["field"]
                self.assertTrue(np.array_equal(data[:, level], field), level)
            self.assertEqual(handle["eigenvalues"][0, 0], 0.074505375090440)  # first line of the log's table


if __name__ == "__main__":
    unittest.main()

"""Write small, synthetic quda_laph binary files (IOMap container) for the tests of the HDF5 conversion.

This is a test helper, not a test (unittest's discovery only collects test*.py). It writes the four kinds of file
quda_laph writes - perambulators, generalized perambulators, eigenvectors, eigenvalues - byte by byte with `struct`,
following the format as quda_laph writes it (io_map.h, io_fm_handler.cc, perambulator_handler.cc,
quark_smearing_handler.cc) and as described in wiki/H5-conversion.md. It deliberately does NOT use
scripts/iomap.py: a reader and a writer built from the same (possibly wrong) understanding would agree with each
other and prove nothing.

The container: 'L' | 32-char file ID | uint64 map start (relative to byte 33) | 'Y'/'N' checksums | int32 header
length | XML header | records (uint64 size | value | [uint32 checksum]) | map: uint64 nrec | uint64 keysize | keys |
uint64 positions (relative to byte 33) | [uint32 checksum] | 'E'.

Every writer returns the values it wrote, in the layout the HDF5 files should have BEFORE the removal of gamma_4,
so that a test can compute the expected HDF5 content independently.
"""

import os
import struct

import numpy as np

PERAMB_ID = "Laph--QuarkPeramb"
GEN_PERAMB_ID = "Laph--QuarkGenPeramb"
EIGVEC_ID = "Laph--SmearedQuarkLevelFile"
EIGVAL_ID = "Laph--SmearedQuarkEigenvalues"


def write_iomap(path, file_id, header_xml, records, keysize, checksums=False, rng=None, map_order="sorted",
                record_order="given", gap_bytes=0, map_start_zero=False, endian=b"L", end_marker=b"E"):  # fmt: skip
    """Write one IOMap file.

    records       list of (key, value): key a tuple of uint32 words (keysize // 4 of them), value the record's
                  bytes after its size field
    map_order     "sorted" (by key, as quda_laph writes it) or "shuffled" (the reader must not care)
    record_order  "given" or "shuffled": the order of the records in the file
    gap_bytes     junk bytes between consecutive records (as left behind by overwritten records)
    map_start_zero, endian, end_marker: to write broken files
    """
    rng = rng or np.random.default_rng(0)
    header = header_xml.encode()
    order = list(range(len(records)))
    if record_order == "shuffled":
        rng.shuffle(order)
    body = bytearray()
    data_start = 46 + len(header)
    position = {}  # record index -> position relative to byte 33
    for index in order:
        _, value = records[index]
        position[index] = data_start + len(body) - 33
        body += struct.pack("<Q", len(value)) + value
        if checksums:
            body += struct.pack("<I", 0xDEADBEEF)  # never verified by the converter
        body += b"\xab" * gap_bytes
    map_start = data_start + len(body) - 33
    map_indices = sorted(range(len(records)), key=lambda i: records[i][0])
    if map_order == "shuffled":
        rng.shuffle(map_indices)
    keys = b"".join(struct.pack(f"<{keysize // 4}I", *records[i][0]) for i in map_indices)
    positions = b"".join(struct.pack("<Q", position[i]) for i in map_indices)
    the_map = struct.pack("<QQ", len(records), keysize) + keys + positions
    if checksums:
        the_map += struct.pack("<I", 0x12345678)
    prefix = endian + file_id.ljust(32).encode() + struct.pack("<Q", 0 if map_start_zero else map_start)
    prefix += (b"Y" if checksums else b"N") + struct.pack("<i", len(header))
    with open(path, "wb") as handle:
        handle.write(prefix + header + body + the_map + end_marker)


def _info_blocks(ensemble, cfg, nev):
    """The header blocks every quda_laph file starts with (shortened: only what the converter reads, and a bit)."""
    return (
        f"<GaugeConfigurationInfo><EnsembleName>{ensemble}</EnsembleName><ConfigNumber>{cfg}</ConfigNumber>"
        "</GaugeConfigurationInfo><GluonStoutSmearingInfo><LinkIterations>20</LinkIterations>"
        "</GluonStoutSmearingInfo><QuarkLaphSmearingInfo><LaphSigmaCutoff>0.32</LaphSigmaCutoff>"
        f"<NumberLaphEigvecs>{nev}</NumberLaphEigvecs></QuarkLaphSmearingInfo>"
    )


def vector_value(values):
    """The value bytes of one (generalized) perambulator record: int32 count, then complex128 numbers."""
    values = np.asarray(values, dtype="<c16")
    return struct.pack("<i", values.size) + values.tobytes()


def key_word(sink_spin, time, source_ev):
    """Word 0 of a record key: bits 0-1 sink spin (0-based), 2-16 time, 17-31 source eigenvector."""
    return sink_spin | (time << 2) | (source_ev << 17)


def random_complex(rng, shape):
    """Random complex128 numbers of the given shape."""
    return rng.standard_normal(shape) + 1j * rng.standard_normal(shape)


def write_perambulators(stub, tsrc, nt, nev, rng, first_number=0, keep=None, ensemble="test", cfg=1, **options):
    """Write the 4 files (one per source spin) of the perambulators of source time `tsrc`, <stub>.<n>.

    keep(a, t, k, b) -> bool decides which records are written (default: all). Returns (raw, next file number):
    raw[t, n, k, a, b] = the stored value, NaN for records not written - the HDF5 layout before removing gamma_4.
    """
    raw = np.full((nt, nev, nev, 4, 4), complex(np.nan, np.nan))
    number = first_number
    for b in range(4):
        records = []
        # quda_laph's order: source eigenvector outermost, then sink time, then sink spin
        for k in range(nev):
            for t in range(nt):
                for a in range(4):
                    if keep is not None and not keep(a, t, k, b):
                        continue
                    values = random_complex(rng, nev)
                    raw[t, :, k, a, b] = values
                    records.append(((key_word(a, t, k),), vector_value(values)))
        header = (
            f"<PerambulatorHandlerDataFile>{_info_blocks(ensemble, cfg, nev)}<FileKey><SourceTime>{tsrc}</SourceTime>"
            f"<SourceSpin>{b + 1}</SourceSpin></FileKey><NumSpinComponents>4</NumSpinComponents>"
            "</PerambulatorHandlerDataFile>"
        )
        write_iomap(f"{stub}.{number}", PERAMB_ID, header, records, 4, rng=rng, **options)
        number += 1
    return raw, number


def gamma_block(names):
    """The <InsertionGammas> header block for the Dirac matrices `names` (the matrices are made-up numbers: the
    converter copies them, it does not recompute them)."""
    entries = []
    for index, name in enumerate(names):
        matrix = " ".join(str((index + i) % 3 - 1) for i in range(32))
        entries.append(f"<Gamma><Index>{index}</Index><Name>{name}</Name><Matrix>{matrix}</Matrix></Gamma>")
    return f"<InsertionGammas><NumGammas>{len(names)}</NumGammas>{''.join(entries)}</InsertionGammas>"


def gamma_matrices(names):
    """The matrices gamma_block() writes, as a complex (n, 4, 4) array."""
    result = []
    for index in range(len(names)):
        values = np.array([(index + i) % 3 - 1 for i in range(32)], dtype=float)
        result.append((values[0::2] + 1j * values[1::2]).reshape(4, 4))
    return np.array(result)


def momentum_block(q2max, momenta):
    """The <InsertionMomenta> header block of quda_laph commit 5bec64d (GenPerambulatorHandler::
    outputInsertionMomenta()): q2max, the number of momenta, the two descriptive strings and one <Momentum> per entry
    of `momenta` (lists [nx, ny, nz], in the order of their momentum index iq)."""
    entries = "".join(
        f"<Momentum><Index>{index}</Index><Components>{n[0]} {n[1]} {n[2]}</Components></Momentum>"
        for index, n in enumerate(momenta)
    )
    return (
        f"<InsertionMomenta><MaxMomentumSquared>{q2max}</MaxMomentumSquared><NumMomenta>{len(momenta)}</NumMomenta>"
        "<PhaseConvention>sum over the sites x of the insertion time slice of exp(-2 pi i (nx X/Lx + ny Y/Ly + "
        "nz Z/Lz)), (X,Y,Z) = global site coordinates</PhaseConvention><RecordLayout>record entry iq*nev + n: "
        f"momentum index iq (Index below), sink LapH eigvec n</RecordLayout>{entries}</InsertionMomenta>"
    )


def write_gen_perambulators(stub, tsrc, tsnk, ins_times, gammas, nev, rng, first_number=0, keep=None,
                            extra_times=(), ensemble="test", cfg=1, momenta=None, q2max=None,
                            **options):  # fmt: skip
    """Write the 4 files of the generalized perambulators of the pair (tsrc, tsnk), <stub>.<n>.

    ins_times are the insertion times of the output (its third axis, after the Dirac matrices and the momenta);
    extra_times are written too but are not part of the output (records of another job's selection, which the
    converter must ignore). keep(a, t, k, g, b) selects records. The records are written in quda_laph's order (per
    source eigenvector: insertion time, Dirac matrix, sink spin).

    momenta: None writes a file as quda_laph wrote it before commit 5bec64d - no <InsertionMomenta> block, records of
    nev numbers (one momentum, zero). A list of [nx, ny, nz] writes the block of that commit (with MaxMomentumSquared
    `q2max`, by default the largest n^2 of the list) and records of len(momenta) * nev numbers, entry iq * nev + n.

    Returns (raw, next number): raw[g, i_q, i_t, n, k, a, b], in the axis order of the HDF5 data set, NaN where
    nothing was written.
    """
    n_mom = 1 if momenta is None else len(momenta)
    raw = np.full((len(gammas), n_mom, len(ins_times), nev, nev, 4, 4), complex(np.nan, np.nan))
    if momenta is None:
        block = ""
    else:
        largest = max(sum(c * c for c in n) for n in momenta)
        block = momentum_block(largest if q2max is None else q2max, momenta)
    number = first_number
    for b in range(4):
        records = []
        for k in range(nev):
            for t in sorted(set(ins_times) | set(extra_times)):
                for g in range(len(gammas)):
                    for a in range(4):
                        if keep is not None and not keep(a, t, k, g, b):
                            continue
                        # One record holds every momentum: values[iq] is the vector over the sink eigenvector n of
                        # momentum iq, and the record is their concatenation (entry iq * nev + n).
                        values = random_complex(rng, (n_mom, nev))
                        if t in ins_times:
                            raw[g, :, list(ins_times).index(t), :, k, a, b] = values
                        records.append(((key_word(a, t, k), g), vector_value(values.reshape(-1))))
        header = (
            f"<GenPerambulatorHandlerDataFile>{_info_blocks(ensemble, cfg, nev)}<FileKey><SourceTime>{tsrc}"
            f"</SourceTime><SinkTime>{tsnk}</SinkTime><SourceSpin>{b + 1}</SourceSpin></FileKey>"
            f"<NumSpinComponents>4</NumSpinComponents>{gamma_block(gammas)}{block}</GenPerambulatorHandlerDataFile>"
        )
        write_iomap(f"{stub}.{number}", GEN_PERAMB_ID, header, records, 8, rng=rng, **options)
        number += 1
    return raw, number


def write_eigenvectors(stub, extents, nev, rng, dtype="<c16", ensemble="test", cfg=1, levels=None, **options):
    """Write the eigenvector level files <stub>_level.<k>, k in `levels` (default 0 .. nev-1).

    Returns the fields as an array of shape (nev, T, Z, Y, X, 3): the site order on disk is x + Nx*(y + Ny*(z +
    Nz*t)) with the colour innermost, which is exactly C order for (T, Z, Y, X, 3).
    """
    nx, ny, nz, nt = extents
    fields = random_complex(rng, (nev, nt, nz, ny, nx, 3)).astype(dtype)
    bytes_per_site = 3 * np.dtype(dtype).itemsize
    for level in range(nev) if levels is None else levels:
        value = struct.pack("<6I", 4, nx, ny, nz, nt, bytes_per_site) + fields[level].tobytes()
        header = f"<LaphEigenvectors>{_info_blocks(ensemble, cfg, nev)}<Level>{level}</Level></LaphEigenvectors>"
        write_iomap(f"{stub}_level.{level}", EIGVEC_ID, header, [((level,), value)], 4, rng=rng, **options)
    return fields


def write_eigenvalues(path, nt, nev, rng, ensemble="test", cfg=1, levels=None, values_per_record=None, **options):
    """Write the LapH eigenvalue file `path` (quda_laph commit 54bb727): one record per level k in `levels`
    (default 0 .. nev-1), key (k,), value = int32 T followed by T float64 numbers lambda_k(0) ... lambda_k(T-1).

    The header is <LaphEigenvalues> with the infos of the eigenvector files but no <Level>, as
    QuarkSmearingHandler::writeHeader(XMLHandler&) writes it. `values_per_record` (default nt) writes records of
    another length, for a file that does not match the lattice. Returns the eigenvalues as an array of shape
    (nev, T) - lam[k, t], the layout of the file -, ascending in k on every time slice as QUDA sorts them, and
    with random digits down to the last bit, so that a test can tell a bit-exact copy from a rounded one.
    """
    count = nt if values_per_record is None else values_per_record
    # Sorted along k (axis 0) on every time slice, in [0, 12): the range of the eigenvalues of -Laplacian.
    lam = np.sort(rng.uniform(0.0, 12.0, size=(nev, count)), axis=0)
    header = f"<LaphEigenvalues>{_info_blocks(ensemble, cfg, nev)}</LaphEigenvalues>"
    records = [((level,), struct.pack("<i", count) + lam[level].astype("<f8").tobytes())
               for level in (range(nev) if levels is None else levels)]  # fmt: skip
    write_iomap(path, EIGVAL_ID, header, records, 4, rng=rng, **options)
    return lam


def expected_without_gamma4(raw):
    """The HDF5 content of a (generalized) perambulator: the stored values with source spins 2 and 3 negated."""
    expected = raw.copy()
    expected[..., 2:4] *= -1
    return expected


def touch_later(path):
    """Move a file's modification time 10 s into the future (as when quda_laph adds records to it)."""
    stat = os.stat(path)
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 10**10))

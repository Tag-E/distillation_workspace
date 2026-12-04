"""Read quda_laph's binary "IOMap" files: the eigenvectors, eigenvalues, perambulators and generalized perambulators.

quda_laph writes all four kinds of binary output in one container format, IOMap (quda_laph's io_map.h and
io_fm_handler.cc). This module reads that container with plain positioned reads (os.pread / os.preadv), so that
many processes can read different parts of the same files at the same time without sharing a file position.

It needs only the standard library and numpy - NOT h5py: the parallel workers of the HDF5 conversion
(scripts/h5_convert.py, "fill" phase) import this module and must stay free of h5py, which on the JSC systems may be
built with MPI support and then must not be imported outside an srun step (see docs/H5-conversion.md).

The container, byte by byte (all integers little-endian; offsets are absolute byte positions in the file)
-------------------------------------------------------------------------------------------------------------
    0        char        endianness: 'L' (little-endian). quda_laph always writes 'L'; 'B' is refused here.
    1..32    char[32]    file ID, padded with spaces, e.g. "Laph--QuarkPeramb"
    33       uint64      start of the record map, RELATIVE TO BYTE 33. quda_laph sets it to 0 while it appends
                         records and writes the real value when it flushes or closes the file, so 0 means "still
                         being written, or the run that wrote it was killed".
    41       char        'Y' if every record (and the map) is followed by a uint32 checksum, else 'N'
    42       int32       h = length of the XML header
    46       char[h]     the XML header (no terminating zero)
    ...      records     each: uint64 size (number of bytes that follow, without the checksum) | value |
                         [uint32 checksum]. Written in the order they were computed, NOT in key order.
    33+map   the map     uint64 nrec | uint64 keysize | nrec keys (keysize bytes each, uint32 words) |
                         nrec uint64 record positions (relative to byte 33) | [uint32 checksum] | 'E'

The record VALUES of the four kinds:
  - perambulators ("Laph--QuarkPeramb"): a vector over the SINK LapH eigenvector n, written as int32 nev followed by
    nev complex128 numbers (two float64: real, imaginary), so size = 4 + 16*nev;
  - generalized perambulators ("Laph--QuarkGenPeramb"): the same for every momentum of the inserted current, one
    after the other: int32 N_q*nev followed by N_q*nev complex128 numbers, entry iq*nev + n for momentum iq (the
    position in the header's <InsertionMomenta> list) and sink eigenvector n, so size = 4 + 16*N_q*nev (quda_laph
    commit 5bec64d; files written before it have no <InsertionMomenta> and N_q = 1, i.e. exactly the old records);
  - eigenvectors ("Laph--SmearedQuarkLevelFile"): a whole lattice field, 6 x uint32 (4, Nx, Ny, Nz, Nt,
    bytes_per_site) followed by the field, site by site in lexicographic order x + Nx*(y + Ny*(z + Nz*t)) with the 3
    colours innermost, complex128 (48 bytes per site) or complex64 (24 bytes per site);
  - eigenvalues ("Laph--SmearedQuarkEigenvalues", quda_laph commit 54bb727 or later): a std::vector<double> over
    the time slice t, written as int32 T followed by T float64 numbers lambda_k(0) ... lambda_k(T-1), the
    eigenvalues of -Laplacian of level k (lattice units), so size = 4 + 8*T. ONE file holds all levels.

The record KEYS (uint32 words):
  - perambulator, one word: bits 0-1 = sink spin - 1, bits 2-16 = sink time, bits 17-31 = source eigenvector k;
  - generalized perambulator, two words: word 0 as above but with the INSERTION time in bits 2-16, word 1 = the
    index g of the inserted Dirac matrix in the header's <InsertionGammas> list;
  - eigenvector, one word: the level (eigenvector number), which is also the file's suffix;
  - eigenvalue, one word: the level k; the file has one record per level, k = 0 .. nev-1.

Which file holds what is written in each file's XML header, under <FileKey> (perambulators: SourceTime and
SourceSpin; generalized: SourceTime, SinkTime and SourceSpin) or <Level> (eigenvectors); the eigenvalue file's
header <LaphEigenvalues> has the infos of the gauge configuration and the smearing, but no key. The numeric
suffix of a perambulator file (<stub>.<n>) says nothing about its content: quda_laph takes the lowest free number.
The header of a generalized perambulator file also lists the inserted Dirac matrices (<InsertionGammas>, read by
insertion_gammas()) and the momenta of the current (<InsertionMomenta>, read by insertion_momenta()).
"""

import os
import re
import struct
import xml.etree.ElementTree as ET
from dataclasses import dataclass

# Optional[X]: an X or None, for the type annotations (X | None needs Python 3.10; the job tools support 3.9).
from typing import Optional

import numpy as np

# The file IDs (bytes 1..32 of the file, without the padding) of the four kinds of file.
PERAMB_FILE_ID = "Laph--QuarkPeramb"
GEN_PERAMB_FILE_ID = "Laph--QuarkGenPeramb"
EIGVEC_FILE_ID = "Laph--SmearedQuarkLevelFile"
EIGVAL_FILE_ID = "Laph--SmearedQuarkEigenvalues"  # laph_eigvals_file_id in quda_laph's quark_smearing_handler.cc

# Byte 33: every position stored in the file (the map start, the record positions) is relative to it.
POSITION_BASE = 33
# The fixed prefix before the XML header: endianness (1) + ID (32) + map start (8) + checksum flag (1) + header
# length (4) = 46 bytes.
PREFIX_SIZE = 46

# The largest number of bytes passed to ONE os.pread/os.pwrite call. Linux transfers at most 0x7ffff000 bytes
# (just under 2 GiB) per call anyway; staying well below it keeps each call's memory view small too.
MAX_IO_CHUNK = 1 << 30

# How many buffers one os.preadv() call may fill: the operating system's limit IOV_MAX (1024 on Linux), queried
# once here; 1024 if the system does not say.
try:
    IOV_MAX = max(1, os.sysconf("SC_IOV_MAX"))
except (ValueError, OSError, AttributeError):
    IOV_MAX = 1024


class IOMapError(Exception):
    """A file is not a complete, readable IOMap file of the expected kind. The message names the file."""


# ---------------------------------------------------------------------------------------------------------------
# Positioned I/O that never stops halfway
#
# os.pread(fd, n, offset) reads up to n bytes at `offset` without moving any shared file position, which is what
# lets many processes (or threads) read one file at once. It may return FEWER bytes than asked for (a "short
# read": signals, network file systems, the 2 GiB per-call limit), so every helper below loops until it has
# everything, and reports a premature end of file as an IOMapError.
# ---------------------------------------------------------------------------------------------------------------


def byte_view(buffer) -> memoryview:
    """Return a flat memoryview of single bytes over `buffer` (a bytes-like object or a C-contiguous numpy array).

    A memoryview gives direct access to an object's memory; with one byte per element, slicing it counts in bytes.
    A numpy array is first viewed as uint8 (np.ndarray.view(np.uint8) reinterprets the same memory, without a copy):
    memoryview.cast() alone cannot turn e.g. a complex128 array's memory into bytes.
    """
    if isinstance(buffer, np.ndarray):
        if not buffer.flags.c_contiguous:
            raise ValueError("positioned I/O needs a C-contiguous numpy array")
        buffer = buffer.reshape(-1).view(np.uint8)
    return memoryview(buffer).cast("B")


def pread_into(fd: int, buffer, offset: int, path: str) -> None:
    """Fill the writable buffer `buffer` (e.g. a bytearray or a numpy array) with the bytes at `offset` of `fd`.

    os.preadv(fd, [view], offset) reads straight into the given memory, with no intermediate bytes object. The
    loop handles short reads and the per-call size limit (MAX_IO_CHUNK). `path` is only used in messages.
    """
    view = byte_view(buffer)
    done = 0
    while done < len(view):
        chunk = view[done : done + MAX_IO_CHUNK]
        got = os.preadv(fd, [chunk], offset + done)
        if got <= 0:
            raise IOMapError(
                f"{path}: unexpected end of file at byte {offset + done} (wanted {len(view)} bytes from byte "
                f"{offset}) - the file is truncated"
            )
        done += got


def pread_exact(fd: int, nbytes: int, offset: int, path: str) -> bytearray:
    """Return exactly `nbytes` bytes read at `offset` of `fd`, as a new bytearray (see pread_into())."""
    buffer = bytearray(nbytes)
    pread_into(fd, buffer, offset, path)
    return buffer


def preadv_exact(fd: int, buffers: list, offset: int, path: str) -> None:
    """Fill the writable `buffers` one after the other with the CONTIGUOUS bytes starting at `offset`.

    One os.preadv() call scatters one contiguous range of the file into several separate buffers ("vectored"
    read). The eigenvector conversion uses it to read several time slices of one eigenvector file directly into
    their (non-adjacent) rows of the output block, with no copy in between. At most IOV_MAX buffers go into one
    call, and a short read continues where it stopped (possibly in the middle of a buffer).
    """
    views = [byte_view(buffer) for buffer in buffers]
    position = offset
    index = 0  # the first buffer not yet completely filled
    while index < len(views):
        batch = views[index : index + IOV_MAX]
        got = os.preadv(fd, batch, position)
        if got <= 0:
            raise IOMapError(f"{path}: unexpected end of file at byte {position} - the file is truncated")
        position += got
        # Skip the buffers that are now full; a partly filled one is replaced by its unfilled rest.
        while index < len(views) and got >= len(views[index]):
            got -= len(views[index])
            index += 1
        if got and index < len(views):
            views[index] = views[index][got:]


def pwrite_all(fd: int, buffer, offset: int, path: str) -> int:
    """Write all bytes of `buffer` at `offset` of `fd` (os.pwrite in a loop: short writes, size limit).

    Returns the number of bytes written (= the size of the buffer). Like pread, pwrite writes at an explicit
    position, so many processes can write disjoint parts of one file at the same time.
    """
    view = byte_view(buffer)
    done = 0
    while done < len(view):
        written = os.pwrite(fd, view[done : done + MAX_IO_CHUNK], offset + done)
        if written <= 0:
            raise OSError(f"{path}: os.pwrite wrote nothing at byte {offset + done}")
        done += written
    return done


# ---------------------------------------------------------------------------------------------------------------
# The container: prefix, header, map
# ---------------------------------------------------------------------------------------------------------------


@dataclass
class IOMapFile:
    """What the prefix, the XML header and the map header of one IOMap file say (see open_iomap()).

    path           the file
    file_id        bytes 1..32 without the padding, e.g. "Laph--QuarkPeramb"
    header_xml     the XML header, as text
    has_checksums  True if a uint32 checksum follows every record and the map (flag 'Y')
    map_offset     ABSOLUTE position of the map (33 + the stored, relative map start)
    nrec           number of records
    keysize        bytes per key (4 for perambulators, eigenvectors and eigenvalues, 8 for generalized
                   perambulators)
    file_size      size of the file in bytes
    mtime_ns       its last modification time, in nanoseconds. Together with file_size it changes whenever
                   quda_laph adds records, which is how the converter notices that an h5 file is out of date.
    """

    path: str
    file_id: str
    header_xml: str
    has_checksums: bool
    map_offset: int
    nrec: int
    keysize: int
    file_size: int
    mtime_ns: int

    @property
    def data_start(self) -> int:
        """Absolute position of the first byte after the XML header, where the records begin."""
        return PREFIX_SIZE + len(self.header_xml.encode("utf-8"))

    @property
    def checksum_size(self) -> int:
        """Bytes of the checksum after each record: 4 with checksums, else 0."""
        return 4 if self.has_checksums else 0

    def header_root(self) -> ET.Element:
        """Return the XML header parsed into an element tree (raises IOMapError if it is not valid XML)."""
        return parse_header_xml(self.header_xml, self.path)


def parse_header_xml(header_xml: str, path: str) -> ET.Element:
    """Parse an IOMap file's XML header into an ElementTree element; raises IOMapError (naming `path`) if invalid."""
    try:
        return ET.fromstring(header_xml)
    except ET.ParseError as err:
        raise IOMapError(f"{path}: the XML header is not valid XML ({err})") from err


@dataclass
class IOMapHeader:
    """The prefix and XML header of an IOMap file, read WITHOUT looking at the map (see read_header()).

    file_id, header_xml, has_checksums   as in IOMapFile
    map_relative                         the stored map start, relative to byte 33; 0 for an unfinished file
    """

    file_id: str
    header_xml: str
    has_checksums: bool
    map_relative: int


def read_header(fd: int, path: str) -> IOMapHeader:
    """Read the 46-byte prefix and the XML header of the file open as `fd`, without checking the map.

    Unlike open_iomap(), this also works for a file whose map is missing (map start 0, an unfinished or aborted
    file): the converter reads the header's <FileKey> first, to know which output a file belongs to, and only then
    reports such a file as broken - for the right output. Raises IOMapError if even the prefix is not that of a
    little-endian IOMap file.
    """
    size = os.fstat(fd).st_size
    if size < PREFIX_SIZE:
        raise IOMapError(f"{path}: only {size} bytes - too short to be an IOMap file")
    prefix = pread_exact(fd, PREFIX_SIZE, 0, path)
    endian = prefix[0:1]
    if endian == b"B":
        raise IOMapError(
            f"{path}: big-endian IOMap file ('B'); quda_laph writes little-endian files, and this converter only "
            "reads those"
        )
    if endian != b"L":
        raise IOMapError(f"{path}: not an IOMap file (first byte {endian!r}, expected b'L')")
    file_id = prefix[1:POSITION_BASE].decode("ascii", errors="replace").strip()
    # struct.unpack_from(format, buffer, offset) decodes C types: "<" little-endian, "Q" uint64, "i" int32.
    (map_relative,) = struct.unpack_from("<Q", prefix, POSITION_BASE)
    checksum_flag = prefix[41:42]
    if checksum_flag not in (b"Y", b"N"):
        raise IOMapError(f"{path}: invalid checksum flag {checksum_flag!r} (expected b'Y' or b'N')")
    (header_length,) = struct.unpack_from("<i", prefix, 42)
    if header_length < 0 or PREFIX_SIZE + header_length > size:
        raise IOMapError(f"{path}: invalid XML header length {header_length}")
    header_xml = pread_exact(fd, header_length, PREFIX_SIZE, path).decode("utf-8", errors="replace")
    return IOMapHeader(file_id=file_id, header_xml=header_xml, has_checksums=checksum_flag == b"Y",
                       map_relative=map_relative)  # fmt: skip


def open_iomap(fd: int, path: str, expected_id: Optional[str] = None) -> IOMapFile:
    """Read and check the prefix, XML header and map header of the IOMap file open as `fd`.

    Raises IOMapError, naming the file, unless the file is a complete little-endian IOMap file (of the kind
    `expected_id`, if given): right ID, a map start that is not 0, a map that fits into the file and ends with the
    'E' marker. Reading the whole map is left to read_map(); this function reads only a few hundred bytes.
    """
    stat = os.fstat(fd)
    header = read_header(fd, path)
    file_id, header_xml, map_relative = header.file_id, header.header_xml, header.map_relative
    if expected_id is not None and file_id != expected_id:
        raise IOMapError(f"{path}: file ID {file_id!r}, expected {expected_id!r}")
    if map_relative == 0:
        raise IOMapError(
            f"{path}: the record map is missing (map start 0): quda_laph is still writing this file, or the run "
            "that wrote it was killed before closing it - such a file cannot be read"
        )
    map_offset = POSITION_BASE + map_relative
    if map_offset + 16 > stat.st_size:
        raise IOMapError(f"{path}: the record map starts at byte {map_offset}, beyond the end of the file")
    nrec, keysize = struct.unpack_from("<QQ", pread_exact(fd, 16, map_offset, path))
    if nrec > 0 and (keysize == 0 or keysize % 4):
        raise IOMapError(f"{path}: invalid key size {keysize} (expected a multiple of 4 bytes)")
    has_checksums = header.has_checksums
    # The map: 16 bytes of counts, the keys, the positions, the optional checksum, and the 'E' marker.
    map_end = map_offset + 16 + nrec * keysize + nrec * 8 + (4 if has_checksums else 0) + 1
    if map_end > stat.st_size:
        raise IOMapError(f"{path}: the record map ({nrec} records) runs past the end of the file - truncated?")
    if pread_exact(fd, 1, map_end - 1, path) != b"E":
        raise IOMapError(f"{path}: the record map does not end with the 'E' marker - the file is damaged")
    return IOMapFile(
        path=path,
        file_id=file_id,
        header_xml=header_xml,
        has_checksums=has_checksums,
        map_offset=map_offset,
        nrec=int(nrec),
        keysize=int(keysize),
        file_size=stat.st_size,
        mtime_ns=stat.st_mtime_ns,
    )


def read_map(fd: int, info: IOMapFile):
    """Return the record map of the file: (keys, positions).

    keys       numpy uint32 array of shape (nrec, keysize // 4): the key words of each record
    positions  numpy int64 array of shape (nrec,): the ABSOLUTE position of each record (its uint64 size field)

    The map is sorted by key, which is NOT the order of the records in the file (and for the generalized
    perambulators not even sorted by word 0 first); nothing here relies on any order. Raises IOMapError if a
    position points outside the records area.
    """
    words = info.keysize // 4
    raw = pread_exact(fd, info.nrec * (info.keysize + 8), info.map_offset + 16, info.path)
    # np.frombuffer interprets bytes as an array without copying; "<u4" = little-endian uint32, "<u8" = uint64.
    # astype() then makes native-order copies, which the bit operations and comparisons below need.
    keys = np.frombuffer(raw, dtype="<u4", count=info.nrec * words).reshape(info.nrec, words).astype(np.uint32)
    positions = np.frombuffer(raw, dtype="<u8", count=info.nrec, offset=info.nrec * info.keysize).astype(np.int64)
    positions += POSITION_BASE
    if info.nrec and (positions.min() < info.data_start or positions.max() >= info.map_offset):
        raise IOMapError(f"{info.path}: a record position lies outside the records area - the map is damaged")
    return keys, positions


def decode_spin_time_ev(word0: np.ndarray):
    """Split word 0 of a (generalized) perambulator key into (sink spin, time, source eigenvector).

    Bits 0-1 hold the sink spin minus 1 (so the result is the 0-based sink spin a), bits 2-16 the sink time (or,
    for the generalized perambulators, the insertion time), bits 17-31 the source LapH eigenvector k. The inverse
    of RecordKey::encode / GenRecordKey::encode in quda_laph's perambulator_handler.h. Returns int64 arrays.
    """
    word0 = word0.astype(np.int64)  # int64, so that the shifts and the later index arithmetic cannot overflow
    return word0 & 0x3, (word0 >> 2) & 0x7FFF, word0 >> 17


# ---------------------------------------------------------------------------------------------------------------
# The XML header
# ---------------------------------------------------------------------------------------------------------------


def xml_int(root: ET.Element, path_in_xml: str, where: str) -> int:
    """Return the integer text of the element `path_in_xml` (an ElementTree path, e.g. "FileKey/SourceTime").

    Raises IOMapError naming `where` (usually the file) if the element is missing or not an integer.
    """
    text = root.findtext(path_in_xml)
    if text is None:
        raise IOMapError(f"{where}: the header has no <{path_in_xml}> element")
    try:
        return int(text)  # int() accepts the surrounding whitespace
    except ValueError:
        raise IOMapError(f"{where}: the header element <{path_in_xml}> = {text!r} is not an integer") from None


def insertion_gammas(root: ET.Element, where: str):
    """Return (names, matrices) of the <InsertionGammas> block of a generalized perambulator header.

    names     list of the Dirac matrices' names, in the order of their gamma index g (the record keys' word 1),
              exactly as quda_laph wrote them (its canonical form, e.g. "gamma1 gamma2", "1" for the identity)
    matrices  complex128 numpy array of shape (n_gamma, 4, 4): each <Matrix>, 16 (real, imaginary) pairs in
              row-major order, the row being the sink-side spin. quda_laph prints them with %g, which is exact for
              the entries of products of Dirac-Pauli matrices (0, +-1, +-i).
    """
    block = root.find("InsertionGammas")
    if block is None:
        raise IOMapError(f"{where}: the header has no <InsertionGammas> block")
    entries = block.findall("Gamma")
    count = xml_int(block, "NumGammas", where)
    if count != len(entries) or count == 0:
        raise IOMapError(f"{where}: <NumGammas> is {count}, but the header lists {len(entries)} <Gamma> entries")
    names, matrices = [], []
    for position, entry in enumerate(entries):
        if xml_int(entry, "Index", where) != position:
            raise IOMapError(f"{where}: <Gamma> number {position} has <Index> {entry.findtext('Index')}")
        names.append(" ".join((entry.findtext("Name") or "").split()))  # normalized single spaces
        values = np.array((entry.findtext("Matrix") or "").split(), dtype=float)
        if values.size != 32:
            raise IOMapError(f"{where}: the <Matrix> of gamma {position} has {values.size} numbers, not 32")
        matrices.append((values[0::2] + 1j * values[1::2]).reshape(4, 4))
    return names, np.array(matrices, dtype=np.complex128)


def insertion_momenta(root: ET.Element, where: str):
    """Return (q2max, momenta) of the <InsertionMomenta> block of a generalized perambulator header.

    q2max    the <MaxMomentumSquared>: all integer momenta n with n^2 <= q2max were computed
    momenta  list of [nx, ny, nz] (ints), in the order of their momentum index iq (record entry iq*nev + n): the
             <Components> of each <Momentum>, whose <Index> must be its position

    quda_laph writes the block since commit 5bec64d, as the last child of the header, after <InsertionGammas>
    (GenPerambulatorHandler::outputInsertionMomenta()). A header WITHOUT it was written before the momenta existed:
    zero momentum only, with records of nev numbers, which quda_laph itself reads as q2max = 0 - so this returns
    (0, [[0, 0, 0]]) for it, exactly what a q2max = 0 file of today holds. Raises IOMapError, naming `where`, for a
    block that contradicts itself (several blocks, <NumMomenta> not the number of <Momentum> entries, an <Index> out
    of place, components that are not three integers, a momentum with n^2 > q2max). Whether the momenta are the
    ones the job asked for is the caller's check (scripts/h5_convert.py:scan_vector_inputs()).
    """
    blocks = root.findall("InsertionMomenta")
    if not blocks:
        return 0, [[0, 0, 0]]
    if len(blocks) > 1:
        raise IOMapError(f"{where}: the header has {len(blocks)} <InsertionMomenta> blocks")
    block = blocks[0]
    q2max = xml_int(block, "MaxMomentumSquared", where)
    entries = block.findall("Momentum")
    count = xml_int(block, "NumMomenta", where)
    if count != len(entries) or count == 0:
        raise IOMapError(f"{where}: <NumMomenta> is {count}, but the header lists {len(entries)} <Momentum> entries")
    momenta = []
    for position, entry in enumerate(entries):
        if xml_int(entry, "Index", where) != position:
            raise IOMapError(f"{where}: <Momentum> number {position} has <Index> {entry.findtext('Index')}")
        text = entry.findtext("Components") or ""
        try:
            components = [int(word) for word in text.split()]
        except ValueError:
            components = []  # not integers: reported just below, like a wrong count
        if len(components) != 3:
            raise IOMapError(f"{where}: the <Components> of momentum {position} are {text!r}, not three integers")
        if sum(n * n for n in components) > q2max:
            raise IOMapError(f"{where}: momentum {position} {components} has n^2 > MaxMomentumSquared {q2max}")
        momenta.append(components)
    return q2max, momenta


# A canonical Dirac-matrix name, as in the headers and in the yaml (scripts/schema.py:_canonical_gamma_name()):
# factors gamma1..gamma5 separated by single spaces, or "1".
_GAMMA_NAME_RE = re.compile(r"1|gamma[1-5]( gamma[1-5])*")


def is_gamma_name(name: str) -> bool:
    """True if `name` has the canonical form of a Dirac-matrix name ("1", "gamma4", "gamma3 gamma5", ...)."""
    return bool(_GAMMA_NAME_RE.fullmatch(name))


# ---------------------------------------------------------------------------------------------------------------
# Records
# ---------------------------------------------------------------------------------------------------------------


def vector_record_dtype(n_values: int, has_checksums: bool) -> np.dtype:
    """The numpy "structured" dtype of one (generalized) perambulator record, from its size field on.

    A structured dtype describes a C struct: here uint64 size, int32 count, `n_values` complex128 values (nev for a
    perambulator, N_q*nev for a generalized perambulator) and, with checksums, a uint32. numpy packs the fields
    without padding (as the file does), so np.frombuffer(bytes, dtype=this) reads back-to-back records directly as an
    array of these structs.
    """
    fields = [("size", "<u8"), ("count", "<i4"), ("values", "<c16", (n_values,))]
    if has_checksums:
        fields.append(("checksum", "<u4"))
    return np.dtype(fields)


def read_vector_records(
    fd: int, info: IOMapFile, positions: np.ndarray, n_values: int, max_gap: int = 64 << 10, max_run: int = 256 << 20
):
    """Read the (generalized) perambulator records at the absolute `positions`; return (values, bytes_read).

    n_values    the complex numbers each record holds: nev for a perambulator, N_q*nev for a generalized
                perambulator (all N_q momenta of the current, momentum index first; see the module docstring)
    values      complex128 numpy array of shape (len(positions), n_values): values[i] is the record at positions[i]
                (same order as `positions`) - for a perambulator its vector over the sink eigenvector n, for a
                generalized perambulator values[i].reshape(N_q, nev)[iq, n]
    bytes_read  how many bytes were read from the file (the records, plus the small gaps read through)

    The records are read in large sequential pieces instead of one by one: sorted by position, records that lie
    at most `max_gap` bytes apart are read with one os.preadv call ("coalescing"), up to `max_run` bytes per call.
    Reading through a small gap costs less than an extra request to a parallel file system. The gap must stay
    small, though: quda_laph writes the records source eigenvector by source eigenvector, so the records of one
    block of sink times are short runs separated by the records of the other sink times - read through, those
    would multiply the data read by the number of blocks. Within a piece, each stretch of back-to-back records is
    decoded in one np.frombuffer call with the structured dtype of vector_record_dtype(). Every record's size and
    count fields are checked against n_values.
    """
    count = len(positions)
    values = np.empty((count, n_values), dtype=np.complex128)
    if count == 0:
        return values, 0
    record_dtype = vector_record_dtype(n_values, info.has_checksums)
    record_size = record_dtype.itemsize
    order = np.argsort(positions, kind="stable")  # indices that sort the positions
    sorted_positions = positions[order]
    if np.any(np.diff(sorted_positions) < record_size):
        raise IOMapError(f"{info.path}: two records overlap - the map is damaged")
    # A new piece starts where the gap to the previous record is larger than max_gap ...
    gap = np.empty(count, dtype=np.int64)
    gap[0] = 0
    gap[1:] = sorted_positions[1:] - (sorted_positions[:-1] + record_size)
    new_piece = gap > max_gap
    new_piece[0] = True
    # ... or where the piece would grow beyond max_run bytes: number the pieces, measure each record's distance
    # from the start of its piece, and start another piece every max_run bytes.
    piece = np.cumsum(new_piece) - 1
    piece_first = np.flatnonzero(new_piece)  # index (in sorted order) of the first record of each piece
    from_start = sorted_positions - sorted_positions[piece_first[piece]]
    sub_piece = from_start // max_run
    combined = np.empty(count, dtype=bool)
    combined[0] = True
    combined[1:] = (piece[1:] != piece[:-1]) | (sub_piece[1:] != sub_piece[:-1])
    starts = np.flatnonzero(combined)
    stops = np.append(starts[1:], count)
    bytes_read = 0
    for first, stop in zip(starts.tolist(), stops.tolist()):
        offset = int(sorted_positions[first])
        length = int(sorted_positions[stop - 1]) + record_size - offset
        buffer = pread_exact(fd, length, offset, info.path)
        bytes_read += length
        relative = sorted_positions[first:stop] - offset
        # Stretches of back-to-back records (each exactly record_size after the previous one) are decoded with one
        # np.frombuffer call each; a gap (a record of another time block, or an overwritten record) ends a stretch.
        breaks = np.flatnonzero(np.diff(relative) != record_size) + 1
        for chunk_first, chunk_stop in zip(np.append(0, breaks).tolist(), np.append(breaks, stop - first).tolist()):
            records = np.frombuffer(
                buffer, dtype=record_dtype, count=chunk_stop - chunk_first, offset=int(relative[chunk_first])
            )
            if np.any(records["size"] != 4 + 16 * n_values) or np.any(records["count"] != n_values):
                raise IOMapError(
                    f"{info.path}: a record does not hold {n_values} complex numbers (size/count field mismatch) - "
                    "the file does not match NumberLaphEigvecs (times the number of momenta of the current, for "
                    "generalized perambulators), or it is damaged"
                )
            # The values go back to the caller's order: order[i] is where sorted record i came from.
            values[order[first + chunk_first : first + chunk_stop]] = records["values"]
    return values, bytes_read


def eigenvalue_record_dtype(nt: int, has_checksums: bool) -> np.dtype:
    """The numpy structured dtype of one record of the LapH eigenvalue file, from its size field on.

    uint64 size | int32 count (= T) | T float64 eigenvalues lambda_k(0..T-1) | [uint32 checksum]: quda_laph's
    serialization of a std::vector<double> (as for the complex vectors of vector_record_dtype(), with real numbers).
    """
    fields = [("size", "<u8"), ("count", "<i4"), ("values", "<f8", (nt,))]
    if has_checksums:
        fields.append(("checksum", "<u4"))
    return np.dtype(fields)


def read_eigenvalue_records(fd: int, info: IOMapFile, positions: np.ndarray, nt: int):
    """Read the records of the LapH eigenvalue file at the absolute `positions`; return (values, bytes_read).

    values      float64 numpy array of shape (len(positions), nt): values[i] holds lambda_k(t) for t = 0 .. nt-1 of the
                record at positions[i] (same order as `positions`; its level k is the key of that record)
    bytes_read  how many bytes were read from the file

    The whole file is small (nev x T doubles, about 1 MB for nev = 768 and T = 192), so the stretch from the first to
    the last record is read with ONE pread, and each record is decoded from it with the structured dtype of
    eigenvalue_record_dtype(). Every record's size and count fields must say T float64 numbers; raises IOMapError
    otherwise (a file of another lattice, or a damaged one), or if two records overlap.
    """
    count = len(positions)
    values = np.empty((count, nt), dtype=np.float64)
    if count == 0:
        return values, 0
    record_dtype = eigenvalue_record_dtype(nt, info.has_checksums)
    record_size = record_dtype.itemsize
    sorted_positions = np.sort(positions)
    if np.any(np.diff(sorted_positions) < record_size):
        raise IOMapError(f"{info.path}: two records overlap - the map is damaged, or the records hold fewer than {nt} "
                         "numbers")  # fmt: skip
    start = int(sorted_positions[0])
    length = int(sorted_positions[-1]) + record_size - start
    if start + length > info.map_offset:
        raise IOMapError(f"{info.path}: a record of {nt} numbers runs into the record map - the file does not hold "
                         f"{nt} time slices, or it is damaged")  # fmt: skip
    buffer = pread_exact(fd, length, start, info.path)
    for i, position in enumerate(positions.tolist()):
        # np.frombuffer(..., count=1, offset=...) views one record of the buffer as the structured dtype (no copy).
        record = np.frombuffer(buffer, dtype=record_dtype, count=1, offset=int(position) - start)[0]
        if int(record["size"]) != 4 + 8 * nt or int(record["count"]) != nt:
            raise IOMapError(
                f"{info.path}: a record holds {int(record['count'])} numbers (size field {int(record['size'])}), not "
                f"{nt} - the eigenvalue file does not match the lattice's time extent, or it is damaged"
            )
        values[i] = record["values"]
    return values, length


@dataclass
class FieldLayout:
    """Where the lattice field of an eigenvector file lies, and how it is stored (see eigvec_field_layout()).

    data_offset     absolute position of the first site of the field
    extents         (Nx, Ny, Nz, Nt)
    bytes_per_site  48 (complex128) or 24 (complex64): 3 colours per site
    dtype           "<c16" or "<c8"
    """

    data_offset: int
    extents: tuple
    bytes_per_site: int
    dtype: str

    @property
    def slice_bytes(self) -> int:
        """Bytes of one time slice of the field (Nx*Ny*Nz sites)."""
        nx, ny, nz, _ = self.extents
        return nx * ny * nz * self.bytes_per_site


def eigvec_field_layout(fd: int, info: IOMapFile, position: int) -> FieldLayout:
    """Read the field header of the eigenvector record at `position` and return its FieldLayout.

    The record is uint64 size | uint32 ndim (= 4) | uint32 Nx, Ny, Nz, Nt | uint32 bytes_per_site | the field.
    Raises IOMapError unless ndim is 4, the bytes per site mean complex128 or complex64 colour vectors, and the
    size field matches the field.
    """
    raw = pread_exact(fd, 8 + 24, position, info.path)
    size, ndim, nx, ny, nz, nt, bytes_per_site = struct.unpack("<Q6I", bytes(raw))
    if ndim != 4:
        raise IOMapError(f"{info.path}: the eigenvector field has {ndim} dimensions, expected 4")
    if bytes_per_site not in (48, 24):
        raise IOMapError(
            f"{info.path}: {bytes_per_site} bytes per site; a colour vector has 48 (double) or 24 (single precision)"
        )
    if size != 24 + nx * ny * nz * nt * bytes_per_site:
        raise IOMapError(f"{info.path}: the record size {size} does not match a {nx}x{ny}x{nz}x{nt} field")
    if position + 8 + size > info.map_offset:
        raise IOMapError(f"{info.path}: the eigenvector field runs into the record map - the file is damaged")
    return FieldLayout(
        data_offset=position + 8 + 24,
        extents=(nx, ny, nz, nt),
        bytes_per_site=bytes_per_site,
        dtype="<c16" if bytes_per_site == 48 else "<c8",
    )

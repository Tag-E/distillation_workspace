"""The solves of a quda_laph log: how many there were, and how many ended above the requested tolerance.

Why this exists
---------------
A perambulator task inverts the Dirac matrix on many sources, and saves the projected solutions. quda_laph prints the
final residual of every solve into its log, but whether it saves a solution depends on the iteration count, not on the
residual (perambulator_handler.cc, both PerambulatorHandler and GenPerambulatorHandler):

  - multi-source solver (computation_set.use_multi_src_inverter, the default): after each batch quda_laph prints one
    line " Residual for src <i> = <r>" per solve. When the iteration count of the batch is above 0 and below
    <MaxIterations>, it saves every solution of the batch, whatever its residual, and prints no warning. Only a batch
    that reached <MaxIterations> drops its solutions above the tolerance; their records are then missing, and the
    HDF5 check at the end of the job fails the file as incomplete;
  - single-source solver: one line " Residual = <r>" per solve, then "Inverter failed to reach required tolerance"
    if the residual is above the tolerance. The solution is saved all the same when the iteration count stayed below
    <MaxIterations>.

QUDA's GCR can stop early with a residual above the tolerance: it leaves its loop when the true residual has grown at
too many reliable updates (max_res_increase and max_res_increase_total of QudaInvertParam). Such a solution is saved,
and the HDF5 file is complete: the check of the file cannot see it, only the log can. A sink-leg solve of a
generalized perambulator enters every generalized perambulator of that sink time.

A normally converged solve ends at or below the tolerance: GCR (also the outer solver of GCR_MULTIGRID) and BiCGStab
decide that they have converged on the same full-precision residual that they report at the end (true_res). So this
module compares strictly, residual > tolerance, the test quda_laph itself applies in its single-source branch.
quda_laph prints the residuals with %g (six significant digits), and rounding cannot move a residual at or below the
tolerance above it. Only CG, the solver of CGNE, decides on its iterated residual between reliable updates, so with
CGNE a true residual slightly above the tolerance can come from a normal solve.

What is read
------------
Three kinds of line, all printed by quda_laph itself with printLaph() (from MPI rank 0, as they are). They do not
depend on QUDA's verbosity, unlike QUDA's own "GCR: Convergence ... true = R (requested = T)" line:

    Inverter Info:                          printed by both perambulator tasks before their solves
    <InverterInfo> ... </InverterInfo>      (task_quark_perambulators.cc), followed by the inverter as quda_laph
                                            uses it, defaults filled in (inverter_info.cc), one tag per line
    " Residual for src <i> = <r>"           one per solve of the multi-source solver
    " Residual = <r>"                       one per solve of the single-source solver

The requested tolerance is the <Tolerance> that is a direct child of <InverterInfo>: the multigrid solver
(GCR_MULTIGRID) also has a <Tolerance> inside <TRLMDeflation>, the tolerance of the eigensolver of its coarsest level,
which is not the one of the solves. Each residual is compared with the tolerance of the last "Inverter Info:" block
before it, since one log can hold several tasks. A residual that is not a finite number (nan, inf) counts as above the
tolerance. A residual with no tolerance before it (no block, or one that cannot be read) is counted apart, as not
compared.

These lines are part of what the workspace reads from quda_laph: a change of them in quda_laph needs the same change
here (CLAUDE.md, "Where the workspace mirrors quda_laph").

Who uses it
-----------
scripts/h5_check.py: the HDF5 check at the end of every perams and gen_perams job writes the result as the
"Solves     :" line of its summary in the run log, as a WARNING when a solve ended above the tolerance; and
`check_h5_files.py solves` scans logs on request, e.g. those of every production run before a merge
(wiki/HDF5-files.md#solves-above-the-tolerance). The verdict on the data is the user's: the scan never changes an exit
status of the check.

Only the standard library is imported, so that the scan also runs with the system python3 of a login node.
"""

import math
import re
import xml.etree.ElementTree as ElementTree
from dataclasses import dataclass, field

# Optional[X]: an X or None, for the type annotations (X | None needs Python 3.10; the job tools support 3.9).
from typing import Optional

# =================================================================================================================
# The lines of the log
# =================================================================================================================

# The line before the inverter's XML (task_quark_perambulators.cc: printLaph("\nInverter Info:\n" + invinfo.output())).
INVERTER_INFO_LINE = "Inverter Info:"

# The last line of the inverter's XML: the block ends at the line that contains it.
INVERTER_INFO_END = "</InverterInfo>"

# An "Inverter Info:" block that has not ended after this many lines is not read (the tolerance is then unknown): the
# XML of a three-level multigrid solver has about 60 lines, so a block this long means that the log is cut or mixed.
MAX_BLOCK_LINES = 400

# The residual of one solve, as quda_laph prints it with make_strf(" Residual for src %d = %g", ...) and
# make_strf(" Residual = %g", ...). ^ and $ anchor the whole line (one leading space, as printed), so that no other
# line that merely contains the word matches. The value is any text without spaces: %g writes a number, nan or inf,
# which float() reads.
MULTI_SOURCE_RE = re.compile(r"^ Residual for src \d+ = (\S+)\s*$")
SINGLE_SOURCE_RE = re.compile(r"^ Residual = (\S+)\s*$")

# The section of the wiki that explains the warning, named in the summary of a log with solves above the tolerance.
WIKI_SECTION = "wiki/HDF5-files.md#solves-above-the-tolerance"


class SolverLogError(Exception):
    """The quda_laph log cannot be read (missing, unreadable). One-line message."""


# =================================================================================================================
# The scan
# =================================================================================================================


@dataclass
class SolveScan:
    """What scan() found in one quda_laph log.

    path              the log
    solves            the number of residual lines: one per solve
    above             the solves whose residual is above the tolerance in force (or not a finite number)
    not_compared      the solves with no known tolerance (no readable "Inverter Info:" block before them)
    not_finite        the solves whose residual is not a finite number (nan, inf); they are counted in `above` too
    tolerances        the distinct requested tolerances of the solves, in the order met
    largest           the largest finite residual of all solves; None if there is none
    first_above_line  the line number (from 1) of the first solve above the tolerance; None if there is none
    """

    path: str
    solves: int = 0
    above: int = 0
    not_compared: int = 0
    not_finite: int = 0
    tolerances: list = field(default_factory=list)
    largest: Optional[float] = None
    first_above_line: Optional[int] = None

    def add(self, residual: float, tolerance: Optional[float], line_number: int) -> None:
        """Count one solve, of `residual`, under the requested `tolerance` (None if unknown), at `line_number`."""
        self.solves += 1
        finite = math.isfinite(residual)
        if finite and (self.largest is None or residual > self.largest):
            self.largest = residual
        if not finite:
            self.not_finite += 1
        if tolerance is None:
            # Without a tolerance a finite residual cannot be judged; a nan or inf is a failed solve all the same.
            if finite:
                self.not_compared += 1
                return
        elif tolerance not in self.tolerances:
            self.tolerances.append(tolerance)
        if not finite or (tolerance is not None and residual > tolerance):
            self.above += 1
            if self.first_above_line is None:
                self.first_above_line = line_number

    def summary(self) -> str:
        """Return the text of the "Solves     :" line of the HDF5 check (also printed by `check_h5_files.py solves`).

        For example "512, all within the requested tolerance 1e-11 (largest residual 9.62e-12)", or, with solves above
        the tolerance, "WARNING - 3 of 512 ended above the requested tolerance 1e-11 (largest residual 4.1e-09, first
        at line 18734 of the quda_laph log) - see wiki/HDF5-files.md#solves-above-the-tolerance".
        """
        if self.solves == 0:
            return "none in the quda_laph log"
        no_tolerance = "no Inverter Info with a Tolerance before them"
        details = []
        if self.largest is not None:
            details.append(f"largest residual {self.largest:.3g}")
        if self.not_finite:
            details.append(f"{self.not_finite} residual(s) not a number")
        if self.not_compared == self.solves:
            # Then every residual is finite (a nan or inf counts as above, not as not compared).
            return f"{self.solves}, none compared with a tolerance: {no_tolerance} ({', '.join(details)})"
        if self.not_compared:
            details.append(f"{self.not_compared} not compared: {no_tolerance}")
        if self.above:
            details.append(f"first at line {self.first_above_line} of the quda_laph log")
            return (
                f"WARNING - {self.above} of {self.solves} ended above {self._tolerance_text()} "
                f"({', '.join(details)}) - see {WIKI_SECTION}"
            )
        within = "all" if not self.not_compared else f"{self.solves - self.not_compared}"
        return f"{self.solves}, {within} within {self._tolerance_text()} ({', '.join(details)})"

    def _tolerance_text(self) -> str:
        """Return "the requested tolerance 1e-11", or with several tasks "the requested tolerances 1e-10, 1e-11"."""
        if not self.tolerances:
            return "the requested tolerance (unknown)"
        if len(self.tolerances) == 1:
            return f"the requested tolerance {self.tolerances[0]:g}"
        return "the requested tolerances " + ", ".join(f"{tolerance:g}" for tolerance in self.tolerances)


def tolerance_of_block(lines: list) -> Optional[float]:
    """Return the requested tolerance of an "Inverter Info:" block, given as its lines (after the "Inverter Info:"
    line, up to the one with </InverterInfo>); None if the block holds no readable <Tolerance> of the inverter.

    xml.etree.ElementTree parses the XML; find("Tolerance") looks among the direct children of <InverterInfo> only, so
    the <Tolerance> of a multigrid solver's <TRLMDeflation> (deeper down) is never taken.
    """
    text = "".join(lines)
    start, end = text.find("<InverterInfo"), text.find(INVERTER_INFO_END)
    if start < 0 or end < start:
        return None
    try:
        root = ElementTree.fromstring(text[start : end + len(INVERTER_INFO_END)])
    except ElementTree.ParseError:
        return None
    value = root.findtext("Tolerance")
    try:
        return float(value) if value is not None else None
    except ValueError:
        return None


def _residual_of(line: str) -> Optional[float]:
    """Return the residual of a residual line of quda_laph (MULTI_SOURCE_RE, SINGLE_SOURCE_RE); None for any other line.

    A value that float() cannot read (quda_laph's %g always writes one it can) counts as nan: the solve is then
    reported above the tolerance rather than dropped unseen.
    """
    match = MULTI_SOURCE_RE.match(line) or SINGLE_SOURCE_RE.match(line)
    if match is None:
        return None
    try:
        return float(match.group(1))
    except ValueError:
        return math.nan


def scan(path: str) -> SolveScan:
    """Read the quda_laph log at `path`, line by line; return what it says about the solves (SolveScan).

    Raises SolverLogError if the log cannot be read. A log that is cut short (a killed job) is read as far as it goes.
    """
    result = SolveScan(path=str(path))
    tolerance: Optional[float] = None
    block: Optional[list] = None  # the lines of the "Inverter Info:" block being read, None outside one
    try:
        # errors="replace": a stray byte (output of another rank cut in half) must not stop the scan.
        with open(path, encoding="utf-8", errors="replace") as handle:
            for line_number, line in enumerate(handle, start=1):
                residual = _residual_of(line)
                starts_block = line.strip() == INVERTER_INFO_LINE
                if block is not None:
                    if residual is None and not starts_block and len(block) < MAX_BLOCK_LINES:
                        block.append(line)
                        if INVERTER_INFO_END in line:
                            tolerance, block = tolerance_of_block(block), None
                        continue
                    # A residual or a new block inside the block, or a block without an end: the block is not read.
                    tolerance, block = None, None
                if starts_block:
                    # A new task: its own inverter, whose tolerance replaces the one before (None until it is read).
                    tolerance, block = None, []
                elif residual is not None:
                    result.add(residual, tolerance, line_number)
    except OSError as err:
        raise SolverLogError(f"cannot read the quda_laph log {path}: {err.strerror or err}") from None
    return result

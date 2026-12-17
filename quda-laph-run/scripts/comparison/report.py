"""The outputs of a comparison: results.json, summary.txt and report.md, in the comparison's folder.

    summary.txt    the verdict of every check, one per line (also printed by compare_jobs.py)
    report.md      the report: the overall verdict, the two jobs, a table of every check, then one part per section
                   with what it compares and why, its checks, its details and its figures; how to read the verdicts;
                   the limitations of the comparison. Markdown, readable as text and rendered by editors and GitHub
    results.json   every number of every section, for scripts

wiki/Comparing-jobs.md#reading-the-report explains the report.
"""

import json
import math
from datetime import datetime
from pathlib import Path

import numpy as np

from . import jobs
from .stats import RANK, fmt

# One sentence per overall verdict, at the top of the report and of the summary.
OVERALL_TEXT = {
    "IDENTICAL": "job B is bit for bit the same as job A wherever both have data.",
    "NOISE": "the jobs agree to within numerical noise (rounding, solver tolerance): no part of the calculation "
    "changed.",
    "SUSPECT": "some differences are larger than numerical noise: explain the SUSPECT checks below before trusting "
    "job B.",
    "FAIL": "some checks failed: job B does not reproduce job A, or a job is not consistent in itself. See the FAIL "
    "checks below.",
}

LEGEND = [
    "| Verdict | Meaning |",
    "| --- | --- |",
    "| IDENTICAL | bit for bit the same (or a difference of exactly 0) |",
    "| NOISE | different, but below the noise threshold of the quantity; for a check of one job: it passed |",
    "| EXPECTED | a difference that is explained and harmless (the detail says why) |",
    "| SKIPPED | the check could not be made (the detail says why) |",
    "| SUSPECT | above the noise threshold, below the failure threshold: must be explained |",
    "| FAIL | at or above the failure threshold, a NaN, a changed shape or attribute, or a failed physics check |",
]

YARDSTICK = (
    "How large is noise? The perambulators come from iterative solves stopped at a tolerance. Their "
    "gamma_5-hermiticity violation, computed in each job on its own, measures that solver error: two runs of the same "
    "job should differ by about as much, or less (the table in the section on perambulators). Eigenvalues, "
    "eigenvectors and gauge links come from deterministic or tightly converged computations and agree much more "
    "closely, to 1e-10 or better."
)

LIMITATIONS = [
    "One configuration and one job: a comparison of two runs shows that they agree, not that both are right. The "
    "checks of each job on its own (the Laplacian eigen-equation, gamma_5-hermiticity, the plaquettes of the log) "
    "are tests of correctness that do not depend on the other job.",
    "The build of quda_laph is not recorded in the run logs: which commits the two jobs ran is up to the reader.",
    "The generalized perambulators are tested on their own only for gamma_4 at zero momentum (the three-point "
    "ratio); for the other Dirac matrices and momenta, only their agreement between the jobs is tested.",
]


def _jsonable(value):
    """Turn numpy values, Paths and non-finite floats into what json.dump() can write (NaN becomes "nan")."""
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    if isinstance(value, np.ndarray):
        return _jsonable(value.tolist())
    if isinstance(value, (bool, np.bool_)):
        return bool(value)
    if isinstance(value, np.integer):
        return int(value)
    if isinstance(value, (float, np.floating)):
        value = float(value)
        if math.isnan(value):
            return "nan"
        if math.isinf(value):
            return "inf" if value > 0 else "-inf"
        return value
    if isinstance(value, complex):
        return [value.real, value.imag]
    if isinstance(value, Path):
        return str(value)
    return value


def cell(text: str) -> str:
    """Text for a cell of a Markdown table: a "|" (e.g. of a norm ||v||) would end the cell, so it is escaped."""
    return str(text).replace("|", "\\|")


def job_rows(a: jobs.Job, b: jobs.Job) -> list:
    """Return (label, value in A, value in B) for the table of the two jobs."""

    def submitted(job):
        """The submission time from the run log's copy, as "YYYY-mm-dd HH:MM:SS", or "-"."""
        stamp = job.record.submitted if job.record else ""
        try:
            return datetime.strptime(stamp, "%Y%m%d_%H%M%S").strftime("%Y-%m-%d %H:%M:%S")
        except ValueError:
            return "-"

    def value(job, what):
        record = job.record
        return {
            "job id": job.jobid,
            "name": job.job_name,
            "submitted": submitted(job),
            "status": (record.status if record and record.status else "-"),
            "run log": (str(record.run_log) if record else "-"),
            "manifest": str(job.manifest_path),
            "input XML": str(job.input_xml) if job.input_xml else "-",
            "quda_laph log": str(job.quda_laph_log) if job.quda_laph_log else "-",
        }[what]

    names = ("job id", "name", "submitted", "status", "run log", "manifest", "input XML", "quda_laph log")
    return [(name, value(a, name), value(b, name)) for name in names]


def summary_text(a: jobs.Job, b: jobs.Job, sections: list, notes: list, overall: str, folder: Path) -> str:
    """Return the summary: the two jobs, every check with its verdict, the overall verdict and the output folder."""
    lines = [
        "--- Comparison of two jobs (wiki/Comparing-jobs.md) ---",
        f"Job A      : {a.title()} (the reference)",
        f"Job B      : {b.title()}",
    ]
    lines += [f"Note       : {note}" for note in notes]
    for section in sections:
        lines.append(f"{section.title}: {section.verdict()}")
        for check in section.checks:
            lines.append(f"  {check.verdict:9s} {check.name}" + (f"  ({fmt(check.value)})" if check.value else ""))
    counts = {}
    for section in sections:
        for check in section.checks:
            counts[check.verdict] = counts.get(check.verdict, 0) + 1
    lines.append(f"Verdict    : {overall} - {OVERALL_TEXT[overall]}")
    lines.append("Checks     : " + ", ".join(f"{n} {v}" for v, n in sorted(counts.items(), key=lambda i: RANK[i[0]])))
    lines.append(f"Report     : {folder / 'report.md'}")
    return "\n".join(lines) + "\n"


def report_markdown(a: jobs.Job, b: jobs.Job, sections: list, notes: list, overall: str, skipped: list) -> str:
    """Return report.md (see the module docstring)."""
    out = [f"# Comparison of {a.title()} and {b.title()}", ""]
    out += [
        f"Written by `quda-laph-run/compare_jobs.py` on {datetime.now():%Y-%m-%d %H:%M}. Job A is the reference, "
        "job B the job checked against it. How to read this report: "
        "[Comparing jobs](https://github.com/Tag-E/distillation_workspace/wiki/Comparing-jobs).",
        "",
    ]
    out += [f"**Verdict: {overall}**: {OVERALL_TEXT[overall]}", ""]
    out += ["| | job A (reference) | job B |", "| --- | --- | --- |"]
    out += [f"| {name} | `{va}` | `{vb}` |" for name, va, vb in job_rows(a, b)] + [""]
    for note in notes:
        out += [f"Note: {note}.", ""]
    if skipped:
        out += [f"Sections skipped on request (`--skip`): {', '.join(skipped)}.", ""]
    out += ["## Summary", "", "| Section | Check | Value | Verdict |", "| --- | --- | --- | --- |"]
    for section in sections:
        for check in section.checks:
            out.append(f"| {section.title} | {cell(check.name)} | {fmt(check.value)} | **{check.verdict}** |")
    out.append("")
    for section in sections:
        out += [
            f"## {section.title}",
            "",
            section.explanation,
            "",
            f"Verdict of the section: **{section.verdict()}**",
            "",
            "| Check | Verdict | Detail |",
            "| --- | --- | --- |",
        ]
        out += [f"| {cell(c.name)} | **{c.verdict}** | {cell(c.detail)} |" for c in section.checks] + [""]
        out += section.details
        for figure in section.figures:
            out += [f"![{section.title}]({figure})", ""]
    out += ["## How to read this report", "", *LEGEND, "", YARDSTICK, "", "## Limitations", ""]
    out += [f"- {item}" for item in LIMITATIONS] + [""]
    return "\n".join(out)


def write_all(folder: Path, a: jobs.Job, b: jobs.Job, sections: list, notes: list, overall: str, skipped: list) -> str:
    """Write the three files into `folder`; return the summary text."""
    text = summary_text(a, b, sections, notes, overall, folder)
    (folder / "summary.txt").write_text(text)
    (folder / "report.md").write_text(report_markdown(a, b, sections, notes, overall, skipped))
    results = {
        "overall": overall,
        "notes": notes,
        "skipped_sections": skipped,
        "jobs": {
            job.label: dict((row[0], row[1 if job.label == "A" else 2]) for row in job_rows(a, b)) for job in (a, b)
        },
        "sections": {
            s.key: {
                "verdict": s.verdict(),
                "checks": [vars(c) for c in s.checks],
                "figures": s.figures,
                "data": s.data,
            }
            for s in sections
        },
    }
    with open(folder / "results.json", "w") as handle:
        json.dump(_jsonable(results), handle, indent=1)
        handle.write("\n")
    return text

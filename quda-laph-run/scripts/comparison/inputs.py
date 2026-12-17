"""Section "inputs": were the two jobs given the same input, and are their HDF5 files built the same way?

1. The input XMLs. Two runs of the same job differ in where they write their files, and nowhere else. The XMLs are
   compared after leaving out the tags that name output files (OUTPUT_FILE_TAGS) and keeping only the file name of
   the gauge configuration (its folder may differ between two copies of it). Anything else that differs (a kappa, a
   solver tolerance, a number of eigenvectors) makes the comparison one of two different calculations: SUSPECT, with
   the differing lines in the report.
2. The files. Every required file of each job must be on disk (the job's own HDF5 check said so too); files that only
   one job has (another job type, or a job of the time of the binary output, which had no smeared gauge field in
   HDF5) are not compared, which the report lists.
3. Every pair of files: the same datasets with the same shapes and types; the same axis datasets (the momenta,
   Dirac matrices and insertion times of the generalized perambulators); the same attributes, except those that say
   who wrote the file and when (PROVENANCE_ATTRIBUTES). The XML headers of the files are compared too, for
   information only: quda_laph's header of a file of the earlier binary output named the source spin of that file,
   which an HDF5 file (holding all spins) does not.
"""

import difflib
import re
import xml.etree.ElementTree as ET
from pathlib import Path

import h5py
import numpy as np

from .. import h5_manifest
from . import jobs
from .stats import Section

# The input-XML tags that name output files (jinja_templates/input_file_xml_imports/): where a job writes, not what
# it computes. Left out of the comparison of the inputs.
OUTPUT_FILE_TAGS = {
    "SmearedGaugeFileName",
    "SmearedQuarkFileStub",
    "LaphEigenvaluesFileName",
    "FileNameStub",
    "MinFileNumber",
    "MaxFileNumber",
    "LogFileStub",
}

# The tag of the gauge configuration's file (inside <GaugeConfigurationInfo>): only its file name is compared.
CONFIG_FILE_TAG = "FileName"

# Attributes of the HDF5 files that say who wrote a file, when, from what, and for which SLURM job. They differ between
# any two runs (written_at, slurm_job_id), and between a file of the earlier conversion (converted_at,
# converter_version, source_files, source_signature, source_stub, spot_checked_records) and one written by quda_laph
# (written_at, layout_version, format).
PROVENANCE_ATTRIBUTES = {
    "converted_at",
    "converter_version",
    "source_files",
    "source_signature",
    "source_stub",
    "spot_checked_records",
    "written_at",
    "layout_version",
    "format",
    "slurm_job_id",
    "job_name",
}

# The XML header of a file (attribute header_xml): compared apart, for information.
HEADER_ATTRIBUTE = "header_xml"

# The small datasets that describe the axes of a generalized-perambulator file: they must be identical.
AXIS_DATASETS = {"gamma_matrices", "gamma_names", "momenta", "ins_times"}

EXPLANATION = (
    "Two runs of the same job must have been given the same input: the input XMLs are compared without the tags "
    "that only say where the files go. Every HDF5 file of one job is paired with the file of the same kind and times "
    "of the other, and their datasets, shapes, types, axis datasets and attributes must agree; only the attributes "
    "that record who wrote a file and when (e.g. `written_at`, `slurm_job_id`) may differ."
)


def input_lines(path: Path) -> list:
    """Return the input XML as sorted-by-position lines "Path/To/Tag = text", without the output-file tags.

    xml.etree.ElementTree parses the file into a tree of elements. Every element becomes one line with its path from
    the root; repeated tags get their position ("Task[2]"), so that two <Task> blocks are not mixed up. A <FileName>
    (the gauge configuration) keeps only its file name.
    """
    root = ET.parse(path).getroot()
    lines = []

    def walk(element, prefix: str) -> None:
        """Add the line of `element` and of everything inside it."""
        counts = {}
        for child in element:
            counts[child.tag] = counts.get(child.tag, 0) + 1
            if child.tag in OUTPUT_FILE_TAGS:
                continue
            name = f"{prefix}/{child.tag}[{counts[child.tag]}]"
            text = (child.text or "").strip()
            if child.tag == CONFIG_FILE_TAG and text:
                text = Path(text).name
            # XML attributes of the element, if any (quda_laph's input has none so far), e.g. [kind="x"].
            attributes = " ".join(f'{k}="{v}"' for k, v in sorted(child.attrib.items()))
            lines.append(f"{name}{f' [{attributes}]' if attributes else ''} = {text}")
            walk(child, name)

    walk(root, root.tag)
    return lines


def compare_inputs(a: jobs.Job, b: jobs.Job, section: Section) -> None:
    """Check 1 of the module docstring."""
    if a.input_xml is None or b.input_xml is None:
        missing = " and ".join(job.title() for job in (a, b) if job.input_xml is None)
        section.add("input XMLs", "SKIPPED", detail=f"the input XML of {missing} is unknown or gone")
        return
    try:
        lines_a, lines_b = input_lines(a.input_xml), input_lines(b.input_xml)
    except (OSError, ET.ParseError) as err:
        section.add("input XMLs", "FAIL", detail=f"cannot read an input XML: {err}")
        return
    # unified_diff yields the lines of a "diff -u"; n=0: no context lines; [2:] drops the ---/+++ header lines.
    diff = list(difflib.unified_diff(lines_a, lines_b, "job A", "job B", n=0, lineterm=""))[2:]
    differing = [line for line in diff if line[:1] in "+-"]
    section.data["input_xml_differences"] = differing
    if not differing:
        section.add("input XMLs (without the output files)", "IDENTICAL", detail="the same input")
        return
    section.add(
        "input XMLs (without the output files)",
        "SUSPECT",
        len(differing),
        f"{len(differing)} differing lines: the jobs were not given the same input, so their data may differ for "
        "that reason (see the lines below)",
    )
    section.details += ["Lines of the input XMLs that differ (`-` job A, `+` job B):", "", "```diff"]
    section.details += differing[:200] + (["... (more lines in results.json)"] if len(differing) > 200 else [])
    section.details += ["```", ""]


def compare_file_sets(a: jobs.Job, b: jobs.Job, section: Section) -> None:
    """Check 2 of the module docstring."""
    missing = [(job, unit) for job in (a, b) for unit in job.missing_required()]
    if missing:
        section.add(
            "required files on disk",
            "FAIL",
            len(missing),
            "; ".join(f"{job.title()} lacks {unit.label()} ({unit.path})" for job, unit in missing[:10]),
        )
    else:
        section.add("required files on disk", "IDENTICAL", detail="every required file of both jobs is there")
    one_sided = []
    for kind in h5_manifest.KINDS:
        _, only_a, only_b = jobs.pair_files(a, b, kind)
        one_sided += [f"{kind} {list(key) if key else ''} only in job A".replace(" []", "") for key in only_a]
        one_sided += [f"{kind} {list(key) if key else ''} only in job B".replace(" []", "") for key in only_b]
    section.data["files_in_one_job_only"] = one_sided
    if one_sided:
        section.add(
            "the same files in both jobs",
            "SKIPPED",
            len(one_sided),
            "not compared, since only one job has them: " + "; ".join(one_sided),
        )
    else:
        section.add("the same files in both jobs", "IDENTICAL", detail="both jobs wrote the same files")


def datasets_of(handle: h5py.File) -> dict:
    """Return {dataset path: (shape, dtype text)} of every dataset in the file."""
    found = {}

    def visit(name, obj):
        """h5py calls this for every object below the root: keep the datasets (not the groups)."""
        if isinstance(obj, h5py.Dataset):
            found[name] = (tuple(obj.shape), str(obj.dtype))

    handle.visititems(visit)
    return found


def attribute_value(value) -> str:
    """An attribute value as comparable text (numpy arrays and bytes turned into plain lists and strings)."""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    if isinstance(value, str):
        return value
    if isinstance(value, np.ndarray):
        return repr([attribute_value(v) for v in value.tolist()])
    return repr(value.item() if isinstance(value, np.generic) else value)


def header_lines(text: str) -> list:
    """The XML header of a file split into one element per line (a header is one line of XML without spaces)."""
    return [line for line in re.sub(r">\s*<", ">\n<", text).splitlines() if line.strip()]


def compare_file_pair(path_a: Path, path_b: Path) -> dict:
    """Compare the structure and attributes of one pair of files; return {"structure": [...], "axes": [...], ...}."""
    out = {"structure": [], "axes": [], "attributes": [], "provenance": [], "header": []}
    with h5py.File(path_a, "r") as fa, h5py.File(path_b, "r") as fb:
        da, db = datasets_of(fa), datasets_of(fb)
        for name in sorted(set(da) | set(db)):
            if da.get(name) != db.get(name):
                out["structure"].append(f"dataset {name}: {da.get(name)} in job A, {db.get(name)} in job B")
        for name in sorted(AXIS_DATASETS & set(da) & set(db)):
            if not np.array_equal(fa[name][()], fb[name][()]):
                out["axes"].append(f"dataset {name} differs")
        aa, ab = dict(fa.attrs), dict(fb.attrs)
        for key in sorted(set(aa) | set(ab)):
            if key == HEADER_ATTRIBUTE:
                continue
            va = attribute_value(aa[key]) if key in aa else "<absent>"
            vb = attribute_value(ab[key]) if key in ab else "<absent>"
            if va != vb:
                entry = f"{key}: {va[:100]} (A) vs {vb[:100]} (B)"
                out["provenance" if key in PROVENANCE_ATTRIBUTES else "attributes"].append(entry)
        if HEADER_ATTRIBUTE in aa and HEADER_ATTRIBUTE in ab:
            ha = header_lines(attribute_value(aa[HEADER_ATTRIBUTE]))
            hb = header_lines(attribute_value(ab[HEADER_ATTRIBUTE]))
            out["header"] = [line for line in difflib.unified_diff(ha, hb, n=0, lineterm="")][2:]
            out["header"] = [line for line in out["header"] if line[:1] in "+-"]
    return out


def compare_files(a: jobs.Job, b: jobs.Job, section: Section) -> None:
    """Check 3 of the module docstring, for every pair of files of every kind."""
    problems = {"structure": [], "axes": [], "attributes": []}
    per_file = {}
    same = []
    n_pairs = 0
    for kind in h5_manifest.KINDS:
        pairs, _, _ = jobs.pair_files(a, b, kind)
        for key, path_a, path_b in pairs:
            label = jobs.Unit(kind, key, path_a, True).label()
            if jobs.same_file(path_a, path_b):
                same.append(label)
                continue
            n_pairs += 1
            result = compare_file_pair(path_a, path_b)
            per_file[label] = result
            for what in problems:
                problems[what] += [f"{label}: {entry}" for entry in result[what]]
    section.data["files"] = per_file
    if same:
        section.add(
            "independent files",
            "SKIPPED",
            len(same),
            "the same file in both jobs (one job reused the other's), so it says nothing: " + "; ".join(same),
        )
    for what, name in (
        ("structure", "datasets, shapes and types"),
        ("axes", "axis datasets (momenta, Dirac matrices, insertion times)"),
        ("attributes", "attributes (except who wrote the file and when)"),
    ):
        if problems[what]:
            section.add(name, "FAIL", len(problems[what]), "; ".join(problems[what][:10]))
        else:
            section.add(name, "IDENTICAL", detail=f"the same in all {n_pairs} pairs of files")
    headers = {label: result["header"] for label, result in per_file.items() if result["header"]}
    if headers:
        section.details += ["Lines of the files' XML headers that differ (for information; `-` job A, `+` job B):", ""]
        for label, lines in headers.items():
            section.details += [f"- {label}: " + "; ".join(f"`{line}`" for line in lines[:6])]
        section.details.append("")


def run(a: jobs.Job, b: jobs.Job, output_dir: Path) -> Section:
    """Run the section and return its result (output_dir is not used: this section draws no figure)."""
    section = Section("inputs", "Inputs and file structure", EXPLANATION)
    compare_inputs(a, b, section)
    compare_file_sets(a, b, section)
    compare_files(a, b, section)
    return section

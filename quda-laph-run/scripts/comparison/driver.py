"""Run the comparison of two jobs: every section, then the outputs (compare()).

The sections run in the order of SECTIONS, each a module of this package with a run(job_a, job_b, folder) function
that returns a stats.Section. A section that stops with an error becomes one FAIL check with the error's message (and
the traceback on stderr): the other sections still run, so one broken file does not hide what the others show.

The outputs go into <output_root>/comparison_<job id A>_<job id B>/ (jobs.folder_name()). Running the same
comparison again replaces them; the files of an earlier run that this one does not write (a figure of a section now
skipped) are removed first, so the folder never mixes two runs.
"""

import sys
import time
import traceback
from pathlib import Path

from . import eigen, gauge, gen_perambulators, inputs, jobs, logs, perambulators, report
from .stats import Section, overall

# The sections: the key that --skip takes, and the function that runs it.
SECTIONS = (
    ("inputs", inputs.run),
    ("logs", logs.run),
    ("gauge", gauge.run),
    ("eigen", eigen.run),
    ("perambulators", perambulators.run),
    ("gen_perambulators", gen_perambulators.run),
)
SECTION_KEYS = tuple(key for key, _ in SECTIONS)

# Every file a comparison writes into its folder.
OUTPUT_FILES = ("report.md", "summary.txt", "results.json", "eigen.png", "perambulators.png", "gen_perambulators.png")


def compare(a: jobs.Job, b: jobs.Job, output_root: Path, skip=()) -> tuple:
    """Compare job A (the reference) with job B; return (overall verdict, output folder, summary text).

    Raises jobs.ComparisonError if the two jobs cannot be compared at all (another ensemble, config or lattice), and
    OSError if the output folder cannot be written.
    """
    notes = jobs.check_comparable(a, b)
    folder = Path(output_root) / jobs.folder_name(a, b)
    folder.mkdir(parents=True, exist_ok=True)
    for name in OUTPUT_FILES:
        (folder / name).unlink(missing_ok=True)  # missing_ok: no error for a file that is not there
    sections = []
    for key, run in SECTIONS:
        if key in skip:
            continue
        print(f"Comparing  : {key} ...", flush=True)
        started = time.monotonic()
        try:
            section = run(a, b, folder)
        except Exception as err:  # noqa: BLE001  (a crash of one section must not stop the others)
            traceback.print_exc()
            section = Section(key, key)
            section.add("the section ran", "FAIL", detail=f"it stopped with {type(err).__name__}: {err}")
        section.data["seconds"] = round(time.monotonic() - started, 1)
        sections.append(section)
    verdict = overall([check.verdict for section in sections for check in section.checks])
    text = report.write_all(folder, a, b, sections, notes, verdict, [key for key in SECTION_KEYS if key in skip])
    sys.stdout.flush()
    return verdict, folder, text

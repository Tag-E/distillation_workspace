#!/usr/bin/env python3
# /// script
# requires-python = ">=3.9"
# dependencies = []
# ///
"""Show, and delete, the data that development runs (paths.production: false) produced.

Usage (with plain python3 - the script needs nothing beyond the standard library, so no fyn, venv or pip step is
needed; `fyn run clean_devel_data.py ...` works too):
    ./clean_devel_data.py                          # list the development runs, then ask what to delete
    ./clean_devel_data.py --list                   # only list them, with their size
    ./clean_devel_data.py --timestamp 20261204_101010 [--dry-run] [--yes]
    ./clean_devel_data.py --yaml run_details/test.yaml [--dry-run] [--yes]
    ./clean_devel_data.py --all [--dry-run] [--yes]

Every run of generate_jobs.py with paths.production false (a "generation", named by the {timestamp} it prints)
records what it will produce in devel_data/devel_data.log (see scripts/devel_data.py): the folders it creates (with
a fresh paths.homefolder, the home folder itself), its job files and its folders in jobs/. When its jobs are
submitted, they add their run logs (with the copies in run_logs/), the PDFs of the analysis and the GPU logs, which
this script finds by their content. Production runs record nothing, and nothing of theirs is ever deleted.

Without a selection option, the script lists the generations with their size and number of files and asks:
delete [a]ll of them, [s]elect them one by one, or [q]uit. --all, --timestamp and --yaml select without asking
(several of them: every generation any of them names). Then it shows what will be deleted, and asks once more
(Continue? [y/N]) unless --yes is given; --dry-run stops before that.

Generations that share a home folder share the folders the first of them created (the data folders have no
{timestamp}: later generations reuse them). Such a folder is only deleted when every generation that still uses it is
selected; otherwise it is kept and its users are named (the interactive mode offers to add them). The files of a
generation alone (job files, job folders, run logs, ...) always go with it.

Before deleting, every path is checked again (never a production home folder, the repository, your home folder, a
path that changed, files of another user), and squeue must show no job of yours that uses what is deleted (or the
check is skipped with --no-queue-check). Each run that deletes something writes devel_data/deletion_logs/
deletion_<YYYYmmdd_HHMMSS>.log, with every path and its fate. See wiki/Devel-data.md.
"""

import argparse
import os
import shlex
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from scripts import devel_data, path_policy  # noqa: E402  (imports after the sys.path change above)

HERE = Path(__file__).resolve().parent


def timestamp_argument(value: str) -> str:
    """The `type` of the --timestamp option: return `value` if it is a {timestamp} YYYYMMDD_HHMMSS, else refuse it.

    The same check as run_jobs.py's option of the same name: the form (path_policy.TIMESTAMP_RE) and a real date and
    time (datetime.strptime()). An argparse.ArgumentTypeError makes argparse print the message and exit with status 2.
    """
    if path_policy.TIMESTAMP_RE.fullmatch(value):
        try:
            datetime.strptime(value, path_policy.TIMESTAMP_FORMAT)
            return value
        except ValueError:
            pass
    raise argparse.ArgumentTypeError(
        f"{value!r} is not a timestamp YYYYMMDD_HHMMSS (e.g. 20261204_101010), as generate_jobs.py prints it"
    )


def parse_args(argv=None):
    """Return the options of the command line (`argv`, default sys.argv[1:]) as an argparse.Namespace."""
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--list", action="store_true", help="only list the development runs recorded, with their size")
    p.add_argument("--all", action="store_true", help="select every development run recorded")
    p.add_argument(
        "--timestamp",
        type=timestamp_argument,
        nargs="+",
        default=[],
        metavar="YYYYMMDD_HHMMSS",
        help="select the runs of generate_jobs.py with these {timestamp}s (it prints them)",
    )
    p.add_argument("--yaml", type=Path, action="append", default=[],
                   help="select every development run of this run_details yaml (may be given more than once)")  # fmt: skip
    p.add_argument("--dry-run", action="store_true", help="show what would be deleted, but delete nothing")
    p.add_argument("-y", "--yes", action="store_true",
                   help="do not ask before deleting (needs --all, --timestamp or --yaml)")  # fmt: skip
    p.add_argument(
        "--no-queue-check",
        action="store_true",
        help="do not ask squeue whether a job still uses what is deleted (where squeue cannot be run, e.g. on a "
        "laptop; make sure yourself that no job of the selection is still queued or running)",
    )
    return p.parse_args(argv)


# ---------------------------------------------------------------------------
# Showing the record
# ---------------------------------------------------------------------------


class Sizes:
    """The sizes of the targets, measured once per run of the script (devel_data.measure() can take a while on a
    parallel file system, for a folder of many files) and kept by path."""

    def __init__(self):
        """Start with nothing measured: `cache` maps a path to its devel_data.Measure."""
        self.cache = {}

    def of(self, path: str) -> devel_data.Measure:
        """Return the size, file count and foreign entries of `path` (devel_data.measure()), measured on first use."""
        if path not in self.cache:
            self.cache[path] = devel_data.measure(path)
        return self.cache[path]

    def total(self, targets: list) -> tuple:
        """Return (bytes, files) of `targets`, a path inside another one of them counted once (with the outer one)."""
        folders = [t.path for t in targets if t.is_folder]
        size = files = 0
        for target in {t.path: t for t in targets}.values():
            if any(folder != target.path and devel_data.is_within(target.path, folder) for folder in folders):
                continue
            measured = self.of(target.path)
            size, files = size + measured.size, files + measured.files
        return size, files


def shown_path(path: str) -> str:
    """Return `path` relative to quda-laph-run/ if it is inside it (e.g. run_details/test.yaml), else as it is."""
    package = str(HERE)
    return os.path.relpath(path, package) if devel_data.is_within(path, package) else path


def describe(entry: devel_data.Entry) -> str:
    """Return the short description of a generation: its yaml, its jobs, how many of them were submitted."""
    submitted = len({item.job_id for item in entry.found})
    note = "" if entry.complete else "  (interrupted)"
    return f"{shown_path(entry.yaml) or '?'}  {len(entry.jobs())} job(s), {submitted} submitted{note}"


def label(entry: devel_data.Entry, entries: list) -> str:
    """Return the name a generation is shown with: its {timestamp}, or its full id if another one shares it."""
    shared = sum(1 for other in entries if other.timestamp == entry.timestamp) > 1
    return entry.generation if shared else entry.timestamp


def print_listing(live: list, sizes: Sizes) -> None:
    """Print one numbered line per live generation with its size, and the total."""
    print(f"Development runs recorded in {devel_data.ledger_path(HERE)}: {len(live)}")
    all_targets = []
    for number, entry in enumerate(live, start=1):
        targets = devel_data.pending_targets(entry)
        all_targets += targets
        size, files = sizes.total(targets)
        print(f"  [{number}] {label(entry, live)}  {describe(entry)}  "
              f"{devel_data.format_size(size)} in {files} file(s)")  # fmt: skip
        if entry.homefolder:
            print(f"      home folder {entry.homefolder}")
    size, files = sizes.total(all_targets)
    print(f"Total: {devel_data.format_size(size)} in {files} file(s)")


def print_entry_details(number: int, entry: devel_data.Entry, live: list, sizes: Sizes) -> None:
    """Print a generation with its roots (size, newest file, what is in them) and a summary of its other files."""
    print(f"\n[{number}] {label(entry, live)}  {describe(entry)}")
    if entry.homefolder:
        print(f"    home folder {entry.homefolder}")
    items = []
    for target in devel_data.pending_targets(entry):
        if target.kind != devel_data.KIND_ROOT:
            items.append(target)
            continue
        measured = sizes.of(target.path)
        if not measured.exists:
            print(f"    folder  {target.path}  (does not exist)")
            continue
        newest = datetime.fromtimestamp(measured.newest).strftime("%Y-%m-%d %H:%M") if measured.newest else "-"
        contents = ", ".join(measured.top[:8]) + (", ..." if len(measured.top) > 8 else "")
        print(f"    folder  {target.path}  {devel_data.format_size(measured.size)} in {measured.files} file(s), "
              f"newest {newest}, holds: {contents or '(empty)'}")  # fmt: skip
    if items:
        size, files = sizes.total(items)
        kinds = sorted({target.kind for target in items})
        print(f"    and {len(items)} file(s)/folder(s) of its own ({', '.join(kinds)}): "
              f"{devel_data.format_size(size)} in {files} file(s)")  # fmt: skip


def print_plan(plan: devel_data.DeletionPlan, entries: dict, sizes: Sizes, full: bool) -> None:
    """Print what the plan deletes (all paths if `full`, else the folders and a count per kind of file), what is
    already gone, unreachable, and kept (with the generations that keep it)."""
    to_delete = plan.of_action("delete")
    size, files = sizes.total([d.target for d in to_delete])
    print(f"\nTo delete: {len(to_delete)} path(s), {devel_data.format_size(size)} in {files} file(s)")
    by_kind = {}
    for decision in to_delete:
        target = decision.target
        if full or target.kind == devel_data.KIND_ROOT:
            measured = sizes.of(target.path)
            print(f"  {target.kind:<19} {devel_data.format_size(measured.size):>10} {measured.files:>8} file(s)  "
                  f"{target.path}")  # fmt: skip
        else:
            by_kind.setdefault(target.kind, []).append(target)
    for kind, targets in sorted(by_kind.items()):
        kind_size, kind_files = sizes.total(targets)
        print(f"  {kind:<19} {len(targets)} path(s), {devel_data.format_size(kind_size)} in {kind_files} file(s)")
    # "gone": not on disk - never written (e.g. the .out of a job that never ran) or deleted already (e.g. purged by
    # the scratch file system): only recorded as done.
    for action, title in (("gone", "Not on disk (never written, or deleted already): only recorded as done"),
                          ("unreachable", "Unreachable from here (file system not mounted?): nothing is done")):  # fmt: skip
        decisions = plan.of_action(action)
        if decisions:
            print(f"{title}: {len(decisions)}")
            for decision in decisions if full else decisions[:5]:
                print(f"  {decision.target.path}")
            if not full and len(decisions) > 5:
                print(f"  ... and {len(decisions) - 5} more")
    for decision in plan.of_action("kept"):
        users = ", ".join(entries[user].timestamp for user in decision.users)
        print(f"Kept: {decision.target.path} ({decision.reason}{': ' + users if users else ''})")
    for decision in plan.of_action("disowned"):
        print(f"Left alone, someone else's: {decision.target.path} ({decision.reason}; only recorded as done)")


# ---------------------------------------------------------------------------
# Asking
# ---------------------------------------------------------------------------


def ask(question: str) -> str:
    """Return the answer typed to `question`, in lower case without spaces ("" at the end of the input)."""
    try:
        return input(question).strip().lower()
    except EOFError:
        return ""


def select_interactively(live: list, sizes: Sizes) -> list:
    """Ask which generations to delete; return their ids ([] to delete nothing)."""
    answer = ask("\nDelete [a]ll of them, [s]elect them one by one, or [q]uit? ")
    if answer in ("a", "all"):
        return [entry.generation for entry in live]
    if answer not in ("s", "select"):
        return []
    selected = []
    for number, entry in enumerate(live, start=1):
        print_entry_details(number, entry, live, sizes)
        reply = ask("Delete this run? [y/N/q] ")
        if reply == "q":
            return []
        if reply == "y":
            selected.append(entry.generation)
    return selected


def select_by_options(args, live: list) -> list:
    """Return the ids of the generations the options --all, --timestamp and --yaml select (their union); exit with
    a message if a --timestamp or --yaml selects none."""
    if args.all:
        return [entry.generation for entry in live]
    selected = set()
    for timestamp in args.timestamp:
        found = [entry.generation for entry in live if entry.timestamp == timestamp]
        if not found:
            known = ", ".join(sorted({entry.timestamp for entry in live})) or "none"
            sys.exit(f"--timestamp {timestamp}: no development run with this timestamp is recorded (recorded: {known})")
        selected.update(found)
    for yaml_path in args.yaml:
        found = [entry.generation for entry in live if entry.yaml == devel_data.real(yaml_path)]
        if not found:
            sys.exit(f"--yaml {yaml_path}: no development run of this yaml is recorded")
        selected.update(found)
    return [entry.generation for entry in live if entry.generation in selected]


# ---------------------------------------------------------------------------
# The queue
# ---------------------------------------------------------------------------


def queue_problems(plan: devel_data.DeletionPlan, paths: list) -> list:
    """Return the problems that forbid deleting `paths` now: conflicting jobs in the queue, or squeue failing."""
    try:
        jobs = devel_data.queued_jobs()
    except devel_data.QueueCheckError as err:
        return [f"cannot check the queue ({err}); run this on a login node, or pass --no-queue-check"]
    return devel_data.queue_conflicts(jobs, plan.job_ids, paths)


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------


def load(sizes: Sizes) -> tuple:
    """Read the ledger and find the files of the submitted jobs; return (entries, live entries in ledger order)."""
    records, warnings = devel_data.read_records(HERE)
    for warning in warnings:
        print(f"Warning: {warning}", file=sys.stderr)
    entries = devel_data.read_entries(records)
    devel_data.discover_submissions(entries, HERE)
    return entries, [entry for entry in entries.values() if devel_data.is_live(entry)]


def decided(plan: devel_data.DeletionPlan) -> set:
    """Return the (path, action) of every decision of a plan: what a re-read of the ledger must reproduce."""
    return {(decision.target.path, decision.action) for decision in plan.decisions}


def main(argv=None) -> int:
    """List the development runs, select some, show what goes, ask, delete; return the exit status.

    0: nothing to do, or everything selected was handled; 1: refused, aborted, or a path could not be deleted.
    """
    args = parse_args(argv)
    selecting = args.all or args.timestamp or args.yaml
    if args.yes and not selecting:
        print("--yes needs a selection: --all, --timestamp or --yaml", file=sys.stderr)
        return 1

    sizes = Sizes()
    entries, live = load(sizes)
    if not live:
        print(f"Nothing to clean up: no development run with data left is recorded in {devel_data.ledger_path(HERE)}")
        return 0
    print_listing(live, sizes)
    if args.list:
        return 0

    selected = select_by_options(args, live) if selecting else select_interactively(live, sizes)
    if not selected:
        print("Nothing selected - nothing deleted.")
        return 0 if selecting else 1
    plan = devel_data.plan_deletion(entries, selected)
    # Interactive: offer to add the generations that keep folders of the selection, until none is left (adding one
    # may keep another folder of its own).
    while not selecting and plan.kept_users():
        users = plan.kept_users()
        print(f"\n{len(plan.of_action('kept'))} folder(s) are kept because other runs still use them: "
              f"{', '.join(entries[user].timestamp for user in users)}")  # fmt: skip
        if ask("Add those runs to the selection? [y/N] ") != "y":
            break
        selected = selected + users
        plan = devel_data.plan_deletion(entries, selected)
    print_plan(plan, entries, sizes, full=args.dry_run)

    to_delete = plan.of_action("delete")
    if not to_delete and not plan.of_action("gone") and not plan.of_action("disowned"):
        print("\nNothing to delete.")
        return 0
    problems = [] if args.no_queue_check else queue_problems(plan, [d.target.path for d in to_delete])
    if problems:
        print("\nRefused - the queue does not allow it now:", file=sys.stderr)
        for problem in problems:
            print(f"  {problem}", file=sys.stderr)
        return 1
    if args.dry_run:
        print("\nDry run: nothing deleted.")
        return 0
    if not args.yes and ask("\nContinue? [y/N] ") != "y":
        print("Aborted.")
        return 1

    # Under the lock of the ledger: no generation records a folder while it is being deleted. The ledger is read
    # again, and the plan made again: if it changed since it was shown (a new run of generate_jobs.py now uses one of
    # the folders, say), nothing is deleted.
    with devel_data.ledger_lock(HERE, wait_message="Waiting for the lock of devel_data/ (generate_jobs.py or "
                                                   "another clean_devel_data.py is writing it) ..."):  # fmt: skip
        entries, _ = load(sizes)
        again = devel_data.plan_deletion(entries, selected)
        if decided(again) != decided(plan):
            print("The record changed since it was shown (a run of generate_jobs.py meanwhile?) - nothing deleted. "
                  "Run this script again.", file=sys.stderr)  # fmt: skip
            return 1
        result = devel_data.execute(
            again,
            entries,
            HERE,
            measures=sizes.cache,
            recheck_queue=None if args.no_queue_check else (lambda paths: queue_problems(again, paths)),
            command=" ".join(shlex.quote(word) for word in ["clean_devel_data.py", *(argv or sys.argv[1:])]),
        )
    print(f"\nDeleted {result.deleted} path(s); {result.gone} not on disk, {result.unreachable} unreachable, "
          f"{result.refused} refused, {result.failed} failed. Deletion log: {result.log_path}")  # fmt: skip
    if result.stopped:
        print(f"Stopped before deleting the data: {result.stopped} (see the deletion log).", file=sys.stderr)
    return 1 if (result.refused or result.failed or result.stopped) else 0


if __name__ == "__main__":
    sys.exit(main())

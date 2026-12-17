#!/usr/bin/env python3
# /// script
# requires-python = ">=3.9"
# dependencies = [
#     "pyyaml",
#     "jinja2",
# ]
# ///
"""Generate quda_laph SLURM job scripts + XML input from a run_details/*.yaml file.

Usage (with fyn - a community fork of uv that reads the PEP 723 "script" block above and installs
pyyaml and jinja2 into a cached, isolated environment for you, so no venv/pip step is needed;
install fyn itself once with `python3 -m pip install --user fyn`):
    fyn run generate_jobs.py [--yaml run_details/my_run.yaml] [--overwrite] [--dry-run]
                              [--cfg N | --cfg-range MIN MAX STEP]
                              [--variant develop|ccmake_compat]

Usage (plain python3, if pyyaml and jinja2 are already importable):
    ./generate_jobs.py [--yaml run_details/my_run.yaml] [--overwrite] [--dry-run]
                        [--cfg N | --cfg-range MIN MAX STEP]
                        [--variant develop|ccmake_compat]

Reads a yaml file describing an ensemble, cluster/account info, a config-number selection
(paths.cfg or paths.cfg_range, or overridden with --cfg/--cfg-range), and a batch of job
templates (any mix of perams, gen_perams, checks and merge). For every (config number, job
template) pair it writes 3 files, each rendered from a Jinja template in jinja_templates/ (see
scripts/render.py): the quda_laph input XML, the SLURM job script, and a submit script that makes
the shared run directory (paths.output_dir/cfg<NNNN>), submits the job script from there and
starts the job's run log. The jobs are automatically pointed at this repo's own quda-laph-build
install and adapted to whichever quda_laph branch is built (detected by probing the installed
binary; pass --variant to assert it yourself if a private fork's binary doesn't match either
known signature - see wiki/Build-variant-detection.md). Use run_jobs.py to submit an entire batch
at once.

Each file is written ONCE, where the yaml's paths.input_xml_file, paths.slurm_job_file and
paths.submit_script_file say - by default under paths.homefolder, in the layout of
scripts/path_policy.py:PRODUCTION_LAYOUT (input_xml/<ensemble>/cfg<cfg>_<job>_timestamp<timestamp>_input_xml.xml,
...). jobs/<name>_timestamp<timestamp>/ then holds symbolic links to them under their usual names
(in_params_<type>_cfg<NNNN>.xml, in_job_<name>.sh, submit_job.sh), so that
`bash jobs/<name>_timestamp<timestamp>/submit_job.sh` submits the job.

<timestamp> is the {timestamp} of this run of the script (YYYYMMDD_HHMMSS, below). It is in the default paths of the
job files (input XML, scripts, SLURM's .out, quda_laph's .log) and in the name of the jobs/ folder, so that every
run of this script writes files of its own: generating the jobs of a config again - e.g. to add source times to a
perambulator - never overwrites the input XML, the scripts or the logs of an earlier run, which stay as the record
of what that run computed and when. The data the jobs write has no timestamp in its default paths: it is the same
whichever run computed it. run_jobs.py submits the newest generation of each job unless told otherwise
(--timestamp).

The placeholders of the yaml's paths ({cfg}, {date}, {timestamp}, {homefolder}, {job}, ...) are
filled in here, with the moment this script started for {date}/{timestamp}. Before any job file is
written, the script checks that every absolute gauge configuration exists and that no two jobs
share a job file, and creates paths.output_dir, the folders of the job files and the folder of
every absolute path a job writes to (quda_laph does not create folders itself) - see
scripts/path_policy.py and wiki/The-run_details-yaml.md.

The perambulator tasks compute the full set unless the yaml's top-level testing_mode is true, which allows subsets
(and is refused in production mode); the script prints the mode and warns when it is on - see
wiki/The-run_details-yaml.md#testing-mode.

The SMEAR_QUARK_FIELD task of every perams and gen_perams job also saves the LapH eigenvalues into the job's
laph_eigenvalues_file_name (by default the production-layout path), if the installed quda_laph can (commit 54bb727 or
later, probed from the binary). An older build gets a warning and jobs without it; in production it is refused - see
wiki/Build-variant-detection.md#the-eigenvalue-probe.

The gen_perams tasks project the generalized perambulators onto the momenta of the inserted current, all n with
n^2 <= insertion_momentum_squared_max (required in production), if the installed quda_laph can (commit 5bec64d or
later, probed from the binary). The script prints q^2max and the number of momenta; an older build is refused for a
task with q^2max > 0 and in production, and otherwise gets a warning - see
wiki/Build-variant-detection.md#the-momentum-probe.

An action with exponential_clover: true needs a quda_laph built against a QUDA with the exponentiated clover term.
A build against one without it (quda_laph commit 94c6c4f or later, e.g. with upstream QUDA, probed from the binary)
would stop every perams and gen_perams job at the start of its perambulator task, so such jobs are refused - see
wiki/Build-variant-detection.md#the-exponential-clover-probe.

Jobs need a quda_laph that writes its output in HDF5 (commit 3710ed8 or later of the fork, 5deb7e3 or later for
gen_perams jobs, probed from the binary); a build that writes binary files is refused - see
wiki/Build-variant-detection.md#hdf5-output. quda_laph writes the HDF5 files where the yaml says: the smeared gauge
field, the eigenvectors, the eigenvalues, one perambulator file per source time and one generalized-perambulator file
per (source, sink) pair, named after the stubs of the yaml (scripts/path_policy.py:h5_file_name()). The SLURM script
of every perams and gen_perams job ends by checking those files (that each exists, has the expected layout, and is
complete). Which files each job writes - its manifest - is decided here (scripts/h5_manifest.py) and written into the
script; the script prints how much HDF5 data the batch will write, and warns when two jobs would write the same
(generalized) perambulator file - see wiki/HDF5-files.md. The manifest of a production job also names quda-laph-run/
production_data.csv, where the check records every HDF5 file of the job once all of them are in order
(scripts/production_data.py, wiki/HDF5-files.md#the-record-of-production-files). The yaml keys of the earlier HDF5
conversion are refused (paths.h5_*_file, h5_conversion) or ignored with a warning (the file numbers of the file
lists, cluster.h5_tasks_per_node).

A development run (paths.production false, not --dry-run) also records what it will produce in
devel_data/devel_data.log - the folders it creates, before it creates them, its job files and its folders in jobs/ -
so that clean_devel_data.py can show that data and delete it later (scripts/devel_data.py, wiki/Devel-data.md).
Production runs record nothing. The record never stops a generation: if it cannot be written, a warning says so.
"""

import argparse
import getpass
import os
import shlex
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
# A problem of the yaml found here (not by schema.validate_config()) stops the script through schema._fail(), the
# exit of every yaml check: one line "<yaml>: <message>" on stderr and exit status 1, the same for all of them.
from scripts import devel_data, h5_manifest, path_policy, production_data, render, repo_paths, schema

HERE = Path(__file__).resolve().parent


def parse_args():
    """Return the options of the command line (sys.argv[1:]) as an argparse.Namespace.

    Each option has its default when not given: args.yaml, args.cfg, args.cfg_range and args.variant are None
    (main() then uses the only yaml of run_details/, the yaml's own config numbers, and the schema variant detected
    from the installed quda_laph), args.overwrite and args.dry_run False. A bad option makes argparse print the
    usage and exit with status 2.
    """
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--yaml", type=Path, help="path to a run_details/*.yaml file")
    p.add_argument(
        "--overwrite",
        action="store_true",
        help="overwrite existing job files and jobs/ folders without prompting",
    )
    p.add_argument(
        "--dry-run",
        action="store_true",
        help=(
            "validate, render and report (incl. the files that would be written and the folders that would be "
            "created), but don't write anything"
        ),
    )
    p.add_argument("--cfg", type=int, default=None, help="override paths.cfg/cfg_range with a single config number")
    p.add_argument(
        "--cfg-range",
        type=int,
        nargs=3,
        default=None,
        metavar=("MIN", "MAX", "STEP"),
        help="override paths.cfg/cfg_range with range(MIN, MAX, STEP) - MAX is exclusive",
    )
    p.add_argument(
        "--variant",
        choices=["develop", "ccmake_compat"],
        default=None,
        help=(
            "assert the quda_laph schema variant instead of auto-detecting it from the "
            "installed binary - use this if a private fork's binary doesn't match either "
            "known signature exactly (e.g. local patches that touch one of the probed tags "
            "without changing which tasks are registered). Bypasses the safety check the "
            "auto-detection provides, so you're responsible for confirming this matches your "
            "build's actual task registration and XML tag placement."
        ),
    )
    return p.parse_args()


# The job files whose existence means that a job was generated (or even run) before, in the order the overwrite
# prompt lists them: the three files this script writes, and the .out and .log of an earlier run of the job, which
# its next run overwrites. Keys of path_policy.ResolvedJob.job_files.
PREVIOUS_RUN_FILES = ("input_xml_file", "slurm_job_file", "submit_script_file", "slurm_out_file", "quda_laph_log_file")


def existing_job_files(resolved_job, job_dir: Path) -> list:
    """Return the files of one job that exist already: its job folder `job_dir` and any of PREVIOUS_RUN_FILES.

    `job_dir` is the job's folder of THIS run, jobs/<name>_timestamp<timestamp>/. With the default job-file paths,
    which hold the same {timestamp}, nothing is found unless the script ran twice within the same second: the
    files of earlier runs have other names. Something is found when the yaml gives job-file paths without
    {timestamp} (allowed outside production): then a new run would overwrite the files of an earlier one, which is
    what the question of confirm_overwrite() is for.

    os.path.lexists() also counts a symbolic link whose target is gone (e.g. a link in the job folder after its file
    was deleted), which a plain exists() would miss.
    """
    candidates = [job_dir] + [Path(resolved_job.job_files[key]) for key in PREVIOUS_RUN_FILES]
    return [path for path in candidates if os.path.lexists(path)]


def confirm_overwrite(existing: list) -> None:
    """Ask once whether to overwrite the files of jobs generated before (`existing`); exit unless the answer is y.

    The question says what overwriting means: the input XML and scripts are written in place (no copy is taken at
    submission), so a job of these that still waits in the queue would start with the new input XML, and the next
    run of a job overwrites the .out and .log of the last one.
    """
    print(f"Found {len(existing)} file(s) of jobs that were generated (or run) before:")
    for path in existing:
        print(f"  - {path}")
    print(
        "Overwriting replaces their input XML and scripts in place: a job that is still waiting in the queue would "
        "start with the new input XML. Running a job again overwrites its .out and .log."
    )
    reply = input("Overwrite them and continue? [y/N] ")
    if reply.strip().lower() != "y":
        print(
            "Aborting. Remove them, re-run with --overwrite, or change the job files' paths (e.g. add {timestamp}, as "
            "their defaults do) or the job names.",
            file=sys.stderr,
        )
        sys.exit(1)


def warn_if_other_user(config: dict) -> None:
    """Warn on stderr if cluster.userid, used in a path, is not the user running this script.

    A copied yaml with someone else's user id would otherwise create folders (and later write data) in that
    user's part of the project's scratch space - which the project group can often write to. Only a warning: a
    shared or service account may be intended. Nothing is said when no path uses {userid}.
    """
    if "userid" not in path_policy.placeholders_used(config):
        return
    try:
        # getpass.getuser() reads $LOGNAME/$USER (or the password database): the login name on the cluster.
        login = getpass.getuser()
    except Exception:  # noqa: BLE001 - no login name to compare with (unusual environment): nothing to say
        return
    userid = config["cluster"]["userid"]
    if userid != login:
        print(
            f"Warning: cluster.userid is {userid!r}, but you are logged in as {login!r} - the paths built from "
            "{userid} point into another user's folder.",
            file=sys.stderr,
        )


def eigenvalue_support(config: dict, yaml_path: Path, quda_exec: Path) -> bool:
    """Decide whether the jobs write the LapH eigenvalues (<LaphEigenvaluesFileName>); return True if they do.

    Since quda_laph commit 54bb727, the SMEAR_QUARK_FIELD task of perams and gen_perams jobs writes the eigenvalues of
    the Laplacian into one file, the job's laph_eigenvalues_file_name (its production-layout default when the key is
    left out), which the job's HDF5 check then looks at too. Older builds - and both upstream branches - ignore the
    tag without a word and never write the file. (Every build that require_task_supported() accepts writes HDF5, and
    is newer than 54bb727, so the refusal and the warning below only concern builds that are refused anyway; they go
    with the support of the upstream branches.) So the installed binary is probed (repo_paths.
    supports_laph_eigenvalues(), whatever --variant says), and:
      - no perams or gen_perams job in the yaml: nothing writes eigenvalues; False, without a message;
      - the build reads the tag: a line saying so; True (the tag goes into the XML, a unit into the manifest);
      - it does not, with paths.production true: refused (exit), since every production data set must have its
        eigenvalues, just as it must have its HDF5 files;
      - it does not, otherwise: a warning on stderr; False, so the tag and the eigenvalue HDF5 unit are left out and
        everything else works as with that build before.
    """
    if not any(job["type"] in schema.EIGENSOLVER_JOB_TYPES for job in config["jobs"]):
        return False
    if repo_paths.supports_laph_eigenvalues(quda_exec):
        print("LapH eigenvalues: saved by the perams/gen_perams jobs (this quda_laph build reads "
              "<LaphEigenvaluesFileName>)")  # fmt: skip
        return True
    if config["paths"]["production"]:
        schema._fail(
            yaml_path,
            "paths.production is true, but this quda_laph build cannot save the LapH eigenvalues "
            f"(<LaphEigenvaluesFileName> is not in {quda_exec}): production jobs must save them. Rebuild quda_laph "
            "from commit 54bb727 or later of the gen-peramb branch of https://github.com/Tag-E/quda_laph - see "
            "wiki/Build-variant-detection.md#the-eigenvalue-probe",
        )
    print(
        "Warning: this quda_laph build cannot save the LapH eigenvalues (no <LaphEigenvaluesFileName>; quda_laph "
        "commit 54bb727 or later needed) - the jobs are generated without it, and their HDF5 check expects no "
        "eigenvalue file.",
        file=sys.stderr,
    )
    return False


def momentum_support(config: dict, yaml_path: Path, quda_exec: Path) -> None:
    """Check that the installed quda_laph computes the momenta the gen_perams tasks ask for; print them.

    Since quda_laph commit 5bec64d, LAPH_GENER_PERAMBULATORS projects the generalized perambulators onto the momenta
    of the inserted current: all integer n with n^2 <= q^2max, the task's insertion_momentum_squared_max
    (<InsertionMomentumSquaredMax>, 0 when left out). Older builds of the task ignore the tag without a word and
    compute zero momentum only. So the installed binary is probed (repo_paths.supports_insertion_momenta(), whatever
    --variant says), and:
      - no gen_perams job in the yaml: nothing to check, no message;
      - the build reads the tag: one line with q^2max and the number of momenta N_q of the tasks (the files grow by
        N_q);
      - it does not, with paths.production true: refused (exit) - production requires the key (scripts/schema.py),
        and its files must carry the momenta in their header;
      - it does not, and a task asks for q^2max > 0: refused, since the build would silently write zero momentum only
        (and the job's HDF5 check would then find files with other shapes);
      - it does not, otherwise: a warning on stderr; the jobs compute zero momentum only, as asked (a tag with 0 is
        ignored by such a build, with the same result).
    Called after repo_paths.require_task_supported(), so a build without the task at all is refused by that first,
    with the clearer message.
    """
    gen_tasks = [
        (f"jobs[{index}].gen_perambulator_tasks[{j}]", task)
        for index, job in enumerate(config["jobs"])
        if job["type"] == "gen_perams"
        for j, task in enumerate(job["gen_perambulator_tasks"])
    ]
    if not gen_tasks:
        return
    # q^2max of each task (0 when left out, see schema.insertion_momentum_squared_max()).
    values = [(where, schema.insertion_momentum_squared_max(task["computation_set"])) for where, task in gen_tasks]
    if repo_paths.supports_insertion_momenta(quda_exec):
        # One entry per distinct value, e.g. "q^2max = 6 (81 momenta)": the files grow by the number of momenta.
        summary = ", ".join(
            f"q^2max = {value} ({len(h5_manifest.insertion_momentum_list(value))} momenta)"
            for value in sorted({value for _, value in values})
        )
        print(f"Momenta of the current (gen_perams): {summary} (this quda_laph build reads "
              "<InsertionMomentumSquaredMax>)")  # fmt: skip
        return
    hint = (
        f"(<InsertionMomentumSquaredMax> is not in {quda_exec}). Rebuild quda_laph from commit 5bec64d or later of "
        "the gen-peramb branch of https://github.com/Tag-E/quda_laph - see "
        "wiki/Build-variant-detection.md#the-momentum-probe"
    )
    if config["paths"]["production"]:
        schema._fail(
            yaml_path,
            "paths.production is true, but this quda_laph build cannot project the generalized perambulators onto "
            f"the momenta of the current {hint}",
        )
    for where, value in values:
        if value > 0:
            schema._fail(
                yaml_path,
                f"{where}.computation_set.insertion_momentum_squared_max is {value}, but this quda_laph build ignores "
                f"it and would compute zero momentum only {hint}",
            )
    print(
        "Warning: this quda_laph build cannot project the generalized perambulators onto momenta (no "
        "<InsertionMomentumSquaredMax>; quda_laph commit 5bec64d or later needed) - the gen_perams jobs compute zero "
        "momentum only, as their yaml asks.",
        file=sys.stderr,
    )


def exponential_clover_support(config: dict, yaml_path: Path, quda_exec: Path) -> None:
    """Refuse the perambulator jobs of an exponential-clover action if the installed quda_laph cannot run them.

    ensemble.action.exponential_clover: true writes <ExponentialClover/> into the action of every task, which asks QUDA
    for the exponentiated clover term (its field clover_exponential of QudaInvertParam). Only a QUDA that implements
    the term has that field, and upstream QUDA - what build-quda.sh builds by default - does not. Since quda_laph commit
    94c6c4f, quda_laph builds against such a QUDA too, and then stops every perambulator task (perams, gen_perams)
    whose action asks for the term, when the task sets up its solver: after the job's wait in the queue and its
    smearing tasks. So the installed binary is probed (repo_paths.refuses_exponential_clover(), whatever --variant
    says), and:
      - exponential_clover false or left out, or no perams or gen_perams job in the yaml: nothing to check, no
        message (checks and merge jobs only read the headers of existing files, which such a build still can);
      - the build has the term (or is older than 94c6c4f, see repo_paths.EXPONENTIAL_CLOVER_REFUSAL): one line
        saying the action uses the exponentiated term;
      - it refuses the term: refused (exit), in production and in testing alike, since the jobs could only fail.
    """
    if not config["ensemble"]["action"].get("exponential_clover", False):
        return
    if not any(job["type"] in schema.EIGENSOLVER_JOB_TYPES for job in config["jobs"]):
        return
    if repo_paths.refuses_exponential_clover(quda_exec):
        schema._fail(
            yaml_path,
            "ensemble.action.exponential_clover is true, but this quda_laph build uses a QUDA without the "
            f"exponentiated clover term ('{repo_paths.EXPONENTIAL_CLOVER_REFUSAL}' is in {quda_exec}): its perams "
            "and gen_perams jobs would stop when their perambulator task starts. Build QUDA from a version that has "
            "the term (the field clover_exponential of QudaInvertParam), then rebuild quda_laph against it - see "
            "wiki/Build-variant-detection.md#the-exponential-clover-probe",
        )
    print("Clover term: exponentiated (ensemble.action.exponential_clover; this quda_laph build does not refuse "
          "<ExponentialClover/>)")  # fmt: skip


def warn_testing_mode() -> None:
    """Print a warning to stderr that the yaml's testing_mode is on, so that it cannot go unnoticed.

    With testing_mode true, every perambulator task gets <TestingMode>true</TestingMode>, which lets quda_laph compute
    the subsets the yaml selects (source LapH eigenvectors; for gen_perams also insertion times and inserted Dirac
    matrices). Their output files may then hold less than the full set - fine for a test run, wrong for production
    data. quda_laph prints a similar banner into the job's log.
    """
    print(
        "Warning: testing_mode is true - the perams and gen_perams tasks may compute subsets (of the source LapH "
        "eigenvectors, insertion times and Dirac matrices), so their output files may not hold the full set. Do not "
        "use them as production data.",
        file=sys.stderr,
    )


@dataclass
class GeneratedFile:
    """One file generate_jobs.py writes for a job.

    path        where it is written: its job-file path of the yaml (e.g. paths.input_xml_file, filled in)
    text        its content, rendered from a Jinja template
    executable  whether to make it executable (the two scripts)
    link_name   the name of the symbolic link to it in the job's folder jobs/<name>_timestamp<timestamp>/ (the name
                the file had in jobs/<name>/ before the job files got their own paths, so that
                `bash jobs/<folder>/submit_job.sh` works as it always did)
    """

    path: Path
    text: str
    executable: bool
    link_name: str


def render_job_files(resolved, name, job_folder, variant, repo_root, quda_exec, run_dir, yaml_path, generated_at,
                     manifest, write_eigenvalues) -> list:  # fmt: skip
    """Render the 3 files of one job and return them as GeneratedFile objects, without writing anything.

    `resolved` is path_policy.resolve_job()'s result for this job: every file is rendered from its filled-in config
    and job (so no template ever sees an unfilled placeholder), and goes to its filled-in job-file path. `name` is
    the job's resolved name (e.g. "perams_cfg2000") and `job_folder` the name of its folder in jobs/ for this run
    (schema.job_folder_name(), e.g. "perams_cfg2000_timestamp20261203_101010"), which the SLURM script names in its
    header and in the work directory of its HDF5 check. The submit script creates the relative folders inside
    the run directory `run_dir`. `generated_at` is recorded in the run log. `manifest` is the manifest of the job's
    HDF5 files (h5_manifest.build_manifest()), or None: with one, the SLURM script checks those files after
    quda_laph. `write_eigenvalues` is eigenvalue_support()'s answer: whether the input XML asks quda_laph to
    save the LapH eigenvalues (the manifest was built with the same value).
    """
    config, job, cfg = resolved.config, resolved.job, resolved.cfg
    job_files = resolved.job_files
    return [
        # The quda_laph input XML (jinja_templates/input_file.xml.jinja). The template picks the tasks from the
        # job's type and adapts tag placement to the build's variant; render_input_xml() also prints any warning
        # about options this build ignores.
        GeneratedFile(
            path=Path(job_files["input_xml_file"]),
            text=render.render_input_xml(config, job, cfg, variant, write_eigenvalues=write_eigenvalues),
            executable=False,
            link_name=schema.xml_filename(job, cfg),
        ),
        # The SLURM job script (jinja_templates/slurm_job.sh.jinja). Executable, like any shell script, though
        # sbatch would not need that.
        GeneratedFile(
            path=Path(job_files["slurm_job_file"]),
            text=render.render_slurm_script(
                job,
                config["cluster"],
                name,
                cfg,
                variant,
                repo_root,
                quda_exec,
                run_dir,
                yaml_path,
                job_files=job_files,
                run_package_dir=HERE,
                h5_manifest=manifest,
                job_folder=job_folder,
            ),
            executable=True,
            link_name=schema.sh_filename(name),
        ),
        # The submit script, which makes the run directory, submits the SLURM job script and starts the run log
        # (jinja_templates/submit_job.sh.jinja). Executable, so that it can also be started as ./submit_job.sh.
        GeneratedFile(
            path=Path(job_files["submit_script_file"]),
            text=render.render_submit_script(
                resolved=resolved,
                name=name,
                cluster=config["cluster"],
                yaml_path=yaml_path,
                generated_at=generated_at,
                run_dir=run_dir,
                run_package_dir=HERE,
                job_folder=job_folder,
            ),
            executable=True,
            link_name="submit_job.sh",
        ),
    ]


def write_job_files(job_dir: Path, files: list) -> None:
    """Write the files of one job at their paths, then link each of them from `job_dir`.

    `job_dir` is the job's folder of this run, jobs/<name>_timestamp<timestamp>/ (schema.job_folder_name()); the
    folders of earlier runs, and the jobs/<name>/ folders of the time before the timestamp, are left as they are.
    The files are written once, where the yaml says; the job folder only holds symbolic links to them, so nothing
    exists twice. Their folders exist already (path_policy.directories_to_create()).

    A link left in place by an earlier generation is never written through: write_text() on a link would change
    whatever file it points to, which may be the file of another layout. So a link found at a file's own path is
    removed first, and every entry already in the job folder (possible only when the script ran twice within the
    same second, or the yaml puts a job file there) is replaced by the new link.
    """
    for generated in files:
        if generated.path.is_symlink():
            generated.path.unlink()
        generated.path.write_text(generated.text)
        if generated.executable:
            os.chmod(generated.path, 0o755)  # rwxr-xr-x
    job_dir.mkdir(parents=True, exist_ok=True)
    for generated in files:
        link = job_dir / generated.link_name
        # The yaml may put a job file into the job folder itself: the file is then its own entry there.
        if os.path.abspath(link) == os.path.abspath(generated.path):
            continue
        if os.path.lexists(link):  # also true for a link whose target no longer exists
            link.unlink()
        # symlink_to() makes `link` a symbolic link pointing at the given (absolute) path.
        link.symlink_to(generated.path)


def record_devel_data(config, yaml_path: Path, timestamp: str, resolved: list, job_folders: dict, jobs_root: Path,
                      manifests: dict, to_create: list):  # fmt: skip
    """Record a development run in devel_data/devel_data.log; return its devel_data.GenerationPlan, or None.

    Called only with paths.production false, after every check and before any folder is created: the record names
    the folders that do not exist yet (devel_data.plan_generation() finds them with walk_up()), which can no longer be
    told from older ones once they are created. `resolved` holds (cfg, job, name, path_policy.ResolvedJob) per job,
    `job_folders` the name of each job's folder in jobs/ for this run, `manifests` each job's HDF5 manifest (or None),
    and `to_create` path_policy.directories_to_create()'s folders. The ledger is locked while the folders are worked
    out and the records appended (devel_data.ledger_lock()), so that clean_devel_data.py never deletes a folder this
    run is about to use.

    The record must never stop a generation: if it cannot be made (e.g. quda-laph-run/ is not writable), a warning
    says that clean_devel_data.py will not know of this run, and None is returned. The warnings of the plan (paths
    that are not recorded, e.g. inside a production home folder) go to stderr.
    """
    jobs = []
    for cfg, _, name, resolved_job in resolved:
        # The run directory and the work folder of the HDF5 check as the generated scripts hold them: resolved
        # (render.render_slurm_script()).
        run_dir = (resolved_job.output_dir / schema.run_dir_name(cfg)).resolve()
        folder = job_folders[name]
        jobs.append(devel_data.job_paths(resolved_job, run_dir, folder, jobs_root / folder, manifests[name],
                                         render.h5_work_dir(run_dir, folder)))  # fmt: skip
    # This yaml's production home folder (the layout's /p/scratch/{account}/{userid}/production, spelled out): recorded
    # with the run, so that the cleanup keeps away from it even if the layout changes later.
    production_home = path_policy.substitute(
        path_policy.PRODUCTION_LAYOUT["homefolder"], path_policy.placeholder_values(config)
    )
    try:
        with devel_data.ledger_lock(HERE, wait_message="Waiting for clean_devel_data.py to finish (it holds the lock "
                                                       "of devel_data/) ..."):  # fmt: skip
            plan = devel_data.plan_generation(
                run_package_dir=HERE,
                timestamp=timestamp,
                yaml_path=yaml_path,
                homefolder=resolved[0][3].config["paths"]["homefolder"],
                production_home=production_home,
                folders_to_create=to_create,
                jobs=jobs,
            )
            devel_data.append_records(HERE, plan.records)
    except Exception as err:  # noqa: BLE001 - whatever goes wrong with the record, the jobs are still generated
        print(
            f"Warning: this development run could not be recorded in {devel_data.ledger_path(HERE)} ({err}): "
            "clean_devel_data.py will not know of its files.",
            file=sys.stderr,
        )
        return None
    for warning in plan.warnings:
        print(warning, file=sys.stderr)
    print(f"Devel data: recorded in {devel_data.ledger_path(HERE)} (clean up with clean_devel_data.py)")
    return plan


def complete_devel_data(plan) -> None:
    """Close the record of a development run once all its files are written (devel_data.complete_record()).

    A record without it shows as interrupted in clean_devel_data.py. Like record_devel_data(), only warns on failure.
    """
    try:
        with devel_data.ledger_lock(HERE):
            devel_data.append_records(HERE, [devel_data.complete_record(plan)])
    except Exception as err:  # noqa: BLE001 - the jobs are generated already; the record only misses its last line
        print(f"Warning: could not complete the record in {devel_data.ledger_path(HERE)} ({err})", file=sys.stderr)


def main():
    """Generate the input XML, the SLURM job script and the submit script of every job of the yaml, for every config.

    In order: find the installed quda_laph and its schema variant; load and validate the yaml; fill in the paths of
    every (config number, job) pair, with one generation time for the whole batch; build the HDF5 manifests; check
    everything that can be checked before writing (the build supports each job type, no two jobs share a job file,
    the gauge configurations exist, existing files may be overwritten; a warning for HDF5 files that two jobs
    write); render every file into
    memory; record a development run (paths.production false) in devel_data/devel_data.log; then create the
    folders, write the files, link them from jobs/<name>_timestamp<timestamp>/, close the record, and print how to
    submit the jobs. A dry run stops before recording, creating or writing anything. Every refusal prints its reason
    on stderr and exits with status 1 (the yaml's problems through schema._fail(), the one exit of every yaml
    check, which names the yaml; the quda_laph build's through scripts/repo_paths.py).
    """
    # The moment of generation, which fills every {date} and {timestamp} of the yaml's paths. Taken once, first
    # thing, so that every job of the batch gets the same value.
    generated_at = datetime.now()
    args = parse_args()

    repo_root = repo_paths.find_repo_root()
    quda_exec = repo_paths.require_quda_laph_built(repo_root)
    if args.variant:
        variant = args.variant
        print(f"Using quda_laph schema variant override: {variant} (--variant, auto-detection skipped)")
    else:
        variant = repo_paths.detect_schema_variant(quda_exec)
        note = "" if variant == "develop" else " (checks/merge jobs not available on this build)"
        print(f"Detected quda_laph build: {variant}{note}")
    print(f"Using quda_laph executable: {quda_exec}")

    yaml_path = schema.resolve_yaml_path(args.yaml, HERE / "run_details")
    config = schema.load_yaml(yaml_path)
    schema.validate_config(config, yaml_path)
    schema.warn_obsolete_keys(config)
    print(f"Loaded {yaml_path}")

    cli_cfg_range = tuple(args.cfg_range) if args.cfg_range else None
    cfg_list = schema.resolve_cfg_list(config, yaml_path, args.cfg, cli_cfg_range)

    clock = path_policy.clock_values(generated_at)
    production = "on" if config["paths"]["production"] else "off"
    print(f"Generation time: {{date}} = {clock['date']}, {{timestamp}} = {clock['timestamp']}")
    print(f"Production mode: {production}")
    # The top-level testing_mode (default off, never on together with production: validate_config() refuses that).
    testing = schema.testing_mode(config)
    print(f"Testing mode: {'on' if testing else 'off'}")
    if testing:
        warn_testing_mode()
    # Whether the build supports a job depends only on the job's type, not on the config number, so each distinct
    # type is checked once, in template order (dict.fromkeys de-duplicates while keeping the order). It comes first
    # among the probes, so that a build that writes binary files, which can run none of the jobs, gets that message
    # (repo_paths.writes_hdf5()) rather than one of the probes below.
    for job_type in dict.fromkeys(job["type"] for job in config["jobs"]):
        repo_paths.require_task_supported(variant, job_type, quda_exec)
    # Whether some job's HDF5 files are checked at its end (perams and gen_perams jobs).
    checking = any(job["type"] in path_policy.H5_CHECKED_JOB_TYPES for job in config["jobs"])
    # Whether the jobs save the LapH eigenvalues: only with a quda_laph build that reads <LaphEigenvaluesFileName>
    # (refused in production without one). The same answer goes into every input XML and every manifest below.
    write_eigenvalues = eigenvalue_support(config, yaml_path, quda_exec)
    warn_if_other_user(config)

    job_templates = config["jobs"]
    jobs_root = HERE / "jobs"

    # One entry per (config number, job template): the job's name, and its paths with every placeholder filled
    # in (path_policy.ResolvedJob). Everything below works from these.
    resolved = []
    for cfg in cfg_list:
        for index, job in enumerate(job_templates):
            name = schema.resolve_job_dir_name(job, cfg)
            resolved_job = path_policy.resolve_job(config, job, cfg, generated_at, where=f"jobs[{index}]")
            resolved.append((cfg, job, name, resolved_job))
    resolved_jobs = [resolved_job for _, _, _, resolved_job in resolved]
    # The folder of each job in jobs/ for THIS run: its name followed by this run's {timestamp}, e.g.
    # "perams_cfg2000_timestamp20261203_101010" (schema.job_folder_name()). A run of this script that generates the
    # same job again later gets a folder of its own, next to this one, exactly as it gets job files of its own
    # through the {timestamp} in their default paths. Keyed by the job's name, which is unique within a batch
    # (schema.check_unique_job_names() keeps the job templates' names apart; the name holds the config number).
    job_folders = {name: schema.job_folder_name(name, clock["timestamp"]) for _, _, name, _ in resolved}

    # The HDF5 files each job writes, checked at its end (None for jobs without a check). The run directory, shared
    # by all job types of a config, is built from the filled-in output_dir, so it holds this run's {date}/{timestamp};
    # relative paths are relative to it. A production job's manifest also names the log where the check records the
    # job's HDF5 files, quda-laph-run/production_data.csv (scripts/production_data.py); build_manifest() leaves it out
    # for every other job.
    production_log = production_data.log_path(HERE)
    manifests = {}
    for cfg, _, name, resolved_job in resolved:
        run_dir = resolved_job.output_dir / schema.run_dir_name(cfg)
        try:
            manifests[name] = h5_manifest.build_manifest(
                resolved_job, name, run_dir.resolve(), write_eigenvalues=write_eigenvalues,
                production_log=str(production_log),
            )  # fmt: skip
        except h5_manifest.H5ManifestError as err:
            schema._fail(yaml_path, f"{err} - see wiki/HDF5-files.md")
    if checking:
        count, total = h5_manifest.total_output_bytes(list(manifests.values()))
        print(f"HDF5 files: {count} file(s) of about {total / 1e9:.2f} GB in total for this batch, checked at the end "
              "of each job")  # fmt: skip
        if config["paths"]["production"]:
            print(f"Production record: every job whose HDF5 files are in order records them in {production_log}")

    # Pre-flight: capability checks, inputs, overwrite confirmations - before writing anything. (The build's support
    # of each job type was checked above, before the eigenvalue probe.)
    # The momenta of the generalized perambulators (quda_laph commit 5bec64d): refused if the build cannot compute
    # what the yaml asks for, and in production without such a build. After the task checks above, so that a build
    # without LAPH_GENER_PERAMBULATORS at all gets that message instead.
    momentum_support(config, yaml_path, quda_exec)
    # The exponentiated clover term (quda_laph commit 94c6c4f): refused for a build against a QUDA without it, whose
    # perambulator tasks would stop at their start.
    exponential_clover_support(config, yaml_path, quda_exec)

    # Two jobs (or two files of one job) at the same path would overwrite each other - e.g. a job-file path of the
    # yaml without {cfg} or {job}. The defaults never collide.
    collisions = path_policy.colliding_job_files(resolved_jobs)
    if collisions:
        listing = "".join(f"\n  - {path}, used by: {', '.join(users)}" for path, users in collisions)
        schema._fail(
            yaml_path,
            f"{len(collisions)} job file(s) would be shared by several jobs or files:{listing}\n"
            "Put {cfg} and {job} into the job files' paths of `paths` (as their defaults do).",
        )

    # Two jobs of the batch that would write one HDF5 file with contents that cannot share it (two kinds of file, or
    # a generalized-perambulator pair with other Dirac matrices, q^2max or insertion times): quda_laph would refuse
    # the file in the second job, after its queue wait.
    conflicts = h5_manifest.conflicting_outputs(list(manifests.values()))
    if conflicts:
        listing = "".join(f"\n  - {path}: {message}" for path, message in conflicts)
        schema._fail(
            yaml_path,
            f"{len(conflicts)} HDF5 file(s) would be written by several jobs with contents that cannot share a "
            f"file:{listing}\nGive those jobs different stubs - see wiki/HDF5-files.md#jobs-that-write-the-same-file.",
        )

    # Two jobs of the batch that write the same (generalized) perambulator file: quda_laph holds the file in memory
    # and writes it whole at each checkpoint, so if the jobs run at the same time the last write wins (the work is
    # done twice, and in testing mode records of the other job may be lost). Not refused: the jobs may well run one
    # after the other. The smeared gauge field and the eigenvectors and eigenvalues of a config are meant to be
    # shared, and are not listed (h5_manifest.shared_outputs()).
    shared = h5_manifest.shared_outputs(list(manifests.values()))
    if shared:
        listing = "".join(f"\n  - {path}, written by: {', '.join(jobs)}" for path, jobs in shared[:10])
        more = f"\n  ... and {len(shared) - 10} more" if len(shared) > 10 else ""
        print(
            f"Warning: {len(shared)} (generalized) perambulator file(s) would be written by more than one job:"
            f"{listing}{more}\nIf those jobs run at the same time, the last write of each file wins (the work is done "
            "twice; in testing mode records can be lost). Submit them one after the other, or give them their own "
            "stubs - see wiki/HDF5-files.md#jobs-that-write-the-same-file.",
            file=sys.stderr,
        )

    # Every job reads its gauge configuration: a missing one would only fail after the queue wait. (A relative
    # gauge_config_file is relative to the run directory, which does not exist yet, so only absolute ones are
    # checked.)
    missing = path_policy.missing_gauge_configs(resolved_jobs)
    if missing:
        listing = "".join(f"\n  - {path}" for path in missing)
        schema._fail(
            yaml_path,
            f"paths.gauge_config_file: {len(missing)} gauge configuration(s) do not exist:{listing}\n"
            "Fix paths.gauge_config_file or the config numbers (paths.cfg/cfg_range, --cfg/--cfg-range).",
        )

    # Files of jobs generated (or run) before: one question for all of them, unless --overwrite. With the default
    # job-file paths there are none (they hold this run's {timestamp}, as does each job's folder); see
    # existing_job_files().
    existing = [path for _, _, name, resolved_job in resolved
                for path in existing_job_files(resolved_job, jobs_root / job_folders[name])]  # fmt: skip
    if existing and not args.overwrite:
        if args.dry_run:
            print("Dry run: these existing files would need --overwrite or confirmation:")
            for path in existing:
                print(f"  - {path}")
        else:
            confirm_overwrite(existing)

    # Render every file into memory first: a template error (e.g. a value the XML cannot hold) then stops the
    # script before it has created any folder or written any job - and --dry-run checks the rendering too.
    rendered = []  # (name, job_dir, [GeneratedFile, ...]) per job
    for cfg, _, name, resolved_job in resolved:
        # Shared by all job types of this cfg: e.g. a checks job reads the perambulator files a perams job of the
        # same cfg wrote there. Built from the filled-in output_dir, so it holds this run's {date}/{timestamp}.
        run_dir = resolved_job.output_dir / schema.run_dir_name(cfg)
        files = render_job_files(resolved_job, name, job_folders[name], variant, repo_root, quda_exec, run_dir,
                                 yaml_path, generated_at, manifests[name], write_eigenvalues)  # fmt: skip
        rendered.append((name, jobs_root / job_folders[name], files))

    # The folders the jobs write into: paths.output_dir, the folders of the job files, and those of the absolute
    # paths the jobs write to. (Relative paths are relative to the run directory; the submit script creates the run
    # directory and the folders inside it at submit time.) The folders that jobs only read from are not created; a
    # missing one is reported.
    try:
        to_create = path_policy.directories_to_create(resolved_jobs)
    except path_policy.PathPolicyError as err:
        schema._fail(yaml_path, str(err))
    for label, folder in path_policy.missing_read_dirs(resolved_jobs, set(to_create)):
        print(
            f"Warning: {label} reads from {folder}, which does not exist (no job of this yaml writes there) - "
            "check the path, and run the job that writes it first.",
            file=sys.stderr,
        )

    if args.dry_run:
        for folder in to_create:
            print(f"Dry run: would create folder {folder}")
        for _, _, files in rendered:
            for generated in files:
                print(f"Dry run: would write {generated.path}")
        print(
            f"Dry run OK - would generate {len(resolved)} job(s), linked from these folders of jobs/: "
            f"{[job_folders[name] for _, _, name, _ in resolved]}"
        )
        return

    # A development run (paths.production false) records what it will produce, so that clean_devel_data.py can delete
    # it later: BEFORE the folders exist, since afterwards a new folder could not be told from an old one. Production
    # runs record nothing (wiki/Devel-data.md).
    devel_plan = None
    if not config["paths"]["production"]:
        devel_plan = record_devel_data(config, yaml_path, clock["timestamp"], resolved, job_folders, jobs_root,
                                       manifests, to_create)  # fmt: skip

    try:
        path_policy.create_directories(to_create)
    except path_policy.PathPolicyError as err:
        schema._fail(yaml_path, str(err))
    for folder in to_create:
        print(f"Created folder {folder}")

    for name, job_dir, files in rendered:
        write_job_files(job_dir, files)
        print(f"Generated {name} (links in {job_dir}/):")
        for generated in files:
            print(f"  {generated.path}")
    if devel_plan is not None:
        complete_devel_data(devel_plan)

    print("\nSubmit each job:")
    for _, _, name, _ in resolved:
        print(f"  bash jobs/{job_folders[name]}/submit_job.sh")
    # The run_jobs.py command that submits exactly this batch: the same yaml and config numbers (run_jobs.py resolves
    # them as this script did), and --timestamp, which picks this run's folders even if the jobs are generated again
    # before they are submitted (without it, run_jobs.py takes the newest generation of each job).
    cfg_options = ""
    if args.cfg is not None:
        cfg_options = f" --cfg {args.cfg}"
    elif args.cfg_range:
        cfg_options = " --cfg-range " + " ".join(str(value) for value in args.cfg_range)
    # The command is meant to be copied into a shell, so the yaml path is written as ONE shell word: shlex.quote()
    # puts it in single quotes when it holds a space, parentheses, $ or the like, and leaves a plain path as it is
    # (the same quoting as the shell_quote filter of the templates, scripts/render.py). The config numbers (integers)
    # and the timestamp (digits and "_") never need it.
    print(
        "\nOr submit all of them at once with:\n"
        f"  fyn run run_jobs.py --yaml {shlex.quote(str(yaml_path))}{cfg_options} --timestamp {clock['timestamp']}"
    )


if __name__ == "__main__":
    main()

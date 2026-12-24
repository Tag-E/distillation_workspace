"""Render every file quda-laph-run generates, from the Jinja templates in jinja_templates/.

The shape of each generated file lives in a template; this module only prepares the values
that need Python (absolute paths, file names) and hands them over:

    generated file (yaml key of its path)         template (under jinja_templates/)
    --------------------------------------------  ------------------------------------------
    the input XML (paths.input_xml_file)          input_file.xml.jinja, which imports the
                                                  pieces in input_file_xml_imports/
    the SLURM job script (paths.slurm_job_file)   slurm_job.sh.jinja (with the manifest of the job's
                                                  HDF5 files, scripts/h5_manifest.py, in it)
    the submit script (paths.submit_script_file)  submit_job.sh.jinja, which embeds the part of
                                                  the run-log header known at generation time,
                                                  run_log_info.log.jinja
    run_logs/time_<ts>_jobid_<id>.log (header,    run_log_header.log.jinja - only for jobs whose
      written by run_jobs.py)                     submit script predates the run log written at
                                                  submission (see scripts/run_log.py)

generate_jobs.py writes the first three at their yaml paths (by default under paths.homefolder, see
scripts/path_policy.py:PRODUCTION_LAYOUT) and links them from jobs/<name>_timestamp<timestamp>/ (one folder
per job and run of generate_jobs.py, see scripts/schema.py:job_folder_name()) under their old names
(in_params_<type>_cfg<NNNN>.xml, in_job_<name>.sh, submit_job.sh).

Jinja in two sentences: a template is the text of the output file with placeholders.
`{{ expression }}` is replaced by the value of the expression, and `{% ... %}` tags hold
logic (if/for/set, and macros, which are reusable template functions).

Two Jinja "environments" (a template loader plus its rendering settings) are used:

  - _XML_ENV, for the input XML. Every `{{ value }}` is passed through xml_text() (so
    booleans become true/false and floats get quda_laph's 12 significant digits) and is then
    XML-escaped (autoescape). The rendered text is then parsed and re-indented with
    ElementTree before it is written - see render_input_xml() for why.
  - _TEXT_ENV, for the shell scripts and the run-log header. Values are inserted exactly as
    Python's str() writes them, the same as the f-strings this module replaced did; nothing
    is escaped, unless a template asks for it with the shell_quote filter.

Neither environment fills in the placeholders of the yaml's paths ({cfg}, {date}, ...): the
callers pass a config and job already resolved by scripts/path_policy.py:resolve_job().

Both are strict about missing values (StrictUndefined): a template that reads a yaml key
that isn't there - e.g. because of a typo - stops with an error naming the key, instead of
silently writing an empty value into a job that would only fail after waiting in the queue.
"""

import os
import re
import shlex
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path

# Optional[X]: an X or None (X | None needs Python 3.10; the job tools support 3.9).
from typing import Optional

import jinja2
from markupsafe import Markup  # installed together with jinja2, which depends on it

from . import h5_manifest as h5_manifest_module, path_policy, repo_paths, schema

# quda-laph-run/jinja_templates/ (this file is quda-laph-run/scripts/render.py).
TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "jinja_templates"

# First line of every generated input XML, written exactly as the earlier ElementTree-based
# code wrote it.
XML_DECLARATION = '<?xml version="1.0" encoding="UTF-8"?>\n'

# Indentation added per nesting level of the input XML.
XML_INDENT = "  "


# ---------------------------------------------------------------------------
# Value formatting for the input XML
# ---------------------------------------------------------------------------


def xml_text(value) -> str:
    """Return `value` (a yaml scalar) as the text quda_laph should read inside an XML tag.

    - bool  -> "true" / "false" (Python's own str() would give "True" / "False").
    - float -> rounded to 12 significant digits, as explained below.
    - anything else (str, int) -> str(value), unchanged.

    Every `{{ ... }}` in the XML templates goes through this function automatically (see
    _xml_finalize()), so templates never have to call it themselves.
    """
    if isinstance(value, bool):
        return "true" if value else "false"
    if not isinstance(value, float):
        return str(value)
    # quda_laph's own numerical_to_string<double>() (xml_handler.h) writes floats with
    # std::ostringstream's default float format at precision(12) - i.e. 12 significant
    # digits - whenever it re-serializes a header (e.g. into a perambulator file's stored
    # header). Any value we emit with *more* precision than that round-trips through such a
    # header with a rounding error that can exceed the fixed 1e-12 absolute tolerance used by
    # e.g. QuarkActionInfo::operator==, causing a spurious "header ... does not match info in
    # current Handler" abort the next time that file is opened (to append to it) - even
    # though the physics parameters are identical. Matching quda_laph's own precision(12) here
    # means we always emit exactly what quda_laph itself would have round-tripped to, so this
    # can't happen regardless of how many digits a yaml value was given with.
    s = f"{value:.12g}"
    # yaml's 1.0e-12 formats as 1e-12 under %.12g; put the ".0" back so generated XML matches
    # the conventional "always show a decimal point" style quda_laph's own sample XML files
    # use (numerically identical either way - cosmetic only).
    if "e" in s and "." not in s.split("e")[0]:
        mantissa, exp = s.split("e")
        s = f"{mantissa}.0e{exp}"
    return s


def _xml_finalize(value):
    """Jinja `finalize` hook of _XML_ENV: applied to the result of every `{{ ... }}`.

    Plain values are formatted with xml_text(); Jinja then escapes the result (& < > ...)
    because autoescape is on. Values that are already Markup - the output of a macro, which
    is finished XML - are passed through untouched, so they are not formatted or escaped a
    second time.
    """
    if isinstance(value, Markup):
        return value
    return xml_text(value)


# ---------------------------------------------------------------------------
# Jinja environments
# ---------------------------------------------------------------------------


def _make_environment(**options) -> jinja2.Environment:
    """Return a Jinja environment that loads templates from TEMPLATES_DIR.

    The settings shared by both environments:
      - undefined=StrictUndefined: reading a missing variable or yaml key raises an error
        instead of rendering as an empty string;
      - trim_blocks / lstrip_blocks: a line holding only a `{% ... %}` tag or a Jinja comment
        disappears completely from the output (its indentation and its newline are removed),
        so templates can use their own indented logic lines without leaving blank lines in
        the generated shell scripts;
      - keep_trailing_newline: the newline at the end of a template file is kept, so each
        generated file ends with exactly one newline, as before.
    `options` adds the per-environment settings (autoescape, finalize).
    """
    return jinja2.Environment(
        loader=jinja2.FileSystemLoader(str(TEMPLATES_DIR)),
        undefined=jinja2.StrictUndefined,
        trim_blocks=True,
        lstrip_blocks=True,
        keep_trailing_newline=True,
        **options,
    )


# Input XML: values formatted by xml_text() and XML-escaped.
_XML_ENV = _make_environment(autoescape=True, finalize=_xml_finalize)

# Shell scripts and the run-log header: values inserted with plain str(), nothing escaped.
_TEXT_ENV = _make_environment(autoescape=False)

# `{{ value | shell_quote }}` in a shell template: the value as ONE shell word. shlex.quote()
# returns it unchanged if it only holds characters the shell does not interpret (letters,
# digits, / . _ - and a few more), and otherwise wraps it in single quotes (escaping any single
# quote inside), so that spaces, &, $, quotes etc. in a path from the yaml reach the command
# literally. str() first, since paths arrive as pathlib.Path objects.
_TEXT_ENV.filters["shell_quote"] = lambda value: shlex.quote(str(value))


# ---------------------------------------------------------------------------
# Input XML
# ---------------------------------------------------------------------------


def render_input_xml(config: dict, job: dict, cfg: int) -> str:
    """Return the complete quda_laph input XML of `job` for config number `cfg`.

    Args:
        config: the whole run_details yaml, already checked by schema.validate_config(), with its
            paths filled in for this job: path_policy.resolve_job(...).config.
        job: the entry of config["jobs"] to render, its paths filled in: resolve_job(...).job.
            The templates write paths as they get them, so an unresolved job would put literal
            "{cfg}" text into the XML.
        cfg: the gauge-configuration number, written as <ConfigNumber>.

    Renders jinja_templates/input_file.xml.jinja, then normalizes the result with _normalize_xml().
    The tags are those of quda_laph commit 5deb7e3 and later of the fork, the only builds
    generate_jobs.py accepts (repo_paths.require_supported_build()).

    The template also gets `run_smearing`, whether the job runs SMEAR_GAUGE_FIELD and
    SMEAR_QUARK_FIELD (path_policy.runs_smearing(), the one place of that rule), and `testing_mode`,
    the yaml's top-level switch read through schema.testing_mode() (so that its default, false, is
    defined in one place only): when it is true, every perambulator task gets a
    <TestingMode>true</TestingMode> tag.
    """
    template = _XML_ENV.get_template("input_file.xml.jinja")
    rendered = template.render(
        config=config,
        job=job,
        cfg=cfg,
        run_smearing=path_policy.runs_smearing(job),
        testing_mode=schema.testing_mode(config),
    )
    return _normalize_xml(rendered)


def _normalize_xml(rendered: str) -> str:
    """Parse the rendered XML and write it back out with uniform indentation.

    The templates are indented for reading. When macros are nested, their raw output is not
    indented consistently, and it contains blank lines where `{% if %}` tags were. So the
    text is parsed into an element tree, re-indented with XML_INDENT per level
    (ET.indent() replaces only the whitespace BETWEEN tags, never the text inside a tag), and
    serialized again, with XML_DECLARATION in front and a final newline. This gives exactly
    the layout of the generated files from before the switch to Jinja: same indentation, same
    `<Tag />` form for empty tags, same escaping.

    Parsing also checks the result: a template mistake that breaks the XML (e.g. an unclosed
    tag) stops generation here with a ValueError naming the offending line, instead of
    writing a file that quda_laph would reject after the job has waited in the queue.
    """
    try:
        root = ET.fromstring(rendered)
    except ET.ParseError as err:
        line_number = err.position[0]  # (line, column) of the error, line counted from 1
        lines = rendered.splitlines()
        bad_line = lines[line_number - 1] if 0 < line_number <= len(lines) else ""
        raise ValueError(
            f"the input XML rendered from {TEMPLATES_DIR / 'input_file.xml.jinja'} is not "
            f"well-formed XML ({err}); offending line: {bad_line.strip()!r}. Check the "
            "templates in jinja_templates/, or a yaml value containing characters that "
            "XML cannot hold."
        ) from err
    ET.indent(root, space=XML_INDENT)
    # encoding="unicode" makes tostring() return a str rather than bytes, without adding an
    # <?xml ...?> line of its own.
    return XML_DECLARATION + ET.tostring(root, encoding="unicode") + "\n"


# ---------------------------------------------------------------------------
# SLURM batch script and submit_job.sh
# ---------------------------------------------------------------------------


def _job_file_paths(job_files: dict) -> dict:
    """Return the six job files of path_policy.ResolvedJob.job_files as Paths, normalized.

    They are absolute already (path_policy.check_field() requires it). os.path.normpath() only removes doubled
    or trailing "/" and "." parts; unlike Path.resolve() it does not follow symbolic links, so the paths keep the
    spelling of the yaml (e.g. /p/scratch/..., not wherever that link of the file system points).
    """
    return {key: Path(os.path.normpath(path)) for key, path in job_files.items()}


def render_slurm_script(
    job: dict,
    cluster: dict,
    name: str,
    cfg: int,
    repo_root: Path,
    quda_exec: Path,
    run_dir: Path,
    yaml_path: Path,
    *,
    job_files: dict,
    run_package_dir: Path,
    h5_manifest,
    job_folder: str,
    production_runs: Optional[dict],
) -> str:
    """Return the SLURM batch script of `job` (jinja_templates/slurm_job.sh.jinja).

    Args:
        job: the job's entry in the yaml's `jobs` list (its `slurm:` block sets the resources).
        cluster: the yaml's `cluster` block (account, partition, environment settings).
        name: the job's resolved name, schema.resolve_job_dir_name(job, cfg), e.g. "perams_cfg2000".
        cfg: the gauge-configuration number.
        repo_root: root of this repository checkout (for config.sh and the run-log helpers),
            absolute (see below).
        quda_exec: the installed quda_laph executable, absolute (see below).
        run_dir: the shared run directory of this config, <paths.output_dir>/cfg<NNNN>.
        yaml_path: the run_details yaml the job was generated from (recorded in the run log).
        job_files: the job's six files, path_policy.ResolvedJob.job_files: where the script reads
            its input XML, where SLURM and quda_laph write their output, and the run-log stub.
        run_package_dir: the quda-laph-run/ folder, which holds the local copies of the run logs
            (see repo_paths.local_run_logs_dir()), absolute (see below).
        h5_manifest: the manifest of the job's HDF5 files (scripts/h5_manifest.py:build_manifest()),
            or None for a job that is not checked. With a manifest, the script checks the files
            after quda_laph (wiki/HDF5-files.md#the-check-at-the-end-of-a-job), and then runs the
            optional perambulator analysis (wiki/Perambulator-analysis.md), which only runs when
            the job is submitted with run_jobs.py --analyze. Required (pass None explicitly), so
            that no caller can forget it.
        job_folder: the name of this generation's folder in jobs/,
            schema.job_folder_name(name, <{timestamp} of the generation>), e.g.
            "perams_cfg2000_timestamp20261203_101010". The script's header says to submit it with
            jobs/<job_folder>/submit_job.sh, and it names the work directory of the HDF5
            check (h5_work_dir()), so that a later generation of the same job keeps its own.
        production_runs: production_record()'s result: for a production job, the script records its outcome in
            quda-laph-run/production_runs.csv when it ends (scripts/run_log.sh); None records nothing. Required
            (pass None explicitly), like h5_manifest.

    The arguments after the `*` are keyword-only: they are paths (or names) that would be easy to swap.

    The script runs from the run directory (#SBATCH --chdir), so every path in it must be
    absolute. The template only places the paths; they are made ready here, in three ways:
      - run_dir and yaml_path go through Path.resolve(): made absolute (a relative one is taken
        relative to the current folder), with symbolic links followed and any ".." removed.
        The HDF5 work directory is built from the resolved run_dir.
      - the six job files are absolute already (path_policy.check_field() requires it). They are
        only tidied by _job_file_paths() (os.path.normpath()), which does NOT follow symbolic
        links, so that they keep the spelling of the yaml (e.g. /p/scratch/...).
      - repo_root, quda_exec and run_package_dir, and the paths built from them (config.sh, the
        check and the analysis with their helpers, the run-log copies), are placed as given:
        the caller must pass them absolute. generate_jobs.py does: repo_root comes from
        repo_paths.find_repo_root(), quda_exec from repo_paths.require_quda_laph_built(repo_root),
        and run_package_dir is generate_jobs.HERE, the resolved folder of that script.
    tests/quda_laph_run/test_render.py:SlurmScriptPathsTest checks the three cases.
    """
    run_dir = run_dir.resolve()
    files = _job_file_paths(job_files)
    h5 = None
    analysis = None
    if h5_manifest is not None:
        h5 = {
            "manifest_json": h5_manifest_module.to_json(h5_manifest),
            "work_dir": h5_work_dir(run_dir, job_folder),
            "checker": repo_root / "quda-laph-run" / "check_h5_files.py",
            "helper": repo_root / "quda-laph-run" / "scripts" / "h5_check.sh",
            "modules": schema.h5_modules(cluster),
        }
    # The optional perambulator analysis after the check: it reads the perambulator files of the manifest, so only the
    # jobs that write perambulators get it (not an eigvecs job). Whether it runs is decided when the job is submitted
    # (run_jobs.py --analyze), not here: the block is always in the script of such a job.
    if h5_manifest is not None and job["type"] in path_policy.PERAMBULATOR_JOB_TYPES:
        analysis = {
            "script": repo_root / "quda-laph-run" / "analyze_perambulators.py",
            "helper": repo_root / "quda-laph-run" / "scripts" / "peram_analysis.sh",
            "output_dir": repo_root / "quda-laph-run" / "run_analysis",
            "modules": schema.analysis_modules(cluster),
        }
    template = _TEXT_ENV.get_template("slurm_job.sh.jinja")
    return template.render(
        job=job,
        cluster=cluster,
        name=name,
        job_folder=job_folder,
        cfg=cfg,
        repo_root=repo_root,
        quda_exec=quda_exec,
        yaml_path=yaml_path.resolve(),
        run_dir=run_dir,
        xml_path=files["input_xml_file"],
        sh_path=files["slurm_job_file"],
        submit_path=files["submit_script_file"],
        out_path=files["slurm_out_file"],
        log_path=files["quda_laph_log_file"],
        run_log_stub=files["run_log_stub"],
        run_logs_dir=repo_paths.local_run_logs_dir(run_package_dir),
        most_recent_run_log=repo_paths.most_recent_run_log_path(run_package_dir),
        run_log_sh=repo_root / "quda-laph-run" / "scripts" / "run_log.sh",
        h5=h5,
        analysis=analysis,
        production_runs=production_runs,
    )


def h5_work_dir(run_dir: Path, job_folder: str) -> Path:
    """Return the work directory of a job's HDF5 check: <run dir>/h5_check/<job folder>/.

    `job_folder` is the name of the job's folder in jobs/ (schema.job_folder_name()), e.g.
    "perams_cfg2000_timestamp20261203_101010": the job's resolved name followed by the {timestamp} of its generation.

    The work directory holds the manifest the job script writes (scripts/h5_manifest.py): the record of which HDF5
    files one run of the job was to write - not data (quda_laph writes the HDF5 files where the yaml says, without
    any timestamp). One per job, since the jobs of a config share the run directory, and one per generation of the
    job, so that running the job again later (e.g. with more source times) does not overwrite the manifest of the
    earlier run, which its run log names. (Jobs generated by workspace commit 6816368 or earlier have their work
    directory in <run dir>/h5_conversion/ instead.)
    """
    return run_dir / "h5_check" / job_folder


def production_record(*, resolved, name: str, run_dir: Path, run_package_dir: Path, job_folder: str,
                      generated_at: datetime, h5_manifest) -> Optional[dict]:  # fmt: skip
    """Return what the scripts of a production job need to record it in production_runs.csv, or None.

    None unless the yaml's paths.production is true: only production runs are recorded (scripts/production_runs.py).
    Otherwise a dict for the templates:
        script  quda-laph-run/production_runs.py, which the scripts run with `mark`
        args    its arguments that are known now: the job's name, type, ensemble, config, {timestamp} and folder in
                jobs/, and its files by type (--file TYPE=PATH): the five job files and, for a checked job, the
                manifest of its HDF5 check (h5_work_dir()/manifest.json, from which the record reads the HDF5 files)
    The submit script adds the status "submitted", the job id and the run log (known only after sbatch); the job's
    EXIT trap (scripts/run_log.sh) adds success or failure, the exit code and the reason.
    The arguments are the same in the two scripts, so the job's end writes a complete row even if the submit
    script could not record the submission.
    """
    config = resolved.config
    if not config["paths"]["production"]:
        return None
    files = _job_file_paths(resolved.job_files)
    args = [
        "--job-name", name,
        "--job-type", resolved.job["type"],
        "--ensemble", str(config["ensemble"]["name"]),
        "--cfg", str(resolved.cfg),
        "--timestamp", path_policy.clock_values(generated_at)["timestamp"],
        "--job-folder", job_folder,
    ]  # fmt: skip
    # The job files by type, in the order of production_runs.DELETED_FILE_TYPES.
    for kind, key in (("input_xml", "input_xml_file"), ("submit_script", "submit_script_file"),
                      ("slurm_job", "slurm_job_file"), ("slurm_out", "slurm_out_file"),
                      ("quda_laph_log", "quda_laph_log_file")):  # fmt: skip
        args += ["--file", f"{kind}={files[key]}"]
    if h5_manifest is not None:
        args += ["--file", f"h5_manifest={h5_work_dir(run_dir.resolve(), job_folder) / 'manifest.json'}"]
    return {"script": Path(run_package_dir) / "production_runs.py", "args": args}


def render_submit_script(
    *,
    resolved,
    name: str,
    cluster: dict,
    yaml_path: Path,
    generated_at: datetime,
    run_dir: Path,
    run_package_dir: Path,
    job_folder: str,
    production_runs: Optional[dict],
) -> str:
    """Return the job's submit script (jinja_templates/submit_job.sh.jinja).

    Args (keyword-only, as there are many and most are paths):
        resolved: path_policy.resolve_job()'s result for this job and config number: its job
            files, its relative folders (written_relative_dirs, e.g. ["eigvecs/2000"], created
            inside run_dir) and the filled-in yaml paths listed in the run log.
        name: the job's resolved name, schema.resolve_job_dir_name(job, cfg).
        cluster: the yaml's `cluster` block (account and partition, for the run log).
        yaml_path: the run_details yaml the job was generated from (for the run log).
        generated_at: the moment generate_jobs.py started, which filled in {date}/{timestamp}.
        run_dir: the shared run directory of this config, <paths.output_dir>/cfg<NNNN>.
        run_package_dir: the quda-laph-run/ folder, which holds the local copies of the run logs.
        job_folder: the name of this generation's folder in jobs/ (schema.job_folder_name()), as
            for render_slurm_script(): the run log lists the HDF5 check's work directory,
            which is named after it.
        production_runs: production_record()'s result: for a production job, the script records the
            submission in quda-laph-run/production_runs.csv; None records nothing. Required (pass None
            explicitly).

    The script creates run_dir (with the relative folders inside it) and the folders of the
    files the job writes when it runs, submits the SLURM job script with sbatch, prints
    JOBID=, RUN_DIR= and RUN_LOG_STUB= (read by run_jobs.py), and then writes the header of
    the job's run log at <run_log_stub>_time_<ts>_jobid_<id>.log, with copies of it in
    run_package_dir. Everything known now is rendered here, once, by render_run_log_info();
    the script only adds what is known at submission (job id, time, host, user).
    """
    run_dir = run_dir.resolve()
    files = _job_file_paths(resolved.job_files)
    # The folders of the files written while the job runs. generate_jobs.py created them already; the script
    # makes them again (mkdir -p does nothing for an existing folder), since SLURM cannot start a job whose
    # --output folder has been removed in between.
    extra_dirs = [run_dir / directory for directory in resolved.written_relative_dirs]
    runtime_dirs = sorted(
        {files[key].parent for key in ("slurm_out_file", "quda_laph_log_file", "run_log_stub")}
        - {run_dir, *extra_dirs}  # those are made by the lines before already
    )
    template = _TEXT_ENV.get_template("submit_job.sh.jinja")
    return template.render(
        name=name,
        run_dir=run_dir,
        extra_dirs=extra_dirs,
        runtime_dirs=runtime_dirs,
        slurm_job_file=files["slurm_job_file"],
        run_log_stub=files["run_log_stub"],
        run_logs_dir=repo_paths.local_run_logs_dir(run_package_dir),
        most_recent_run_log=repo_paths.most_recent_run_log_path(run_package_dir),
        production_runs=production_runs,
        run_log_info=render_run_log_info(
            resolved=resolved,
            cluster=cluster,
            yaml_path=yaml_path,
            generated_at=generated_at,
            run_dir=run_dir,
            run_package_dir=run_package_dir,
            job_folder=job_folder,
        ),
    )


# ---------------------------------------------------------------------------
# Run log: the part of the header known at generation time
# ---------------------------------------------------------------------------


def _absolute(path: str, base: Path) -> str:
    """Return `path` as an absolute, normalized path: unchanged if absolute, else taken relative to `base`."""
    return os.path.normpath(path if os.path.isabs(path) else os.path.join(str(base), path))


def render_run_log_info(
    *,
    resolved,
    cluster: dict,
    yaml_path: Path,
    generated_at: datetime,
    run_dir: Path,
    run_package_dir: Path,
    job_folder: str,
) -> str:
    """Return the part of a job's run-log header that is known at generation time (run_log_info.log.jinja).

    It lists the job (yaml, generation time, config number, type, cluster), all of its files, and
    every path of the yaml filled in for it, so that a run log tells where everything of its job is.
    The submit script writes it into the run log right after the lines only it knows (job id,
    submission time, host, user) - see submit_job.sh.jinja.

    Args (keyword-only): as for render_submit_script() (whose `run_dir` is already resolved), but
    without `name`, which this part of the header does not need; `job_folder` is the name of this
    generation's folder in jobs/ (for the work directory of the job's HDF5 check, see
    h5_work_dir()).

    Every path is shown absolute: a relative path of a job is relative to the run directory (where
    the job runs), and a relative paths.output_dir to the folder generate_jobs.py was run from.
    """
    files = _job_file_paths(resolved.job_files)
    job, paths = resolved.job, resolved.config["paths"]

    # The files of the job, each with the yaml key that sets its path (shown as "label : path").
    job_rows = [
        ("Run dir (#SBATCH --chdir)", str(run_dir)),
        ("Input XML (input_xml_file)", str(files["input_xml_file"])),
        ("Submit script (submit_script_file)", str(files["submit_script_file"])),
        ("SLURM job script (slurm_job_file)", str(files["slurm_job_file"])),
        ("SLURM output (slurm_out_file)", str(files["slurm_out_file"])),
        ("quda_laph log (quda_laph_log_file)", str(files["quda_laph_log_file"])),
        ("Run logs (run_log_stub)", f"{files['run_log_stub']}_time_<YYYYmmdd_HHMMSS>_jobid_<jobid>.log"),
    ]
    if job["slurm"].get("gpu_monitor", False):
        job_rows.append(("GPU usage (gpu_monitor)", f"{run_dir}/gpu_usage_<jobid>.csv"))
    # The HDF5 check after quda_laph (every job type, path_policy.H5_CHECKED_JOB_TYPES): its work directory, which
    # holds the manifest.
    if job["type"] in path_policy.H5_CHECKED_JOB_TYPES:
        job_rows.append(("H5 check (work dir)", str(h5_work_dir(run_dir, job_folder))))

    # Every other path of the yaml, filled in for this job: the shared ones of `paths`, then the job's own (its
    # data: gauge configuration, smeared fields, eigenvectors, eigenvalues, perambulators, ...), labelled with their
    # yaml keys.
    yaml_rows = []
    for spec in path_policy.PATHS_FIELDS:
        if spec.job_file:  # listed above
            continue
        base = Path.cwd() if spec.key == "output_dir" else run_dir
        yaml_rows.append((f"paths.{spec.key}", _absolute(paths[spec.key], base)))
    job_rows_of_yaml = [
        (path_field.label, _absolute(path_field.value, run_dir))
        for path_field in path_policy.iter_job_path_fields(job, resolved.where)
    ]
    # iter_job_path_fields() walks one key after the other (e.g. the file_list of every task, then the
    # perambulator_file_list of every task). Sorted by the list indices in the label after the job's own
    # ("perambulator_tasks[1]" -> [1]), the paths of one task come together; sorted() is stable, so the keys of one
    # task keep their order, and the keys outside the tasks (no index: []) come first.
    yaml_rows += sorted(job_rows_of_yaml, key=lambda row: [int(n) for n in re.findall(r"\[(\d+)\]", row[0])[1:]])

    template = _TEXT_ENV.get_template("run_log_info.log.jinja")
    return template.render(
        job=job,
        cfg=resolved.cfg,
        cluster=cluster,
        yaml_path=yaml_path.resolve(),
        generated_at=generated_at,
        clock=path_policy.clock_values(generated_at),
        most_recent_run_log=repo_paths.most_recent_run_log_path(run_package_dir),
        # Each list is padded to its longest label, so that the paths line up.
        job_rows=[(label.ljust(max(len(lab) for lab, _ in job_rows)), value) for label, value in job_rows],
        yaml_rows=[(label.ljust(max(len(lab) for lab, _ in yaml_rows)), value) for label, value in yaml_rows],
    )


# ---------------------------------------------------------------------------
# Run-log header written by run_jobs.py - only for submit scripts of the old layout
#
# A submit script generated by the current code writes the whole header itself (see
# render_submit_script()). One generated before that, which copied its files into the run
# directory and printed no RUN_LOG_STUB= line, still gets its header from run_jobs.py through
# this function, with the paths of that old layout - so that jobs generated before an update
# can still be submitted with a complete run log.
# ---------------------------------------------------------------------------


def render_run_log_header(
    *,
    jobid: str,
    name: str,
    job: dict,
    cluster: dict,
    cfg: int,
    yaml_path: Path,
    run_dir: Path,
    xml_path: Path,
    sh_path: Path,
    out_path: Path,
    log_path: Path,
    sbatch_cmd: list,
    submitted_at: datetime,
    hostname: str,
    user: str,
) -> str:
    """Return the submission-time header of a job's run log (run_log_header.log.jinja).

    Called through run_log.write_run_log_header(), right after the job was submitted. The
    arguments are keyword-only (the `*` above) because there are many of them and most are
    paths, which would be easy to pass in the wrong order. The time, host and user are
    arguments rather than looked up here, so that the output can be tested.

    Args:
        jobid: SLURM job id returned by sbatch.
        name, job, cluster, cfg: as for render_slurm_script().
        yaml_path, run_dir: resolved here to absolute paths, as before.
        xml_path, sh_path, out_path, log_path: the job's files in the run directory.
        sbatch_cmd: the submission command (a list of words), joined with spaces.
        submitted_at: submission time; hostname, user: who submitted from where.
    """
    template = _TEXT_ENV.get_template("run_log_header.log.jinja")
    return template.render(
        jobid=jobid,
        name=name,
        job=job,
        cluster=cluster,
        cfg=cfg,
        yaml_path=yaml_path.resolve(),
        run_dir=run_dir.resolve(),
        xml_path=xml_path,
        sh_path=sh_path,
        out_path=out_path,
        log_path=log_path,
        sbatch_cmd=sbatch_cmd,
        submitted_at=submitted_at,
        hostname=hostname,
        user=user,
    )

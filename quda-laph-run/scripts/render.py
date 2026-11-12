"""Render every file quda-laph-run generates, from the Jinja templates in jinja_templates/.

The shape of each generated file lives in a template; this module only prepares the values
that need Python (absolute paths, file names) and hands them over:

    generated file                               template (under jinja_templates/)
    -------------------------------------------  ------------------------------------------
    jobs/<name>/in_params_<type>_cfg<NNNN>.xml   input_file.xml.jinja, which imports the
                                                 pieces in input_file_xml_imports/
    jobs/<name>/in_job_<name>.sh                 slurm_job.sh.jinja
    jobs/<name>/submit_job.sh                    submit_job.sh.jinja
    run_logs/time_<ts>_jobid_<id>.log (header)   run_log_header.log.jinja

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
import shlex
import sys
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path

import jinja2
from markupsafe import Markup  # installed together with jinja2, which depends on it

from . import schema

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
    # current Handler" abort the next time that file is opened (checks/merge/append) - even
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


def warn_ignored_options(job: dict, variant: str) -> None:
    """Print a warning to stderr for each yaml option the quda_laph build would ignore.

    Only builds that are not "develop" (ccmake_compat, or an unknown signature treated like
    it) are affected. On those:
      - SMEAR_QUARK_FIELD reads neither <Verbosity> nor <PrintEigenvalues/>, so
        smear_quark_field.verbosity/print_eigenvalues (perams and gen_perams jobs) are left
        out of the XML;
      - LAPH_QUARK_PERAMBULATORS has no <PrintCoefficients/>: it prints the coefficients only
        at verbosity "full", so print_coefficients (perams jobs) does nothing without it.
    The templates already leave these tags out; this only tells the user why.
    """
    if variant == "develop" or job["type"] not in ("perams", "gen_perams"):
        return

    smear = job.get("smear_quark_field") or {}
    if smear.get("verbosity") or smear.get("print_eigenvalues"):
        print(
            "Warning: smear_quark_field.verbosity/print_eigenvalues have no effect on this "
            "quda_laph build (ccmake_compat) - skipping.",
            file=sys.stderr,
        )

    if job["type"] == "perams":
        for task in job["perambulator_tasks"]:
            verbosity = task.get("verbosity")
            if task.get("print_coefficients") and verbosity != "full":
                print(
                    f"Warning: print_coefficients=true has no effect on this quda_laph build "
                    f"(ccmake_compat) unless verbosity is 'full' (got {verbosity!r}) - "
                    "coefficients will not be printed.",
                    file=sys.stderr,
                )


def render_input_xml(config: dict, job: dict, cfg: int, variant: str) -> str:
    """Return the complete quda_laph input XML of `job` for config number `cfg`.

    Args:
        config: the whole run_details yaml, already checked by schema.validate_config(), with its
            paths filled in for this job: path_policy.resolve_job(...).config.
        job: the entry of config["jobs"] to render, its paths filled in: resolve_job(...).job.
            The templates write paths as they get them, so an unresolved job would put literal
            "{cfg}" text into the XML.
        cfg: the gauge-configuration number, written as <ConfigNumber>.
        variant: the quda_laph schema variant ("develop", "ccmake_compat" or "unknown",
            see repo_paths.detect_schema_variant()); the templates adapt tag placement to it.

    First prints the warnings from warn_ignored_options(), then renders
    jinja_templates/input_file.xml.jinja, then normalizes the result with _normalize_xml().

    The template also gets `testing_mode`, the yaml's top-level switch read through
    schema.testing_mode() (so that its default, false, is defined in one place only): when it is
    true, every perambulator task gets a <TestingMode>true</TestingMode> tag.
    """
    warn_ignored_options(job, variant)
    template = _XML_ENV.get_template("input_file.xml.jinja")
    rendered = template.render(
        config=config, job=job, cfg=cfg, variant=variant, testing_mode=schema.testing_mode(config)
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


def render_slurm_script(
    job: dict,
    cluster: dict,
    name: str,
    cfg: int,
    variant: str,
    repo_root: Path,
    quda_exec: Path,
    run_dir: Path,
    yaml_path: Path,
) -> str:
    """Return the SLURM batch script of `job` (jinja_templates/slurm_job.sh.jinja).

    Args:
        job: the job's entry in the yaml's `jobs` list (its `slurm:` block sets the resources).
        cluster: the yaml's `cluster` block (account, partition, environment settings).
        name: the job's resolved name, schema.resolve_job_dir_name(job, cfg).
        cfg: the gauge-configuration number.
        variant: the quda_laph schema variant, recorded in the run log.
        repo_root: root of this repository checkout (for config.sh and the run-log helpers).
        quda_exec: the installed quda_laph executable.
        run_dir: the shared run directory of this config, <paths.output_dir>/cfg<NNNN>.
        yaml_path: the run_details yaml the job was generated from (recorded in the run log).

    The script runs from the run directory, so every path in it is absolute: the paths are
    resolved here (Path.resolve() also cleans up any "..") and the template only places them.
    """
    run_dir = run_dir.resolve()
    template = _TEXT_ENV.get_template("slurm_job.sh.jinja")
    return template.render(
        job=job,
        cluster=cluster,
        name=name,
        cfg=cfg,
        variant=variant,
        repo_root=repo_root,
        quda_exec=quda_exec,
        yaml_path=yaml_path.resolve(),
        run_dir=run_dir,
        xml_path=run_dir / schema.xml_filename(job, cfg),
        sh_path=run_dir / schema.sh_filename(name),
        out_path=run_dir / schema.out_filename(name),
        log_path=run_dir / schema.log_filename(name),
        run_logs_dir=repo_root / "quda-laph-run" / "run_logs",
        run_log_sh=repo_root / "quda-laph-run" / "scripts" / "run_log.sh",
    )


def render_submit_script(
    job_dir: Path, run_dir: Path, xml_filename: str, name: str, relative_dirs=()
) -> str:
    """Return the job's submit_job.sh (jinja_templates/submit_job.sh.jinja).

    Args:
        job_dir: the job's folder jobs/<name>/, which holds the freshly generated files.
        run_dir: the shared run directory of this config, <paths.output_dir>/cfg<NNNN>.
        xml_filename: file name of the job's input XML, schema.xml_filename(job, cfg).
        name: the job's resolved name, schema.resolve_job_dir_name(job, cfg).
        relative_dirs: folders, relative to run_dir, that the job writes into
            (path_policy.ResolvedJob.written_relative_dirs, e.g. ["eigvecs/2000"]); the script
            creates them inside run_dir. Empty when every relative path is a bare file name.

    The script creates run_dir (and the relative_dirs inside it), copies the input XML and the
    SLURM script from job_dir to run_dir and submits the copy, so the source (src) and
    destination (dst) paths of both files are passed in. It ends by printing RUN_DIR=<run_dir>,
    which run_jobs.py reads.
    """
    job_dir = job_dir.resolve()
    run_dir = run_dir.resolve()
    sh_filename = schema.sh_filename(name)
    template = _TEXT_ENV.get_template("submit_job.sh.jinja")
    return template.render(
        run_dir=run_dir,
        extra_dirs=[run_dir / directory for directory in relative_dirs],
        xml_src=job_dir / xml_filename,
        xml_dst=run_dir / xml_filename,
        sh_src=job_dir / sh_filename,
        sh_dst=run_dir / sh_filename,
    )


# ---------------------------------------------------------------------------
# Run-log header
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

# Templates

Every file that `quda-laph-run/` generates is a [Jinja](https://jinja.palletsprojects.com/) template in
`quda-laph-run/jinja_templates/`, filled in from the yaml by `scripts/render.py`. To see, or change, what a
generated file looks like, open its template.

| Generated file | Template |
| --- | --- |
| `jobs/<name>/in_params_<type>_cfg<NNNN>.xml` | `input_file.xml.jinja`, which imports the blocks in `input_file_xml_imports/` |
| `jobs/<name>/in_job_<name>.sh` | `slurm_job.sh.jinja` |
| `jobs/<name>/submit_job.sh` | `submit_job.sh.jinja` |
| `run_logs/time_<ts>_jobid_<id>.log` (the header of stage 1) | `run_log_header.log.jinja` |

Jinja in two sentences: a template is the text of the output file with placeholders. `{{ expression }}` is
replaced by the value of the expression, and `{% … %}` tags hold logic (`if`, `for`, `set`, and macros, which are
reusable template functions); `{# … #}` is a comment that never reaches the output.

## The input XML

The XML is split into small pieces:

| File (under `jinja_templates/`) | Content |
| --- | --- |
| `input_file.xml.jinja` | the `<QudaLaph>` skeleton, which picks the tasks of the job's type |
| `input_file_xml_imports/task_smear_gauge_field.xml.jinja` | `SMEAR_GAUGE_FIELD` |
| `input_file_xml_imports/task_smear_quark_field.xml.jinja` | `SMEAR_QUARK_FIELD` |
| `input_file_xml_imports/task_laph_quark_perambulators.xml.jinja` | `LAPH_QUARK_PERAMBULATORS` (`perams` jobs) |
| `input_file_xml_imports/task_laph_check_perambulators.xml.jinja` | `LAPH_CHECK_PERAMBULATORS` (`checks` jobs) |
| `input_file_xml_imports/task_laph_merge_perambulators.xml.jinja` | `LAPH_MERGE_PERAMBULATORS` (`merge` jobs) |
| `input_file_xml_imports/task_laph_gener_perambulators.xml.jinja` | `LAPH_GENER_PERAMBULATORS` (`gen_perams` jobs) |
| `input_file_xml_imports/info_blocks.xml.jinja` | the `*Info` blocks that several tasks share: lattice, QUDA precisions, gauge configuration, smearing, action, eigensolver, file lists |
| `input_file_xml_imports/inverter_info.xml.jinja` | `<InverterInfo>`, with the multigrid preconditioner |
| `input_file_xml_imports/computation_sets.xml.jinja` | `<ComputationSet>` and `<CheckSet>`: what a task computes or checks |

Each piece is a Jinja **macro** with explicit arguments, so every file states what it needs. The places where the
XML depends on the quda_laph build (`develop` or `ccmake_compat`, see
[Build variant detection](Build-variant-detection.md)) are visible as `{% if variant == "develop" %}` blocks. Tag
names and placement follow quda_laph's own source.

## Conventions

These are also explained in the header comment of each template.

- `mapping.key` reads a **required** yaml key, `mapping.get("key", default)` an **optional** one. A template that
  reads a missing key (e.g. a typo) stops generation with an error naming it, rather than writing an empty value
  (Jinja's `StrictUndefined`).
- In the XML templates, every `{{ value }}` is formatted and escaped automatically: booleans as `true`/`false`,
  floats rounded to 12 significant digits (see
  [Generating jobs](Generating-jobs.md#floats-are-written-with-12-significant-digits)), and `&`, `<`, `>`
  escaped. So a template simply writes `<Kappa>{{ action.kappa }}</Kappa>`.
- The rendered XML is then parsed and re-indented (two spaces per level) before it is written. The indentation
  inside the templates therefore does not matter, and a template change that breaks the XML stops generation
  instead of writing a broken input file.
- The placeholders of the yaml's paths (`{cfg}`, `{date}`, `{homefolder}`, …) are filled in **before** rendering,
  by `resolve_job()` in `scripts/path_policy.py`: the templates receive the config and the job with their paths
  already filled in, and write them as they are, e.g. `<FileNameStub>{{ file_list.file_name_stub }}</FileNameStub>`.
  A template never calls `.format()` itself (a test checks this).
- The shell templates are written out exactly as they look, with values inserted as Python's `str()` writes them,
  without quoting or escaping (the yaml checks restrict the values that could break a line, such as
  `cluster.account`). Values that come from free-form yaml text and must stay one shell word, such as the folders
  `submit_job.sh` creates from the stubs, go through the `shell_quote` filter (Python's `shlex.quote()`). Lines
  that hold only a `{% … %}` tag or a `{# … #}` comment vanish from the output; everything else is copied verbatim.
- In the shell templates, `${…}` is bash, not Jinja. A bash `${#array[@]}` contains `{#`, though, which Jinja
  reads as the start of a comment: wrap such a line in `{% raw %}` … `{% endraw %}`.

## Changing a template

1. Edit the template (or `scripts/schema.py`, for the validation, or `scripts/path_policy.py`, for the rules
   about paths).
2. Run the tests, from `quda-laph-run/`:

   ```bash
   python3 -m unittest discover tests
   ```

   `tests/test_render.py` compares every generated file with the golden files in `tests/golden/` and prints the
   difference.
3. If the change of the output is intended, rewrite the golden files and review them before committing:

   ```bash
   python3 tests/test_render.py --update
   git diff tests/golden/
   ```

4. If a template reads a new yaml key, either require it in `scripts/schema.py` or read it with a default
   (`.get("key", default)`): `tests/test_schema.py` fails until you do. See [Testing](Testing.md). If the new key
   is a path, also add it to the field tables `PATHS_FIELDS` or `JOB_PATH_FIELDS` of `scripts/path_policy.py`, so
   that its placeholders are checked and filled in and its folder is created: `tests/test_path_policy.py` fails
   until you do, once a fixture uses a placeholder in it.
5. Update these pages, and `run_details/example.yaml` if the new key is useful there.

# Testing

The repository has two sets of tests, both plain Python `unittest`, which run on a JURECA login node with its
system `python3`:

| Tests | Where to run them | Checks |
| --- | --- | --- |
| `quda-laph-run/tests/` | `quda-laph-run/` | the generated files and the yaml validation |
| `tests/test_docs.py` | the root of the repository | these documentation pages |

The build scripts have no automated tests: they need the cluster, its modules and its GPUs.

## The tests of `quda-laph-run`

```bash
cd quda-laph-run
python3 -m unittest discover tests      # all of them
python3 tests/test_render.py            # one file
fyn run tests/test_render.py            # the same, with fyn providing pyyaml and jinja2
```

They need `pyyaml` and `jinja2`, like the scripts (see
[Running quda_laph jobs](Running-quda_laph-jobs.md#python-and-fyn)), and nothing else: no quda_laph build, no
SLURM.

Run them after any change to a template, to `scripts/render.py` or to `scripts/schema.py`.

### `test_render.py`

For the two fixture yamls in `tests/fixtures/` (`full.yaml`, and `edge.yaml` with the optional keys and edge cases) and
both quda_laph variants (`develop`, `ccmake_compat`), the test renders every generated file of every (config, job)
pair: the input XML, the SLURM script, `submit_job.sh`, the run-log header, and the warnings printed while
rendering. `checks` and `merge` jobs are rendered for `develop` only, since only it can run them. The result is
compared byte for byte with `tests/golden/<fixture>.<variant>.txt`, and a failure prints the difference. Fixed fake
paths, times, hosts and job ids keep the output independent of where and when the test runs.

It also checks that `run_details/example.yaml` renders, the name and content of a run-log file, and the float
formatting of `xml_text()`.

If a change of the output is intended, rewrite the golden files, then review the change with `git diff` before
committing it:

```bash
python3 tests/test_render.py --update
git diff tests/golden/
```

`--update` only works when the file is run directly like this, not through `unittest discover`.

### `test_schema.py`

The central promise of the yaml validation is that **a yaml which passes it always renders**: every key a
template reads without a default has been checked, so a missing key gives a one-line message before anything is
written, never a template error halfway through generation. The test checks this systematically: it deletes each
key of the fixture yamls in turn, and every yaml that `scripts/schema.py` still accepts must render, for both
variants. If a template starts reading a new key, this test fails until the key is either required in
`schema.py` or read with a default (`.get("key", default)`) in the template.

It also pins down the messages for the ensemble keys and the rules of `ensemble.eigensolver`.

## Checks of the documentation

```bash
python3 -m unittest discover tests      # from the root of the repository
```

Nothing else reads these Markdown pages before people do, so `tests/test_docs.py` catches the usual ways in which
documentation goes stale:

- every page starts with its title, and is listed in the index, `docs/README.md`;
- every link to a page or to a file of the repository points to something that exists, and every `#section` to
  an existing heading. This also covers the README and the `docs/…` references in the code and comments of the
  scripts;
- links between pages use the file name (`Run-logs.md#section`), and links to the repository `../path`, so that
  the pages can become a wiki without rewriting (see [About these pages](README.md#about-these-pages));
- the paths of the repository named in the pages (`quda-laph-run/scripts/schema.py`, …) exist;
- the command-line options shown with one of the scripts (`build-quda.sh --repo-path …`) are options of that
  script, and every other option named in the text is an option of one of the scripts (or of a known external
  command);
- the formulas are written so that GitHub renders them: closed delimiters, inline formulas in braces, no macros
  GitHub refuses, no display formulas inside lists or quotes.

Run them after changing a page, renaming a file or a section, or renaming an option of a script. They only need
Python's standard library.

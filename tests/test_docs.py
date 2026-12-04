#!/usr/bin/env python3
"""Checks of the documentation in docs/, of the README, and of the links to them.

The folder docs/ holds the documentation of this repository as Markdown pages (docs/README.md is the
index). Nothing reads these pages before people do, so the tests below catch the usual ways in which
documentation goes stale:

  - links to pages, sections or files that do not exist (any more);
  - pages missing from the index;
  - paths of the repository named in the text that were moved or renamed;
  - command-line options shown with one of the scripts that the script no longer has;
  - references to docs/<page>.md in the code and comments of the scripts that point nowhere;
  - formulas that GitHub would show as raw LaTeX.

Conventions checked here (they are also described in docs/README.md, "About these pages"). They keep the pages
readable in the repository today, and convertible into the pages of a GitHub wiki later with a few mechanical
replacements:

  - the file name is the page name, and the first line of a page is its title: the file name with "-" read as a
    space (docs/Run-logs.md starts with "# Run logs");
  - pages link to each other by bare file name, [text](Run-logs.md#section); to files of the repository with a
    path that starts with "../"; and to the README with ../README.md#section;
  - inline math is written $`{...}`$ (braced) and display math in ```math blocks, outside lists and quotes.

Only Python's standard library is used, so the tests run with any python3 >= 3.9 (also the system python3 of a
JURECA login node), without the test venv.

Usage (from the root of the repository; see docs/Testing.md):
    ./run_checks.sh tests                   # every test of the repository (this file and tests/quda_laph_run/)
    python3 -m unittest discover tests      # the same, with any python3
    python3 tests/test_docs.py              # this file only
"""

import re
import subprocess
import unittest
from pathlib import Path

# ---------------------------------------------------------------------------
# The files that are checked
# ---------------------------------------------------------------------------

# This file is tests/test_docs.py, so the root of the repository is one level above its folder.
ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
INDEX = DOCS / "README.md"  # the index of the documentation (the "Home" page of a future wiki)
README = ROOT / "README.md"  # the README of the repository, which links into docs/

# Every Markdown file of docs/, and the pages among them, by page name (the file name without .md). The index is
# not a page of its own in that sense: it is the list of the pages.
DOC_FILES = sorted(DOCS.glob("*.md"))
PAGES = {path.stem: path for path in DOC_FILES if path != INDEX}
# Every Markdown file whose links, paths and options are checked: the documentation and the README.
DOCUMENTS = DOC_FILES + [README]

# The scripts whose command-line options the documentation shows, by the name used in a command line. A
# documented command such as "./quda-build/build-quda.sh --repo-path /x" is checked against the source of the
# script it names.
SCRIPTS = {
    "build-quda.sh": ROOT / "quda-build" / "build-quda.sh",
    "build-quda-laph.sh": ROOT / "quda-laph-build" / "build-quda-laph.sh",
    "clean-quda.sh": ROOT / "quda-build" / "clean-quda.sh",
    "clean-quda-laph.sh": ROOT / "quda-laph-build" / "clean-quda-laph.sh",
    "generate_jobs.py": ROOT / "quda-laph-run" / "generate_jobs.py",
    "run_jobs.py": ROOT / "quda-laph-run" / "run_jobs.py",
    "convert_to_h5.py": ROOT / "quda-laph-run" / "convert_to_h5.py",
    "analyze_perambulators.py": ROOT / "quda-laph-run" / "analyze_perambulators.py",
    "clean_devel_data.py": ROOT / "quda-laph-run" / "clean_devel_data.py",
    "test_render.py": ROOT / "tests" / "quda_laph_run" / "test_render.py",
    # the development tooling at the root (see docs/Testing.md)
    "setup_test_venv.sh": ROOT / "setup_test_venv.sh",
    "run_checks.sh": ROOT / "run_checks.sh",
}

# A script name in a command line. The look-behind (no letter, digit, "_" or "-" right before it) keeps e.g.
# "build-quda.sh" from matching inside "rebuild-quda.sh"; "build-quda.sh" cannot match "build-quda-laph.sh",
# since ".sh" must follow "build-quda" directly.
SCRIPT_RE = re.compile(r"(?<![\w-])(" + "|".join(re.escape(name) for name in SCRIPTS) + r")")

# A command-line option: "-" or "--", then a letter, then letters, digits, "_" or "-". The look-behind skips the
# "-" inside words and paths, e.g. the "-checkout" of "quda_laph-checkout".
OPTION_RE = re.compile(r"(?<![\w-])(--?[A-Za-z][\w-]*)")

# Long options of other programs that the documentation names on their own (sbatch, srun, pip, git, cmake, the
# reference converters of quda_laph_conversion, nvidia-smi, sacct, ...). An option written alone in inline code, e.g. `--overwrite`, must be either an option of
# one of SCRIPTS or one of these.
EXTERNAL_LONG_OPTIONS = {
    "--account", "--build", "--chdir", "--dependency", "--depth", "--force", "--format", "--gres", "--h5-dir",
    "--install", "--mail-type", "--mail-user", "--output", "--parallel", "--parsable", "--partition", "--query-gpu",
    "--signal", "--target", "--upgrade", "--user",
}  # fmt: skip

# Top-level folders (and files) of the repository. An inline-code word that starts with one of them, e.g.
# `quda-laph-run/scripts/schema.py` or `tests/quda_laph_run/test_render.py`, is a path relative to the root and must
# exist. Other prefixes are relative to a sub-folder (docs often write `scripts/render.py` for
# quda-laph-run/scripts/): the path must exist relative to one of the listed folders.
PATH_BASES = {
    "common/": [ROOT],
    "quda-build/": [ROOT],
    "quda-laph-build/": [ROOT],
    "quda-laph-run/": [ROOT],
    "docs/": [ROOT],
    "tests/": [ROOT],
    "requirements-dev.txt": [ROOT],
    "pytest.ini": [ROOT],
    "ruff.toml": [ROOT],
    "setup_test_venv.sh": [ROOT],
    "run_checks.sh": [ROOT],
    "scripts/": [ROOT / "quda-laph-run"],
    "jinja_templates/": [ROOT / "quda-laph-run"],
    "run_details/": [ROOT / "quda-laph-run"],
    "input_file_xml_imports/": [ROOT / "quda-laph-run" / "jinja_templates"],
    "aux_scripts/": [ROOT / "quda-build", ROOT / "quda-laph-build"],
}

# Path components that only exist after a build, a run or the set-up of the test venv (git-ignored), e.g.
# quda-build/install/quda or .venv/bin/python: paths through them are not checked.
GENERATED_PARTS = {
    "source", "build", "install", "quda_resources", "compile.log", "compile_logs", "jobs", "run_logs",
    "most_recent_run_log.log", "run_analysis", "devel_data", "production_data.csv", "__pycache__", ".venv",
    ".pytest_cache", ".ruff_cache",
}  # fmt: skip

# Characters that mark a placeholder rather than a real path: <name>, {cfg}, *.yaml, …, $VAR.
PLACEHOLDER_CHARS = set("<>{}*…$")


# ---------------------------------------------------------------------------
# Reading Markdown
# ---------------------------------------------------------------------------

# A fenced code block: an opening ``` (with an optional language) at the start of a line, possibly indented (in
# a list) or quoted (">"), its content, and the closing ```.
_FENCED_BLOCK = re.compile(r"^[ \t>]*```(\w*)[ \t]*\n(.*?)^[ \t>]*```[ \t]*$", re.DOTALL | re.MULTILINE)

# An inline code span: a run of backticks, the content, and the same number of backticks, not followed by one
# more. `code` and ``code with a ` inside`` both count.
_INLINE_CODE = re.compile(r"(?<!`)(`+)(?!`)(.+?)(?<!`)\1(?!`)")


def _code_blocks(markdown: str) -> list:
    """The fenced code blocks of *markdown*, as (language, content) pairs, e.g. ("bash", "ls\\n")."""
    return _FENCED_BLOCK.findall(markdown)


def _prose(markdown: str) -> str:
    """*markdown* without its fenced code blocks, whose lines (e.g. shell comments "# ...") are not headings.

    Every removed block is replaced by as many empty lines as it had, so that line numbers stay the same.
    """
    return _FENCED_BLOCK.sub(lambda match: "\n" * match.group(0).count("\n"), markdown)


def _without_inline_code(text: str) -> str:
    """*text* without its inline code spans, in which "[x](y)" is code, not a link."""
    return _INLINE_CODE.sub("", text)


def _without_code_spans(text: str) -> str:
    """*text* without its inline code spans, but with its formulas $`...`$ kept.

    A code span such as `$CMAKE_EXTRA_FLAGS` contains a backtick followed by "$", which would otherwise be taken
    for the end of a formula by the checks of the math delimiters.
    """

    def keep_formulas(match):
        before = match.string[match.start() - 1] if match.start() > 0 else ""
        after = match.string[match.end()] if match.end() < len(match.string) else ""
        return match.group(0) if before == "$" and after == "$" else ""

    return _INLINE_CODE.sub(keep_formulas, text)


def _inline_code(text: str) -> list:
    """The contents of the inline code spans of *text*, stripped, without the formulas $`...`$.

    A formula is written like code with a "$" on each side; its content is LaTeX, not code.
    """
    spans = []
    for match in _INLINE_CODE.finditer(text):
        before = text[match.start() - 1] if match.start() > 0 else ""
        after = text[match.end()] if match.end() < len(text) else ""
        if before == "$" and after == "$":
            continue
        spans.append(match.group(2).strip())
    return spans


def _slug(heading: str) -> str:
    """The anchor GitHub gives to a heading: "## The C++20 patch" has the anchor "the-c20-patch".

    GitHub lowercases the text, drops every character that is not a letter, a digit, a space, "-" or "_" (so
    backticks, dots, commas, "+", ... disappear), and replaces each space with "-".
    """
    text = re.sub(r"[^\w\- ]", "", heading.strip().lower())
    return text.replace(" ", "-")


def _anchors(markdown: str) -> set:
    """The anchors of all headings of a Markdown page.

    A repeated heading gets "-1", "-2", ... appended to its anchor, as on GitHub.
    """
    anchors, seen = set(), {}
    for heading in re.findall(r"^#{1,6}[ \t]+(.+?)[ \t#]*$", _prose(markdown), re.MULTILINE):
        slug = _slug(heading)
        anchors.add(slug if slug not in seen else f"{slug}-{seen[slug]}")
        seen[slug] = seen.get(slug, 0) + 1
    return anchors


def _links(markdown: str) -> list:
    """The targets of the Markdown links and images of a page, as (line number, target) pairs.

    Links in code (fenced blocks and inline code) are not links, so they are left out.
    """
    links = []
    for number, line in enumerate(_prose(markdown).split("\n"), start=1):
        for target in re.findall(r"\]\(\s*([^)\s]+)[^)]*\)", _without_inline_code(line)):
            links.append((number, target))
    return links


def _is_external(target: str) -> bool:
    """Whether a link target is a web address (or an e-mail address) rather than a relative path."""
    return target.startswith(("https://", "http://", "mailto:"))


def _code_lines(markdown: str) -> list:
    """Every line of code of a page: the lines of its fenced blocks and its inline code spans."""
    lines = []
    for _, content in _code_blocks(markdown):
        lines += content.split("\n")
    lines += _inline_code(_prose(markdown))
    return lines


def _read(path: Path) -> str:
    """The text of a file, read as UTF-8 (the pages use characters such as "…" and "×")."""
    return path.read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# Structure of the documentation
# ---------------------------------------------------------------------------


class StructureTest(unittest.TestCase):
    """The index exists, every page has its title, and every page is listed in the index."""

    def test_index_exists(self):
        """docs/README.md is the index, which GitHub shows when the folder docs/ is opened."""
        self.assertTrue(INDEX.is_file(), "docs/README.md is missing")
        self.assertTrue(_read(INDEX).startswith("# "), "docs/README.md does not start with a '# ' title")

    def test_pages_start_with_their_title(self):
        """The first line of docs/Page-Name.md is "# Page Name" (up to capitals and punctuation).

        In a wiki, the page title comes from the file name, so the two must agree.
        """
        for name, path in PAGES.items():
            with self.subTest(page=path.name):
                first_line = _read(path).split("\n", 1)[0]
                self.assertTrue(first_line.startswith("# "), f"{path.name}: the first line is not a '# ' title")
                self.assertEqual(
                    _slug(first_line[2:]),
                    name.lower(),
                    f"{path.name}: the title {first_line!r} does not match the file name",
                )

    def test_index_lists_every_page(self):
        """Every page can be reached from the index (the sidebar of a future wiki)."""
        linked = {target.split("#")[0][: -len(".md")] for _, target in _links(_read(INDEX)) if ".md" in target}
        missing = sorted(set(PAGES) - linked)
        self.assertFalse(missing, f"pages missing from docs/README.md: {missing}")


# ---------------------------------------------------------------------------
# Links
# ---------------------------------------------------------------------------


class LinksTest(unittest.TestCase):
    """Every relative link points to something that exists, in the form the conventions ask for."""

    def test_links_resolve(self):
        """Every relative link points to an existing file or folder, and its #section to an existing heading.

        A link to a code file may carry a line anchor such as #L10 or #L10-L20.
        """
        for path in DOCUMENTS:
            markdown = _read(path)
            for number, target in _links(markdown):
                if _is_external(target):
                    continue
                with self.subTest(file=path.name, line=number, target=target):
                    file_part, _, anchor = target.partition("#")
                    if not file_part:  # a section of the same page
                        self.assertIn(anchor, _anchors(markdown), f"{path.name}:{number}: no section #{anchor}")
                        continue
                    resolved = (path.parent / file_part).resolve()
                    self.assertTrue(resolved.exists(), f"{path.name}:{number}: {file_part} does not exist")
                    self.assertTrue(
                        resolved == ROOT or ROOT in resolved.parents,
                        f"{path.name}:{number}: {file_part} is outside the repository",
                    )
                    if anchor and resolved.suffix == ".md":
                        self.assertIn(
                            anchor,
                            _anchors(_read(resolved)),
                            f"{path.name}:{number}: {file_part} has no section #{anchor}",
                        )
                    elif anchor:
                        self.assertRegex(anchor, r"^L\d+(-L\d+)?$", f"{path.name}:{number}: odd anchor #{anchor}")

    def test_docs_link_style(self):
        """Links in docs/ use the forms a wiki conversion can rewrite mechanically.

        Another page: its bare file name (Run-logs.md); the README: ../README.md; any other file of the
        repository: a path starting with ../ that does not lead back into docs/.
        """
        for path in DOC_FILES:
            for number, target in _links(_read(path)):
                file_part = target.partition("#")[0]
                if _is_external(target) or not file_part:
                    continue
                with self.subTest(file=path.name, line=number, target=target):
                    if file_part.endswith(".md"):
                        self.assertTrue(
                            file_part == "../README.md" or re.fullmatch(r"[\w\-]+\.md", file_part),
                            f"{path.name}:{number}: link to {file_part!r}: write Page-Name.md or ../README.md",
                        )
                    else:
                        self.assertTrue(
                            file_part.startswith("../") and not file_part.startswith("../docs"),
                            f"{path.name}:{number}: link to {file_part!r}: write ../<path in the repository>",
                        )

    def test_readme_links_into_docs(self):
        """The README links to pages as docs/Page-Name.md, never to Markdown files elsewhere."""
        for number, target in _links(_read(README)):
            file_part = target.partition("#")[0]
            if _is_external(target) or not file_part.endswith(".md"):
                continue
            with self.subTest(line=number, target=target):
                self.assertRegex(file_part, r"^docs/[\w\-]+\.md$", f"README.md:{number}: link to {file_part!r}")

    def test_code_references_to_docs_exist(self):
        """Every docs/<page>.md (and #section) named in the code or comments of a tracked file exists.

        Error messages, docstrings and comments of the scripts point users to the documentation, e.g.
        "see docs/Run-logs.md#gpu-monitor". Markdown files are left out (their links are checked above), and so
        is this test file.
        """
        reference = re.compile(r"docs/([\w\-]+\.md)(?:#([\w\-]+))?")
        for path in _tracked_files():
            if path.suffix == ".md" or path == Path(__file__).resolve():
                continue
            for number, line in enumerate(_read(path).split("\n"), start=1):
                for page, anchor in reference.findall(line):
                    where = f"{path.relative_to(ROOT)}:{number}"
                    with self.subTest(where=where, page=page):
                        self.assertTrue((DOCS / page).is_file(), f"{where}: docs/{page} does not exist")
                        if anchor:
                            self.assertIn(anchor, _anchors(_read(DOCS / page)), f"{where}: no section #{anchor}")


def _tracked_files() -> list:
    """The text files of the repository that are under version control (git ls-files).

    Without git (e.g. a copy of the files), fall back to the scripts, templates and yaml files on disk, skipping
    the generated folders.
    """
    suffixes = {".py", ".sh", ".jinja", ".yaml", ".md", ".txt"}
    try:
        out = subprocess.run(["git", "-C", str(ROOT), "ls-files"], capture_output=True, text=True, check=True)
        paths = [ROOT / line for line in out.stdout.splitlines()]
    except (subprocess.CalledProcessError, FileNotFoundError):
        paths = [p for p in ROOT.rglob("*") if not (GENERATED_PARTS | {".git"}) & set(p.relative_to(ROOT).parts)]
    return [p for p in paths if p.is_file() and (p.suffix in suffixes or p.name == ".gitignore")]


# ---------------------------------------------------------------------------
# Paths and options named in the text
# ---------------------------------------------------------------------------


def _path_words(span: str) -> list:
    """The words of an inline code span that are paths of the repository, e.g. `quda-laph-run/scripts/render.py`.

    A word counts if it starts with one of PATH_BASES. Trailing punctuation is dropped, and words with a
    placeholder (<name>, {cfg}, *, …) are skipped.
    """
    words = []
    for word in span.split():
        word = word.rstrip(".,;:)")
        if word.startswith("./"):
            word = word[2:]
        if any(word.startswith(prefix) for prefix in PATH_BASES) and not PLACEHOLDER_CHARS & set(word):
            words.append(word)
    return words


def _is_generated(word: str) -> bool:
    """Whether a path only exists after a build or a run, e.g. quda-build/install/quda, or is a user's file.

    The user's own yaml files in run_details/ (e.g. run_details/my_run.yaml) are not in the repository either:
    only example.yaml is.
    """
    parts = Path(word).parts
    if GENERATED_PARTS & set(parts):
        return True
    return "run_details" in parts and parts[-1] not in ("run_details", "example.yaml")


class PathsAndOptionsTest(unittest.TestCase):
    """Paths and command-line options named in the documentation exist."""

    def test_paths_exist(self):
        """Every path of the repository written in inline code exists (generated paths excepted)."""
        for path in DOCUMENTS:
            for span in _inline_code(_prose(_read(path))):
                for word in _path_words(span):
                    if _is_generated(word):
                        continue
                    prefix = next(prefix for prefix in PATH_BASES if word.startswith(prefix))
                    with self.subTest(file=path.name, path=word):
                        self.assertTrue(
                            any((base / word).exists() for base in PATH_BASES[prefix]),
                            f"{path.name}: `{word}` does not exist",
                        )

    def test_options_shown_with_a_script_exist(self):
        """In a command such as `build-quda.sh --repo-path /x`, every option is an option of that script.

        The command ends at "|", ";", "&&" or a "#" comment. -h and --help are always accepted, since argparse
        provides them without naming them in the source.
        """
        sources = {name: _read(script) for name, script in SCRIPTS.items()}
        for path in DOCUMENTS:
            for line in _code_lines(_read(path)):
                for match in SCRIPT_RE.finditer(line):
                    command = re.split(r"\||;|&&|\s#", line[match.end() :])[0]
                    for option in OPTION_RE.findall(command):
                        if option in ("-h", "--help"):
                            continue
                        with self.subTest(file=path.name, script=match.group(1), option=option):
                            self.assertIn(
                                option,
                                sources[match.group(1)],
                                f"{path.name}: {match.group(1)} has no option {option} ({line.strip()!r})",
                            )

    def test_options_named_alone_exist(self):
        """An option written on its own in inline code, e.g. `--overwrite`, belongs to one of the scripts.

        Options of other programs (sbatch, git, cmake, ...) are listed in EXTERNAL_LONG_OPTIONS. Only long options
        are checked: short ones such as -i or -n mean different things to different programs.
        """
        known = set(EXTERNAL_LONG_OPTIONS)
        for script in SCRIPTS.values():
            known |= set(re.findall(r"--[A-Za-z][\w-]*", _read(script)))
        for path in DOCUMENTS:
            for span in _inline_code(_prose(_read(path))):
                if not span.startswith("-"):
                    continue
                for option in re.findall(r"(?<![\w-])--[A-Za-z][\w-]*", span):
                    with self.subTest(file=path.name, option=option):
                        self.assertIn(option, known, f"{path.name}: `{span}`: {option} is not a known option")


# ---------------------------------------------------------------------------
# Formulas (the same rules as for the wiki of h4lat)
# ---------------------------------------------------------------------------

# Macros that GitHub's math renderer refuses: it then shows "The following macros are not allowed: ..." instead of
# the formula. GitHub does not publish its list; \operatorname is confirmed (write \mathrm{Tr}), the others are
# reported as refused or unsupported by other projects. \slashed is not a MathJax macro at all.
GITHUB_BLOCKED_MACROS = {
    "operatorname", "DeclareMathOperator", "newcommand", "renewcommand", "def", "href", "bm", "boldsymbol",
    "label", "ref", "eqref", "verb", "intertext", "mathds", "colorbox", "fcolorbox", "definecolor", "slashed",
    "require",
}  # fmt: skip


def _formulas(markdown: str) -> list:
    """The formulas of a page, as (line number, TeX, display) triples.

    Display formulas are the ```math blocks (the line number is that of the opening fence); inline formulas are
    the $`...`$ spans outside the fenced code blocks.
    """
    formulas, fence, start, block = [], None, 0, []
    for number, line in enumerate(markdown.split("\n"), start=1):
        opening = re.match(r"^[ \t>]*```(\w*)[ \t]*$", line)
        if fence is None and opening:
            fence, start, block = opening.group(1), number, []
        elif fence is not None and re.match(r"^[ \t>]*```[ \t]*$", line):
            if fence == "math":
                formulas.append((start, "\n".join(block), True))
            fence = None
        elif fence is not None:
            block.append(line)
        else:
            formulas += [(number, tex, False) for tex in re.findall(r"\$`(.+?)`\$", _without_code_spans(line))]
    return formulas


def _is_one_group(tex: str) -> bool:
    """Whether *tex* is a single {...} group, from its first to its last character (\\{ and \\} are not braces)."""
    depth = 0
    for i, char in enumerate(tex):
        if char not in "{}" or (i > 0 and tex[i - 1] == "\\"):
            continue
        depth += 1 if char == "{" else -1
        if depth == 0 and i < len(tex) - 1:
            return False  # the first group closes before the end, e.g. {a} + {b}
    return tex.startswith("{") and depth == 0


class FormulasTest(unittest.TestCase):
    """Formulas are written so that GitHub renders them, in the repository and in a wiki."""

    def test_delimiters_are_balanced(self):
        """Every fenced block is closed, and every inline formula $`...`$ opens and closes on one line.

        An unclosed delimiter raises no error on GitHub: the page just shows the raw LaTeX.
        """
        for path in DOCUMENTS:
            markdown = _read(path)
            with self.subTest(file=path.name):
                fences = re.findall(r"^[ \t>]*```", markdown, re.MULTILINE)
                self.assertEqual(len(fences) % 2, 0, f"{path.name}: a fenced block is not closed")
                for line in _prose(markdown).split("\n"):
                    text = _without_code_spans(line)
                    self.assertEqual(text.count("$`"), text.count("`$"), f"{path.name}: $`...`$ split: {line[:60]!r}")

    def test_no_macros_that_github_refuses(self):
        """No formula uses a macro of GITHUB_BLOCKED_MACROS."""
        for path in DOCUMENTS:
            for number, tex, _ in _formulas(_read(path)):
                blocked = set(re.findall(r"\\([A-Za-z]+)", tex)) & GITHUB_BLOCKED_MACROS
                with self.subTest(file=path.name, line=number):
                    self.assertFalse(blocked, f"{path.name}:{number}: GitHub refuses {sorted(blocked)} in {tex!r}")

    def test_inline_math_is_braced(self):
        """Every inline formula is one braced group, $`{...}`$, so that it is never split over two lines.

        GitHub renders math with MathJax, which lets the browser break an inline formula at its top-level
        operators (=, +, ...) when the line is full, e.g. in a narrow table cell; a braced group cannot be broken.
        """
        for path in DOCUMENTS:
            for number, tex, display in _formulas(_read(path)):
                if not display:
                    with self.subTest(file=path.name, line=number):
                        self.assertTrue(_is_one_group(tex), f"{path.name}:{number}: write $`{{{tex}}}`$")

    def test_math_is_placed_where_github_renders_it(self):
        """No ```math block in a list or a quote, no formula in bold text, no "|" in a formula of a table row."""
        for path in DOCUMENTS:
            for number, line in enumerate(_read(path).split("\n"), start=1):
                with self.subTest(file=path.name, line=number):
                    self.assertIsNone(
                        re.match(r"^([ \t]+|[ \t]*>[ \t>]*)```math", line), f"{path.name}:{number}: math in a list"
                    )
                    for bold in re.findall(r"\*\*(.+?)\*\*", line):
                        self.assertNotIn("$`", bold, f"{path.name}:{number}: formula in bold text")
                    if line.lstrip().startswith("|"):
                        for tex in re.findall(r"\$`(.+?)`\$", _without_code_spans(line)):
                            self.assertNotIn("|", tex, f"{path.name}:{number}: '|' in a formula of a table")


if __name__ == "__main__":
    unittest.main()

#!/usr/bin/env python3
"""Checks of the wiki pages in wiki/, of the other Markdown files of the repository, and of the links to them.

The folder wiki/ holds the pages of the GitHub wiki of this repository (https://github.com/Tag-E/distillation_workspace/wiki),
which .github/workflows/wiki.yml copies to the wiki, unchanged, at every push to main that changes the folder. Nothing
reads these pages before people do, so the tests below catch the usual ways in which documentation goes stale:

  - links to pages, sections or files that do not exist (any more), and pages missing from the sidebar;
  - paths of the repository named in the text that were moved or renamed;
  - command-line options shown with one of the scripts that the script no longer has;
  - references to wiki/<page>.md, or to a wiki page by its address, in the code and comments of the repository that
    point nowhere;
  - formulas that GitHub would show as raw LaTeX.

Conventions checked here (they are also described in .github/CONTRIBUTING.md, "Documentation (wiki)"):

  - the file name is the page name: wiki/Run-logs.md is the page "Run logs". Home.md is the start page, and
    _Sidebar.md and _Footer.md are shown next to and under every page. A page has no "# Title" line, since the wiki
    shows the page name as the title;
  - links to wiki pages are full addresses, https://github.com/Tag-E/distillation_workspace/wiki/Page-Name#section
    (GitHub documents only those for Markdown wikis), and so are links to files of the repository
    (.../blob/main/<path>) and to sections of the README (https://github.com/Tag-E/distillation_workspace#section).
    A link that is only #section points into the same page;
  - "[[" is written only in code: in a wiki, [[Name]] is a link to the page "Name";
  - inline math is written $`{...}`$ (braced) and display math in ```math blocks, outside lists and quotes.

The README, CLAUDE.md (the instructions for Claude Code) and the Markdown files of .github/ (contributing guide,
security policy, pull-request template) are checked too. They live in the repository itself, so they may link to its
files with relative paths, but they link to the documentation by the addresses of the wiki pages.

Only Python's standard library is used, so the tests run with any python3 >= 3.9 (also the system python3 of a
JURECA login node), without the test venv.

Usage (from the root of the repository; see wiki/Testing.md):
    ./run_checks.sh tests                   # every test of the repository (this file and tests/quda_laph_run/)
    python3 -m unittest discover tests      # the same, with any python3
    python3 tests/test_wiki.py              # this file only
"""

import re
import subprocess
import unittest
from pathlib import Path

# ---------------------------------------------------------------------------
# The files that are checked
# ---------------------------------------------------------------------------

# This file is tests/test_wiki.py, so the root of the repository is one level above its folder.
ROOT = Path(__file__).resolve().parents[1]
WIKI = ROOT / "wiki"
HOME = WIKI / "Home.md"  # the start page of the wiki
SIDEBAR = WIKI / "_Sidebar.md"  # shown next to every page
FOOTER = WIKI / "_Footer.md"  # shown under every page
README = ROOT / "README.md"  # the README of the repository, which links to the pages of the wiki
CLAUDE = ROOT / "CLAUDE.md"  # the instructions for Claude Code, which name many paths, options and pages

# The repository on GitHub, its wiki, and the branch that links to files of the repository point to.
REPO_URL = "https://github.com/Tag-E/distillation_workspace"
WIKI_URL = REPO_URL + "/wiki"
BRANCH = "main"

# Every file of wiki/, and the pages among them by page name (the file name without .md, Home included).
# _Sidebar.md and _Footer.md are not pages: GitHub shows them next to and under every page.
WIKI_FILES = sorted(WIKI.glob("*.md"))
PAGES = {path.stem: path for path in WIKI_FILES if not path.name.startswith("_")}
# The other Markdown files of the repository: the README, CLAUDE.md and the files of .github/. The two root files
# are named one by one rather than found with ROOT.glob("*.md"): the root also holds local files that git ignores,
# which are not part of the repository and must not be checked.
OTHER_DOCUMENTS = [README, CLAUDE] + sorted((ROOT / ".github").rglob("*.md"))
# Every Markdown file whose links, paths, options and formulas are checked.
DOCUMENTS = WIKI_FILES + OTHER_DOCUMENTS

# A link to the wiki: the bare address is Home; the page name, a trailing "/" and the #section are optional.
WIKI_LINK = re.compile(re.escape(WIKI_URL) + r"(?:/([\w\-]+))?/?(?:#([\w\-]+))?")
# A link to a file or folder of the repository on its branch, with an optional #section or #L10 line anchor.
REPO_FILE_LINK = re.compile(re.escape(REPO_URL) + r"/(?:blob|tree)/" + BRANCH + r"(?:/([^#]+))?(?:#(.+))?")
# A link to the front page of the repository (which shows the README), with an optional #section of the README.
README_LINK = re.compile(re.escape(REPO_URL) + r"/?(?:#([\w\-]+))?")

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
    "check_h5_files.py": ROOT / "quda-laph-run" / "check_h5_files.py",
    "analyze_perambulators.py": ROOT / "quda-laph-run" / "analyze_perambulators.py",
    "compare_jobs.py": ROOT / "quda-laph-run" / "compare_jobs.py",
    "clean_devel_data.py": ROOT / "quda-laph-run" / "clean_devel_data.py",
    "production_runs.py": ROOT / "quda-laph-run" / "production_runs.py",
    "merge_production.py": ROOT / "quda-laph-run" / "merge_production.py",
    "cleanup_production.py": ROOT / "quda-laph-run" / "cleanup_production.py",
    "test_render.py": ROOT / "tests" / "quda_laph_run" / "test_render.py",
    # the development tooling at the root (see wiki/Testing.md)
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
    "wiki/": [ROOT],
    "tests/": [ROOT],
    "requirements-dev.txt": [ROOT],
    "pytest.ini": [ROOT],
    "ruff.toml": [ROOT],
    "setup_test_venv.sh": [ROOT],
    "run_checks.sh": [ROOT],
    ".github/": [ROOT],
    "CITATION.cff": [ROOT],
    "CLAUDE.md": [ROOT],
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
    "most_recent_run_log.log", "run_analysis", "devel_data", "production_data.csv", "production_runs.csv",
    "merged_data.csv", "__pycache__", ".venv", ".pytest_cache", ".ruff_cache",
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
# Structure of the wiki
# ---------------------------------------------------------------------------


class StructureTest(unittest.TestCase):
    """The start page, the sidebar and the footer exist, page names are valid, and the sidebar lists every page."""

    def test_special_files_exist(self):
        """wiki/ has Home.md (the start page), _Sidebar.md and _Footer.md."""
        for path in (HOME, SIDEBAR, FOOTER):
            with self.subTest(file=path.name):
                self.assertTrue(path.is_file(), f"wiki/{path.name} is missing")

    def test_pages_have_no_title_line(self):
        """No file of wiki/ starts with a "# Title" line: the wiki shows the page name (the file name) as the title."""
        for path in WIKI_FILES:
            with self.subTest(file=path.name):
                self.assertFalse(_read(path).startswith("# "), f"wiki/{path.name}: drop the '# Title' line")

    def test_page_names_are_valid(self):
        """Page names are made of letters, digits, "_" and "-", and differ in more than capitals.

        The page name is the file name, which is also the end of the page's address. The wiki does not distinguish
        capitals, so Run-logs.md and run-logs.md would be the same page.
        """
        seen = {}
        for name in PAGES:
            with self.subTest(page=name):
                self.assertRegex(name, r"^[\w\-]+$", f"wiki/{name}.md: use only letters, digits, '_' and '-'")
                self.assertNotIn(
                    name.lower(), seen, f"wiki/{name}.md: the same page as wiki/{seen.get(name.lower())}.md"
                )
                seen[name.lower()] = name

    def test_sidebar_lists_every_page(self):
        """Every page can be reached from the sidebar, which is shown next to every page."""
        linked = set()
        for _, target in _links(_read(SIDEBAR)):
            match = WIKI_LINK.fullmatch(target)
            if match:
                linked.add(match.group(1) or "Home")  # the bare address of the wiki is Home
        missing = sorted(set(PAGES) - linked)
        self.assertFalse(missing, f"pages missing from wiki/_Sidebar.md: {missing}")


# ---------------------------------------------------------------------------
# Links
# ---------------------------------------------------------------------------


def _target_file(target: str):
    """The file of the repository that the address *target* points to, with its #section ("" if none), or None.

    A wiki page (WIKI_LINK) is its file in wiki/; a file or folder on the branch (REPO_FILE_LINK) is that path; the
    front page of the repository (README_LINK) is the README. Any other address (another site, another repository,
    or a page of GitHub such as .../security/policy) gives None: it is not followed.
    """
    match = WIKI_LINK.fullmatch(target)
    if match:
        return WIKI / f"{match.group(1) or 'Home'}.md", match.group(2) or ""
    match = REPO_FILE_LINK.fullmatch(target)
    if match:
        return ROOT / (match.group(1) or ""), match.group(2) or ""
    match = README_LINK.fullmatch(target)
    if match:
        return README, match.group(1) or ""
    return None


class LinksTest(unittest.TestCase):
    """Every link points to something that exists, in the form the conventions ask for."""

    def _check_file_and_section(self, where: str, path: Path, anchor: str) -> None:
        """Assert that *path* exists inside the repository, and that *anchor* (if any) is one of its sections.

        A Markdown file's anchor must be one of its headings; any other file's anchor a line, #L10 or #L10-L20.
        """
        resolved = path.resolve()  # resolve() removes ".." and follows symbolic links
        self.assertTrue(resolved == ROOT or ROOT in resolved.parents, f"{where}: {path} is outside the repository")
        relative = resolved.relative_to(ROOT)
        self.assertTrue(resolved.exists(), f"{where}: {relative} does not exist")
        if anchor and resolved.suffix == ".md":
            self.assertIn(anchor, _anchors(_read(resolved)), f"{where}: {relative} has no section #{anchor}")
        elif anchor:
            self.assertRegex(anchor, r"^L\d+(-L\d+)?$", f"{where}: odd anchor #{anchor}")

    def test_links_resolve(self):
        """Every link to the wiki, to the repository or within the repository points to an existing page or file.

        Its #section must also exist. Links to other sites are not followed. A relative link (only allowed outside
        wiki/) is resolved from the folder of the file that contains it.
        """
        for path in DOCUMENTS:
            markdown = _read(path)
            name = path.relative_to(ROOT)
            for number, target in _links(markdown):
                where = f"{name}:{number}"
                with self.subTest(file=str(name), line=number, target=target):
                    file_part, _, anchor = target.partition("#")
                    if not file_part:  # a section of the same page
                        self.assertIn(anchor, _anchors(markdown), f"{where}: no section #{anchor}")
                    elif _is_external(target):
                        found = _target_file(target)
                        if found:
                            self._check_file_and_section(where, *found)
                    else:
                        self._check_file_and_section(where, path.parent / file_part, anchor)

    def test_wiki_pages_use_full_addresses(self):
        """In wiki/, every link is a full address, or a #section of the same page.

        The wiki is a separate git repository, in which a relative path such as ../README.md would point nowhere,
        and a bare page name such as Run-logs would depend on the address of the page it is written on.
        """
        for path in WIKI_FILES:
            for number, target in _links(_read(path)):
                with self.subTest(file=path.name, line=number, target=target):
                    self.assertTrue(
                        _is_external(target) or target.startswith("#"),
                        f"wiki/{path.name}:{number}: write the full address instead of {target!r}",
                    )

    def test_no_wiki_link_syntax_outside_code(self):
        """In wiki/, "[[" is written only in code: GitHub's wiki reads [[Name]] in the text as a link to a page."""
        for path in WIKI_FILES:
            for number, line in enumerate(_prose(_read(path)).split("\n"), start=1):
                with self.subTest(file=path.name, line=number):
                    self.assertNotIn(
                        "[[", _without_inline_code(line), f"wiki/{path.name}:{number}: write [[...]] in `code`"
                    )

    def test_other_documents_link_to_the_wiki(self):
        """The README, CLAUDE.md and the files of .github/ link to the documentation by the addresses of the wiki pages.

        A relative link to wiki/<Page>.md would show the raw file in the repository, without the sidebar, and its
        links would leave the version of the repository being read. The folder wiki/ itself may be linked, as the
        source of the pages.
        """
        for path in OTHER_DOCUMENTS:
            for number, target in _links(_read(path)):
                file_part = target.partition("#")[0]
                if _is_external(target) or not file_part:
                    continue
                resolved = (path.parent / file_part).resolve()
                with self.subTest(file=str(path.relative_to(ROOT)), line=number, target=target):
                    self.assertFalse(
                        resolved.parent == WIKI and resolved.suffix == ".md",
                        f"{path.relative_to(ROOT)}:{number}: link the page by its address, {WIKI_URL}/{resolved.stem}",
                    )

    def test_code_references_to_the_wiki_exist(self):
        """Every wiki/<page>.md (and #section), and every address of a wiki page, named in a file of the repository
        exists.

        Error messages, docstrings and comments of the scripts point users to the documentation, e.g.
        "see wiki/Run-logs.md#gpu-monitor"; the workflows, the citation file and the issue templates give the
        address of the wiki. Markdown files are left out (their links are checked above), and so is this test file.
        """
        # A path wiki/<page>.md that is not part of a longer path (the look-behind) or of a wiki address.
        reference = re.compile(r"(?<![\w/.\-])wiki/([\w\-]+\.md)(?:#([\w\-]+))?")
        for path in _tracked_files():
            if path.suffix == ".md" or path == Path(__file__).resolve():
                continue
            for number, line in enumerate(_read(path).split("\n"), start=1):
                where = f"{path.relative_to(ROOT)}:{number}"
                found = [(WIKI / page, anchor) for page, anchor in reference.findall(line)]
                found += [(WIKI / f"{page or 'Home'}.md", anchor) for page, anchor in WIKI_LINK.findall(line)]
                for page, anchor in found:
                    with self.subTest(where=where, page=page.name):
                        self.assertTrue(page.is_file(), f"{where}: wiki/{page.name} does not exist")
                        if anchor:
                            self.assertIn(
                                anchor, _anchors(_read(page)), f"{where}: wiki/{page.name} has no section #{anchor}"
                            )


def _tracked_files() -> list:
    """The text files of the repository: those under version control, and the new ones git does not ignore.

    git ls-files --cached lists the files under version control, and --others --exclude-standard the files that are
    not yet but would be (not ignored by .gitignore), so a new page or workflow is checked before its first commit.
    Without git (e.g. a copy of the files), fall back to every file on disk, skipping the generated folders.
    """
    suffixes = {".py", ".sh", ".jinja", ".yaml", ".yml", ".md", ".txt", ".cff", ".toml", ".ini"}
    try:
        command = ["git", "-C", str(ROOT), "ls-files", "--cached", "--others", "--exclude-standard"]
        out = subprocess.run(command, capture_output=True, text=True, check=True)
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
    only the shipped examples are (example.yaml, example_compute_eigvec.yaml, example_compute_genper.yaml).
    """
    parts = Path(word).parts
    if GENERATED_PARTS & set(parts):
        return True
    shipped = ("example.yaml", "example_compute_eigvec.yaml", "example_compute_genper.yaml")
    return "run_details" in parts and parts[-1] not in ("run_details",) + shipped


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

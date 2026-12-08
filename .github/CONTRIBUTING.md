# Contributing to distillation_workspace

Bug reports, questions and pull requests are welcome. This page says how to report a problem and what a change
needs before it can be merged.

## Reporting a problem

Open an issue with the **Bug report** form. It asks for:

- the commit of this repository (`git rev-parse HEAD`);
- the quda_laph you built: the repository, branch and commit, which the build log `quda-laph-build/compile.log`
  records;
- the command you ran, and the relevant part of its output or of the job's run log.

Issues are public: remove account (budget) names, user names, private paths, tokens and passwords before you paste
anything. **Security problems** are not reported in issues: see the [security policy](SECURITY.md).

## Changing the code

1. **Branch from `main`**, in a fork or (for collaborators) in this repository, and open a pull request into
   `main`.
2. **Run the checks** from the root of the repository:

   ```bash
   ./run_checks.sh    # sets up the test venv on first use, then: tests, ruff, format, shellcheck
   ```

   All four must pass. The same checks run on GitHub for every pull request, on Python 3.9 and 3.12
   ([Testing](https://github.com/Tag-E/distillation_workspace/wiki/Testing)).
3. **Generated files.** A change of a template, or of what `generate_jobs.py` writes, changes the golden files of
   the tests. Rewrite them on purpose, and review the difference before committing it:

   ```bash
   python3 tests/quda_laph_run/test_render.py --update
   git diff tests/quda_laph_run/golden/
   ```

4. **Explain the code.** Every function has a docstring, and comments say what a call does and why it is needed,
   so that a reader who does not know the library can follow. A line that breaks a linter rule on purpose carries
   the linter's comment with the reason (`# noqa: <rule>`, `# fmt: skip`, `# shellcheck disable=SC<code>`).
5. **Document the change in `wiki/`, in the same pull request** (see [Documentation](#documentation-wiki) below).
6. **Say how you tested what GitHub cannot run.** The build scripts and the job scripts need the cluster (its
   modules, GPUs and SLURM). For a change to them, describe in the pull request what you ran on the cluster, and
   with which result.
7. **Commit messages**: a short title line, an empty line, then one `- ` bullet per change.

## Documentation (wiki)

The documentation is the [wiki](https://github.com/Tag-E/distillation_workspace/wiki). Its pages are the Markdown
files of the `wiki/` folder: edit them there, in a pull request like the code. At every push to `main` that changes
`wiki/`, the workflow `.github/workflows/wiki.yml` copies the folder to the wiki (a separate git repository), so
changes made in the web editor of the wiki are overwritten.

- The file name is the page name: `Run-logs.md` is the page "Run logs". A page has no `# Title` line, since the wiki
  shows the page name as the title. `Home.md` is the start page; `_Sidebar.md` and `_Footer.md` are shown on every
  page. Add every new page to `_Sidebar.md`.
- Link to wiki pages with full addresses, `https://github.com/Tag-E/distillation_workspace/wiki/Page-Name#section`:
  GitHub documents only those for Markdown wikis. Link to files of the repository with
  `https://github.com/Tag-E/distillation_workspace/blob/main/<path>`, and to sections of the README with
  `https://github.com/Tag-E/distillation_workspace#section`. The section is the heading in lower case, with spaces
  replaced by `-` and punctuation removed.
- Write `[[` only in code: in a wiki, `[[Name]]` is a link to the page "Name".
- Write inline math as `` $`{…}`$ ``, with the braces: GitHub renders math with MathJax, which otherwise lets the
  browser split a formula over two lines at an operator (=, +, …), e.g. in a table cell. Write display math in a
  ` ```math ` block, outside lists and quotes, and keep formulas out of bold text. GitHub refuses some macros and
  shows "The following macros are not allowed: …" instead of the formula: write `\mathrm{Tr}`, not
  `\operatorname{Tr}`.
- The code and its messages point to pages as `wiki/<Page>.md#section` (readable in a clone on the cluster, without
  a browser).
- `python3 tests/test_wiki.py` checks the links and sections (also those of the README, of these `.github/` files
  and of the `wiki/…` references in the code), the sidebar, the paths and the command-line options named in the
  pages, and the formulas. Check the rendering on the wiki after the merge.

The wiki has to be set up once (maintainer): in *Settings → General → Features*, tick *Wikis* and *Restrict editing
to collaborators only*; open the *Wiki* tab and save a first page with any content, which creates the wiki
repository (the workflow replaces the page); then run the workflow (*Actions → Wiki → Run workflow*), or push a
change to `wiki/`.

## Repository settings (maintainer)

Some protections of the repository are GitHub settings, not files, so they are recorded here. They were set up once
on GitHub and need no maintenance:

- *Settings → Rules → Rulesets*, branch ruleset `main`: it targets the default branch, with *Restrict deletions*,
  *Block force pushes* and *Require linear history*, and an empty bypass list (a user on that list would skip all
  three rules). Commits are still pushed directly to `main`, but its history can't be rewritten or deleted, not even
  by mistake (e.g. `git push --force` from an old clone). A push that contains a merge commit is refused: run
  `git pull --rebase` and push again.
- *Settings → Rules → Rulesets*, tag ruleset `release tags`: it targets the tags `v*`, with *Restrict updates*,
  *Restrict deletions* and *Block force pushes*, and an empty bypass list. A tag such as `v0.9-multi-upstream`
  therefore always points to the commit it was made on.
- *Settings → General → Pull Requests*: *Allow squash merging* and *Allow rebase merging*, but not *Allow merge
  commits* (the ruleset `main` refuses them anyway), and *Automatically delete head branches*.
- *Settings → General → Features*: *Issues* on; *Wikis* on with *Restrict editing to collaborators only*, since the
  workflow overwrites the wiki with `wiki/` anyway; *Discussions*, *Projects* and *Sponsorships* off.
- *Settings → Actions → General*: only actions created by GitHub are allowed, and only pinned to a full commit SHA;
  the default token of a workflow can only read the repository (`wiki.yml` asks for more itself), and can't create
  or approve pull requests; workflows of pull requests from outside contributors wait for approval.
- *Settings → Advanced Security*: private vulnerability reporting (see [SECURITY.md](SECURITY.md)), the dependency
  graph, Dependabot alerts and security updates, CodeQL's default setup, and secret scanning with push protection.

If the history of `main` or a tag really has to change, set the enforcement status of the ruleset to *Disabled*, make
the change, and set it back to *Active*. A secret (password, token) pushed by mistake must be revoked in any case:
the repository is public, and rewriting the history doesn't make the secret private again.

## License

This project is distributed under the GNU General Public License, version 3 or (at your option) any later version
(see [LICENSE](../LICENSE)). By contributing, you agree that your contribution is distributed under the same terms.

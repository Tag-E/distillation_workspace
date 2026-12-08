# Security policy

## Reporting a vulnerability

Please do **not** report a security problem in a public issue. Report it privately through GitHub instead: on the
**Security** tab of the repository, choose **Report a vulnerability**. Only the maintainer sees the report, and the
fix can be prepared before the problem is made public.

Please include what is affected (the script or file, and the commit), how to reproduce the problem, and what an
attacker could do with it. You will get an answer as soon as possible.

## Supported versions

Fixes go into the latest state of `main` (and, once there are releases, into the next release). Older commits are
not patched: update to the latest `main`.

## Scope

The scripts of this repository run with the rights of the person who runs them: on the login nodes of an HPC
system (the build scripts, `generate_jobs.py`, `run_jobs.py`) and in their batch jobs, which are billed to their
budget (the generated SLURM scripts). Examples of problems that matter:

- a value of the run_details yaml that ends up run as shell code, or written outside the paths it names, in a
  generated script (the values are validated by `quda-laph-run/scripts/schema.py` before anything is written);
- a build script that fetches or builds other code than the repository and commit it was asked for;
- private data (account names, paths, credentials) written to files or logs that other users can read.

Out of scope: QUDA and quda_laph themselves (please report to their projects:
[QUDA](https://github.com/lattice/quda), [quda_laph](https://github.com/cosmon-collaboration/quda_laph), or the fork
[Tag-E/quda_laph](https://github.com/Tag-E/quda_laph) for its additions), and the HPC system itself (please report
to its operators).

## Keeping your own data private

Your run_details yaml files (account names, user names, data paths) are git-ignored on purpose. Do not paste them,
run logs with private paths, tokens or passwords into issues or pull requests: everything posted there is public.

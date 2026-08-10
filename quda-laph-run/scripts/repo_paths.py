"""Repo-root discovery and quda_laph build / schema-variant detection.

quda_laph has two buildable branches (see quda-laph-build/aux_scripts/versions.sh) with
genuinely different XML schemas for the tasks this generator produces:

- "develop" registers SMEAR_GAUGE_FIELD, SMEAR_QUARK_FIELD, LAPH_QUARK_PERAMBULATORS,
  LAPH_CHECK_PERAMBULATORS, LAPH_MERGE_PERAMBULATORS, and reads Verbosity/PrintCoefficients/
  ReportGflops as <Task>-level siblings of <QuarkPerambulatorInfo>, plus an optional
  Verbosity/PrintEigenvalues on SMEAR_QUARK_FIELD.
- "ccmake_compat" has no LAPH_CHECK_PERAMBULATORS task at all, reads Verbosity nested
  *inside* <QuarkPerambulatorInfo> instead (full/low/none, tied to coefficient printing),
  and does not read Verbosity/PrintEigenvalues on SMEAR_QUARK_FIELD at all.

Rather than trust the source checkout under quda-laph-build/source/ (which can be re-fetched
independently of the last build and so go stale relative to what's actually installed), we
probe the built binary's raw bytes for literal task/tag names that only exist on one branch.
"""
import os
import subprocess
import sys
from pathlib import Path

SchemaVariant = str  # "develop" | "ccmake_compat" | "unknown"


def find_repo_root() -> Path:
    script_dir = Path(__file__).resolve().parent
    try:
        out = subprocess.run(
            ["git", "-C", str(script_dir), "rev-parse", "--show-toplevel"],
            capture_output=True,
            text=True,
            check=True,
        )
        return Path(out.stdout.strip())
    except (subprocess.CalledProcessError, FileNotFoundError):
        # quda-laph-run/scripts/repo_paths.py -> repo root is two levels up
        return script_dir.parent.parent


def quda_laph_exec_path(repo_root: Path) -> Path:
    return repo_root / "quda-laph-build" / "install" / "quda_laph" / "bin" / "quda_laph"


def require_quda_laph_built(repo_root: Path) -> Path:
    exec_path = quda_laph_exec_path(repo_root)
    if not exec_path.is_file() or not os.access(exec_path, os.X_OK):
        print(
            "quda_laph is not built yet.\n"
            f"Expected executable at: {exec_path}\n"
            "Run ./quda-laph-build/build-quda-laph.sh first, then re-run this generator.",
            file=sys.stderr,
        )
        sys.exit(1)
    return exec_path


def binary_contains(exec_path: Path, needle: str) -> bool:
    return needle.encode() in exec_path.read_bytes()


def detect_schema_variant(exec_path: Path) -> SchemaVariant:
    data = exec_path.read_bytes()
    has_checks = b"LAPH_CHECK_PERAMBULATORS" in data
    has_print_coeffs = b"PrintCoefficients" in data
    if has_checks and has_print_coeffs:
        return "develop"
    if not has_checks and not has_print_coeffs:
        return "ccmake_compat"
    print(
        "Warning: this quda_laph build doesn't match either known schema signature exactly "
        f"(LAPH_CHECK_PERAMBULATORS {'present' if has_checks else 'absent'}, "
        f"PrintCoefficients {'present' if has_print_coeffs else 'absent'}). "
        "Falling back to the more conservative ccmake_compat XML shape for 'perams' jobs; "
        "'checks' jobs will still be refused.",
        file=sys.stderr,
    )
    return "unknown"


_DEVELOP_ONLY_TASKS = {
    "checks": "LAPH_CHECK_PERAMBULATORS",
    "merge": "LAPH_MERGE_PERAMBULATORS",
}


def require_task_supported(variant: SchemaVariant, job_type: str) -> None:
    task_name = _DEVELOP_ONLY_TASKS.get(job_type)
    if task_name and variant != "develop":
        print(
            f"This quda_laph build does not support '{job_type}' jobs "
            f"({task_name} is only registered on the develop branch).\n"
            "Rebuild with: ./quda-laph-build/build-quda-laph.sh   (develop is the default)",
            file=sys.stderr,
        )
        sys.exit(1)

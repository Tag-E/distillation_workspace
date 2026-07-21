"""YAML loading, defaults, and validation for run_details/*.yaml."""
import sys
from pathlib import Path

import yaml

REQUIRED_CLUSTER_KEYS = ["account", "partition"]
REQUIRED_ENSEMBLE_KEYS = [
    "name",
    "lattice_extents",
    "file_format",
    "config_type",
    "cpu_precision",
    "cuda_precision",
    "cuda_sloppy_precision",
    "gluon_stout_smearing",
    "quark_laph_smearing",
    "action",
]


def load_yaml(path: Path) -> dict:
    with open(path) as f:
        return yaml.safe_load(f)


def _fail(yaml_path: Path, message: str) -> None:
    print(f"{yaml_path}: {message}", file=sys.stderr)
    sys.exit(1)


def require(d: dict, dotted_key: str, yaml_path: Path, label: str = None):
    node = d
    for part in dotted_key.split("."):
        if not isinstance(node, dict) or part not in node:
            _fail(yaml_path, f"missing required key '{label or dotted_key}'")
        node = node[part]
    return node


def validate_source_eigvec_entry(entry: dict, where: str, yaml_path: Path) -> None:
    if "source_time" not in entry:
        _fail(yaml_path, f"{where}: missing required key 'source_time'")
    has_indices = "indices" in entry
    has_range = "index_min" in entry or "index_max" in entry
    if has_indices and has_range:
        _fail(
            yaml_path,
            f"{where}: has both 'indices' and 'index_min'/'index_max' - use exactly one",
        )
    if not has_indices and not has_range:
        _fail(yaml_path, f"{where}: needs either 'indices' or 'index_min'+'index_max'")
    if has_range and ("index_min" not in entry or "index_max" not in entry):
        _fail(yaml_path, f"{where}: needs both 'index_min' and 'index_max'")


def _validate_job_slurm(job: dict, extents, i: int, yaml_path: Path) -> None:
    where = f"jobs[{i}].slurm"
    nodes = require(job, "slurm.nodes", yaml_path, label=f"{where}.nodes")
    gpus = require(job, "slurm.gpus_per_node", yaml_path, label=f"{where}.gpus_per_node")
    npart = require(job, "slurm.npartitions", yaml_path, label=f"{where}.npartitions")
    if len(npart) != 4:
        _fail(yaml_path, f"{where}.npartitions must have exactly 4 entries (X Y Z T)")
    for dim_name, extent, part in zip("XYZT", extents, npart):
        if extent % part != 0:
            _fail(
                yaml_path,
                f"{where}.npartitions: {dim_name}={part} does not evenly divide "
                f"lattice extent {extent}",
            )
    product = npart[0] * npart[1] * npart[2] * npart[3]
    if product != nodes * gpus:
        _fail(
            yaml_path,
            f"{where}.npartitions product ({product}) must equal "
            f"nodes*gpus_per_node ({nodes}*{gpus}={nodes * gpus})",
        )


def _validate_mg_preconditioner(mg: dict, where: str, yaml_path: Path) -> None:
    if "num_levels" not in mg or "levels" not in mg:
        _fail(yaml_path, f"{where}: mg_preconditioner needs 'num_levels' and 'levels'")
    # Levels not given explicitly fall back to quda_laph's own built-in defaults (all
    # MGPreconditioner tags except <NumLevels> are optional), so fewer "levels" entries
    # than num_levels is normal - only reject more entries than levels that could exist.
    if len(mg["levels"]) > mg["num_levels"]:
        _fail(
            yaml_path,
            f"{where}: mg_preconditioner.levels has {len(mg['levels'])} entries "
            f"but num_levels={mg['num_levels']}",
        )


def _validate_perambulator_task(task: dict, where: str, yaml_path: Path) -> None:
    require(task, "file_list.file_name_stub", yaml_path, label=f"{where}.file_list.file_name_stub")
    require(task, "file_list.min_file_number", yaml_path, label=f"{where}.file_list.min_file_number")
    require(task, "file_list.max_file_number", yaml_path, label=f"{where}.file_list.max_file_number")
    require(task, "inverter.name", yaml_path, label=f"{where}.inverter.name")
    if task["inverter"].get("mg_preconditioner"):
        _validate_mg_preconditioner(
            task["inverter"]["mg_preconditioner"], f"{where}.inverter.mg_preconditioner", yaml_path
        )
    comp_set = task.get("computation_set")
    if not comp_set:
        _fail(yaml_path, f"{where}: missing required key 'computation_set'")
    for key in ("num_sinks_before_project", "num_sinks_in_project_batch", "num_eigs_in_project_batch"):
        if key not in comp_set:
            _fail(yaml_path, f"{where}.computation_set: missing required key '{key}'")
    computations = comp_set.get("computations")
    if not computations:
        _fail(yaml_path, f"{where}.computation_set: 'computations' must be a non-empty list")
    for k, entry in enumerate(computations):
        validate_source_eigvec_entry(entry, f"{where}.computation_set.computations[{k}]", yaml_path)


def _validate_check_task(task: dict, where: str, yaml_path: Path) -> None:
    require(task, "file_list.file_name_stub", yaml_path, label=f"{where}.file_list.file_name_stub")
    require(task, "file_list.min_file_number", yaml_path, label=f"{where}.file_list.min_file_number")
    require(task, "file_list.max_file_number", yaml_path, label=f"{where}.file_list.max_file_number")
    require(task, "log_file_stub", yaml_path, label=f"{where}.log_file_stub")
    checks = task.get("checks")
    if not checks:
        _fail(yaml_path, f"{where}: 'checks' must be a non-empty list")
    for k, entry in enumerate(checks):
        validate_source_eigvec_entry(entry, f"{where}.checks[{k}]", yaml_path)


def validate_config(config: dict, yaml_path: Path) -> None:
    for key in REQUIRED_CLUSTER_KEYS:
        require(config, f"cluster.{key}", yaml_path)
    gauge_file = require(config, "paths.gauge_config_file", yaml_path)
    if "{cfg}" not in gauge_file:
        _fail(yaml_path, "paths.gauge_config_file must contain a '{cfg}' placeholder")
    for key in REQUIRED_ENSEMBLE_KEYS:
        require(config, f"ensemble.{key}", yaml_path)
    extents = config["ensemble"]["lattice_extents"]
    if len(extents) != 4:
        _fail(yaml_path, "ensemble.lattice_extents must have exactly 4 entries (X Y Z T)")

    jobs = config.get("jobs")
    if not jobs:
        _fail(yaml_path, "'jobs' must be a non-empty list")

    for i, job in enumerate(jobs):
        where = f"jobs[{i}]"
        job_type = job.get("type")
        if job_type not in ("perams", "checks"):
            _fail(yaml_path, f"{where}: 'type' must be 'perams' or 'checks'")
        if not isinstance(job.get("config_number"), int):
            _fail(yaml_path, f"{where}: 'config_number' must be an integer")

        _validate_job_slurm(job, extents, i, yaml_path)

        if job_type == "checks":
            require(job, "check_tasks", yaml_path, label=f"{where}.check_tasks")
            if not job["check_tasks"]:
                _fail(yaml_path, f"{where}: 'check_tasks' must be a non-empty list")
            for j, task in enumerate(job["check_tasks"]):
                _validate_check_task(task, f"{where}.check_tasks[{j}]", yaml_path)
        else:
            require(job, "smeared_gauge_file_name", yaml_path, label=f"{where}.smeared_gauge_file_name")
            require(job, "smeared_quark_file_stub", yaml_path, label=f"{where}.smeared_quark_file_stub")
            require(job, "perambulator_tasks", yaml_path, label=f"{where}.perambulator_tasks")
            if not job["perambulator_tasks"]:
                _fail(yaml_path, f"{where}: 'perambulator_tasks' must be a non-empty list")
            for j, task in enumerate(job["perambulator_tasks"]):
                _validate_perambulator_task(task, f"{where}.perambulator_tasks[{j}]", yaml_path)

    check_unique_job_names(jobs, yaml_path)


def resolve_job_dir_name(job: dict) -> str:
    return job.get("name") or f"{job['type']}_cfg{job['config_number']}"


def check_unique_job_names(jobs, yaml_path: Path) -> None:
    seen = {}
    for job in jobs:
        name = resolve_job_dir_name(job)
        seen.setdefault(name, []).append(job)
    dupes = [name for name, js in seen.items() if len(js) > 1]
    if dupes:
        _fail(
            yaml_path,
            f"duplicate job names (add an explicit 'name:' to disambiguate): {dupes}",
        )

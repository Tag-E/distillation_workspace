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
        return yaml.safe_load(f) or {}


def resolve_yaml_path(explicit: Path, run_details_dir: Path) -> Path:
    if explicit:
        return explicit
    candidates = sorted(p for p in run_details_dir.glob("*.yaml") if p.name != "example.yaml")
    if not candidates:
        print(
            f"No yaml file found in {run_details_dir}.\n"
            "Copy run_details/example.yaml, fill in your account/ensemble/paths, and re-run.",
            file=sys.stderr,
        )
        sys.exit(1)
    if len(candidates) > 1:
        names = ", ".join(p.name for p in candidates)
        print(
            f"Multiple yaml files found in {run_details_dir}: {names}\nPass --yaml to pick one.",
            file=sys.stderr,
        )
        sys.exit(1)
    return candidates[0]


def _fail(yaml_path: Path, message: str) -> None:
    print(f"{yaml_path}: {message}", file=sys.stderr)
    sys.exit(1)


def padded_cfg(cfg: int) -> str:
    return f"{cfg:04d}"


def xml_filename(job: dict, cfg: int) -> str:
    return f"in_params_{job['type']}_cfg{padded_cfg(cfg)}.xml"


def sh_filename(name: str) -> str:
    return f"in_job_{name}.sh"


def out_filename(name: str) -> str:
    return f"{name}.out"


def log_filename(name: str) -> str:
    return f"{name}.log"


def resolve_cfg_list(config: dict, yaml_path: Path, cli_cfg, cli_cfg_range) -> list:
    if cli_cfg is not None and cli_cfg_range is not None:
        _fail(yaml_path, "--cfg and --cfg-range cannot both be given")

    if cli_cfg is not None:
        print(f"Warning: overriding yaml's cfg/cfg_range with --cfg {cli_cfg}", file=sys.stderr)
        cfg_list = [cli_cfg]
    elif cli_cfg_range is not None:
        cmin, cmax, cstep = cli_cfg_range
        print(
            f"Warning: overriding yaml's cfg/cfg_range with --cfg-range {cmin} {cmax} {cstep}",
            file=sys.stderr,
        )
        if cstep == 0:
            _fail(yaml_path, "--cfg-range step must not be 0")
        cfg_list = list(range(cmin, cmax, cstep))
    else:
        has_cfg = "cfg" in config.get("paths", {})
        has_range = "cfg_range" in config.get("paths", {})
        if has_cfg and has_range:
            _fail(yaml_path, "paths: exactly one of 'cfg' or 'cfg_range' is allowed, not both")
        if not has_cfg and not has_range:
            _fail(yaml_path, "paths: exactly one of 'cfg' or 'cfg_range' is required")
        if has_cfg:
            cfg_list = [config["paths"]["cfg"]]
        else:
            cfg_range = config["paths"]["cfg_range"]
            for key in ("min", "max", "step"):
                if key not in cfg_range:
                    _fail(yaml_path, f"paths.cfg_range: missing required key '{key}'")
            if cfg_range["step"] == 0:
                _fail(yaml_path, "paths.cfg_range.step must not be 0")
            cfg_list = list(range(cfg_range["min"], cfg_range["max"], cfg_range["step"]))

    if not cfg_list:
        _fail(
            yaml_path,
            "resolved config number list is empty - check min/max/step "
            "('max' is EXCLUSIVE, like Python's range())",
        )
    print(f"Resolved config numbers: {cfg_list}")
    return cfg_list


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

    gpu_monitor = job["slurm"].get("gpu_monitor", False)
    if not isinstance(gpu_monitor, bool):
        _fail(yaml_path, f"{where}.gpu_monitor must be a boolean (true/false), got {gpu_monitor!r}")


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


def _validate_merge_task(task: dict, where: str, yaml_path: Path) -> None:
    require(task, "output_file_list.file_name_stub", yaml_path, label=f"{where}.output_file_list.file_name_stub")
    require(task, "output_file_list.min_file_number", yaml_path, label=f"{where}.output_file_list.min_file_number")
    require(task, "output_file_list.max_file_number", yaml_path, label=f"{where}.output_file_list.max_file_number")
    input_lists = task.get("input_file_lists")
    if not input_lists:
        _fail(yaml_path, f"{where}: 'input_file_lists' must be a non-empty list")
    for k, entry in enumerate(input_lists):
        entry_where = f"{where}.input_file_lists[{k}]"
        require(entry, "file_name_stub", yaml_path, label=f"{entry_where}.file_name_stub")
        require(entry, "min_file_number", yaml_path, label=f"{entry_where}.min_file_number")
        require(entry, "max_file_number", yaml_path, label=f"{entry_where}.max_file_number")


def validate_config(config: dict, yaml_path: Path) -> None:
    for key in REQUIRED_CLUSTER_KEYS:
        require(config, f"cluster.{key}", yaml_path)
    gauge_file = require(config, "paths.gauge_config_file", yaml_path)
    if "{cfg}" not in gauge_file:
        _fail(yaml_path, "paths.gauge_config_file must contain a '{cfg}' placeholder")
    require(config, "paths.output_dir", yaml_path)
    for key in REQUIRED_ENSEMBLE_KEYS:
        require(config, f"ensemble.{key}", yaml_path)
    extents = config["ensemble"]["lattice_extents"]
    if len(extents) != 4:
        _fail(yaml_path, "ensemble.lattice_extents must have exactly 4 entries (X Y Z T)")

    exp_clover = config["ensemble"]["action"].get("exponential_clover", False)
    if not isinstance(exp_clover, bool):
        _fail(
            yaml_path,
            f"ensemble.action.exponential_clover must be a boolean (true/false), got {exp_clover!r}",
        )

    jobs = config.get("jobs")
    if not jobs:
        _fail(yaml_path, "'jobs' must be a non-empty list")

    for i, job in enumerate(jobs):
        where = f"jobs[{i}]"
        job_type = job.get("type")
        if job_type not in ("perams", "checks", "merge"):
            _fail(yaml_path, f"{where}: 'type' must be 'perams', 'checks', or 'merge'")
        if "config_number" in job:
            _fail(
                yaml_path,
                f"{where}: 'config_number' is no longer a per-job field - "
                "use paths.cfg / paths.cfg_range instead (see run_details/example.yaml)",
            )

        _validate_job_slurm(job, extents, i, yaml_path)

        if job_type == "checks":
            require(job, "check_tasks", yaml_path, label=f"{where}.check_tasks")
            if not job["check_tasks"]:
                _fail(yaml_path, f"{where}: 'check_tasks' must be a non-empty list")
            for j, task in enumerate(job["check_tasks"]):
                _validate_check_task(task, f"{where}.check_tasks[{j}]", yaml_path)
        elif job_type == "merge":
            require(job, "merge_tasks", yaml_path, label=f"{where}.merge_tasks")
            if not job["merge_tasks"]:
                _fail(yaml_path, f"{where}: 'merge_tasks' must be a non-empty list")
            for j, task in enumerate(job["merge_tasks"]):
                _validate_merge_task(task, f"{where}.merge_tasks[{j}]", yaml_path)
        else:
            require(job, "smeared_gauge_file_name", yaml_path, label=f"{where}.smeared_gauge_file_name")
            require(job, "smeared_quark_file_stub", yaml_path, label=f"{where}.smeared_quark_file_stub")
            require(job, "perambulator_tasks", yaml_path, label=f"{where}.perambulator_tasks")
            if not job["perambulator_tasks"]:
                _fail(yaml_path, f"{where}: 'perambulator_tasks' must be a non-empty list")
            for j, task in enumerate(job["perambulator_tasks"]):
                _validate_perambulator_task(task, f"{where}.perambulator_tasks[{j}]", yaml_path)

    check_unique_job_names(jobs, yaml_path)


def _template_key(job: dict) -> str:
    return job.get("name") or job["type"]


def resolve_job_dir_name(job: dict, cfg: int) -> str:
    return f"{_template_key(job)}_cfg{padded_cfg(cfg)}"


def check_unique_job_names(jobs, yaml_path: Path) -> None:
    # Dedup at the template level (name-or-type), independent of cfg: the same template
    # list is applied to every resolved cfg, so a collision at one cfg is a collision at all.
    seen = {}
    for job in jobs:
        key = _template_key(job)
        seen.setdefault(key, []).append(job)
    dupes = [key for key, js in seen.items() if len(js) > 1]
    if dupes:
        _fail(
            yaml_path,
            f"duplicate job names (add an explicit 'name:' to disambiguate): {dupes}",
        )

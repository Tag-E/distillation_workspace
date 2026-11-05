"""Build quda_laph input XML from a parsed run_details yaml, via xml.etree.ElementTree.

Tag placement is verified against quda_laph's actual source (source/task_*.cc,
include/inverter_info.h) on both buildable branches - see scripts/repo_paths.py's module
docstring for the schema differences this module adapts to via the `variant` argument.
"""
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

# ---------------------------------------------------------------------------
# Shared, variant-independent primitives
# ---------------------------------------------------------------------------


def build_lattice_layout_info(ensemble: dict) -> ET.Element:
    e = ET.Element("LatticeLayoutInfo")
    ET.SubElement(e, "XYZTExtents").text = " ".join(str(x) for x in ensemble["lattice_extents"])
    return e


def build_quda_info(ensemble: dict) -> ET.Element:
    e = ET.Element("QudaInfo")
    ET.SubElement(e, "CPUPrecision").text = ensemble["cpu_precision"]
    ET.SubElement(e, "CUDAPrecision").text = ensemble["cuda_precision"]
    ET.SubElement(e, "CUDASloppyPrecision").text = ensemble["cuda_sloppy_precision"]
    return e


def build_gauge_config_info(
    ensemble: dict, gauge_file: str, cfg: int, include_fermion_time_bc: bool
) -> ET.Element:
    e = ET.Element("GaugeConfigurationInfo")
    ET.SubElement(e, "EnsembleName").text = ensemble["name"]
    ET.SubElement(e, "FileFormat").text = ensemble["file_format"]
    ET.SubElement(e, "ConfigType").text = ensemble["config_type"]
    ET.SubElement(e, "FileName").text = gauge_file
    ET.SubElement(e, "ConfigNumber").text = _fmt(cfg)
    if include_fermion_time_bc:
        ET.SubElement(e, "FermionTimeBC").text = ensemble["action"]["fermion_time_bc"]
    return e


def build_gluon_stout_smearing_info(ensemble: dict) -> ET.Element:
    cfg = ensemble["gluon_stout_smearing"]
    e = ET.Element("GluonStoutSmearingInfo")
    ET.SubElement(e, "LinkIterations").text = _fmt(cfg["link_iterations"])
    ET.SubElement(e, "LinkStapleWeight").text = _fmt(cfg["link_staple_weight"])
    return e


def build_quark_laph_smearing_info(ensemble: dict) -> ET.Element:
    cfg = ensemble["quark_laph_smearing"]
    e = ET.Element("QuarkLaphSmearingInfo")
    ET.SubElement(e, "LaphSigmaCutoff").text = _fmt(cfg["laph_sigma_cutoff"])
    ET.SubElement(e, "NumberLaphEigvecs").text = _fmt(cfg["number_laph_eigvecs"])
    return e


def build_quark_action_info(ensemble: dict) -> ET.Element:
    a = ensemble["action"]
    e = ET.Element("QuarkActionInfo")
    ET.SubElement(e, "Name").text = a["name"]
    ET.SubElement(e, "Flavor").text = a["flavor"]
    ET.SubElement(e, "Kappa").text = _fmt(a["kappa"])
    ET.SubElement(e, "clovCoeff").text = _fmt(a["clover_coeff"])
    ET.SubElement(e, "TimeBC").text = a["fermion_time_bc"]
    if a.get("exponential_clover"):
        ET.SubElement(e, "ExponentialClover")
    return e


def build_eigen_solver_info(ensemble: dict) -> ET.Element:
    cfg = ensemble["eigensolver"]
    e = ET.Element("LaphEigenSolverInfo")
    ET.SubElement(e, "ResidualTolerance").text = _fmt(cfg["residual_tolerance"])
    ET.SubElement(e, "MaxIterations").text = _fmt(cfg["max_iterations"])
    ET.SubElement(e, "KrylovDimension").text = _fmt(cfg["krylov_dimension"])
    ET.SubElement(e, "ChebyshevOrder").text = _fmt(cfg["chebyshev_order"])
    ET.SubElement(e, "MaxEigenvalue").text = _fmt(cfg["max_eigenvalue"])
    ET.SubElement(e, "CutoffEigenvalue").text = _fmt(cfg["cutoff_eigenvalue"])
    return e


def build_file_list_info(file_list_cfg: dict, cfg: int) -> ET.Element:
    e = ET.Element("FileListInfo")
    ET.SubElement(e, "FileNameStub").text = file_list_cfg["file_name_stub"].format(cfg=cfg)
    ET.SubElement(e, "MinFileNumber").text = _fmt(file_list_cfg["min_file_number"])
    ET.SubElement(e, "MaxFileNumber").text = _fmt(file_list_cfg["max_file_number"])
    return e


def build_source_eigvec_entry(tag_name: str, entry: dict) -> ET.Element:
    e = ET.Element(tag_name)
    ET.SubElement(e, "SourceTime").text = _fmt(entry["source_time"])
    if "indices" in entry:
        ET.SubElement(e, "SourceLaphEigvecIndices").text = " ".join(str(i) for i in entry["indices"])
    else:
        ET.SubElement(e, "SourceLaphEigvecIndexMin").text = _fmt(entry["index_min"])
        ET.SubElement(e, "SourceLaphEigvecIndexMax").text = _fmt(entry["index_max"])
    return e


def build_check_set(checks: list) -> ET.Element:
    e = ET.Element("CheckSet")
    for c in checks:
        e.append(build_source_eigvec_entry("Check", c))
    return e


def build_computation_set(cfg: dict) -> ET.Element:
    e = ET.Element("ComputationSet")
    ET.SubElement(e, "NumSinksBeforeProject").text = _fmt(cfg["num_sinks_before_project"])
    ET.SubElement(e, "NumSinksInProjectBatch").text = _fmt(cfg["num_sinks_in_project_batch"])
    ET.SubElement(e, "NumEigsInProjectBatch").text = _fmt(cfg["num_eigs_in_project_batch"])
    for c in cfg["computations"]:
        e.append(build_source_eigvec_entry("Computation", c))
    return e


_MG_LEVEL_FIELDS = [
    ("xyzt_block_extents", "XYZTBlockExtents"),
    ("null_space_dim", "NullSpaceDim"),
    ("null_space_solve_steps", "NullSpaceSolveSteps"),
    ("coarse_solver_tolerance", "CoarseSolverTolerance"),
    ("coarse_solver_max_iterations", "CoarseSolverMaxIterations"),
    ("num_pre_smooth", "NumPreSmooth"),
    ("num_post_smooth", "NumPostSmooth"),
]

_MG_TRLM_FIELDS = [
    ("num_vectors", "NumVectors"),
    ("tolerance", "Tolerance"),
    ("max_iterations", "MaxIterations"),
    ("chebyshev_order", "ChebyshevOrder"),
    ("cutoff_eigenvalue", "CutoffEigenvalue"),
]

_MG_TOP_LEVEL_FIELDS = [
    ("load_null_vectors", "LoadNullVectors"),
    ("generate_all_levels", "GenerateAllLevels"),
    ("pre_ortho_null_vectors", "PreOrthoNullVectors"),
    ("post_ortho_null_vectors", "PostOrthoNullVectors"),
    ("run_verify", "RunVerify"),
    ("verbosity", "Verbosity"),
]


def _fmt(value):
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


def _build_mg_level(level_cfg: dict, index: int) -> ET.Element:
    e = ET.Element(f"Level{index}")
    for key, tag in _MG_LEVEL_FIELDS:
        if key in level_cfg:
            value = level_cfg[key]
            if key == "xyzt_block_extents":
                value = " ".join(str(x) for x in value)
            else:
                value = _fmt(value)
            ET.SubElement(e, tag).text = value
    if "trlm_deflation" in level_cfg:
        trlm = level_cfg["trlm_deflation"]
        trlm_e = ET.SubElement(e, "TRLMDeflation")
        for key, tag in _MG_TRLM_FIELDS:
            if key in trlm:
                ET.SubElement(trlm_e, tag).text = _fmt(trlm[key])
    return e


def build_mg_preconditioner(cfg: dict) -> ET.Element:
    e = ET.Element("MGPreconditioner")
    ET.SubElement(e, "NumLevels").text = _fmt(cfg["num_levels"])
    for i, level_cfg in enumerate(cfg["levels"]):
        e.append(_build_mg_level(level_cfg, i))
    for key, tag in _MG_TOP_LEVEL_FIELDS:
        if key in cfg:
            ET.SubElement(e, tag).text = _fmt(cfg[key])
    return e


def build_inverter_info(cfg: dict) -> ET.Element:
    e = ET.Element("InverterInfo")
    ET.SubElement(e, "Name").text = cfg["name"]
    for key, tag in [("tolerance", "Tolerance"), ("max_iterations", "MaxIterations"), ("nkrylov", "NKrylov")]:
        if key in cfg:
            ET.SubElement(e, tag).text = _fmt(cfg[key])
    if cfg.get("mg_preconditioner"):
        e.append(build_mg_preconditioner(cfg["mg_preconditioner"]))
    return e


# ---------------------------------------------------------------------------
# Per-task builders
# ---------------------------------------------------------------------------


def build_smear_gauge_field_task(job: dict, ensemble: dict, gauge_file: str, cfg: int) -> ET.Element:
    task = ET.Element("Task")
    ET.SubElement(task, "Name").text = "SMEAR_GAUGE_FIELD"
    task.append(build_gauge_config_info(ensemble, gauge_file, cfg, include_fermion_time_bc=False))
    task.append(build_gluon_stout_smearing_info(ensemble))
    ET.SubElement(task, "SmearedGaugeFileName").text = job["smeared_gauge_file_name"].format(cfg=cfg)
    return task


def build_smear_quark_field_task(job: dict, ensemble: dict, gauge_file: str, variant: str, cfg: int) -> ET.Element:
    task = ET.Element("Task")
    ET.SubElement(task, "Name").text = "SMEAR_QUARK_FIELD"
    task.append(build_gauge_config_info(ensemble, gauge_file, cfg, include_fermion_time_bc=False))
    task.append(build_gluon_stout_smearing_info(ensemble))
    ET.SubElement(task, "SmearedGaugeFileName").text = job["smeared_gauge_file_name"].format(cfg=cfg)
    task.append(build_quark_laph_smearing_info(ensemble))
    ET.SubElement(task, "SmearedQuarkFileStub").text = job["smeared_quark_file_stub"].format(cfg=cfg)
    task.append(build_eigen_solver_info(ensemble))

    smear_cfg = job.get("smear_quark_field") or {}
    verbosity = smear_cfg.get("verbosity")
    print_eigvals = smear_cfg.get("print_eigenvalues")

    if variant == "develop":
        if verbosity:
            ET.SubElement(task, "Verbosity").text = verbosity
        if print_eigvals:
            ET.SubElement(task, "PrintEigenvalues")
    elif verbosity or print_eigvals:
        print(
            "Warning: smear_quark_field.verbosity/print_eigenvalues have no effect on this "
            "quda_laph build (ccmake_compat) - skipping.",
            file=sys.stderr,
        )
    return task


def build_perambulator_task(
    task_cfg: dict, job: dict, ensemble: dict, gauge_file: str, variant: str, cfg: int
) -> ET.Element:
    task = ET.Element("Task")
    ET.SubElement(task, "Name").text = "LAPH_QUARK_PERAMBULATORS"
    qpi = ET.SubElement(task, "QuarkPerambulatorInfo")
    qpi.append(build_gauge_config_info(ensemble, gauge_file, cfg, include_fermion_time_bc=True))
    qpi.append(build_gluon_stout_smearing_info(ensemble))
    qpi.append(build_quark_laph_smearing_info(ensemble))
    ET.SubElement(qpi, "SmearedQuarkFileStub").text = job["smeared_quark_file_stub"].format(cfg=cfg)
    qpi.append(build_quark_action_info(ensemble))
    qpi.append(build_file_list_info(task_cfg["file_list"], cfg))
    qpi.append(build_inverter_info(task_cfg["inverter"]))

    verbosity = task_cfg.get("verbosity")
    print_coefficients = bool(task_cfg.get("print_coefficients"))

    if variant != "develop":
        # ccmake_compat: Verbosity is nested inside QuarkPerambulatorInfo, and "full" is
        # what triggers coefficient printing - there's no independent PrintCoefficients tag.
        if verbosity:
            ET.SubElement(qpi, "Verbosity").text = verbosity
        if print_coefficients and verbosity != "full":
            print(
                f"Warning: print_coefficients=true has no effect on this quda_laph build "
                f"(ccmake_compat) unless verbosity is 'full' (got {verbosity!r}) - "
                "coefficients will not be printed.",
                file=sys.stderr,
            )

    if task_cfg.get("extra_solution_checks"):
        ET.SubElement(qpi, "ExtraSolutionChecks")

    task.append(build_computation_set(task_cfg["computation_set"]))

    if variant == "develop":
        if verbosity:
            ET.SubElement(task, "Verbosity").text = verbosity
        if print_coefficients:
            ET.SubElement(task, "PrintCoefficients")

    return task


def build_check_task(task_cfg: dict, job: dict, ensemble: dict, gauge_file: str, cfg: int) -> ET.Element:
    task = ET.Element("Task")
    ET.SubElement(task, "Name").text = "LAPH_CHECK_PERAMBULATORS"
    qpi = ET.SubElement(task, "QuarkPerambulatorInfo")
    qpi.append(build_gauge_config_info(ensemble, gauge_file, cfg, include_fermion_time_bc=True))
    qpi.append(build_gluon_stout_smearing_info(ensemble))
    qpi.append(build_quark_laph_smearing_info(ensemble))
    qpi.append(build_quark_action_info(ensemble))
    qpi.append(build_file_list_info(task_cfg["file_list"], cfg))
    task.append(build_check_set(task_cfg["checks"]))
    ET.SubElement(task, "LogFileStub").text = task_cfg["log_file_stub"].format(cfg=cfg)
    return task


def build_merge_task(task_cfg: dict, ensemble: dict, gauge_file: str, cfg: int) -> ET.Element:
    task = ET.Element("Task")
    ET.SubElement(task, "Name").text = "LAPH_MERGE_PERAMBULATORS"
    qpi = ET.SubElement(task, "QuarkPerambulatorInfo")
    qpi.append(build_gauge_config_info(ensemble, gauge_file, cfg, include_fermion_time_bc=True))
    qpi.append(build_gluon_stout_smearing_info(ensemble))
    qpi.append(build_quark_laph_smearing_info(ensemble))
    qpi.append(build_quark_action_info(ensemble))
    qpi.append(build_file_list_info(task_cfg["output_file_list"], cfg))
    inputs = ET.SubElement(task, "InputFileListInfos")
    for input_cfg in task_cfg["input_file_lists"]:
        inputs.append(build_file_list_info(input_cfg, cfg))
    return task


# ---------------------------------------------------------------------------
# gen_perams: LAPH_GENER_PERAMBULATORS (generalized perambulators)
#
# This task only exists on quda_laph branches that add it (based on develop), so its XML
# shape has no variant dependence. Tag names and placement follow doLaphGenerPerambulators()
# in task_quark_perambulators.cc and GenPerambulatorHandler::setComputationSet() in
# perambulator_handler.cc, as well as that branch's aux/input_gen_perambulators_A653.xml.
#
# The layout is the one of quda_laph commit beacecc and later, where the task also computes
# the ordinary perambulators with the same inversions: <QuarkPerambulatorInfo> holds a second
# file list (<PerambulatorFileListInfo>) and <ComputationSet> the two LapH-projection batch
# sizes. Builds from before that commit can't read this layout; repo_paths.py refuses them.
# ---------------------------------------------------------------------------


def build_gen_computation_entry(entry: dict) -> ET.Element:
    """Build one <Computation> of a generalized-perambulator <ComputationSet>.

    It computes J_G(t_f, t, t_i) for source time t_i (<SourceTime>), sink time t_f
    (<SinkTime>), every insertion time t in the given set, and every inserted Dirac matrix G
    of the enclosing <InsertionGammas>. The insertion times are either an explicit list
    (`insertion_times` -> <InsertionTimes>) or an inclusive range (`insertion_time_min`/
    `insertion_time_max`). The source LapH eigenvector indices are written exactly as for
    ordinary perambulators. They are optional here: without them quda_laph uses all of them.
    """
    e = ET.Element("Computation")
    ET.SubElement(e, "SourceTime").text = _fmt(entry["source_time"])
    ET.SubElement(e, "SinkTime").text = _fmt(entry["sink_time"])
    if "insertion_times" in entry:
        ET.SubElement(e, "InsertionTimes").text = " ".join(str(t) for t in entry["insertion_times"])
    else:
        ET.SubElement(e, "InsertionTimeMin").text = _fmt(entry["insertion_time_min"])
        ET.SubElement(e, "InsertionTimeMax").text = _fmt(entry["insertion_time_max"])
    if "indices" in entry:
        ET.SubElement(e, "SourceLaphEigvecIndices").text = " ".join(str(i) for i in entry["indices"])
    elif "index_min" in entry:
        ET.SubElement(e, "SourceLaphEigvecIndexMin").text = _fmt(entry["index_min"])
        ET.SubElement(e, "SourceLaphEigvecIndexMax").text = _fmt(entry["index_max"])
    return e


def build_gen_computation_set(cfg: dict) -> ET.Element:
    """Build the <ComputationSet> of a LAPH_GENER_PERAMBULATORS task from `computation_set`.

    Tag order follows the A653 template: UseMultiSrcInverter, NumSinksBeforeProject,
    NumSinksInProjectBatch, NumEigsInProjectBatch, InsertionGammas, then one <Computation> per
    entry. (quda_laph looks the tags up by name, so the order is for readability only.)
    """
    e = ET.Element("ComputationSet")
    if "use_multi_src_inverter" in cfg:
        # quda_laph reads this tag as text and treats only yes/y (any capitalization it
        # lists) as "yes"; everything else, including "true", silently means "no". So the
        # yaml bool is written as yes/no, never through _fmt() (which would give true/false).
        # When the key is absent the tag is left out and quda_laph's default, yes, applies.
        ET.SubElement(e, "UseMultiSrcInverter").text = "yes" if cfg["use_multi_src_inverter"] else "no"
    # Number of sources inverted together, before the solutions are contracted (generalized
    # perambulators) and projected onto the LapH eigenvectors (ordinary perambulators).
    ET.SubElement(e, "NumSinksBeforeProject").text = _fmt(cfg["num_sinks_before_project"])
    # Tile sizes of that LapH projection (QUDA laphSinkProject): solutions per tile and
    # eigenvectors per tile. Same tags and meaning as in LAPH_QUARK_PERAMBULATORS
    # (build_computation_set()); quda_laph requires both for this task.
    ET.SubElement(e, "NumSinksInProjectBatch").text = _fmt(cfg["num_sinks_in_project_batch"])
    ET.SubElement(e, "NumEigsInProjectBatch").text = _fmt(cfg["num_eigs_in_project_batch"])
    # One <Gamma> per inserted Dirac matrix, a product of factors read left to right. Their
    # order sets the gamma index used in the output files' record keys.
    gammas = ET.SubElement(e, "InsertionGammas")
    for name in cfg["insertion_gammas"]:
        ET.SubElement(gammas, "Gamma").text = str(name)  # str(): an unquoted yaml 1 is an int
    for c in cfg["computations"]:
        e.append(build_gen_computation_entry(c))
    return e


def build_gen_perambulator_task(task_cfg: dict, job: dict, ensemble: dict, gauge_file: str, cfg: int) -> ET.Element:
    """Build one LAPH_GENER_PERAMBULATORS <Task> from a `gen_perambulator_tasks` entry.

    <QuarkPerambulatorInfo> holds the same blocks as for an ordinary perambulator task (see
    build_perambulator_task()), plus a second file list:
      - <FileListInfo> (from `file_list`): the generalized perambulator files. quda_laph
        reads it only among the DIRECT children of <QuarkPerambulatorInfo>, and requires
        exactly one there;
      - <PerambulatorFileListInfo><FileListInfo>...</FileListInfo></PerambulatorFileListInfo>
        (from `perambulator_file_list`): the ordinary perambulator files that the task writes
        with the same inversions, in the LAPH_QUARK_PERAMBULATORS format. The wrapper tag
        keeps this second <FileListInfo> out of the direct children, so the two lists can't
        be confused.
    <SmearedQuarkFileStub> is always set, so the task reads the LapH eigenvectors from the
    files the job's SMEAR_QUARK_FIELD task wrote (or found already on disk). <Verbosity>,
    <PrintCoefficients/> and <ReportGflops/> sit at Task level, as in develop's
    LAPH_QUARK_PERAMBULATORS. <PrintCoefficients/> now also prints the coefficients of the
    ordinary perambulators.
    """
    task = ET.Element("Task")
    ET.SubElement(task, "Name").text = "LAPH_GENER_PERAMBULATORS"
    qpi = ET.SubElement(task, "QuarkPerambulatorInfo")
    qpi.append(build_gauge_config_info(ensemble, gauge_file, cfg, include_fermion_time_bc=True))
    qpi.append(build_gluon_stout_smearing_info(ensemble))
    qpi.append(build_quark_laph_smearing_info(ensemble))
    ET.SubElement(qpi, "SmearedQuarkFileStub").text = job["smeared_quark_file_stub"].format(cfg=cfg)
    qpi.append(build_quark_action_info(ensemble))
    # Generalized perambulator files: a direct child of <QuarkPerambulatorInfo>.
    qpi.append(build_file_list_info(task_cfg["file_list"], cfg))
    # Ordinary perambulator files: the same <FileListInfo> shape, nested in its wrapper tag.
    peramb_files = ET.SubElement(qpi, "PerambulatorFileListInfo")
    peramb_files.append(build_file_list_info(task_cfg["perambulator_file_list"], cfg))
    qpi.append(build_inverter_info(task_cfg["inverter"]))
    if task_cfg.get("extra_solution_checks"):
        ET.SubElement(qpi, "ExtraSolutionChecks")

    task.append(build_gen_computation_set(task_cfg["computation_set"]))

    if task_cfg.get("verbosity"):
        ET.SubElement(task, "Verbosity").text = task_cfg["verbosity"]
    if task_cfg.get("print_coefficients"):
        ET.SubElement(task, "PrintCoefficients")
    if task_cfg.get("report_gflops"):
        ET.SubElement(task, "ReportGflops")
    return task


# ---------------------------------------------------------------------------
# Top-level assembly
# ---------------------------------------------------------------------------


def _gauge_file_for(paths_cfg: dict, cfg: int) -> str:
    return paths_cfg["gauge_config_file"].format(cfg=cfg)


def build_perams_xml(
    job: dict, ensemble: dict, paths_cfg: dict, variant: str, cfg: int, root_verbosity: str = "none"
) -> ET.Element:
    root = ET.Element("QudaLaph")
    ET.SubElement(root, "EchoXML")
    root.append(build_lattice_layout_info(ensemble))
    root.append(build_quda_info(ensemble))
    ET.SubElement(root, "Verbosity").text = root_verbosity
    gauge_file = _gauge_file_for(paths_cfg, cfg)
    root.append(build_smear_gauge_field_task(job, ensemble, gauge_file, cfg))
    root.append(build_smear_quark_field_task(job, ensemble, gauge_file, variant, cfg))
    for task_cfg in job["perambulator_tasks"]:
        root.append(build_perambulator_task(task_cfg, job, ensemble, gauge_file, variant, cfg))
    return root


def build_checks_xml(job: dict, ensemble: dict, paths_cfg: dict, cfg: int, root_verbosity: str = "none") -> ET.Element:
    root = ET.Element("QudaLaph")
    ET.SubElement(root, "EchoXML")
    root.append(build_lattice_layout_info(ensemble))
    root.append(build_quda_info(ensemble))
    ET.SubElement(root, "Verbosity").text = root_verbosity
    gauge_file = _gauge_file_for(paths_cfg, cfg)
    for task_cfg in job["check_tasks"]:
        root.append(build_check_task(task_cfg, job, ensemble, gauge_file, cfg))
    return root


def build_merge_xml(job: dict, ensemble: dict, paths_cfg: dict, cfg: int, root_verbosity: str = "none") -> ET.Element:
    root = ET.Element("QudaLaph")
    ET.SubElement(root, "EchoXML")
    root.append(build_lattice_layout_info(ensemble))
    root.append(build_quda_info(ensemble))
    ET.SubElement(root, "Verbosity").text = root_verbosity
    gauge_file = _gauge_file_for(paths_cfg, cfg)
    for task_cfg in job["merge_tasks"]:
        root.append(build_merge_task(task_cfg, ensemble, gauge_file, cfg))
    return root


def build_gen_perams_xml(
    job: dict, ensemble: dict, paths_cfg: dict, variant: str, cfg: int, root_verbosity: str = "none"
) -> ET.Element:
    """Build the full quda_laph input of a `gen_perams` job.

    Same layout as a `perams` job (and as the template aux/input_gen_perambulators_A653.xml):
    SMEAR_GAUGE_FIELD, then SMEAR_QUARK_FIELD (which still depends on `variant` for its
    optional Verbosity/PrintEigenvalues), then one LAPH_GENER_PERAMBULATORS task per
    gen_perambulator_tasks entry. Each of those writes both the generalized perambulators and
    the ordinary perambulators computed with the same inversions (see
    build_gen_perambulator_task()). Both smearing tasks skip their work when their output files
    already exist, so a gen_perams job that shares its smeared-field stubs with an earlier
    perams job for the same config reuses those fields instead of recomputing them.
    """
    root = ET.Element("QudaLaph")
    ET.SubElement(root, "EchoXML")
    root.append(build_lattice_layout_info(ensemble))
    root.append(build_quda_info(ensemble))
    ET.SubElement(root, "Verbosity").text = root_verbosity
    gauge_file = _gauge_file_for(paths_cfg, cfg)
    root.append(build_smear_gauge_field_task(job, ensemble, gauge_file, cfg))
    root.append(build_smear_quark_field_task(job, ensemble, gauge_file, variant, cfg))
    for task_cfg in job["gen_perambulator_tasks"]:
        root.append(build_gen_perambulator_task(task_cfg, job, ensemble, gauge_file, cfg))
    return root


def write_xml(root: ET.Element, out_path: Path) -> None:
    tree = ET.ElementTree(root)
    ET.indent(tree, space="  ")
    with open(out_path, "w") as f:
        f.write('<?xml version="1.0" encoding="UTF-8"?>\n')
        tree.write(f, encoding="unicode")
        f.write("\n")

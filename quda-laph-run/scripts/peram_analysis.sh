# Sourced by the generated SLURM job script of perams and gen_perams jobs (jinja_templates/slurm_job.sh.jinja), right
# after the HDF5 conversion. Not meant to be executed directly. It runs quda-laph-run/analyze_perambulators.py, the
# quick look at the perambulators the job wrote: one PDF per perambulator file in quda-laph-run/run_analysis/, with
# the pion correlator and checks of the data - see wiki/Perambulator-analysis.md. Only if the job was submitted with
# `run_jobs.py --analyze`.
#
# Call order in the job script (after the HDF5 conversion, which sets H5_STATUS - see scripts/h5_conversion.sh):
#   source ".../scripts/peram_analysis.sh"
#   run_perambulator_analysis <analyze_perambulators.py> <manifest.json> <output folder> [<module> ...]
#
# The switch is the environment variable QUDA_LAPH_RUN_ANALYZE. run_jobs.py sets it to 1 with --analyze (to 0
# without) when it runs the job's submit script, and sbatch hands the environment of the submission on to the job
# (SLURM's default, --export=ALL). By hand: QUDA_LAPH_RUN_ANALYZE=1 bash jobs/<name>_timestamp<timestamp>/submit_job.sh.
#
# It sets these global variables, which scripts/run_log.sh's finalize_run_log() uses for the Result block of the run
# log:
#   ANALYSIS_STATUS        not_requested | skipped | running | ok | problems | failed. "running" while the analysis
#                          runs, so that a job stopped meanwhile (walltime) shows an interrupted analysis; "problems":
#                          the analysis ran, but found missing files or failed checks (exit status 1)
#   ANALYSIS_EXIT          the exit status of analyze_perambulators.py (0 ok, 1 problems found, 2 it could not run),
#                          or 3 when there is no usable Python
#   ANALYSIS_START_EPOCH   when the analysis started (seconds since 1970), ANALYSIS_SECONDS how long it took
# The function always returns 0, and the job script never uses these variables for its exit status: the analysis is
# a quick look, and its outcome must not turn a job whose data is complete into a failed one.
#
# Like run_log.sh and h5_conversion.sh, this file is sourced from the repository when the job RUNS, so an update of
# it also reaches jobs that were generated earlier and are still waiting in the queue.

# Usage: run_perambulator_analysis <analyzer> <manifest> <output folder> [<module> ...]
#   analyzer       quda-laph-run/analyze_perambulators.py of this repository
#   manifest       the job's manifest (scripts/h5_manifest.py): which HDF5 files the job wrote
#   output folder  where the PDFs go: quda-laph-run/run_analysis/ of this repository
#   module ...     environment modules to load on top of those of the HDF5 conversion (cluster.analysis_modules of
#                  the yaml, by default matplotlib), so that python3 can also import matplotlib
run_perambulator_analysis() {
    local analyzer=$1 manifest=$2 output_dir=$3
    shift 3
    # ${VAR:-0}: the value of VAR, or 0 if it is unset or empty.
    if [[ ${QUDA_LAPH_RUN_ANALYZE:-0} != 1 ]]; then
        ANALYSIS_STATUS=not_requested
        echo "Perambulator analysis: not requested (submit with run_jobs.py --analyze to get it)"
        return 0
    fi
    if [[ ${H5_STATUS:-} == skipped ]]; then
        # quda_laph failed, so the conversion did not run: there are no new perambulators to look at.
        ANALYSIS_STATUS=skipped
        echo "Perambulator analysis skipped: quda_laph failed"
        return 0
    fi
    ANALYSIS_STATUS=running
    ANALYSIS_START_EPOCH="$(date +%s)"
    echo "PERAMBULATOR ANALYSIS START $(date "+%Y-%m-%dT%H:%M:%S")"
    # The command that runs the analysis again by hand, on a login node, printed if something goes wrong. printf %q
    # quotes each word for bash (a path with spaces or quotes stays one argument); printf -v stores the result in the
    # variable instead of printing it.
    printf -v ANALYSIS_RERUN 'fyn run %q --jobid %q' "$analyzer" "${SLURM_JOB_ID:-<job id>}"

    # `module load` (Lmod) fails for a module that does not exist; the import check below also catches modules that
    # load but do not provide what is needed. The modules of the HDF5 conversion (numpy, h5py) are loaded already.
    if [[ $# -gt 0 ]] && ! module load "$@"; then
        _analysis_failed 3 "could not load the modules '$*' (cluster.analysis_modules of the yaml)"
        return 0
    fi
    if ! python3 -c "import numpy, h5py, matplotlib" >/dev/null 2>&1; then
        local python
        python=$(command -v python3 || echo 'not found')
        _analysis_failed 3 "python3 ($python) cannot import numpy, h5py and matplotlib - check cluster.h5_modules and \
cluster.analysis_modules"
        return 0
    fi

    # MPLBACKEND=Agg: matplotlib draws into files only, it needs no display (there is none on a compute node).
    # HDF5_USE_FILE_LOCKING=FALSE: as for the conversion, HDF5's file locks fail on some parallel file systems, and
    # the files are only read. Set for this command only. --run-log "" (no run log) is allowed: then no summary is
    # appended. The script's output goes into the job's .out file.
    MPLBACKEND=Agg HDF5_USE_FILE_LOCKING=FALSE \
        python3 -B "$analyzer" --manifest "$manifest" --jobid "${SLURM_JOB_ID:-unknown}" --output-dir "$output_dir" \
        --run-log "${RUN_LOG_FILE:-}"
    ANALYSIS_EXIT=$?
    ANALYSIS_SECONDS=$(( $(date +%s) - ANALYSIS_START_EPOCH ))
    case $ANALYSIS_EXIT in
        0) ANALYSIS_STATUS=ok ;;
        1) ANALYSIS_STATUS=problems ;;
        *) ANALYSIS_STATUS=failed ;;
    esac
    if [[ $ANALYSIS_STATUS != ok ]]; then
        # analyze_perambulators.py has written its summary (what is missing or failed, and why) into the run log.
        echo "Perambulator analysis: $ANALYSIS_STATUS (exit code $ANALYSIS_EXIT) - the job's status is not affected." \
            "Run it again with:" >&2
        printf '  %s\n' "$ANALYSIS_RERUN" >&2  # printf, not echo: the backslashes of %q must stay as they are
    fi
    echo "PERAMBULATOR ANALYSIS END $(date "+%Y-%m-%dT%H:%M:%S") ($ANALYSIS_STATUS, ${ANALYSIS_SECONDS}s)"
    return 0
}

# Usage: _analysis_failed <exit status> <message>
# The analysis could not even start: say why on stderr (the .out file) and in the run log, with the command that runs
# it again by hand.
_analysis_failed() {
    ANALYSIS_STATUS=failed
    ANALYSIS_EXIT=$1
    ANALYSIS_SECONDS=$(( $(date +%s) - ANALYSIS_START_EPOCH ))
    echo "Perambulator analysis FAILED: $2. The job's status is not affected. Run it again with:" >&2
    printf '  %s\n' "$ANALYSIS_RERUN" >&2  # printf, not echo: see run_perambulator_analysis
    if [[ -n "${RUN_LOG_FILE:-}" ]]; then
        {
            echo ""
            echo "--- Perambulator analysis (wiki/Perambulator-analysis.md) ---"
            echo "Status     : FAILED - $2"
            printf 'Rerun      : %s\n' "$ANALYSIS_RERUN"
        } >> "$RUN_LOG_FILE" 2>/dev/null
    fi
    echo "PERAMBULATOR ANALYSIS END $(date "+%Y-%m-%dT%H:%M:%S") ($ANALYSIS_STATUS, ${ANALYSIS_SECONDS}s)"
}

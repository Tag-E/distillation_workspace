# Sourced by the generated SLURM job script of perams and gen_perams jobs (jinja_templates/slurm_job.sh.jinja), right
# after quda_laph has finished, when the yaml's h5_conversion is on (the default). Not meant to be executed directly.
# It runs quda-laph-run/convert_to_h5.py, which converts the binary files the job wrote into HDF5 files, in
# parallel on all nodes of the job's allocation - see docs/H5-conversion.md.
#
# Call order in the job script (after `SRUN_EXIT=$?`):
#   source ".../scripts/h5_conversion.sh"
#   if [[ $SRUN_EXIT -eq 0 ]]; then
#       run_h5_conversion <convert_to_h5.py> <manifest.json> <tasks per node> [<module> ...]
#   else
#       skip_h5_conversion "$SRUN_EXIT"
#   fi
#
# Both set these global variables, which the job script uses for its exit status and scripts/run_log.sh's
# finalize_run_log() for the Result block of the run log:
#   H5_STATUS        ok | failed | skipped. It is "running" while the conversion runs, so a job that is stopped
#                    meanwhile (walltime) shows up as an interrupted conversion.
#   H5_EXIT          the exit status of the conversion: 0 for ok, non-zero exactly when H5_STATUS is failed
#   H5_START_EPOCH   when the conversion started (seconds since 1970), H5_SECONDS how long it took
#
# Like run_log.sh, this file is sourced from the repository when the job RUNS, so an update of it also reaches jobs
# that were generated earlier and are still waiting in the queue.

# Usage: run_h5_conversion <converter> <manifest> <tasks per node> [<module> ...]
#   converter       quda-laph-run/convert_to_h5.py of this repository
#   manifest        the job's manifest (what to convert, written by the job script: see scripts/h5_manifest.py)
#   tasks per node  converter processes per node (the yaml's cluster.h5_tasks_per_node)
#   module ...      environment modules that give a python3 with numpy and h5py (cluster.h5_modules); the job
#                   script started from `module --force purge` (quda-laph-build/aux_scripts/setup_env.sh), so none is
#                   loaded yet. Loaded only now, after quda_laph, so that they cannot change quda_laph's environment.
run_h5_conversion() {
    local converter=$1 manifest=$2 tasks_per_node=$3
    shift 3
    H5_STATUS=running
    H5_START_EPOCH="$(date +%s)"
    echo "H5 CONVERSION START $(date "+%Y-%m-%dT%H:%M:%S")"
    # The command that converts again by hand, printed whenever something goes wrong (in SLURM's output file, and in
    # the run log when the conversion cannot even start). It must work when pasted into bash as it is:
    #   - printf %q writes each word quoted for bash, so that bash reads it back as the same single word: a path
    #     with spaces, quotes, $ or & stays one argument, and plain words such as module names stay as they are;
    #   - printf -v NAME stores the result in the variable NAME instead of printing it (no subshell needed);
    #   - "module load ... && " only comes with modules (they are optional, see the usage above). The $# test is
    #     needed: with no arguments, printf ' %q' would still print one empty word ('').
    local rerun_modules=""
    if [[ $# -gt 0 ]]; then
        printf -v rerun_modules ' %q' "$@"
        rerun_modules="module load${rerun_modules} && "
    fi
    printf -v H5_RERUN '%spython3 %q run --manifest %q' "$rerun_modules" "$converter" "$manifest"

    # `module load` (Lmod) returns a non-zero status when a module does not exist; the import check below also
    # catches modules that load but do not provide what is needed.
    if [[ $# -gt 0 ]] && ! module load "$@"; then
        _h5_conversion_failed 3 "could not load the modules '$*' (cluster.h5_modules of the yaml)"
        return 0
    fi
    if ! python3 -c "import numpy, h5py" >/dev/null 2>&1; then
        _h5_conversion_failed 3 "python3 ($(command -v python3 || echo 'not found')) cannot import numpy and h5py - check cluster.h5_modules"
        return 0
    fi

    # One thread per converter process (they are many already: no thread pools of numpy's BLAS), and no HDF5 file
    # locking (not needed: no two processes open the same HDF5 file with h5py at once; and locking fails on some
    # parallel file systems). Set for this command only; srun passes them on to the processes it starts.
    OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 HDF5_USE_FILE_LOCKING=FALSE \
        python3 -B "$converter" run --manifest "$manifest" --tasks-per-node "$tasks_per_node" \
        --run-log "${RUN_LOG_FILE:-}"
    H5_EXIT=$?
    H5_SECONDS=$(( $(date +%s) - H5_START_EPOCH ))
    if [[ $H5_EXIT -eq 0 ]]; then
        H5_STATUS=ok
    else
        # The converter has already written its own summary (which HDF5 files failed, and why) into the run log.
        H5_STATUS=failed
        echo "H5 conversion FAILED (exit code $H5_EXIT) - the binary files are untouched. Convert again with:" >&2
        # printf '%s', not echo: H5_RERUN holds the backslashes of printf %q, which must come out exactly as they
        # are (echo would turn them into escapes in a shell with xpg_echo set).
        printf '  %s\n' "$H5_RERUN" >&2
    fi
    echo "H5 CONVERSION END $(date "+%Y-%m-%dT%H:%M:%S") ($H5_STATUS, ${H5_SECONDS}s)"
    return 0
}

# Usage: skip_h5_conversion <quda_laph's exit status>
# quda_laph failed: its output may be incomplete (a file it was writing has no record map), so nothing is converted.
skip_h5_conversion() {
    H5_STATUS=skipped
    H5_EXIT=0
    echo "H5 conversion skipped: quda_laph failed (exit code $1)"
}

# Usage: _h5_conversion_failed <exit status> <message>
# The conversion could not even start: say why on stderr (the .out file) and in the run log, with the command that
# converts again by hand.
_h5_conversion_failed() {
    H5_STATUS=failed
    H5_EXIT=$1
    H5_SECONDS=$(( $(date +%s) - H5_START_EPOCH ))
    echo "H5 conversion FAILED: $2. Convert again with:" >&2
    printf '  %s\n' "$H5_RERUN" >&2  # printf, not echo: see run_h5_conversion
    if [[ -n "${RUN_LOG_FILE:-}" ]]; then
        {
            echo ""
            echo "--- H5 conversion (docs/H5-conversion.md) ---"
            echo "Status     : FAILED - $2; the binary files are untouched"
            printf 'Rerun      : %s\n' "$H5_RERUN"
        } >> "$RUN_LOG_FILE" 2>/dev/null
    fi
    echo "H5 CONVERSION END $(date "+%Y-%m-%dT%H:%M:%S") ($H5_STATUS, ${H5_SECONDS}s)"
}

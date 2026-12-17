# Sourced by the generated SLURM job script of perams and gen_perams jobs (jinja_templates/slurm_job.sh.jinja), right
# after quda_laph has finished. Not meant to be executed directly. It runs quda-laph-run/check_h5_files.py, which
# checks the HDF5 files that quda_laph wrote (that each exists, has the expected layout, and is complete) and records
# a production job's files - see wiki/HDF5-files.md#the-check-at-the-end-of-a-job.
#
# Call order in the job script (after `SRUN_EXIT=$?`):
#   source ".../scripts/h5_check.sh"
#   if [[ $SRUN_EXIT -eq 0 ]]; then
#       run_h5_check <check_h5_files.py> <manifest.json> [<module> ...]
#   else
#       skip_h5_check "$SRUN_EXIT"
#   fi
#
# Both set these global variables, which the job script uses for its exit status and scripts/run_log.sh's
# finalize_run_log() for the Result block of the run log (the same names as for the earlier conversion, see
# scripts/h5_conversion.sh, so that run_log.sh reads both):
#   H5_STATUS        ok | failed | skipped. It is "running" while the check runs, so a job that is stopped meanwhile
#                    (walltime) shows up as an interrupted check.
#   H5_EXIT          the exit status of the check: 0 for ok, non-zero exactly when H5_STATUS is failed
#   H5_START_EPOCH   when the check started (seconds since 1970), H5_SECONDS how long it took
#   H5_STEP          "check", so that the Result block of the run log says "H5 check"
#
# Like run_log.sh, this file is sourced from the repository when the job RUNS, so an update of it also reaches jobs
# that were generated earlier and are still waiting in the queue.

# Usage: run_h5_check <checker> <manifest> [<module> ...]
#   checker   quda-laph-run/check_h5_files.py of this repository
#   manifest  the job's manifest (which files quda_laph writes, written by the job script: see scripts/h5_manifest.py)
#   module    environment modules that give a python3 with numpy and h5py (cluster.h5_modules); the job script
#             started from `module --force purge` (quda-laph-build/aux_scripts/setup_env.sh), so none of them is
#             loaded yet. Loaded only now, after quda_laph, so that they cannot change quda_laph's environment.
# H5_STEP is read by scripts/run_log.sh (the Result block of the run log), not here, hence the directive.
# shellcheck disable=SC2034
run_h5_check() {
    local checker=$1 manifest=$2
    shift 2
    H5_STEP=check
    H5_STATUS=running
    H5_START_EPOCH="$(date +%s)"
    echo "H5 CHECK START $(date "+%Y-%m-%dT%H:%M:%S")"
    # The command that checks again by hand, printed whenever something goes wrong (in SLURM's output file, and in
    # the run log when the check cannot even start). It must work when pasted into bash as it is:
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
    printf -v H5_RERUN '%spython3 %q run --manifest %q' "$rerun_modules" "$checker" "$manifest"

    # `module load` (Lmod) returns a non-zero status when a module does not exist; the import check below also
    # catches modules that load but do not provide what is needed.
    if [[ $# -gt 0 ]] && ! module load "$@"; then
        _h5_check_failed 3 "could not load the modules '$*' (cluster.h5_modules of the yaml)"
        return 0
    fi
    if ! python3 -c "import numpy, h5py" >/dev/null 2>&1; then
        _h5_check_failed 3 "python3 ($(command -v python3 || echo 'not found')) cannot import numpy and h5py - check cluster.h5_modules"
        return 0
    fi

    # Inside a SLURM job, the check runs as a one-task srun step: a module-provided h5py may be built with MPI, which
    # must start inside an srun step. --wait=0: no time limit for other tasks (there are none); --kill-on-bad-exit=0:
    # the exit status of the check is the step's. Outside SLURM (by hand on a login node), it runs directly.
    # HDF5_USE_FILE_LOCKING=FALSE: the files are only read, and locking fails on some parallel file systems. Set for
    # this command only; srun passes it on to the process it starts. -B: no __pycache__ written into the repository.
    local launcher=()
    if [[ -n "${SLURM_JOB_ID:-}" ]] && command -v srun >/dev/null 2>&1; then
        launcher=(srun --nodes=1 --ntasks=1 --wait=0 --kill-on-bad-exit=0)
    fi
    HDF5_USE_FILE_LOCKING=FALSE "${launcher[@]}" python3 -B "$checker" run --manifest "$manifest" \
        --run-log "${RUN_LOG_FILE:-}"
    H5_EXIT=$?
    H5_SECONDS=$(( $(date +%s) - H5_START_EPOCH ))
    if [[ $H5_EXIT -eq 0 ]]; then
        H5_STATUS=ok
    else
        # The check has already written its own summary (which files failed, and why) into the run log.
        H5_STATUS=failed
        echo "H5 check FAILED (exit code $H5_EXIT) - see the H5 check block of the run log. Check again with:" >&2
        # printf '%s', not echo: H5_RERUN holds the backslashes of printf %q, which must come out exactly as they
        # are (echo would turn them into escapes in a shell with xpg_echo set).
        printf '  %s\n' "$H5_RERUN" >&2
    fi
    echo "H5 CHECK END $(date "+%Y-%m-%dT%H:%M:%S") ($H5_STATUS, ${H5_SECONDS}s)"
    return 0
}

# Usage: skip_h5_check <quda_laph's exit status>
# quda_laph failed: its files may be incomplete (a killed run leaves the file of its last checkpoint), and the job
# has failed anyway, so nothing is checked.
# H5_STEP is read by scripts/run_log.sh (the Result block of the run log), not here, hence the directive.
# shellcheck disable=SC2034
skip_h5_check() {
    H5_STEP=check
    H5_STATUS=skipped
    H5_EXIT=0
    echo "H5 check skipped: quda_laph failed (exit code $1)"
}

# Usage: _h5_check_failed <exit status> <message>
# The check could not even start: say why on stderr (the .out file) and in the run log, with the command that checks
# again by hand.
_h5_check_failed() {
    H5_STATUS=failed
    H5_EXIT=$1
    H5_SECONDS=$(( $(date +%s) - H5_START_EPOCH ))
    echo "H5 check FAILED: $2. Check again with:" >&2
    printf '  %s\n' "$H5_RERUN" >&2  # printf, not echo: see run_h5_check
    if [[ -n "${RUN_LOG_FILE:-}" ]]; then
        {
            echo ""
            echo "--- H5 check (wiki/HDF5-files.md) ---"
            echo "Status     : FAILED - $2"
            printf 'Rerun      : %s\n' "$H5_RERUN"
        } >> "$RUN_LOG_FILE" 2>/dev/null
    fi
    echo "H5 CHECK END $(date "+%Y-%m-%dT%H:%M:%S") ($H5_STATUS, ${H5_SECONDS}s)"
}

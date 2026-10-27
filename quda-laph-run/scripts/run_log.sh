# Sourced by the generated SLURM script (see quda-laph-run/scripts/slurm_template.py) at
# compute-node runtime. Mirrors common/lib.sh's init_compile_log/finalize_compile_log shape
# (see README's "Build configuration logs"), scoped to quda-laph-run/run_logs/. Appends to the
# run_logs/time_<ts>_jobid_<id>.log file that run_jobs.py wrote at submission time - or, if the
# job was submitted directly with `bash submit_job.sh` (bypassing run_jobs.py, so no such file
# exists yet), builds it from scratch using the RUN_LOG_* vars slurm_template.py always embeds
# into the generated script. Not meant to be executed directly.
#
# Call order from the generated SLURM script:
#   RUN_LOGS_DIR="<repo_root>/quda-laph-run/run_logs"
#   RUN_LOG_JOB_TYPE=... RUN_LOG_CFG=... ... (see slurm_template.py for the full set)
#   source ".../scripts/run_log.sh"
#   init_run_log "$RUN_LOGS_DIR"   # installs the EXIT/TERM traps - no explicit finalize call
#                                    needed, finalize_run_log runs automatically at script exit
#   ... srun ...
#   SRUN_EXIT=$?
#   exit $SRUN_EXIT                # must be the script's actual last statement - see README

# Usage: init_run_log <run_logs_dir>
init_run_log() {
    local run_logs_dir=$1
    mkdir -p "$run_logs_dir"

    # Deliberately NOT `local`: finalize_run_log (invoked later, from the EXIT trap) needs to
    # see these too.
    RUN_LOG_START_EPOCH="$(date +%s)"

    local matches=("$run_logs_dir"/*"_jobid_${SLURM_JOB_ID}.log")
    if [[ -e "${matches[0]}" ]]; then
        # Newest by mtime, in the extremely unlikely case of a job-id-counter wraparound
        # colliding with an old, never-pruned log from a previous era - see README.
        RUN_LOG_FILE="$(ls -t "${matches[@]}" | head -n1)"
        {
            echo ""
            echo "--- Runtime (compute node) ---"
            echo "Dispatched      : $(date -d "@$RUN_LOG_START_EPOCH" '+%Y-%m-%d %H:%M:%S %Z')"
            echo "Node(s)         : ${SLURM_JOB_NODELIST:-$(hostname -f 2>/dev/null || hostname)}"
            echo "Running as      : $(id -un)"
            echo "quda_laph build : ${RUN_LOG_QUDA_LAPH_VARIANT:-<unset>} (schema variant detected at generation"
            echo "                  time - perams/gen_perams jobs' input XML depends on this, see repo_paths.py)"
        } >> "$RUN_LOG_FILE"
    else
        # No submission-time header found - most likely submitted directly via
        # `bash submit_job.sh` rather than run_jobs.py. Build the header from the RUN_LOG_*
        # vars slurm_template.py always embeds, so this path still produces a complete log.
        RUN_LOG_FILE="$run_logs_dir/time_$(date -d "@$RUN_LOG_START_EPOCH" +%Y%m%d_%H%M%S)_jobid_${SLURM_JOB_ID}.log"
        {
            echo "======================================================================"
            echo "Run log: job $SLURM_JOB_ID"
            echo "Note        : no submission-time header found - likely submitted directly"
            echo "              (bash submit_job.sh) rather than via run_jobs.py"
            echo "Job type    : ${RUN_LOG_JOB_TYPE:-<unset>}"
            echo "Cfg         : ${RUN_LOG_CFG:-<unset>}"
            echo "Name        : ${RUN_LOG_NAME:-<unset>}"
            echo "Yaml config : ${RUN_LOG_YAML_PATH:-<unset>}"
            echo "Cluster     : account=${RUN_LOG_CLUSTER_ACCOUNT:-<unset>} partition=${RUN_LOG_CLUSTER_PARTITION:-<unset>}"
            echo "Run dir     : ${RUN_LOG_RUN_DIR:-<unset>}"
            echo "XML path    : ${RUN_LOG_XML_PATH:-<unset>}"
            echo "Script path : ${RUN_LOG_SH_PATH:-<unset>}"
            echo "Out path    : ${RUN_LOG_OUT_PATH:-<unset>}"
            echo "Log path    : ${RUN_LOG_LOG_PATH:-<unset>}"
            echo "GPU monitor : ${RUN_LOG_GPU_MONITOR:-<unset>}"
            echo ""
            echo "--- Runtime (compute node) ---"
            echo "Dispatched      : $(date -d "@$RUN_LOG_START_EPOCH" '+%Y-%m-%d %H:%M:%S %Z')"
            echo "Node(s)         : ${SLURM_JOB_NODELIST:-$(hostname -f 2>/dev/null || hostname)}"
            echo "Running as      : $(id -un)"
            echo "quda_laph build : ${RUN_LOG_QUDA_LAPH_VARIANT:-<unset>} (schema variant detected at generation"
            echo "                  time - perams/gen_perams jobs' input XML depends on this, see repo_paths.py)"
        } >> "$RUN_LOG_FILE"
    fi

    trap 'finalize_run_log $?' EXIT
    # SLURM's walltime-warning signal - convert to a normal exit so the EXIT trap above fires
    # exactly once, with a real (143 = 128+15) status. Best-effort only: if the cluster's grace
    # window before the follow-up SIGKILL is too short for finalize_run_log's sacct round-trip
    # to complete, the footer may be partial or missing entirely - same limitation class as
    # common/lib.sh's documented SIGKILL gap for build logs.
    trap 'exit 143' TERM
}

# Installed as an EXIT trap by init_run_log - runs no matter how the script exits: falling off
# the end, an explicit `exit N`, or a caught SIGTERM converted to exit 143 above.
#
# IMPORTANT: never call `exit` in here. The real exit code is whatever was already current when
# the trap fired (passed in as $1); an explicit `exit` here would overwrite that real code.
finalize_run_log() {
    local exit_code=$1
    set +e   # best-effort footer: a failure here must not mask the real job status

    if [[ -n "${NVIDIA_SMI_PID:-}" ]]; then
        # Defensive backstop for a signal landing mid-srun, before the script's own cleanup
        # line ever runs. No-op if already dead.
        kill "$NVIDIA_SMI_PID" 2>/dev/null || true
    fi

    local end_epoch duration status
    end_epoch="$(date +%s)"
    duration=$(( end_epoch - RUN_LOG_START_EPOCH ))
    if [[ "$exit_code" == 0 ]]; then status="success"; else status="failed"; fi

    {
        echo ""
        echo "--- Result ---"
        echo "Run ended : $(date -d "@$end_epoch" '+%Y-%m-%d %H:%M:%S %Z')"
        echo "Duration  : ${duration}s (self-measured, epoch-diff; independent of sacct)"
        echo "Status    : $status (exit code $exit_code)"
        echo "Caveat    : sacct's State below may still read RUNNING/COMPLETING for the"
        echo "            top-level job id for a while after this - accounting is only"
        echo "            finalized once the whole batch script has exited. Status above is"
        echo "            this script's own \$? at exit time, not re-derived from sacct."
        echo ""
        echo "--- sacct ---"
        if command -v sacct >/dev/null 2>&1; then
            sacct -j "$SLURM_JOB_ID" --format=JobID,JobName,Partition,State,Elapsed,TimeLimit,NNodes,NCPUS,CPUTime,TotalCPU,MaxRSS,ReqMem,ExitCode,AllocTRES%40
        else
            echo "(sacct not found on PATH on this compute node - accounting stats unavailable)"
        fi
        echo "======================================================================"
    } >> "$RUN_LOG_FILE" 2>&1

    echo "Run log      : $RUN_LOG_FILE"
}

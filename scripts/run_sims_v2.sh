#!/usr/bin/env bash
# Spec v2 §9.2-9.3 simulations for v2 (dataset arms) and v1 (strategy arms) vLLM pools.
# Each model's runs start as soon as run_full.py logs "[done] v1" for it (both pools complete);
# every (set, model, oracle column, sampling) config is its own single-threaded process.
# Sensitivity (alpha x B) and the shuffled-arms null need all models of a set, so they run last.
set -uo pipefail
cd "$(dirname "$0")/.."
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 PYTHONWARNINGS=ignore
PY=./.venv/bin/python
LOG=logs_v2/sims
mkdir -p "$LOG"
MODELS=("Qwen2.5-Coder-7B-Instruct" "gemma-4-E4B-it" "phi-4")
declare -A ODIR=([v2]=results/oracle_v2_vllm [v1]=results/oracle_vllm)
declare -A SDIR=([v2]=results/sim_metrics_v2_vllm [v1]=results/sim_metrics_vllm)
pids=()

run() {  # name, args...
  local name=$1; shift
  ( $PY run_crn_sim.py "$@" > "$LOG/$name.log" 2>&1; echo "[sim] $name exit=$?" ) &
  pids+=($!)
}

for m in "${MODELS[@]}"; do
  until grep -q "\[done\] v1 results/oracle_vllm/oracle_${m}.parquet" logs_v2/full_run.log 2>/dev/null; do
    if ! kill -0 "$(cat logs_v2/full_run.pid)" 2>/dev/null && \
       ! grep -q "\[done\] v1 results/oracle_vllm/oracle_${m}.parquet" logs_v2/full_run.log; then
      echo "[sim] run_full.py exited before finishing $m; stopping"; wait; exit 1
    fi
    sleep 20
  done
  echo "[sim] pools ready for $m; launching"
  for s in v2 v1; do
    common=(--oracle-dir "${ODIR[$s]}" --out-dir "${SDIR[$s]}" --models "$m" --no-sweep)
    for samp in perm iid; do
      run "${s}_${m}_primary_${samp}" "${common[@]}" --sampling "$samp"
      run "${s}_${m}_icdonly_${samp}" "${common[@]}" --sampling "$samp" --cwe-col cwe_list_icd_only
    done
    [ "$s" = v2 ] && run "v2_${m}_raw_perm" "${common[@]}" --sampling perm --cwe-col cwe_list_raw
    ( $PY scripts/null_headroom.py --oracle-dir "${ODIR[$s]}" --models "$m" --reps 200 --R 50 \
        --out "${SDIR[$s]}/null_headroom_${m}.csv" > "$LOG/${s}_${m}_null.log" 2>&1
      echo "[sim] ${s}_${m}_null exit=$?" ) &
    pids+=($!)
  done
done

# alpha x B sensitivity over all models of each set (primary oracle, perm replay); outer bootstrap off
# because summaries for these files are already written by the primary runs above.
for s in v2 v1; do
  ( $PY run_crn_sim.py --oracle-dir "${ODIR[$s]}" --out-dir "${SDIR[$s]}/sens_run" --no-sweep --outer 0 \
      --sensitivity > "$LOG/${s}_sensitivity.log" 2>&1
    mv "${SDIR[$s]}/sens_run/sensitivity.csv" "${SDIR[$s]}/sensitivity.csv" 2>/dev/null
    echo "[sim] ${s}_sensitivity exit=$?" ) &
  pids+=($!)
done
wait "${pids[@]}"
echo "[sim] ALL DONE"

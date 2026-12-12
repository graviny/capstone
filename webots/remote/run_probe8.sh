#!/usr/bin/env bash
# Probe v8 (docs/probe8_design.md): batch picking, XL layout (800 slots), big fleets. In this order, each with its
# own result file (hours for 12 workers; about 17-18 h in all):
#   inputs  XL scenario sets (16 days x 2 error types; the large-layout sets are probe v3's) (~1 h)
#   main    team / H / 4 batching rules, 4 conditions x 2 error types x 16 days (~11 h)   -> probe8_study_main_*
#   reads   passive reads off, H and the seed rule (~4 h)                                -> probe8_study_reads_*
#   cap5    5 cartons a trip (~2.5 h)                                                    -> probe8_study_cap5_*
#   all     everything in one file (nothing runs again)                                  -> probe8_study_all_*
#   bash webots/remote/run_probe8.sh [workers] [stages, default main,reads,cap5,all]
# A stopped run resumes (same command). Send the last RESULT FILE.
set -euo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
# shellcheck disable=SC1091
source "$REPO/.runtime/env.sh"
WORKERS="${1:-}"
STAGES=",${2:-main,reads,cap5,all},"
if pgrep -f "bound_study.py|bound_inputs.py|cem_info.py|distil_rollout.py|webots_passive.py|webots_validation.py" >/dev/null; then
  echo "another study is still running (pgrep -af \"bound_study|bound_inputs|cem_info|distil_rollout|webots_\"); stop it first"
  exit 1
fi
cd "$REPO/webots"
mkdir -p results
LOG=results/run_probe8.log
DESIGN=experiments/probe8_study.json
has() { [[ "$STAGES" == *",$1,"* ]]; }
study() {   # profile
  echo "=== probe v8 $1 $(date -u +%Y-%m-%dT%H:%M:%SZ)" | tee -a "$LOG"
  "$PY" tools/bound_study.py --design "$DESIGN" --profile "$1" ${WORKERS:+--workers "$WORKERS"} 2>&1 | tee -a "$LOG"
  echo "RESULT FILE: $REPO/webots/$(ls -1t results/probe8_study_"$1"_*.json.gz | head -1)" | tee -a "$LOG"
}
echo "=== probe v8 inputs $(date -u +%Y-%m-%dT%H:%M:%SZ), stages ${STAGES//,/ }" | tee -a "$LOG"
"$PY" tools/bound_inputs.py --design "$DESIGN" 2>&1 | tee -a "$LOG"
has main && study main
has reads && study reads
has cap5 && study cap5
has all && study all
echo "=== done $(date -u +%Y-%m-%dT%H:%M:%SZ). Send the last RESULT FILE above." | tee -a "$LOG"

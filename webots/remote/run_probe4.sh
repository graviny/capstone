#!/usr/bin/env bash
# Probe v4 + holdout (docs/probe4_design.md), in this order, each with its own result file:
#   1. holdout   (reserved Sep-Oct days, opened once; ~1.5 h)          -> holdout_study_main_*.json.gz
#   2. baselines (passive reads vs explicit verification; ~3 h)        -> probe4_study_baselines_*.json.gz
#   3. learning  (CEM with mu = 0 and 20; ~4 h), then its evaluation  -> probe4_study_learned_*.json.gz
#   4. all       (baselines + learned in one file; nothing runs again) -> probe4_study_all_*.json.gz
#   bash webots/remote/run_probe4.sh [workers]
# A stopped run resumes. Send the holdout file and the last probe4 file.
set -euo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
# shellcheck disable=SC1091
source "$REPO/.runtime/env.sh"
WORKERS="${1:-}"
if pgrep -f "bound_study.py|bound_inputs.py|cem_info.py|webots_passive.py" >/dev/null; then
  echo "another study is still running (pgrep -af \"bound_study|bound_inputs|cem_info|webots_passive\"); stop it first"
  exit 1
fi
cd "$REPO/webots"
mkdir -p results
LOG=results/run_probe4.log
study() {   # design profile prefix
  echo "=== $1 $2 $(date -u +%Y-%m-%dT%H:%M:%SZ)" | tee -a "$LOG"
  "$PY" tools/bound_study.py --design "$1" --profile "$2" ${WORKERS:+--workers "$WORKERS"} 2>&1 | tee -a "$LOG"
  echo "RESULT FILE: $REPO/webots/$(ls -1t results/"$3"_"$2"_*.json.gz | head -1)" | tee -a "$LOG"
}
echo "=== inputs $(date -u +%Y-%m-%dT%H:%M:%SZ)" | tee -a "$LOG"
"$PY" tools/bound_inputs.py --design experiments/holdout_study.json 2>&1 | tee -a "$LOG"
"$PY" tools/bound_inputs.py --design experiments/probe4_study.json 2>&1 | tee -a "$LOG"
study experiments/holdout_study.json main holdout_study
study experiments/probe4_study.json baselines probe4_study
echo "=== learning $(date -u +%Y-%m-%dT%H:%M:%SZ)" | tee -a "$LOG"
"$PY" tools/cem_info.py --design experiments/probe4_study.json ${WORKERS:+--workers "$WORKERS"} 2>&1 | tee -a "$LOG"
study experiments/probe4_study.json learned probe4_study
study experiments/probe4_study.json all probe4_study
echo "=== done $(date -u +%Y-%m-%dT%H:%M:%SZ). Send the holdout file and the last probe4 file." | tee -a "$LOG"

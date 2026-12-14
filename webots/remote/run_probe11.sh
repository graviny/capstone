#!/usr/bin/env bash
# Probe v11 (docs/probe11_design.md): the inbound flow. In this order:
#   screen   putaways in the candidate window, + bonus, cross-docking, window + cross-docking; training days (~8 h)
#            -> probe11_study_screen_*
#   train    CEM for the putaway bonus weights (window + cross-docking), training days (~2.5 h)
#   confirm  baseline, the learned policy and every candidate that passed screening; evaluation days (~3-8 h)
#            -> probe11c_study_confirm_*
#   bash webots/remote/run_probe11.sh [workers] [stages, default screen,train,confirm]
# Hours are for 12 workers. Scenario files are probe v9's and v8's (nothing to generate if they ran here).
# A stopped run resumes (same command). Send both RESULT FILEs.
set -euo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
# shellcheck disable=SC1091
source "$REPO/.runtime/env.sh"
WORKERS="${1:-}"
STAGES=",${2:-screen,train,confirm},"
if pgrep -f "bound_study.py|bound_inputs.py|cem_info.py|cem_prio.py|distil_rollout.py|webots_passive.py|webots_validation.py" >/dev/null; then
  echo "another study is still running (pgrep -af \"bound_study|bound_inputs|cem_|distil_rollout|webots_\"); stop it first"
  exit 1
fi
cd "$REPO/webots"
mkdir -p results
LOG=results/run_probe11.log
DESIGN=experiments/probe11_study.json
has() { [[ "$STAGES" == *",$1,"* ]]; }
echo "=== probe v11 inputs $(date -u +%Y-%m-%dT%H:%M:%SZ), stages ${STAGES//,/ }" | tee -a "$LOG"
"$PY" tools/bound_inputs.py --design "$DESIGN" 2>&1 | tee -a "$LOG"
if has screen; then
  echo "=== probe v11 screen $(date -u +%Y-%m-%dT%H:%M:%SZ)" | tee -a "$LOG"
  "$PY" tools/bound_study.py --design "$DESIGN" --profile screen ${WORKERS:+--workers "$WORKERS"} 2>&1 | tee -a "$LOG"
  echo "RESULT FILE: $REPO/webots/$(ls -1t results/probe11_study_screen_*.json.gz | head -1)" | tee -a "$LOG"
fi
if has train; then
  echo "=== probe v11 training $(date -u +%Y-%m-%dT%H:%M:%SZ)" | tee -a "$LOG"
  "$PY" tools/cem_prio.py --design "$DESIGN" ${WORKERS:+--workers "$WORKERS"} 2>&1 | tee -a "$LOG"
fi
if has confirm; then
  SCREEN="$(ls -1t results/probe11_study_screen_*.json.gz | head -1)"
  "$PY" tools/probe11_report.py "$SCREEN" --confirm-design results/probe11c_study.json 2>&1 | tee -a "$LOG"
  "$PY" tools/bound_inputs.py --design results/probe11c_study.json 2>&1 | tee -a "$LOG"
  echo "=== probe v11 confirm $(date -u +%Y-%m-%dT%H:%M:%SZ)" | tee -a "$LOG"
  "$PY" tools/bound_study.py --design results/probe11c_study.json --profile confirm ${WORKERS:+--workers "$WORKERS"} 2>&1 | tee -a "$LOG"
  echo "RESULT FILE: $REPO/webots/$(ls -1t results/probe11c_study_confirm_*.json.gz | head -1)" | tee -a "$LOG"
fi
echo "=== done $(date -u +%Y-%m-%dT%H:%M:%SZ). Send the RESULT FILEs above." | tee -a "$LOG"

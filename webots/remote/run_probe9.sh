#!/usr/bin/env bash
# Probe v9 screening (docs/probe9_design.md): three changes on top of batch picking, on probe v4's 16 training days.
#   inputs  XL scenario sets for the training days (16 days x 2 error types; the large sets are probe v3's) (~1 h)
#   screen  batch_fcfs and 5 candidates, 3 conditions x 2 error types x 16 days (~9-10 h)  -> probe9_study_screen_*
#   bash webots/remote/run_probe9.sh [workers]
# Hours are for 12 workers. A stopped run resumes (same command). Send the last RESULT FILE.
set -euo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
# shellcheck disable=SC1091
source "$REPO/.runtime/env.sh"
WORKERS="${1:-}"
if pgrep -f "bound_study.py|bound_inputs.py|cem_info.py|distil_rollout.py|webots_passive.py|webots_validation.py" >/dev/null; then
  echo "another study is still running (pgrep -af \"bound_study|bound_inputs|cem_info|distil_rollout|webots_\"); stop it first"
  exit 1
fi
cd "$REPO/webots"
mkdir -p results
LOG=results/run_probe9.log
DESIGN=experiments/probe9_study.json
echo "=== probe v9 inputs $(date -u +%Y-%m-%dT%H:%M:%SZ)" | tee -a "$LOG"
"$PY" tools/bound_inputs.py --design "$DESIGN" 2>&1 | tee -a "$LOG"
echo "=== probe v9 screen $(date -u +%Y-%m-%dT%H:%M:%SZ)" | tee -a "$LOG"
"$PY" tools/bound_study.py --design "$DESIGN" --profile screen ${WORKERS:+--workers "$WORKERS"} 2>&1 | tee -a "$LOG"
echo "RESULT FILE: $REPO/webots/$(ls -1t results/probe9_study_screen_*.json.gz | head -1)" | tee -a "$LOG"
echo "=== done $(date -u +%Y-%m-%dT%H:%M:%SZ). Send the RESULT FILE above." | tee -a "$LOG"

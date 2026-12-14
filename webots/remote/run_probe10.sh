#!/usr/bin/env bash
# Probe v10 screening (docs/probe10_design.md): zone picking and order-first batching on top of batch picking, on probe
# v9's days, conditions and scenario files (nothing to generate if probe v9 ran here).
#   screen  batch_fcfs, batch_seed, 2 / 4 zones, order-first; 3 conditions x 2 error types x 16 days (~8-9 h)
#           -> probe10_study_screen_*
#   bash webots/remote/run_probe10.sh [workers]
# Hours are for 12 workers. A stopped run resumes (same command). Send the RESULT FILE.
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
LOG=results/run_probe10.log
DESIGN=experiments/probe10_study.json
echo "=== probe v10 inputs $(date -u +%Y-%m-%dT%H:%M:%SZ)" | tee -a "$LOG"
"$PY" tools/bound_inputs.py --design "$DESIGN" 2>&1 | tee -a "$LOG"
echo "=== probe v10 screen $(date -u +%Y-%m-%dT%H:%M:%SZ)" | tee -a "$LOG"
"$PY" tools/bound_study.py --design "$DESIGN" --profile screen ${WORKERS:+--workers "$WORKERS"} 2>&1 | tee -a "$LOG"
echo "RESULT FILE: $REPO/webots/$(ls -1t results/probe10_study_screen_*.json.gz | head -1)" | tee -a "$LOG"
echo "=== done $(date -u +%Y-%m-%dT%H:%M:%SZ). Send the RESULT FILE above." | tee -a "$LOG"

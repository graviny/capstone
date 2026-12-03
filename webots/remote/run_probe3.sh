#!/usr/bin/env bash
# Probe v3 (experiments/probe3_study.json): passive label reads as the main method, on 32 days.
#   bash webots/remote/run_probe3.sh [workers]
# 1. scenarios (10 sets x 32 days; the reserved Sep-Oct days never)
# 2. core     (M + R)  -> result file 1 (main effect, density, robustness)
# 3. frontier (F)      -> result file 2
# 4. all               -> final result file with everything (nothing is run again)
# A stopped run resumes. Send the last RESULT FILE (or the core one if the run had to be stopped).
set -euo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
# shellcheck disable=SC1091
source "$REPO/.runtime/env.sh"
WORKERS="${1:-}"
if pgrep -f "run_assign.sh|run_deadline.sh|assign_train.py|train_assign.py|bound_study.py|bound_inputs.py" >/dev/null; then
  echo "another study is still running (pgrep -af \"bound_study|bound_inputs|train_assign\"); stop it first"
  exit 1
fi
cd "$REPO/webots"
mkdir -p results
LOG=results/run_probe3.log
DESIGN=experiments/probe3_study.json
echo "=== probe v3 inputs $(date -u +%Y-%m-%dT%H:%M:%SZ)" | tee -a "$LOG"
"$PY" tools/bound_inputs.py --design "$DESIGN" 2>&1 | tee -a "$LOG"
for prof in core frontier all; do
  echo "=== probe v3 $prof $(date -u +%Y-%m-%dT%H:%M:%SZ)" | tee -a "$LOG"
  "$PY" tools/bound_study.py --design "$DESIGN" --profile "$prof" ${WORKERS:+--workers "$WORKERS"} 2>&1 | tee -a "$LOG"
  echo "RESULT FILE: $REPO/webots/$(ls -1t results/probe3_study_"$prof"_*.json.gz | head -1)" | tee -a "$LOG"
done
echo "=== done $(date -u +%Y-%m-%dT%H:%M:%SZ). Send the last RESULT FILE above." | tee -a "$LOG"

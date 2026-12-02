#!/usr/bin/env bash
# Direction probes v2 (experiments/probe2_study.json): chaining bound, pairing that values passive reads,
# sensing robustness, error map, putaway rule. Generates its own scenarios (reserved Sep-Oct days never).
#   bash webots/remote/run_probe2.sh [workers] [profile]        profile: main (default) or smoke
# A stopped run resumes. The last line prints the result file.
set -euo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
# shellcheck disable=SC1091
source "$REPO/.runtime/env.sh"
WORKERS="${1:-}"
PROFILE="${2:-main}"
if pgrep -f "run_assign.sh|run_deadline.sh|assign_train.py|train_assign.py|bound_study.py|bound_inputs.py" >/dev/null; then
  echo "another study is still running (pgrep -af \"bound_study|bound_inputs|train_assign\"); stop it first"
  exit 1
fi
cd "$REPO/webots"
mkdir -p results
LOG=results/run_probe2.log
echo "=== probe v2 inputs $(date -u +%Y-%m-%dT%H:%M:%SZ)" | tee -a "$LOG"
"$PY" tools/bound_inputs.py --design experiments/probe2_study.json 2>&1 | tee -a "$LOG"
echo "=== probe v2 study ($PROFILE) $(date -u +%Y-%m-%dT%H:%M:%SZ)" | tee -a "$LOG"
"$PY" tools/bound_study.py --design experiments/probe2_study.json --profile "$PROFILE" ${WORKERS:+--workers "$WORKERS"} \
  2>&1 | tee -a "$LOG"
echo "RESULT FILE: $REPO/webots/$(ls -1t results/probe2_study_"$PROFILE"_*.json.gz | head -1)" | tee -a "$LOG"

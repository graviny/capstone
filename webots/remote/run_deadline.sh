#!/usr/bin/env bash
# Assignment study v2: the same verify deadline for every policy (experiments/assign_deadline.json).
#   bash webots/remote/run_deadline.sh [workers]
# Reuses the finished v1 rows (same partial file), so stop the v1 run first. The last line prints the result file.
set -euo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
# shellcheck disable=SC1091
source "$REPO/.runtime/env.sh"
WORKERS="${1:-}"
if pgrep -f "run_assign.sh|assign_train.py|train_assign.py|bound_study.py" >/dev/null; then
  echo "another study or training is still running (pgrep -af \"run_assign|train_assign|bound_study\"); stop it first"
  exit 1
fi
cd "$REPO/webots"
mkdir -p results
"$PY" tools/bound_study.py --design experiments/assign_deadline.json --profile main ${WORKERS:+--workers "$WORKERS"} \
  2>&1 | tee -a results/run_deadline.log
echo "RESULT FILE: $REPO/webots/$(ls -1t results/assign_deadline_main_*.json.gz | head -1)" | tee -a results/run_deadline.log

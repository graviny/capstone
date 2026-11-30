#!/usr/bin/env bash
# Assignment study: 4/6/8 robots, data regions and balanced regions, learned score vs distance Hungarian.
#   bash webots/remote/run_assign.sh [workers]
# 1. stage1: team, heuristic, H and the 8-robot learned weights at 4/6/8 robots     -> result file 1
# 2. train the weights for 6 robots (greedy and Hungarian), evaluate them            -> result file 2
# 3. train the weights for 4 robots, evaluate them                                   -> result file 3 (final)
# Every result file holds everything run so far; send the newest one. A stopped run resumes:
# finished episodes and finished trainings are kept.
set -euo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
# shellcheck disable=SC1091
source "$REPO/.runtime/env.sh"
WORKERS="${1:-}"
cd "$REPO/webots"
mkdir -p results
LOG=results/run_assign.log
DESIGN=experiments/assign_study.json

study() {
  "$PY" tools/bound_study.py --design "$DESIGN" --profile "$1" ${WORKERS:+--workers "$WORKERS"} 2>&1 | tee -a "$LOG"
  echo "RESULT FILE: $REPO/webots/$(ls -1t results/assign_study_"$1"_*.json.gz | head -1)" | tee -a "$LOG"
}

echo "=== assignment study $(date -u +%Y-%m-%dT%H:%M:%SZ)" | tee -a "$LOG"
study stage1
for robots in 6 4; do
  echo "=== training for $robots robots $(date -u +%H:%M:%SZ)" | tee -a "$LOG"
  "$PY" tools/assign_train.py --design "$DESIGN" --robots "$robots" ${WORKERS:+--workers "$WORKERS"} 2>&1 | tee -a "$LOG"
  study all
done
echo "=== done $(date -u +%Y-%m-%dT%H:%M:%SZ). Send the last RESULT FILE above." | tee -a "$LOG"

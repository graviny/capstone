#!/usr/bin/env bash
# Run the bound study and leave ONE result file in webots/results/.
#   bash webots/remote/run_bounds.sh [smoke|quick|full] [workers]
# A stopped run resumes where it left off (same profile). The last line prints the result file.
set -euo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
# shellcheck disable=SC1091
source "$REPO/.runtime/env.sh"
PROFILE="${1:-quick}"
WORKERS="${2:-}"
cd "$REPO/webots"
mkdir -p results
"$PY" tools/bound_study.py --profile "$PROFILE" ${WORKERS:+--workers "$WORKERS"} 2>&1 | tee -a "results/run_${PROFILE}.log"
OUT="$(ls -1t results/bound_study_"${PROFILE}"_*.json.gz | head -1)"
echo "RESULT FILE: $REPO/webots/$OUT"

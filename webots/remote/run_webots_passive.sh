#!/usr/bin/env bash
# Webots check of passive label reads (tools/webots_passive.py): 3 days x ghost/hidden 20% x team/H x reads off/on,
# 4 robots, standard layout, 24 runs. Uses probe v3's scenarios, so it waits until probe v3 has made them
# (it can then run alongside probe v3). The last line prints the result file.
#   bash webots/remote/run_webots_passive.sh [parallel]
set -euo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
# shellcheck disable=SC1091
source "$REPO/.runtime/env.sh"
PAR="${1:-2}"
cd "$REPO/webots"
mkdir -p results
LOG=results/run_webots_passive.log
if pgrep -f "webots_passive.py" >/dev/null; then
  echo "tools/webots_passive.py is already running"; exit 1
fi
ready() {
  for e in ghost hidden; do
    for d in 2023-05-05 2023-08-15 2023-03-06; do
      [ -f "logs/probe3_std_${e}/train/${d}_s42_l0.2.json" ] || return 1
    done
  done
  ! pgrep -f "bound_inputs.py" >/dev/null
}
until ready; do
  echo "$(date +%H:%M) waiting for probe v3 to finish making its scenarios" | tee -a "$LOG"
  sleep 60
done
echo "=== webots passive check $(date -u +%Y-%m-%dT%H:%M:%SZ)" | tee -a "$LOG"
"$PY" tools/webots_passive.py --parallel "$PAR" 2>&1 | tee -a "$LOG"

#!/usr/bin/env bash
# Probe v7 (docs/probe7_design.md): lookahead dispatch, its upper bound, and a fast score learned from it.
# In this order, each with its own result file (hours for 12 workers; about 16-18 h in all):
#   base    team / H / hand rule / v4 learned score, 4 conditions x 32 days (~1.5 h)  -> probe7_study_base_*
#   look    lookahead with WMS records only (roll_b), 32 days; logs its decisions (~6 h) -> probe7_study_look_*
#   distil  fit the fast score to the lookahead's decisions on the 16 training days (minutes)
#   dist    the fast scores on the 16 evaluation days (~30 min)                    -> probe7_study_dist_*
#   bound   lookahead with the true shelves (roll_o, upper bound), 16 days (~4 h)  -> probe7_study_bound_*
#   long    lookahead 300 s ahead, 8 days (~3 h)                                  -> probe7_study_long_*
#   all     everything in one file (nothing runs again)                            -> probe7_study_all_*
#   bash webots/remote/run_probe7.sh [workers] [stages, default base,look,distil,dist,bound,long,all]
# A stopped run resumes (same command). Send the last RESULT FILE.
set -euo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
# shellcheck disable=SC1091
source "$REPO/.runtime/env.sh"
WORKERS="${1:-}"
STAGES=",${2:-base,look,distil,dist,bound,long,all},"
if pgrep -f "bound_study.py|bound_inputs.py|cem_info.py|distil_rollout.py|webots_passive.py|webots_validation.py" >/dev/null; then
  echo "another study is still running (pgrep -af \"bound_study|bound_inputs|cem_info|distil_rollout|webots_\"); stop it first"
  exit 1
fi
cd "$REPO/webots"
mkdir -p results
LOG=results/run_probe7.log
DESIGN=experiments/probe7_study.json
has() { [[ "$STAGES" == *",$1,"* ]]; }
study() {   # profile
  echo "=== probe v7 $1 $(date -u +%Y-%m-%dT%H:%M:%SZ)" | tee -a "$LOG"
  "$PY" tools/bound_study.py --design "$DESIGN" --profile "$1" ${WORKERS:+--workers "$WORKERS"} 2>&1 | tee -a "$LOG"
  echo "RESULT FILE: $REPO/webots/$(ls -1t results/probe7_study_"$1"_*.json.gz | head -1)" | tee -a "$LOG"
}
echo "=== probe v7 inputs $(date -u +%Y-%m-%dT%H:%M:%SZ), stages ${STAGES//,/ }" | tee -a "$LOG"
"$PY" tools/bound_inputs.py --design "$DESIGN" 2>&1 | tee -a "$LOG"
has base && study base
has look && study look
if has distil; then
  echo "=== probe v7 distil $(date -u +%Y-%m-%dT%H:%M:%SZ)" | tee -a "$LOG"
  "$PY" tools/distil_rollout.py --design "$DESIGN" 2>&1 | tee -a "$LOG"
fi
has dist && study dist
has bound && study bound
has long && study long
has all && study all
echo "=== done $(date -u +%Y-%m-%dT%H:%M:%SZ). Send the last RESULT FILE above." | tee -a "$LOG"

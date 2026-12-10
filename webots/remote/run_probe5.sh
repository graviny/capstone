#!/usr/bin/env bash
# Probe v5 (docs/probe5_design.md): a mixed fleet (slow, larger robots), in this order, each with its own result file:
#   core     M: passive reads and speed-aware dispatch, team / H / probe v4 learned score (~5 h)  -> probe5_study_core_*
#   train    T: the learned score retrained on the mixed fleet, seeds 0 and 1 (~3 h)
#   learned  E: the retrained scores on the evaluation days (~0.5 h)                            -> probe5_study_learned_*
#   comp     C: 1/4 and 3/4 slow robots (~1.5 h)                                                  -> probe5_study_comp_*
#   all      everything in one file (nothing runs again)                                          -> probe5_study_all_*
#   bash webots/remote/run_probe5.sh [workers] [stages, default core,train,learned,comp,all]
# Hours are for 12 workers. A stopped run resumes (same command). Send the last RESULT FILE.
set -euo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
# shellcheck disable=SC1091
source "$REPO/.runtime/env.sh"
WORKERS="${1:-}"
STAGES=",${2:-core,train,learned,comp,all},"
if pgrep -f "bound_study.py|bound_inputs.py|cem_info.py|webots_passive.py|webots_validation.py" >/dev/null; then
  echo "another study is still running (pgrep -af \"bound_study|bound_inputs|cem_info|webots_\"); stop it first"
  exit 1
fi
cd "$REPO/webots"
mkdir -p results
LOG=results/run_probe5.log
DESIGN=experiments/probe5_study.json
has() { [[ "$STAGES" == *",$1,"* ]]; }
study() {   # profile
  echo "=== probe v5 $1 $(date -u +%Y-%m-%dT%H:%M:%SZ)" | tee -a "$LOG"
  "$PY" tools/bound_study.py --design "$DESIGN" --profile "$1" ${WORKERS:+--workers "$WORKERS"} 2>&1 | tee -a "$LOG"
  echo "RESULT FILE: $REPO/webots/$(ls -1t results/probe5_study_"$1"_*.json.gz | head -1)" | tee -a "$LOG"
}
echo "=== probe v5 inputs $(date -u +%Y-%m-%dT%H:%M:%SZ), stages ${STAGES//,/ }" | tee -a "$LOG"
"$PY" tools/bound_inputs.py --design "$DESIGN" 2>&1 | tee -a "$LOG"
has core && study core
if has train; then
  echo "=== probe v5 training $(date -u +%Y-%m-%dT%H:%M:%SZ)" | tee -a "$LOG"
  "$PY" tools/cem_info.py --design "$DESIGN" ${WORKERS:+--workers "$WORKERS"} 2>&1 | tee -a "$LOG"
fi
has learned && study learned
has comp && study comp
has all && study all
echo "=== done $(date -u +%Y-%m-%dT%H:%M:%SZ). Send the last RESULT FILE above." | tee -a "$LOG"

#!/usr/bin/env bash
# Probe v6 (docs/probe6_design.md): orders released in batches (wave picking), in this order, each with its own result file:
#   core     W: team / H / learned score best-first / the same score with optimal matching (~4 h)  -> probe6_study_core_*
#   reads    R: passive reads under 15-min release (~40 min)                                       -> probe6_study_reads_*
#   train    T: the learned score retrained under 15-min release, optimal matching (~1.5-2 h)
#   learned  E: the retrained score on the evaluation days (~40 min)                                -> probe6_study_learned_*
#   all      everything in one file (nothing runs again)                                            -> probe6_study_all_*
#   bash webots/remote/run_probe6.sh [workers] [stages, default core,reads,train,learned,all]
# Hours are for 12 workers (about 8 h in all). A stopped run resumes (same command). Send the last RESULT FILE.
set -euo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
# shellcheck disable=SC1091
source "$REPO/.runtime/env.sh"
WORKERS="${1:-}"
STAGES=",${2:-core,reads,train,learned,all},"
if pgrep -f "bound_study.py|bound_inputs.py|cem_info.py|webots_passive.py|webots_validation.py" >/dev/null; then
  echo "another study is still running (pgrep -af \"bound_study|bound_inputs|cem_info|webots_\"); stop it first"
  exit 1
fi
cd "$REPO/webots"
mkdir -p results
LOG=results/run_probe6.log
DESIGN=experiments/probe6_study.json
has() { [[ "$STAGES" == *",$1,"* ]]; }
study() {   # profile
  echo "=== probe v6 $1 $(date -u +%Y-%m-%dT%H:%M:%SZ)" | tee -a "$LOG"
  "$PY" tools/bound_study.py --design "$DESIGN" --profile "$1" ${WORKERS:+--workers "$WORKERS"} 2>&1 | tee -a "$LOG"
  echo "RESULT FILE: $REPO/webots/$(ls -1t results/probe6_study_"$1"_*.json.gz | head -1)" | tee -a "$LOG"
}
echo "=== probe v6 inputs $(date -u +%Y-%m-%dT%H:%M:%SZ), stages ${STAGES//,/ }" | tee -a "$LOG"
"$PY" tools/bound_inputs.py --design "$DESIGN" 2>&1 | tee -a "$LOG"
has core && study core
has reads && study reads
if has train; then
  echo "=== probe v6 training $(date -u +%Y-%m-%dT%H:%M:%SZ)" | tee -a "$LOG"
  "$PY" tools/cem_info.py --design "$DESIGN" ${WORKERS:+--workers "$WORKERS"} 2>&1 | tee -a "$LOG"
fi
has learned && study learned
has all && study all
echo "=== done $(date -u +%Y-%m-%dT%H:%M:%SZ). Send the last RESULT FILE above." | tee -a "$LOG"

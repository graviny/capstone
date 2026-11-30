#!/usr/bin/env bash
# Setup (skips what is installed already) and the assignment study in one go:
#   nohup bash webots/remote/all_assign.sh [workers] > assign.log 2>&1 &
set -uo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
bash "$HERE/setup.sh" || { echo "setup failed: see webots/results/setup.log"; exit 1; }
bash "$HERE/run_assign.sh" "${1:-}"

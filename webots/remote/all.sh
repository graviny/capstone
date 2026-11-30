#!/usr/bin/env bash
# Setup and bound study in one go:  bash webots/remote/all.sh [smoke|quick|full] [workers]
# For a long run that survives logout:  nohup bash webots/remote/all.sh full > all.log 2>&1 &
set -uo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
bash "$HERE/setup.sh" || { echo "setup failed: see webots/results/setup.log"; exit 1; }
bash "$HERE/run_bounds.sh" "${1:-quick}" "${2:-}"

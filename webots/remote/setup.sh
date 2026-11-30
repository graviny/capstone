#!/usr/bin/env bash
# One-command setup on a Linux machine without sudo. Run from anywhere inside the clone:
#   bash webots/remote/setup.sh [--skip-webots] [--with-torch]
# Installs into <repo>/.runtime (nothing outside the clone):
#   micromamba + Python 3.11 env (numpy, scipy, pillow, pytest), Webots R2025a (tar, no sudo),
#   the scenarios of the studies (train + validation days only), then runs the tests and a short headless
#   Webots episode. Everything is logged to webots/results/setup.log and summarised in
#   webots/results/setup_report.json (it goes into the result file of the study).
set -uo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
WEB="$REPO/webots"
RT="$REPO/.runtime"
WEBOTS_VERSION="${WEBOTS_VERSION:-R2025a}"
WEBOTS_URL="${WEBOTS_URL:-https://github.com/cyberbotics/webots/releases/download/${WEBOTS_VERSION}/webots-${WEBOTS_VERSION}-x86-64.tar.bz2}"
MAMBA_URL="${MAMBA_URL:-https://micro.mamba.pm/api/micromamba/linux-64/latest}"
SKIP_WEBOTS=0
WITH_TORCH=0
for arg in "$@"; do
  case "$arg" in
    --skip-webots) SKIP_WEBOTS=1 ;;
    --with-torch) WITH_TORCH=1 ;;
    *) echo "unknown option $arg"; exit 2 ;;
  esac
done

mkdir -p "$RT" "$WEB/results"
exec > >(tee -a "$WEB/results/setup.log") 2>&1
echo "=== setup $(date -u +%Y-%m-%dT%H:%M:%SZ) in $REPO"

fetch() {  # fetch URL FILE
  if command -v curl >/dev/null 2>&1; then curl -fL --retry 3 -o "$2" "$1"
  elif command -v wget >/dev/null 2>&1; then wget -q -O "$2" "$1"
  else echo "need curl or wget"; return 1; fi
}

STATUS_ENV=fail; STATUS_WEBOTS=skipped; STATUS_INPUTS=fail; STATUS_TESTS=fail; STATUS_SMOKE=skipped; STATUS_LIBS=skipped

# 1. Python environment (micromamba, conda-forge)
if [ ! -x "$RT/bin/micromamba" ]; then
  echo "--- micromamba"
  fetch "$MAMBA_URL" "$RT/micromamba.tar.bz2" && tar -xjf "$RT/micromamba.tar.bz2" -C "$RT" bin/micromamba && rm -f "$RT/micromamba.tar.bz2"
fi
export MAMBA_ROOT_PREFIX="$RT/mamba"
if [ ! -x "$RT/env/bin/python" ]; then
  echo "--- python env"
  "$RT/bin/micromamba" create -y -p "$RT/env" -c conda-forge python=3.11 numpy scipy pillow pytest
fi
PY="$RT/env/bin/python"
if "$PY" -c "import numpy, scipy, PIL, pytest" 2>/dev/null; then STATUS_ENV=ok; else echo "python env is broken"; fi
if [ "$WITH_TORCH" = 1 ]; then
  echo "--- torch (for the PPO tools)"
  "$PY" -m pip install --quiet torch || echo "torch install failed (only the PPO tools need it)"
fi

# 2. Webots (tar archive, no sudo)
if [ "$SKIP_WEBOTS" = 0 ]; then
  if [ ! -x "$RT/webots/webots" ]; then
    echo "--- webots $WEBOTS_VERSION"
    fetch "$WEBOTS_URL" "$RT/webots.tar.bz2" && tar -xjf "$RT/webots.tar.bz2" -C "$RT" && rm -f "$RT/webots.tar.bz2"
  fi
  if [ -x "$RT/webots/webots" ]; then STATUS_WEBOTS=installed; else STATUS_WEBOTS=fail; fi
  if [ "$STATUS_WEBOTS" = installed ]; then
    echo "--- webots system libraries (no sudo: apt-get download, else a stub)"
    if bash "$WEB/remote/webots_libs.sh" "$RT/webots" "$RT/syslibs"; then STATUS_LIBS=ok; else STATUS_LIBS=fail; fi
  fi
fi

# 3. environment file for later shells
cat > "$RT/env.sh" <<EOF
export PATH="$RT/env/bin:\$PATH"
export PY="$PY"
export WEBOTS="$RT/webots/webots"
export WEBOTS_HOME="$RT/webots"
export WEBOTS_PYTHON_COMMAND="$PY"
export QT_QPA_PLATFORM=offscreen
export PYTHONHASHSEED=0
export LD_LIBRARY_PATH="$RT/syslibs\${LD_LIBRARY_PATH:+:\$LD_LIBRARY_PATH}"
export ALSOFT_DRIVERS="-sndio"
EOF
# shellcheck disable=SC1091
source "$RT/env.sh"

# 4. scenarios of the studies (train + validation days; never test)
echo "--- scenarios"
cd "$WEB" && "$PY" tools/bound_inputs.py --design experiments/bound_study.json   && "$PY" tools/bound_inputs.py --design experiments/assign_study.json && STATUS_INPUTS=ok

# 5. tests (the two pre-refactor checks compare against an old scenario.json and fail on the source branch too)
echo "--- tests"
cd "$WEB" && "$PY" -m pytest -q tests -k "not pre_refactor" && STATUS_TESTS=ok

# 6. short headless Webots episode
if [ "$STATUS_WEBOTS" = installed ]; then
  echo "--- webots smoke"
  cd "$WEB" && "$PY" tools/remote_webots_smoke.py --webots "$WEBOTS" && STATUS_SMOKE=ok || STATUS_SMOKE=fail
fi

# 7. report
cd "$WEB"
STATUS_ENV=$STATUS_ENV STATUS_WEBOTS=$STATUS_WEBOTS STATUS_INPUTS=$STATUS_INPUTS STATUS_TESTS=$STATUS_TESTS \
STATUS_SMOKE=$STATUS_SMOKE STATUS_LIBS=$STATUS_LIBS "$PY" - <<'PYEOF'
import json, os, platform, shutil, subprocess, sys
def sh(*c):
    try:
        return subprocess.run(c, capture_output=True, text=True, timeout=60).stdout.strip()
    except Exception as e:
        return f"n/a ({e!r})"
rep = {k.lower(): os.environ.get(k) for k in ("STATUS_ENV", "STATUS_WEBOTS", "STATUS_LIBS", "STATUS_INPUTS", "STATUS_TESTS", "STATUS_SMOKE")}
rep.update(python=sys.version, platform=platform.platform(), cpu_count=os.cpu_count(),
           cpu=sh("bash", "-c", "grep -m1 'model name' /proc/cpuinfo"),
           memory=sh("bash", "-c", "grep MemTotal /proc/meminfo"),
           gpu=sh("nvidia-smi", "--query-gpu=name,memory.total,driver_version", "--format=csv,noheader") if shutil.which("nvidia-smi") else "no nvidia-smi",
           disk_free_gb=round(shutil.disk_usage(".").free / 1e9, 1),
           git_commit=sh("git", "rev-parse", "HEAD"), git_branch=sh("git", "rev-parse", "--abbrev-ref", "HEAD"))
for name in ("webots_smoke.json", "inputs_check.json"):
    p = os.path.join("results", name)
    if os.path.exists(p):
        rep[name] = json.load(open(p))
p = os.path.join("..", ".runtime", "syslibs", "report.txt")
if os.path.exists(p):
    rep["webots_libs"] = open(p).read()
json.dump(rep, open("results/setup_report.json", "w"), indent=2)
print(json.dumps({k: rep[k] for k in ("status_env", "status_webots", "status_libs", "status_inputs", "status_tests", "status_smoke", "cpu_count", "gpu")}, indent=1))
PYEOF

echo "=== setup done. Next: bash webots/remote/run_assign.sh   (or run_bounds.sh quick)"
[ "$STATUS_ENV" = ok ] && [ "$STATUS_INPUTS" = ok ]

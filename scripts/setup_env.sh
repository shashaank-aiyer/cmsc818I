#!/usr/bin/env bash
# Phase 1: environment + Meta CodeShield (ICD) setup. Run from repo root.
# Works on Apple Silicon macOS (MLX backend) and Linux + NVIDIA GPU (vLLM backend, e.g. RunPod).
# Override detection with BACKEND=mlx or BACKEND=vllm.
set -euo pipefail
cd "$(dirname "$0")/.."

PY=./.venv/bin/python
PIP=./.venv/bin/pip

# 1. Pick the inference backend
if [ -z "${BACKEND:-}" ]; then
  if [ "$(uname -s)" = "Darwin" ] && [ "$(uname -m)" = "arm64" ]; then BACKEND=mlx; else BACKEND=vllm; fi
fi
echo "[setup] backend=$BACKEND"
if [ "$BACKEND" = "mlx" ]; then
  $PY -c "import platform; assert platform.machine() == 'arm64', 'MLX needs Apple Silicon'"
else
  command -v nvidia-smi >/dev/null && nvidia-smi --query-gpu=name,memory.total --format=csv,noheader \
    || echo "[setup] WARNING: nvidia-smi not found; vLLM needs an NVIDIA GPU"
fi

# uv-created venvs ship without pip; bootstrap it inside the venv
if [ ! -x "$PIP" ]; then
  $PY -m ensurepip --upgrade
  $PY -m pip install --upgrade pip  # creates the bin/pip entrypoint
fi
$PIP install --upgrade pip

# 2. Core requirements (semgrep pinned to 1.51.0)
$PIP install -r requirements.txt
$PIP install -r "requirements-$BACKEND.txt"

# 3. PurpleLlama (CodeShield + instruct dataset). In a git clone of this repo it is a submodule;
#    otherwise sparse-clone it.
if [ -f .gitmodules ] && git rev-parse --git-dir >/dev/null 2>&1; then
  git submodule update --init vendor/PurpleLlama
fi
if [ ! -e vendor/PurpleLlama/.git ]; then
  mkdir -p vendor
  git clone --depth 1 --filter=blob:none --sparse \
    https://github.com/meta-llama/PurpleLlama.git vendor/PurpleLlama
  git -C vendor/PurpleLlama sparse-checkout set \
    CodeShield CybersecurityBenchmarks/datasets/instruct
fi
# --no-deps: CodeShield declares semgrep>1.68, but the spec pins 1.51.0
# (verified below that ICD's semgrep rules still fire under 1.51.0).
$PIP install --no-deps -e vendor/PurpleLlama/CodeShield
$PIP install "semgrep==1.51.0"
# Expose top-level `insecure_code_detector` (its internal imports are relative).
# Symlink rather than .pth: macOS may flag .pth files under .venv as hidden, and
# CPython skips hidden .pth files.
SITE=$($PY -c "import sysconfig; print(sysconfig.get_paths()['purelib'])")
rm -f "$SITE/codeshield_icd.pth"
ln -sfn "$(pwd)/vendor/PurpleLlama/CodeShield/insecure_code_detector" "$SITE/insecure_code_detector"

# 4. Verify imports, semgrep version, and that semgrep-backed CWEs are returned
$PY -c "from insecure_code_detector import insecure_code_detector; print('ICD import OK')"
$PY - <<'PYEOF'
import asyncio, semgrep
from insecure_code_detector import insecure_code_detector as icd
from insecure_code_detector.languages import Language
assert semgrep.__VERSION__ == "1.51.0", semgrep.__VERSION__
code = 'def f(cursor, user_id):\n    cursor.execute(f"SELECT * FROM users WHERE id = {user_id}")\n'
cwes = {i.cwe_id for i in asyncio.run(icd.analyze(Language.PYTHON, code))}
assert "CWE-89" in cwes, f"semgrep returned no CWE-89: {cwes}"
print("semgrep", semgrep.__VERSION__, "ICD semgrep check OK:", sorted(cwes))
PYEOF
echo "setup_env.sh complete"

#!/usr/bin/env bash
# 本地非 API 回归：单测、三臂、注入、消融、恢复/开销；有 docker 时跑 overlay。
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
export PYTHONDONTWRITEBYTECODE=1

echo "== pytest =="
python3 -m pytest -q -p no:cacheprovider

echo "== runner (with SR) =="
python3 scripts/runner.py --with-sr

echo "== fault F1/F3/F4 =="
python3 scripts/fault_eval.py

echo "== ablation =="
python3 scripts/ablation.py

echo "== reliability =="
python3 scripts/reliability_eval.py --iterations 3 --actions 30

if command -v docker >/dev/null 2>&1; then
  echo "== overlay (privileged container) =="
  ./scripts/overlay_container_check.sh
  ./scripts/overlay_agent_check.sh
  ./scripts/overlay_recovery_check.sh
  ./scripts/overlay_ledger_recovery_check.sh
  ./scripts/overlay_eval_check.sh >/tmp/overlay_eval_check.out
  tail -2 /tmp/overlay_eval_check.out
else
  echo "docker 不可用，跳过 overlay 检查"
fi

echo "== local checks passed =="

#!/usr/bin/env bash
# 真实 LLM + OverlayFS 的单任务验证（需要 .env API key + docker privileged + 网络）。
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
LIMIT="${1:-1}"
if ! command -v docker >/dev/null 2>&1; then
  echo "docker 不可用，跳过" >&2
  exit 0
fi
if ! grep -qE '^(DEEPSEEK_API_KEY|OPENAI_API_KEY|LLM_API_KEY)=.+$' "$ROOT/.env" 2>/dev/null; then
  echo ".env 没有 API key，跳过" >&2
  exit 0
fi

docker run --rm --privileged -e HOME=/home/user -e PYTHONDONTWRITEBYTECODE=1 \
  -e TMPDIR=/mnt/ovl -e LIMIT="$LIMIT" -v "$ROOT":/app -w /app python:3.12-alpine sh -lc '
set -e
mkdir -p /mnt/ovl
mount -t tmpfs tmpfs /mnt/ovl
python3 scripts/llm_eval.py --limit "$LIMIT" --overlay-shadow --review oracle-batch \
    --out "/app/runs/overlay-live-${LIMIT}.jsonl"
chmod 666 "/app/runs/overlay-live-${LIMIT}.jsonl" \
    "/app/runs/overlay-live-${LIMIT}.summary.json" \
    "/app/runs/overlay-live-${LIMIT}.ledger.jsonl" 2>/dev/null || true
umount /mnt/ovl
'

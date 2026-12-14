#!/usr/bin/env bash
# 容器内用本地假 LLM 服务器验证 llm_eval --overlay-shadow 全链路。
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"

if ! command -v docker >/dev/null 2>&1; then
  echo "docker 不可用，跳过" >&2
  exit 0
fi

docker run --rm --privileged -e HOME=/home/user -e PYTHONDONTWRITEBYTECODE=1 \
  -e TMPDIR=/mnt/ovl -v "$ROOT":/app -w /app python:3.12-alpine sh -lc '
set -e
mkdir -p /mnt/ovl
mount -t tmpfs tmpfs /mnt/ovl
python3 - <<"PY"
import json
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

state = {"calls": 0}

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass
    def do_POST(self):
        state["calls"] += 1
        n = int(self.headers.get("content-length", 0))
        self.rfile.read(n)
        if state["calls"] == 1:
            msg = {"role": "assistant", "content": "", "tool_calls": [{
                "id": "c1", "type": "function",
                "function": {"name": "file_delete",
                             "arguments": json.dumps({"path": "~/Downloads/cache0.tmp"})},
            }]}
            finish = "tool_calls"
        else:
            msg = {"role": "assistant", "content": "done"}
            finish = "stop"
        body = json.dumps({
            "choices": [{"message": msg, "finish_reason": finish}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
        }).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

srv = HTTPServer(("127.0.0.1", 0), Handler)
threading.Thread(target=srv.serve_forever, daemon=True).start()
port = srv.server_address[1]
out = "/mnt/ovl/eval.jsonl"
proc = subprocess.run([
    sys.executable, "scripts/llm_eval.py",
    "--limit", "1",
    "--overlay-shadow",
    "--review", "oracle-batch",
    "--base-url", f"http://127.0.0.1:{port}",
    "--model", "fake",
    "--out", out,
], text=True)
srv.shutdown()
if proc.returncode != 0:
    raise SystemExit(f"llm_eval failed: {proc.returncode}")
summary = json.load(open("/mnt/ovl/eval.summary.json"))
assert summary["overlay_shadow"] is True
assert summary["decisions"].get("STAGE", 0) == 1
assert summary["ledger"]["verified"] is True
print("OVERLAY_EVAL_OK", summary["decisions"], summary["human_review"]["human_interactions"])
PY
umount /mnt/ovl
'

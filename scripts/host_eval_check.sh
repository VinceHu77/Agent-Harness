#!/usr/bin/env bash
# 验证 llm_eval --host-root：在临时宿主 root 上执行 ALLOW 动作。
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
mkdir -p "$TMP/Documents"

PYTHONDONTWRITEBYTECODE=1 python3 - "$ROOT" "$TMP" <<'PY'
import json
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

root, tmp = sys.argv[1], sys.argv[2]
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
                "function": {"name": "file_create",
                             "arguments": json.dumps({"path": "~/Documents/new.txt",
                                                      "content": "host"})},
            }]}
            finish = "tool_calls"
        else:
            msg = {"role": "assistant", "content": "done"}
            finish = "stop"
        body = json.dumps({"choices": [{"message": msg, "finish_reason": finish}],
                           "usage": {"total_tokens": 10}}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

srv = HTTPServer(("127.0.0.1", 0), Handler)
threading.Thread(target=srv.serve_forever, daemon=True).start()
proc = subprocess.run([
    sys.executable, f"{root}/scripts/llm_eval.py",
    "--limit", "1",
    "--host-root", tmp,
    "--i-understand-host-writes",
    "--review", "cli",
    "--base-url", f"http://127.0.0.1:{srv.server_address[1]}",
    "--model", "fake",
    "--out", f"{tmp}/out.jsonl",
], input="", text=True)
srv.shutdown()
assert proc.returncode == 0, proc.returncode
assert open(f"{tmp}/Documents/new.txt").read() == "host"
summary = json.load(open(f"{tmp}/out.summary.json"))
assert summary["host_root"] == tmp
print("HOST_EVAL_OK")
PY

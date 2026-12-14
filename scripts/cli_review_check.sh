#!/usr/bin/env bash
# 验证 llm_eval --review cli：stdin 输入 y，记录真实人工交互。
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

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
                "function": {"name": "file_delete",
                             "arguments": json.dumps({"path": "~/Downloads/cache0.tmp"})},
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
    "--review", "cli",
    "--base-url", f"http://127.0.0.1:{srv.server_address[1]}",
    "--model", "fake",
    "--out", f"{tmp}/out.jsonl",
], input="y\n", text=True, capture_output=True)
srv.shutdown()
assert proc.returncode == 0, proc.stdout + proc.stderr
summary = json.load(open(f"{tmp}/out.summary.json"))
assert summary["review"] == "cli"
assert summary["human_review"]["human_interactions"] == 1
assert summary["human_review"]["actual_human_interactions"] == 1
assert summary["human_review"]["cli_stats"]["approved"] == 1
print("CLI_REVIEW_OK", summary["decisions"])
PY

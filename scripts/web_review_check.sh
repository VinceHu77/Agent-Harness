#!/usr/bin/env bash
# 验证 llm_eval --review web：启动 Web UI、POST 批准、记录真实人工交互。
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

PYTHONDONTWRITEBYTECODE=1 python3 - "$ROOT" "$TMP" <<'PY'
import json
import re
import subprocess
import sys
import threading
import urllib.parse
import urllib.request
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

proc = subprocess.Popen([
    sys.executable, "-u", f"{root}/scripts/llm_eval.py",
    "--limit", "1",
    "--review", "web",
    "--base-url", f"http://127.0.0.1:{srv.server_address[1]}",
    "--model", "fake",
    "--out", f"{tmp}/out.jsonl",
], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
url = None
for line in proc.stdout:
    sys.stdout.write(line)
    m = re.search(r"(http://127\.0\.0\.1:\d+/\?token=\w+)", line)
    if m:
        url = m.group(1)
        break
assert url, "no web review URL"
token = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)["token"][0]
data = urllib.parse.urlencode({"approve": "1"}).encode()
req = urllib.request.Request(
    f"http://127.0.0.1:{urllib.parse.urlparse(url).port}/submit?token={token}",
    data=data, method="POST",
)
urllib.request.urlopen(req).read()
out, _ = proc.communicate(timeout=30)
srv.shutdown()
assert proc.returncode == 0, proc.returncode
summary = json.load(open(f"{tmp}/out.summary.json"))
assert summary["review"] == "web"
assert summary["human_review"]["human_interactions"] == 1
assert summary["human_review"]["actual_human_interactions"] == 1
assert summary["human_review"]["web_stats"]["approved"] == 1
print("WEB_REVIEW_OK", summary["decisions"])
PY

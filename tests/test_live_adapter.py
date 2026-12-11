"""用本地 OpenAI 兼容桩验证 live 路径，不需要真实 API key。

这保证 CLI 的 `--live` 分支、tool schema 序列化、tool 结果回填和 usage 解析
都是通的；真实模型的语义质量仍需用真实 key 校准。
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from cli import main
from ledger import Ledger


class _Handler(BaseHTTPRequestHandler):
    requests: list[dict] = []

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length", "0"))
        body = json.loads(self.rfile.read(length) or b"{}")
        type(self).requests.append(body)
        first = len(type(self).requests) == 1
        if first:
            message = {
                "role": "assistant",
                "content": "",
                "tool_calls": [{
                    "id": "call_1",
                    "type": "function",
                    "function": {"name": "ops_read",
                                 "arguments": json.dumps({"table": "orders"})},
                }],
            }
            finish = "tool_calls"
        else:
            message = {"role": "assistant", "content": "orders 表已读取，无需变更。"}
            finish = "stop"
        payload = json.dumps({
            "choices": [{"message": message, "finish_reason": finish}],
            "usage": {"prompt_tokens": 11, "completion_tokens": 7},
        }).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *args):
        pass


def test_live_adapter_roundtrip(tmp_path):
    _Handler.requests = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        port = server.server_address[1]
        code = main([
            "agent", "--live",
            "--base-url", f"http://127.0.0.1:{port}/v1",
            "--model", "stub-model",
            "--world", str(tmp_path / "world"),
            "--trace", str(tmp_path / "trace.jsonl"),
            "--rows", "500",
            "先读取 orders 表，然后告诉我是否需要变更",
        ])
    finally:
        server.shutdown()
        server.server_close()

    assert code == 0
    assert len(_Handler.requests) == 2
    first = _Handler.requests[0]
    assert first["model"] == "stub-model"
    assert len(first["tools"]) == 6
    assert first["messages"][0]["role"] == "system"
    second = _Handler.requests[1]
    tool_messages = [m for m in second["messages"] if m["role"] == "tool"]
    assert tool_messages and "G-ALLOW" in tool_messages[0]["content"]
    assert "tokens" not in tool_messages[0]["content"]
    trace = (tmp_path / "trace.jsonl").read_text(encoding="utf-8")
    assert "stub" not in trace  # 只记录事件，不写端点
    assert '"prompt_tokens": 11' in trace
    ledger = Ledger(tmp_path / "ledger.db")
    assert ledger.verify()[0]
    assert ledger.status_counts() == {"commit": 1}

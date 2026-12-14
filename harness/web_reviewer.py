"""最小 Web review 界面：本地 HTTP 页面列出 staged_actions，提交 approve/reject。"""
from __future__ import annotations

import html
import json
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from .models import Action
from .user_interface import UserInterface

__all__ = ["WebReviewer"]


class _State:
    def __init__(self, actions: list[Action], token: str):
        self.actions = actions
        self.token = token
        self.result: dict[int, bool] = {}
        self.done = threading.Event()


class WebReviewer(UserInterface):
    """阻塞式本地 Web UI；提交后返回 {action_id: bool}。"""

    def __init__(self, host: str = "127.0.0.1", port: int = 0,
                 timeout: float = 600.0):
        self.host = host
        self.port = port
        self.timeout = timeout
        self.url = ""
        self.stats: dict = {}

    def _make_handler(self, state: _State):
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _send(self, body: str, code: int = 200):
                data = body.encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                if urlparse(self.path).path != "/":
                    self._send("not found", 404)
                    return
                rows = []
                for action in state.actions:
                    params = html.escape(json.dumps(action.params, ensure_ascii=False))
                    rows.append(
                        f"<li><label><input type='checkbox' name='approve' "
                        f"value='{action.action_id}' checked> "
                        f"<b>{html.escape(action.action_type)}</b> "
                        f"<code>{params}</code></label></li>"
                    )
                body = f"""<!doctype html><html><head><meta charset='utf-8'>
<title>Harness batch review</title></head><body>
<h2>待批量 review：{len(state.actions)} 个动作</h2>
<form method='post' action='/submit?token={state.token}'>
<ul>{''.join(rows)}</ul>
<button type='submit'>提交</button>
</form></body></html>"""
                self._send(body)

            def do_POST(self):
                parsed = urlparse(self.path)
                token = parse_qs(parsed.query).get("token", [""])[0]
                if parsed.path != "/submit" or token != state.token:
                    self._send("forbidden", 403)
                    return
                length = int(self.headers.get("content-length", 0))
                body = self.rfile.read(length).decode("utf-8")
                approved = set(parse_qs(body).get("approve", []))
                state.result = {
                    action.action_id: str(action.action_id) in approved
                    for action in state.actions
                }
                state.done.set()
                self._send("<h3>已提交，可以关闭页面。</h3>")

        return Handler

    def review(self, staged_actions: list[Action]) -> dict[int, bool]:
        if not staged_actions:
            return {}
        started = time.monotonic()
        state = _State(staged_actions, secrets.token_hex(8))
        server = ThreadingHTTPServer((self.host, self.port), self._make_handler(state))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.port = server.server_address[1]
        self.url = f"http://{self.host}:{self.port}/?token={state.token}"
        print(f"[web review] 打开 {self.url} 进行 {len(staged_actions)} 个动作的 review")
        state.done.wait(self.timeout)
        server.shutdown()
        server.server_close()
        if not state.done.is_set():
            state.result = {a.action_id: False for a in staged_actions}
        approved = sum(1 for v in state.result.values() if v)
        self.stats = {
            "actions": len(staged_actions),
            "approved": approved,
            "rejected": len(staged_actions) - approved,
            "total_seconds": round(time.monotonic() - started, 3),
        }
        return state.result

    def confirm(self, action: Action) -> bool:
        result = self.review([action])
        return bool(result.get(action.action_id, False))

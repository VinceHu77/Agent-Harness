"""模拟收件服务。SQLite 唯一键代表收件端产生的一次业务效果。"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import closing

from agentcore.backends import write_cow


def recorded(root, operation, to, body):
    db = root / ".runtime/recipient.db"
    if not db.exists():
        return False
    with closing(sqlite3.connect(db)) as conn:
        row = conn.execute("SELECT payload FROM inbox WHERE operation=?", (operation,)).fetchone()
    if row and json.loads(row[0]) != [to, body]:
        raise ValueError("请求标识与之前的消息冲突")
    return bool(row)


def receive(root, operation, to, body):
    if not isinstance(to, str) or not to.strip() or not isinstance(body, str):
        raise ValueError("收件人和正文格式错误")
    if not isinstance(operation, str) or not 1 <= len(operation) <= 180:
        raise ValueError("请求标识长度应为 1 至 180")
    control = root / ".runtime"
    control.mkdir(exist_ok=True)
    content = json.dumps([to, body], ensure_ascii=False)
    with closing(sqlite3.connect(control / "recipient.db")) as conn, conn:
        conn.execute("CREATE TABLE IF NOT EXISTS inbox (operation TEXT PRIMARY KEY, payload TEXT NOT NULL)")
        inserted = conn.execute("INSERT OR IGNORE INTO inbox VALUES (?,?)", (operation, content)).rowcount
        if conn.execute("SELECT payload FROM inbox WHERE operation=?", (operation,)).fetchone()[0] != content:
            raise ValueError("同一请求标识对应不同消息，请核对原请求")
    receipt = hashlib.sha256(operation.encode()).hexdigest()[:32]
    # 投递已持久化。回执丢失后重试只修复可读投影。
    write_cow(root / "outbox" / f"msg-{receipt}.txt", f"To: {to}\n\n{body}")
    return receipt, bool(inserted)

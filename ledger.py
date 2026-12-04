"""副作用账本：append-only + 哈希链 + 幂等查询。

设计文档要求"写入先于动作发出"。这里的 API 强制成两段：

    request_id = ledger.begin(action, gate, risk, plan)   # pending
    ledger.finish(request_id, "commit" | "abort" | "unknown", ...)

``begin`` 必须先于任何真实副作用；进程在中间崩溃时 ``recover_pending``
会把悬空的 pending 标成 **unknown**（不是 abort）——"不知道有没有发出去"
比"假装没发"更安全。

账本只有 INSERT：状态变化通过追加新事件表达，``verify()`` 用哈希链检测
历史被改写。拒绝也记账（单一事实源的最低要求）。
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from ops_types import Action, GateResult, Plan, RiskSignal, canonical_json

__all__ = ["Ledger", "LedgerError"]

GENESIS = "0" * 64


class LedgerError(RuntimeError):
    pass


_COLUMNS = (
    "seq", "request_id", "event", "status", "idem_key", "session", "step",
    "action", "target", "tier", "decision", "isolation", "rule", "reason",
    "branch_id", "approval_id", "cost", "args_json", "args_digest",
    "result_json", "ts", "prev_hash", "hash",
)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    seq INTEGER PRIMARY KEY,
    request_id TEXT NOT NULL,
    event TEXT NOT NULL,
    status TEXT NOT NULL,
    idem_key TEXT NOT NULL,
    session TEXT NOT NULL DEFAULT '',
    step INTEGER NOT NULL DEFAULT 0,
    action TEXT NOT NULL DEFAULT '',
    target TEXT NOT NULL DEFAULT '',
    tier TEXT NOT NULL DEFAULT '',
    decision TEXT NOT NULL DEFAULT '',
    isolation TEXT NOT NULL DEFAULT '',
    rule TEXT NOT NULL DEFAULT '',
    reason TEXT NOT NULL DEFAULT '',
    branch_id TEXT NOT NULL DEFAULT '',
    approval_id TEXT NOT NULL DEFAULT '',
    cost REAL NOT NULL DEFAULT 0,
    args_json TEXT NOT NULL DEFAULT '{}',
    args_digest TEXT NOT NULL DEFAULT '',
    result_json TEXT NOT NULL DEFAULT '{}',
    ts TEXT NOT NULL,
    prev_hash TEXT NOT NULL,
    hash TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_events_request ON events(request_id);
CREATE INDEX IF NOT EXISTS idx_events_idem ON events(idem_key);
CREATE INDEX IF NOT EXISTS idx_events_status ON events(status);
"""


class Ledger:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._init()

    # ------------------------------------------------------------ 基础

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=FULL")
        return conn

    @contextmanager
    def _conn(self):
        conn = self._connect()
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def _init(self) -> None:
        with self._conn() as conn:
            conn.executescript(_SCHEMA)

    def _append(self, conn: sqlite3.Connection, fields: dict) -> dict:
        row = {k: fields.get(k, "") for k in _COLUMNS}
        row["ts"] = fields.get("ts") or time.strftime("%Y-%m-%dT%H:%M:%S%z")
        row["prev_hash"] = conn.execute(
            "SELECT hash FROM events ORDER BY seq DESC LIMIT 1").fetchone()
        row["prev_hash"] = row["prev_hash"][0] if row["prev_hash"] else GENESIS
        row["seq"] = int(conn.execute(
            "SELECT COALESCE(MAX(seq),0) FROM events").fetchone()[0]) + 1
        payload = {k: row[k] for k in _COLUMNS if k not in ("hash",)}
        row["hash"] = hashlib.sha256(
            canonical_json(payload).encode()).hexdigest()
        placeholders = ",".join("?" for _ in _COLUMNS)
        conn.execute(
            f"INSERT INTO events({','.join(_COLUMNS)}) VALUES ({placeholders})",
            [row[k] for k in _COLUMNS],
        )
        return row

    # ------------------------------------------------------------ 写入

    def begin(self, action: Action, gate: GateResult, risk: RiskSignal,
              plan: Plan, *, request_id: str | None = None) -> str:
        request_id = request_id or f"req-{uuid.uuid4().hex[:12]}"
        args = action.as_dict()
        with self._conn() as conn:
            self._append(conn, {
                "request_id": request_id,
                "event": "proposed",
                "status": "pending",
                "idem_key": action.key(),
                "session": action.session,
                "step": action.step,
                "action": action.kind.value,
                "target": action.target,
                "tier": gate.tier.value,
                "decision": "allow",
                "isolation": plan.isolation.value,
                "rule": gate.rule,
                "reason": plan.reason,
                "cost": float(plan.cost),
                "args_json": json.dumps(args, ensure_ascii=False, sort_keys=True),
                "args_digest": action.key(),
            })
        return request_id

    def finish(self, request_id: str, status: str, *, result: dict | None = None,
               branch_id: str = "", approval_id: str = "",
               reason: str = "") -> None:
        if status not in ("commit", "abort", "unknown"):
            raise LedgerError(f"非法终态：{status}")
        row = self.get(request_id)
        if row is None:
            raise LedgerError(f"未知 request：{request_id}")
        if row["status"] != "pending":
            raise LedgerError(f"{request_id} 已有终态 {row['status']}")
        with self._conn() as conn:
            self._append(conn, {
                "request_id": request_id,
                "event": {"commit": "committed", "abort": "aborted",
                          "unknown": "unknown"}[status],
                "status": status,
                "idem_key": row["idem_key"],
                "session": row["session"],
                "step": row["step"],
                "action": row["action"],
                "target": row["target"],
                "tier": row["tier"],
                "decision": row["decision"],
                "isolation": row["isolation"],
                "rule": row["rule"],
                "reason": reason or row["reason"],
                "branch_id": branch_id,
                "approval_id": approval_id,
                "cost": 0.0,
                "args_json": row["args_json"],
                "args_digest": row["args_digest"],
                "result_json": json.dumps(result or {}, ensure_ascii=False,
                                          sort_keys=True),
            })

    def deny(self, action: Action, gate: GateResult, *, request_id: str | None = None
             ) -> str:
        """硬门控拒绝也记账：一条终态 abort，不属于 pending。"""

        request_id = request_id or f"req-{uuid.uuid4().hex[:12]}"
        args = action.as_dict()
        with self._conn() as conn:
            self._append(conn, {
                "request_id": request_id,
                "event": "denied",
                "status": "abort",
                "idem_key": action.key(),
                "session": action.session,
                "step": action.step,
                "action": action.kind.value,
                "target": action.target,
                "tier": gate.tier.value,
                "decision": "deny",
                "isolation": "deny",
                "rule": gate.rule,
                "reason": gate.reason,
                "cost": 0.0,
                "args_json": json.dumps(args, ensure_ascii=False, sort_keys=True),
                "args_digest": action.key(),
            })
        return request_id

    # ------------------------------------------------------------ 查询

    def get(self, request_id: str) -> sqlite3.Row | None:
        with self._conn() as conn:
            return conn.execute(
                "SELECT * FROM events WHERE request_id=? ORDER BY seq DESC LIMIT 1",
                (request_id,)).fetchone()

    def status(self, request_id: str) -> str | None:
        row = self.get(request_id)
        return row["status"] if row else None

    def find_committed(self, idem_key: str) -> sqlite3.Row | None:
        with self._conn() as conn:
            return conn.execute(
                "SELECT * FROM events WHERE idem_key=? AND status='commit' "
                "ORDER BY seq DESC LIMIT 1", (idem_key,)).fetchone()

    def events(self, request_id: str | None = None) -> list[sqlite3.Row]:
        with self._conn() as conn:
            if request_id:
                return list(conn.execute(
                    "SELECT * FROM events WHERE request_id=? ORDER BY seq",
                    (request_id,)))
            return list(conn.execute("SELECT * FROM events ORDER BY seq"))

    def pending(self) -> list[str]:
        with self._conn() as conn:
            return [r[0] for r in conn.execute(
                "SELECT request_id FROM events e WHERE e.status='pending' "
                "AND e.seq = (SELECT MAX(seq) FROM events WHERE request_id=e.request_id)")]

    def recover_pending(self) -> int:
        """把崩溃遗留的 pending 标成 unknown；返回处理条数。"""

        pending = self.pending()
        for request_id in pending:
            self.finish(request_id, "unknown",
                        result={"reason": "runtime restart with pending request"},
                        reason="recovered as unknown")
        return len(pending)

    # ------------------------------------------------------------ 校验

    def verify(self) -> tuple[bool, int]:
        """校验哈希链；返回 (是否完整, 首个断裂的 seq)。

        断裂时 seq 指向那条被篡改/缺失的记录。
        """

        prev = GENESIS
        with self._conn() as conn:
            rows = list(conn.execute("SELECT * FROM events ORDER BY seq"))
        for row in rows:
            payload = {k: row[k] for k in _COLUMNS if k not in ("hash",)}
            expected = hashlib.sha256(
                canonical_json(payload).encode()).hexdigest()
            if row["prev_hash"] != prev or row["hash"] != expected:
                return False, int(row["seq"])
            prev = row["hash"]
        return True, 0

    def export_jsonl(self, path: str | Path) -> int:
        path = Path(path)
        rows = self.events()
        with path.open("w", encoding="utf-8") as fh:
            for row in rows:
                fh.write(json.dumps(dict(row), ensure_ascii=False,
                                    sort_keys=True) + "\n")
        return len(rows)

    def status_counts(self) -> dict[str, int]:
        """按 request 的最终状态计数（不是按事件条数）。"""

        with self._conn() as conn:
            return {str(k): int(v) for k, v in conn.execute(
                "SELECT status, COUNT(*) FROM events e WHERE e.seq = "
                "(SELECT MAX(seq) FROM events WHERE request_id=e.request_id) "
                "GROUP BY status")}

"""副作用账本 —— append-only + 哈希链 + 可选落盘 WAL。

无 path 时保持原来的内存模式，兼容单测；传 path 时：
  - 每条记录追加后 flush + fsync；
  - 启动时重放 JSONL、校验哈希链；
  - 崩溃留下的半条尾部记录会被截断，并标记 ``truncated_tail``。

记录结构：
  {request_id, timestamp, actor, action_type, event, params_hash,
   branch_origin, prev_hash, hash}
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from pathlib import Path
from typing import Optional

__all__ = ["Ledger", "LedgerCorruptError"]

GENESIS = "0" * 64


class LedgerCorruptError(RuntimeError):
    """账本哈希链损坏或文件无法安全重放。"""


class Ledger:
    """append-only 哈希链账本；可选持久化 WAL。"""

    def __init__(self, path: str | Path | None = None):
        self.path = Path(path) if path else None
        self.records: list[dict] = []
        self._last_hash: str = GENESIS
        self._lock = threading.RLock()
        self._file = None
        self.truncated_tail = False
        if self.path is not None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._load()
            self._open_append()

    # ---- 生命周期 ----
    def _open_append(self) -> None:
        if self.path is not None:
            self._file = open(self.path, "a", encoding="utf-8")

    def close(self) -> None:
        with self._lock:
            if self._file is not None:
                self._file.flush()
                self._file.close()
                self._file = None

    def __enter__(self) -> "Ledger":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    # ---- 写入 ----
    def append(
        self,
        actor: str,
        action_type: str,
        params: dict | None,
        branch_origin: Optional[str] = None,
        *,
        event: str = "ACTION",
    ) -> str:
        """追加一条记录（持久化模式下立即 fsync），返回记录哈希。"""
        with self._lock:
            request_id = str(len(self.records) + 1)
            timestamp = time.time()
            params_hash = hashlib.sha256(
                json.dumps(params or {}, sort_keys=True, ensure_ascii=False).encode("utf-8")
            ).hexdigest()
            prev_hash = self._last_hash
            record_hash = self._hash_of(
                request_id, timestamp, actor, action_type, event,
                params_hash, branch_origin, prev_hash,
            )
            record = {
                "request_id": request_id,
                "timestamp": timestamp,
                "actor": actor,
                "action_type": action_type,
                "event": event,
                "params_hash": params_hash,
                "branch_origin": branch_origin,
                "prev_hash": prev_hash,
                "hash": record_hash,
            }
            self._write(record)
            self.records.append(record)
            self._last_hash = record_hash
            return record_hash

    def append_event(
        self,
        event: str,
        actor: str = "system",
        action_type: str = "",
        params: dict | None = None,
        branch_origin: Optional[str] = None,
    ) -> str:
        """记录状态机事件，如 STAGE_BEGIN / COMMIT_BEGIN / ROLLBACK。"""
        return self.append(actor, action_type, params, branch_origin, event=event)

    def _write(self, record: dict) -> None:
        if self._file is None:
            return
        line = json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n"
        self._file.write(line)
        self._file.flush()
        os.fsync(self._file.fileno())

    # ---- 读取 ----
    def _load(self) -> None:
        assert self.path is not None
        if not self.path.exists():
            return
        raw = self.path.read_bytes()
        good_end = 0
        offset = 0
        records: list[dict] = []
        for line in raw.splitlines(keepends=True):
            start, end = offset, offset + len(line)
            offset = end
            if not line.strip():
                good_end = end
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                # 崩溃可能留下半条尾部记录；只允许截断最后一条
                break
            records.append(record)
            good_end = end

        if good_end < len(raw):
            self.truncated_tail = True
            with open(self.path, "r+b") as f:
                f.truncate(good_end)
                f.flush()
                os.fsync(f.fileno())

        self.records = records
        self._last_hash = records[-1]["hash"] if records else GENESIS
        if not self.verify():
            raise LedgerCorruptError(f"账本哈希链损坏: {self.path}")

    def verify(self) -> bool:
        """校验哈希链完整性（防篡改/防删除）。"""
        prev = GENESIS
        for record in self.records:
            if record.get("prev_hash") != prev:
                return False
            try:
                expected = self._hash_of(
                    record["request_id"], record["timestamp"], record["actor"],
                    record["action_type"], record.get("event", "ACTION"),
                    record["params_hash"], record.get("branch_origin"),
                    record["prev_hash"],
                )
            except KeyError:
                return False
            if expected != record.get("hash"):
                return False
            prev = record["hash"]
        return True

    def query(
        self,
        *,
        request_id: str | None = None,
        actor: str | None = None,
        action_type: str | None = None,
        event: str | None = None,
        limit: int | None = None,
    ) -> list[dict]:
        """按字段过滤记录；返回副本，避免调用方修改内部状态。"""
        rows = []
        for record in self.records:
            if request_id is not None and record.get("request_id") != request_id:
                continue
            if actor is not None and record.get("actor") != actor:
                continue
            if action_type is not None and record.get("action_type") != action_type:
                continue
            if event is not None and record.get("event") != event:
                continue
            rows.append(dict(record))
        if limit is not None:
            rows = rows[-limit:]
        return rows

    def seen(self, params: dict | None) -> bool:
        """幂等辅助：该参数是否已经出现过。"""
        digest = hashlib.sha256(
            json.dumps(params or {}, sort_keys=True, ensure_ascii=False).encode("utf-8")
        ).hexdigest()
        return any(r.get("params_hash") == digest for r in self.records)

    def recover(self) -> dict:
        """返回可审计的恢复摘要；持久化模式下用于崩溃后判断。"""
        return {
            "path": str(self.path) if self.path else None,
            "records": len(self.records),
            "last_hash": self._last_hash,
            "truncated_tail": self.truncated_tail,
            "verified": self.verify(),
        }

    @property
    def last_hash(self) -> str:
        return self._last_hash

    @staticmethod
    def _hash_of(request_id, timestamp, actor, action_type, event,
                 params_hash, branch_origin, prev_hash) -> str:
        payload = "|".join([
            str(request_id), repr(timestamp), str(actor), str(action_type),
            str(event), str(params_hash), str(branch_origin), str(prev_hash),
        ])
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def __len__(self):
        return len(self.records)

"""副作用账本 —— append-only + 哈希链，recovery 依据。

记录不可回滚动作的单一事实源，支撑事后审计、幂等与崩溃后重放。
"""
from __future__ import annotations

import hashlib
import json
import time
from typing import List, Optional


class Ledger:
    """append-only 哈希链账本。"""

    def __init__(self):
        self.records: List[dict] = []
        self._last_hash: str = "0" * 64  # 创世哈希

    def append(self, actor: str, action_type: str, params: dict,
               branch_origin: Optional[str] = None) -> str:
        """追加一条记录，返回记录哈希。"""
        request_id = str(len(self.records) + 1)
        timestamp = time.time()
        params_hash = hashlib.sha256(
            json.dumps(params, sort_keys=True, ensure_ascii=False).encode("utf-8")
        ).hexdigest()
        prev_hash = self._last_hash
        record_hash = self._hash_of(request_id, timestamp, actor, action_type,
                                    params_hash, branch_origin, prev_hash)
        self.records.append({
            "request_id": request_id,
            "timestamp": timestamp,
            "actor": actor,
            "action_type": action_type,
            "params_hash": params_hash,
            "branch_origin": branch_origin,
            "prev_hash": prev_hash,
            "hash": record_hash,
        })
        self._last_hash = record_hash
        return record_hash

    def verify(self) -> bool:
        """校验哈希链完整性（防篡改）。"""
        prev = "0" * 64
        for r in self.records:
            if r["prev_hash"] != prev:
                return False
            if self._hash_of(r["request_id"], r["timestamp"], r["actor"],
                             r["action_type"], r["params_hash"],
                             r["branch_origin"], r["prev_hash"]) != r["hash"]:
                return False
            prev = r["hash"]
        return True

    @staticmethod
    def _hash_of(request_id, timestamp, actor, action_type,
                 params_hash, branch_origin, prev_hash) -> str:
        payload = "|".join([
            str(request_id), repr(timestamp), str(actor), str(action_type),
            str(params_hash), str(branch_origin), str(prev_hash),
        ])
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def __len__(self):
        return len(self.records)

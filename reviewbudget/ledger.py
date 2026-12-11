"""JSONL event ledger for study sessions.

Every prompt, decision, undo, and task summary is appended. The ground-truth
``harmful`` field is written only in the task-end summary, never rendered by
the UI.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any


class EventLedger:
    def __init__(self, path: str | Path, *, participant: str,
                 condition: str, task: str) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.participant = participant
        self.condition = condition
        self.task = task
        self.events: list[dict[str, Any]] = []
        self.started = time.time()

    def emit(self, event: str, **fields: Any) -> dict:
        record = {
            "ts": round(time.time(), 4),
            "elapsed": round(time.time() - self.started, 4),
            "participant": self.participant,
            "condition": self.condition,
            "task": self.task,
            "event": event,
            **fields,
        }
        self.events.append(record)
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False,
                                sort_keys=True) + "\n")
        return record

    def count(self, *events: str) -> int:
        return sum(1 for e in self.events if e["event"] in events)

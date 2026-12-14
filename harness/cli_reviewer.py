"""最小 CLI 人工 review 界面：把 staged_actions 逐条展示给终端用户。"""
from __future__ import annotations

import json
import time
from typing import Callable

from .models import Action
from .user_interface import UserInterface

__all__ = ["CLIReviewer"]


class CLIReviewer(UserInterface):
    """交互式终端 reviewer；输入 y/yes 批准，其他拒绝。"""

    def __init__(self, input_fn: Callable[[str], str] | None = None,
                 output_fn: Callable[[str], None] | None = None):
        self._input = input_fn or input
        self._output = output_fn or print
        self.events: list[dict] = []

    def _ask(self, prompt: str, kind: str = "review") -> bool:
        start = time.perf_counter()
        try:
            answer = self._input(prompt).strip().lower()
            approved = answer in ("y", "yes", "是", "批准")
        except (EOFError, KeyboardInterrupt):
            approved = False
        self.events.append({
            "kind": kind,
            "approved": approved,
            "elapsed_s": time.perf_counter() - start,
        })
        return approved

    def stats(self) -> dict:
        actions = len(self.events)
        total = sum(e["elapsed_s"] for e in self.events)
        return {
            "actions": actions,
            "approved": sum(1 for e in self.events if e["approved"]),
            "rejected": sum(1 for e in self.events if not e["approved"]),
            "total_seconds": round(total, 3),
            "avg_seconds": round(total / actions, 3) if actions else 0.0,
        }

    def confirm(self, action: Action) -> bool:
        return self._ask(
            f"确认执行 {action.action_type} {json.dumps(action.params, ensure_ascii=False)}? [y/N] ",
            kind="confirm",
        )

    def review(self, staged_actions: list[Action]) -> dict[int, bool]:
        if not staged_actions:
            return {}
        self._output(f"\n=== 待批量 review：{len(staged_actions)} 个动作 ===")
        decisions: dict[int, bool] = {}
        for index, action in enumerate(staged_actions, 1):
            self._output(
                f"[{index}] {action.action_type} "
                f"{json.dumps(action.params, ensure_ascii=False)}"
            )
            decisions[action.action_id] = self._ask(
                f"    批准 action {action.action_id}? [y/N] ",
                kind="batch",
            )
        approved = sum(1 for ok in decisions.values() if ok)
        self._output(f"=== review 完成：批准 {approved}/{len(decisions)} ===")
        return decisions

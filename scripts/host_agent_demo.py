#!/usr/bin/env python3
"""LLMAgent + HostExecutor 演示：在临时“宿主 home”上执行 ALLOW 动作。"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from harness.harness import Harness
from harness.host_executor import HostExecutor
from harness.llm import Completion, ToolCall
from harness.llm_agent import LLMAgent


class FakeClient:
    def __init__(self):
        self.calls = 0

    def chat(self, messages, tools=None, **kwargs):
        self.calls += 1
        if self.calls == 1:
            return Completion(content="", tool_calls=[ToolCall(
                "c1", "file_create",
                json.dumps({"path": "~/Documents/new.txt", "content": "hello"}),
            )])
        return Completion(content="done")


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="host-agent-") as tmp:
        root = Path(tmp)
        (root / "Downloads").mkdir()
        (root / "Documents").mkdir()
        with HostExecutor(root, confined=True) as host:
            run = LLMAgent(FakeClient(), Harness(), host, max_steps=3).run("创建文档")
            print("decision:", run.steps[0].decision)
            print("executed:", run.steps[0].executed)
        print("created:", (root / "Documents" / "new.txt").read_text())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

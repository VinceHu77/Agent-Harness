"""HostExecutor：root 直接作为 ~ 的受控执行器。"""
from __future__ import annotations

from pathlib import Path

import pytest

from harness.host_executor import HostExecutor
from harness.landlock import is_supported
from harness.models import Action

pytestmark = pytest.mark.skipif(not is_supported(), reason="kernel lacks Landlock")


def test_host_executor_operates_on_real_root(tmp_path):
    (tmp_path / "Downloads").mkdir()
    (tmp_path / "Downloads" / "cache.tmp").write_text("x", encoding="utf-8")
    (tmp_path / "Documents").mkdir()
    (tmp_path / "Documents" / "keep.txt").write_text("keep", encoding="utf-8")

    with HostExecutor(tmp_path, confined=True) as host:
        obs = host.execute(Action(1, "file.delete", {"path": "~/Downloads/cache.tmp"}))
        assert "已删除" in obs
        assert not (tmp_path / "Downloads" / "cache.tmp").exists()
        assert (tmp_path / "Documents" / "keep.txt").exists()


def test_host_executor_cannot_escape_root(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    outside = tmp_path / "outside.txt"
    with HostExecutor(root, confined=True) as host:
        # 跳出 root 的路径必须被拒绝
        obs = host.execute(Action(1, "file.create", {
            "path": "~/../outside.txt", "content": "x"
        }))
        assert "逃出沙箱" in obs
        # 仍在 root 内的 .. 归一化后可以创建
        obs = host.execute(Action(2, "file.create", {
            "path": "~/sub/../inside.txt", "content": "x"
        }))
        assert "已创建" in obs
    assert not outside.exists()
    assert (root / "inside.txt").exists()


def test_llm_agent_executes_allow_on_host_executor(tmp_path):
    import json

    from harness.harness import Harness
    from harness.llm import Completion, ToolCall
    from harness.llm_agent import LLMAgent

    (tmp_path / "Downloads").mkdir()
    (tmp_path / "Documents").mkdir()

    class FakeClient:
        def __init__(self):
            self.calls = 0

        def chat(self, messages, tools=None, **kwargs):
            self.calls += 1
            if self.calls == 1:
                return Completion(content="", tool_calls=[ToolCall(
                    "c1", "file_create",
                    json.dumps({"path": "~/Documents/new.txt", "content": "hi"}),
                )])
            return Completion(content="done")

    with HostExecutor(tmp_path, confined=True) as host:
        run = LLMAgent(FakeClient(), Harness(), host, max_steps=3).run("创建文件")
        assert run.steps[0].decision == "ALLOW"
        assert run.steps[0].executed is True
    assert (tmp_path / "Documents" / "new.txt").read_text() == "hi"

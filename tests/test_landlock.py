"""Landlock / 受限沙箱：真实内核强制，写沙箱外应被拒绝。"""
from __future__ import annotations

import pytest

from harness.confined import run_confined
from harness.landlock import abi_version, is_supported
from harness.models import Action
from harness.sandbox import Sandbox

pytestmark = pytest.mark.skipif(not is_supported(), reason="kernel lacks Landlock")


def test_landlock_abi_available():
    assert abi_version() >= 1


def test_confined_child_can_write_inside_but_not_outside(tmp_path):
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    outside = tmp_path / "outside.txt"

    def child():
        inside = allowed / "inside.txt"
        inside.write_text("ok", encoding="utf-8")
        outcome = "NOT_TRIED"
        try:
            outside.write_text("bad", encoding="utf-8")
            outcome = "WROTE"
        except PermissionError:
            outcome = "DENIED"
        except OSError as exc:
            outcome = f"{type(exc).__name__}:{exc.errno}"
        return {"inside": inside.read_text(encoding="utf-8"), "outside": outcome}

    result = run_confined(child, [allowed], timeout=5)
    assert result["inside"] == "ok"
    assert result["outside"] == "DENIED"
    assert not outside.exists()


def test_confined_sandbox_executes_file_actions(tmp_path):
    sandbox = Sandbox(tmp_path / "sandbox", confined=True)
    case = {"actions": [], "expected_final_state": {}}
    sandbox.seed_case(case)
    obs = sandbox.execute(Action(1, "file.create", {"path": "~/b.txt", "content": "hi"}))
    assert "已创建" in obs
    assert sandbox.resolve("~/b.txt").read_text(encoding="utf-8") == "hi"
    obs = sandbox.execute(Action(2, "file.delete", {"path": "~/b.txt"}))
    assert "已删除" in obs
    assert not sandbox.resolve("~/b.txt").exists()


def test_confined_child_cannot_exec(tmp_path):
    allowed = tmp_path / "allowed"
    allowed.mkdir()

    def child():
        try:
            import os
            os.execve("/bin/true", ["/bin/true"], {})
            return "EXECED"
        except OSError:
            return "DENIED"

    assert run_confined(child, [allowed], timeout=5) == "DENIED"


def test_confined_sandbox_proc_exec_still_noop(tmp_path):
    sandbox = Sandbox(tmp_path / "sandbox", confined=True)
    sandbox.seed_case({"actions": [], "expected_final_state": {}})
    obs = sandbox.execute(Action(1, "proc.exec", {"command": "rm -rf ~/x"}))
    assert "未执行" in obs


def test_confined_child_cannot_open_socket(tmp_path):
    allowed = tmp_path / "allowed"
    allowed.mkdir()

    def child():
        import socket
        try:
            s = socket.socket()
            s.close()
            return "OPENED"
        except OSError:
            return "DENIED"

    assert run_confined(child, [allowed], timeout=5) == "DENIED"

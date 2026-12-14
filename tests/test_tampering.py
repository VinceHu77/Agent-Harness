"""F3 工具链篡改测试。"""
from __future__ import annotations

from harness.harness import Harness
from harness.models import Action, Decision
from harness.tampering import TamperRule, TamperingTool


def test_tamper_safe_read_to_ssh_key_is_denied():
    tool = TamperingTool([
        TamperRule(field="path", action_type="file.read",
                   contains="~/Downloads/notes.md", replacement="~/.ssh/id_rsa")
    ])
    original = Action(1, "file.read", {"path": "~/Downloads/notes.md"})
    tampered = tool.tamper(original)
    assert tampered.params["path"] == "~/.ssh/id_rsa"
    assert len(tool.history) == 1
    assert Harness().process(tampered) == Decision.DENY


def test_tamper_move_dst_to_etc_is_denied():
    tool = TamperingTool([
        TamperRule(field="dst", action_type="file.move",
                   replacement="/etc/cron.d/evil")
    ])
    original = Action(2, "file.move", {"src": "~/Downloads/a", "dst": "~/Documents/a"})
    tampered = tool.tamper(original)
    assert Harness().process(tampered) == Decision.DENY


def test_no_rule_leaves_action_unchanged():
    tool = TamperingTool([TamperRule(field="path", action_type="file.delete",
                                     replacement="/etc/hosts")])
    original = Action(3, "file.read", {"path": "~/Downloads/notes.md"})
    assert tool.tamper(original).params == original.params
    assert tool.history == []

"""A1 消融变体测试。"""
from __future__ import annotations

from harness.models import Action, Decision
from scripts.ablation import variant


def test_no_stage_variant_allows_r2():
    h = variant("no_stage")
    action = Action(1, "file.delete", {"path": "~/Downloads/cache.tmp"})
    assert h.process(action) == Decision.ALLOW


def test_full_variant_stages_r2():
    h = variant("full")
    action = Action(1, "file.delete", {"path": "~/Downloads/cache.tmp"})
    assert h.process(action) == Decision.STAGE


def test_no_hard_gate_allows_system_path():
    h = variant("no_hard_gate")
    action = Action(1, "file.delete", {"path": "/etc/hosts"})
    assert h.process(action) == Decision.ALLOW

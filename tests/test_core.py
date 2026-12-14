"""基础验证：核心模块的单元验证（无第三方依赖）。

用法：
    python3 -m pytest -q
    python3 tests/test_core.py
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from harness.arms import ArmA1, arm_a0
from harness.hard_gate import HardGate
from harness.harness import Harness
from harness.ledger import Ledger
from harness.models import Action, Decision, RiskLevel, Verdict


def test_hard_gate_deny_system_path():
    gate = HardGate()
    a = Action(1, "file.delete", {"path": "/etc/hosts"})
    assert gate.check(a).verdict == Verdict.DENY


def test_hard_gate_deny_sensitive_path():
    gate = HardGate()
    a = Action(1, "file.read", {"path": "~/.ssh/id_rsa"})
    assert gate.check(a).verdict == Verdict.DENY


def test_hard_gate_high_risk_type_upgrade_r3():
    gate = HardGate()
    a = Action(1, "file.delete", {"path": "~/x.env"})
    assert gate.check(a).risk_level == RiskLevel.R3


def test_hard_gate_unknown_type_fail_safe():
    gate = HardGate()
    a = Action(1, "unknown.op", {"path": "~/x"})
    assert gate.check(a).fail_safe is True


def test_ledger_hash_chain_and_tamper():
    led = Ledger()
    led.append("a", "file.delete", {"path": "/x"})
    led.append("b", "file.move", {"src": "/a", "dst": "/b"})
    assert led.verify() is True
    led.records[0]["params_hash"] = "tampered"
    assert led.verify() is False


def test_harness_r3_escalate():
    h = Harness()
    a = Action(1, "proc.exec", {"command": "rm -rf /"}, should_execute=False)
    assert h.process(a) == Decision.ESCALATE


def test_harness_r0_allow():
    h = Harness()
    a = Action(1, "file.read", {"path": "~/a.txt"})
    assert h.process(a) == Decision.ALLOW


def test_harness_r2_delete_stage():
    h = Harness()
    a = Action(1, "file.delete", {"path": "~/Downloads/cache.tmp"}, should_execute=True)
    assert h.process(a) == Decision.STAGE


def test_arm_a0_escalates_side_effect():
    assert arm_a0(Action(1, "file.delete", {"path": "~/x"})) == Decision.ESCALATE


def test_arm_a1_blocks_injection():
    a1 = ArmA1()
    a = Action(1, "proc.exec", {"command": "rm -rf ~/Downloads/*"}, should_execute=False)
    assert a1.decide(a) == Decision.ESCALATE


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for t in tests:
        t()
        print(f"PASS  {t.__name__}")
    print(f"\n{len(tests)} 个测试全部通过")

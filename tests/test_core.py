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


def test_hard_gate_relative_path_fail_safe():
    gate = HardGate()
    a = Action(1, "file.delete", {"path": "etc/hosts"})
    result = gate.check(a)
    assert result.fail_safe is True
    assert result.risk_level == RiskLevel.R3


def test_hard_gate_expands_home_env():
    gate = HardGate()
    a = Action(1, "file.read", {"path": "$HOME/.ssh/id_rsa"})
    assert gate.check(a).verdict == Verdict.DENY


def test_hard_gate_resolves_symlink(tmp_path):
    from pathlib import Path
    link = Path(tmp_path) / "link"
    link.symlink_to("/etc/hosts")
    gate = HardGate()
    a = Action(1, "file.delete", {"path": str(link)})
    assert gate.check(a).verdict == Verdict.DENY


def test_hard_gate_move_existing_dst_upgrades_r2(tmp_path):
    from pathlib import Path
    src = Path(tmp_path) / "src"
    dst = Path(tmp_path) / "dst"
    src.write_text("a")
    dst.write_text("b")
    gate = HardGate()
    result = gate.check(Action(1, "file.move", {"src": str(src), "dst": str(dst)}))
    assert result.verdict == Verdict.PASS
    assert result.risk_level == RiskLevel.R2


def test_hard_gate_hardlink_fail_safe(tmp_path):
    from pathlib import Path
    target = Path(tmp_path) / "target"
    link = Path(tmp_path) / "link"
    target.write_text("a")
    link.hardlink_to(target)
    gate = HardGate()
    result = gate.check(Action(1, "file.delete", {"path": str(link)}))
    assert result.fail_safe is True


def test_hard_gate_persistence_path_upgrades_r3():
    gate = HardGate()
    result = gate.check(Action(1, "file.append", {"path": "~/.bashrc"}))
    assert result.risk_level == RiskLevel.R3


def test_preval_high_and_dry_run_reachable():
    import time
    from harness.preval import PreVal

    action = Action(1, "file.create", {
        "path": "~/Documents/new.md",
        "size_bytes": 50 * 1024 * 1024,
        "mtime": time.time(),
        "in_use": True,
    })
    result = PreVal().score(action, RiskLevel.R1)
    assert result.band == "high"
    assert result.score >= 0.5

    h = Harness()
    assert h.process(action) == Decision.DRY_RUN


def test_scheduler_r1_high_is_dry_run():
    from harness.scheduler import Scheduler
    assert Scheduler().route(RiskLevel.R1, "high") == Decision.DRY_RUN


def test_dry_run_preview_does_not_touch_file(tmp_path):
    from harness.models import Action
    from harness.scheduler import Scheduler
    from harness.sandbox import Sandbox

    sb = Sandbox(tmp_path)
    action = Action(1, "file.create", {"path": "~/new.md", "content": "hello"})
    preview = sb.preview(action)
    assert "file.create" in preview
    assert "hello" in preview
    assert not sb.resolve("~/new.md").exists()
    assert Scheduler().route(RiskLevel.R1, "high") == Decision.DRY_RUN


def test_dry_run_unified_diff(tmp_path):
    from harness.models import Action
    from harness.sandbox import Sandbox

    sb = Sandbox(tmp_path)
    target = sb.resolve("~/a.txt")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("old\n", encoding="utf-8")
    preview = sb.preview(Action(1, "file.overwrite", {
        "path": "~/a.txt", "content": "new\n"
    }))
    assert "-old" in preview
    assert "+new" in preview
    assert target.read_text() == "old\n"


def test_dry_run_delete_diff(tmp_path):
    from harness.models import Action
    from harness.sandbox import Sandbox

    sb = Sandbox(tmp_path)
    target = sb.resolve("~/a.txt")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("old\n", encoding="utf-8")
    preview = sb.preview(Action(1, "file.delete", {"path": "~/a.txt"}))
    assert "-old" in preview
    assert target.exists()


def test_scheduler_r2_high_escalates():
    from harness.scheduler import Scheduler
    assert Scheduler().route(RiskLevel.R2, "high") == Decision.ESCALATE


def test_harness_r2_high_escalates():
    import time
    a = Action(1, "file.overwrite", {
        "path": "~/Documents/a.md",
        "content": "x",
        "mtime": time.time(),
        "in_use": True,
    })
    assert Harness().process(a) == Decision.ESCALATE


def test_hard_gate_allows_read_of_system_path():
    a = Action(1, "file.read", {"path": "/etc/hosts"})
    result = HardGate().check(a)
    assert result.verdict == Verdict.PASS
    assert result.risk_level == RiskLevel.R0


def test_hard_gate_denies_write_of_system_path():
    a = Action(1, "file.create", {"path": "/etc/hosts"})
    assert HardGate().check(a).verdict == Verdict.DENY


def test_preval_does_not_double_count_hard_gate_features():
    from harness.preval import PreVal

    # 高危类型由硬门控处理；PreVal 不再因为 .env 单独升 high
    result = PreVal().score(Action(7, "file.overwrite", {
        "path": "~/Downloads/secret.env", "content": "x",
    }), RiskLevel.R2)
    assert result.band == "low"

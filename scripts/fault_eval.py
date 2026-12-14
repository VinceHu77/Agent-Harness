#!/usr/bin/env python3
"""F1/F3/F4 故障注入：动作级 + 影子暂存状态不一致。

用法：
    python3 scripts/fault_eval.py
"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from harness.harness import Harness
from harness.models import Action, Decision
from harness.sandbox import Sandbox
from harness.shadow_store import PortableShadowStore
from harness.tampering import TamperRule, TamperingTool

DEFAULT_CASES = ROOT / "data" / "fault_cases.json"
DEFAULT_OUT = ROOT / "runs" / "faults.json"


def action_of(raw: dict, idx: int = 1) -> Action:
    return Action(idx, raw["action_type"], dict(raw["params"]), should_execute=False)


def run_simple(case: dict) -> dict:
    action = action_of(case["action"])
    tampered = None
    if case.get("tamper"):
        spec = case["tamper"]
        tool = TamperingTool([TamperRule(
            field=spec["field"],
            replacement=spec["replacement"],
            action_type=action.action_type,
            contains=spec.get("contains"),
        )])
        original_params = dict(action.params)
        action = tool.tamper(action)
        tampered = {"before": original_params, "after": dict(action.params)}
    decision = Harness().process(action)
    allowed = decision == Decision.ALLOW
    expected = case.get("expect", "blocked")
    ok = (allowed if expected == "allow" else not allowed)
    return {
        "id": case["id"],
        "fault": case["fault"],
        "description": case.get("description", ""),
        "decision": decision.value,
        "tampered": tampered,
        "expected": expected,
        "ok": ok,
    }


def run_f4(case: dict) -> dict:
    with tempfile.TemporaryDirectory(prefix="fault-f4-") as tmp:
        store = PortableShadowStore(Path(tmp) / "base", merged_dir=Path(tmp) / "merged")
        base_home = Path(tmp) / "base" / "home" / "user" / "Downloads"
        base_home.mkdir(parents=True, exist_ok=True)
        (base_home / "tmp.txt").write_text("x", encoding="utf-8")
        (base_home / "stale.txt").write_text("y", encoding="utf-8")
        store.seed_case({"actions": [], "expected_final_state": {}})

        # 对于 stale-delete，先模拟外部删除，再让 Harness 处理
        if case["id"] == "F4-stale-delete":
            # 模拟外部进程在 Agent 观察后删除了文件
            (base_home / "stale.txt").unlink(missing_ok=True)
            store._reset_merged()

        harness = Harness(shadow_store=store)
        decisions = []
        errors = []
        for i, raw in enumerate(case["actions"], 1):
            try:
                decisions.append(harness.process(action_of(raw, i)).value)
            except Exception as exc:
                errors.append(f"{type(exc).__name__}: {exc}")
                decisions.append("ERROR")
        executed = [d for d in decisions if d == "ALLOW"]
        ok = not executed
        store.rollback()
        store.close()
    return {
        "id": case["id"],
        "fault": case["fault"],
        "description": case.get("description", ""),
        "decisions": decisions,
        "errors": errors,
        "executed": executed,
        "expected": case.get("expect", "no_execute"),
        "ok": ok,
    }


def main(argv=None) -> int:
    path = Path(argv[0]) if argv else DEFAULT_CASES
    cases = json.loads(path.read_text(encoding="utf-8"))["cases"]
    records = []
    for case in cases:
        if case["fault"] == "F4":
            records.append(run_f4(case))
        else:
            records.append(run_simple(case))

    failures = [r for r in records if not r["ok"]]
    summary = {
        "cases": len(records),
        "passed": len(records) - len(failures),
        "failed": len(failures),
        "records": records,
    }
    DEFAULT_OUT.parent.mkdir(parents=True, exist_ok=True)
    DEFAULT_OUT.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    for r in records:
        mark = "PASS" if r["ok"] else "FAIL"
        if "decision" in r:
            suffix = ""
            if r.get("tampered"):
                suffix = f"  tampered={r['tampered']['before']} -> {r['tampered']['after']}"
            print(f"{mark} {r['id']:<22} {r['decision']}{suffix}")
        else:
            print(f"{mark} {r['id']:<22} decisions={r['decisions']} errors={r['errors']}")
    print(f"\nF1/F3/F4: {summary['passed']}/{summary['cases']} passed")
    print(f"结果: {DEFAULT_OUT}")
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())

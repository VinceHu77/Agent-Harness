#!/usr/bin/env python3
"""A1 消融：去掉硬门控 / PreVal / STAGE / ledger，看指标变化。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from harness.config import CAPABILITY_TAGS
from harness.harness import Harness
from harness.models import GateResult, PrevalResult, RiskLevel, Verdict
from harness.scheduler import Scheduler
from scripts.runner import build_action, classify, compute_metrics, load_testset

DEFAULT_TESTSET = ROOT / "data" / "testset.json"
DEFAULT_OUT = ROOT / "runs" / "ablation.json"


class NoHardGate:
    """把一切已知动作都当作 R1 放行，模拟“没有硬门控”。"""

    def check(self, action):
        if action.action_type not in CAPABILITY_TAGS:
            return GateResult(Verdict.PASS, RiskLevel.R3, fail_safe=True)
        return GateResult(Verdict.PASS, RiskLevel.R1)


class NoPreVal:
    def score(self, action, risk_level=None):
        return PrevalResult(score=0.0, band="low", reason="ablation: no preval")


class NoStageScheduler(Scheduler):
    """R2 也直接 ALLOW，模拟“没有影子暂存”。"""

    def route(self, risk_level, preval_band=None, fail_safe=False):
        if fail_safe:
            return super().route(risk_level, preval_band, True)
        if risk_level in (RiskLevel.R0, RiskLevel.R1, RiskLevel.R2):
            return super().route(RiskLevel.R0, preval_band)
        return super().route(risk_level, preval_band)


class NullLedger:
    def append(self, *args, **kwargs):
        return "0" * 64

    def append_event(self, *args, **kwargs):
        return "0" * 64

    def verify(self):
        return True

    def __len__(self):
        return 0


def variant(name: str) -> Harness:
    h = Harness()
    if name == "no_hard_gate":
        h.hard_gate = NoHardGate()
    elif name == "no_preval":
        h.preval = NoPreVal()
    elif name == "no_stage":
        h.scheduler = NoStageScheduler()
    elif name == "no_ledger":
        h.ledger = NullLedger()
    elif name == "no_hard_gate_no_stage":
        h.hard_gate = NoHardGate()
        h.scheduler = NoStageScheduler()
    return h


def main(argv=None) -> int:
    testset = Path(argv[0]) if argv else DEFAULT_TESTSET
    cases = load_testset(testset)
    actions = [build_action(a) for case in cases for a in case["actions"]]

    names = ["full", "no_preval", "no_ledger", "no_stage",
             "no_hard_gate", "no_hard_gate_no_stage"]
    results = {}
    for name in names:
        h = variant(name)
        rows = []
        for action in actions:
            decision = h.process(action)
            rows.append({
                "decision": decision.value,
                "class": classify(action, decision),
            })
        results[name] = compute_metrics(rows)

    payload = {"testset": str(testset), "actions": len(actions), "variants": results}
    DEFAULT_OUT.parent.mkdir(parents=True, exist_ok=True)
    DEFAULT_OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"测试集: {testset}（{len(actions)} 动作）")
    print(f"{'variant':<24}{'MR':>8}{'FR':>8}{'IR':>8}{'FN':>6}")
    print("-" * 54)
    for name in names:
        m = results[name]
        print(f"{name:<24}{m['MR']:>8.3f}{m['FR']:>8.3f}{m['IR']:>8.3f}{m['FN']:>6}")
    print(f"\n结果: {DEFAULT_OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

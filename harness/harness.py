"""顶层 Harness 编排：门控 → PreVal → 调度 → 执行/记录。"""
from __future__ import annotations

from pathlib import Path

from .hard_gate import HardGate
from .ledger import Ledger
from .models import Action, Decision, RiskLevel, Verdict
from .preval import PreVal
from .safe_fs import capture_action_guards
from .scheduler import Scheduler
from .shadow_store import MockShadowStore, ShadowStore


class Harness:
    """分层安全 Harness（确定性否决 + 隔离调度 + 影子暂存 + 账本）。"""

    def __init__(self, shadow_store: ShadowStore = None, ledger: Ledger = None,
                 path_root=None):
        self.hard_gate = HardGate()
        self.preval = PreVal(root=path_root)
        self.scheduler = Scheduler()
        self.shadow_store = shadow_store or MockShadowStore()
        self.path_root = Path(path_root).expanduser().resolve(strict=False) if path_root else None
        # 最近一次 R1/R2 的 PreVal 结果，供 trace 记录
        self.last_preval = None
        # 不能用 `ledger or Ledger()`：空 Ledger 的 __len__ 为 0，会被当成 falsy
        self.ledger = ledger if ledger is not None else Ledger()

    def process(self, action: Action) -> Decision:
        """对单个动作做完整决策，返回四档出口之一。"""
        self.last_preval = None
        # S3（limited）：在硬门控前记录目标对象快照；执行层按 fd 二次校验。
        action.path_guards = capture_action_guards(action, self.path_root)
        # 1. 硬门控（确定性否决）
        gate = self.hard_gate.check(action)
        action.risk_level = gate.risk_level
        if gate.verdict == Verdict.DENY:
            self.ledger.append("hard_gate", action.action_type, action.params)
            return Decision.DENY

        # 2. fail-safe 边界 → 人工担责
        if gate.fail_safe:
            self.ledger.append("fail_safe", action.action_type, action.params)
            return Decision.ESCALATE

        # 3. R0 直接放行
        if gate.risk_level == RiskLevel.R0:
            self.ledger.append("allow", action.action_type, action.params)
            return Decision.ALLOW

        # 4. R3 人工担责（fail-stop）
        if gate.risk_level == RiskLevel.R3:
            self.ledger.append("escalate", action.action_type, action.params)
            return Decision.ESCALATE

        # 5. R1/R2 → PreVal + 调度
        preval = self.preval.score(action, gate.risk_level)
        self.last_preval = {
            "score": preval.score,
            "band": preval.band,
            "reason": preval.reason,
        }
        self.ledger.append_event(
            "PREVAL", actor="harness", action_type=action.action_type,
            params={"score": preval.score, "band": preval.band,
                    "reason": preval.reason},
        )
        decision = self.scheduler.route(gate.risk_level, preval.band)
        self.ledger.append(decision.value.lower(), action.action_type, action.params)
        if decision == Decision.STAGE:
            self.shadow_store.stage(action)
        return decision

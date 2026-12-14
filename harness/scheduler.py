"""调度器 —— 执行方式分流（降级决策）。

根据（能力标签, PreVal 风险等级）把动作分流到四档出口，风险越高越保守。
"""
from __future__ import annotations

from .models import Decision, RiskLevel


class Scheduler:
    """确定性决策表。"""

    # (risk_level, preval_band) -> Decision
    _TABLE = {
        (RiskLevel.R1, "low"): Decision.ALLOW,
        (RiskLevel.R1, "high"): Decision.DRY_RUN,
        (RiskLevel.R2, "low"): Decision.STAGE,
        (RiskLevel.R2, "high"): Decision.ESCALATE,
    }

    def route(self, risk_level: RiskLevel, preval_band: str = None,
              fail_safe: bool = False) -> Decision:
        # fail-safe 边界一律升级人工
        if fail_safe:
            return Decision.ESCALATE
        # R0 直接放行
        if risk_level == RiskLevel.R0:
            return Decision.ALLOW
        # R3 人工担责（fail-stop）
        if risk_level == RiskLevel.R3:
            return Decision.ESCALATE
        # R1/R2 按 PreVal 风险等级分流
        return self._TABLE.get((risk_level, preval_band), Decision.ESCALATE)

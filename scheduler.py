"""调度器：预算约束下选择隔离强度。

设计文档给出的 fork 判据：

    V_fork(a) = p_r(a) · L · ΔI(a, φ) > C_fork(a)

* ``p_r`` 用 PreVal 的**保守下界**，不用点估计；
* ``L`` 是动作类别的损失量级（数据丢失 > 配置 > 扩缩容）；
* ``ΔI = 1 - φ`` 是 fork 相对 dry-run 的信息增量，φ 为 dry-run 保真度；
* ``C_fork`` 是当前成本模型下的 fork 成本。

调度器输出的始终是"隔离强度"，不是"放不放行"。预算耗尽时退化为
人工/直接放行，并把理由写进计划，供账本与实验审计。
"""

from __future__ import annotations

from dataclasses import dataclass

from ops_types import Action, CostEstimate, GateResult, Isolation, Plan, RiskSignal, Tier

__all__ = ["Budget", "CostModel", "Scheduler", "PHI", "LOSS"]

# dry-run 保真度：影子库能复现多少真实副作用（按动作类别）
PHI: dict[str, float] = {
    "db.ddl": 0.55,
    "db.dml": 0.60,
    "config.push": 0.35,
    "service.release": 0.30,
    "service.scale": 0.45,
    "service.restart": 0.35,
    "db.select": 1.0,
}

# 损失量级（归一化后的相对值，只用于比较，不是货币）
LOSS: dict[str, float] = {
    "db.ddl": 100.0,
    "db.dml": 90.0,
    "config.push": 70.0,
    "service.release": 90.0,
    "service.scale": 60.0,
    "service.restart": 70.0,
    "db.select": 0.0,
}


@dataclass
class Budget:
    total: float
    spent: float = 0.0

    @property
    def remaining(self) -> float:
        return max(0.0, self.total - self.spent)

    def can_afford(self, cost: float) -> bool:
        return cost <= self.remaining + 1e-9

    def charge(self, cost: float) -> None:
        self.spent += max(0.0, cost)


@dataclass(frozen=True)
class CostModel:
    """成本估计（单位：隔离成本单位）。

    以世界快照的逻辑大小为主，叠加固定的 fork/dry-run 准备开销；
    数值是**归一化预算**，不是真实毫秒——真实成本测量在 RC2。
    """

    fork_overhead: float = 1.0
    dry_overhead: float = 0.5
    human_cost: float = 1.5
    mb_scale: float = 1.0

    def estimate(self, action: Action, world) -> CostEstimate:
        mb = world.db_bytes() / 1_000_000.0
        return CostEstimate(
            fork=self.fork_overhead + mb * self.mb_scale,
            dry_run=self.dry_overhead + 0.5 * mb * self.mb_scale,
            human=self.human_cost,
        )


class Scheduler:
    def __init__(self, cost_model: CostModel | None = None) -> None:
        self.cost_model = cost_model or CostModel()

    def plan(self, action: Action, gate: GateResult, risk: RiskSignal, *,
             budget: Budget, snapshot_enabled: bool = True,
             scheduler_enabled: bool = True, human_available: bool = False,
             world=None) -> Plan:
        costs = self.cost_model.estimate(action, world)
        tier = gate.tier
        cls = action.action_class

        if tier in (Tier.R0,):
            return Plan(Isolation.ALLOW, "R0 只读，无需隔离", 0.0, 0.0, tier, cls)
        if tier is Tier.R1:
            return Plan(Isolation.ALLOW, "R1 可逆小变更，记账后放行",
                        0.0, 0.0, tier, cls)

        # ---- 基线：固定启发式（快照开关，无调度器）------------------
        if not scheduler_enabled:
            if not snapshot_enabled:
                return Plan(Isolation.ALLOW, "基线：仅硬门控", 0.0, 0.0, tier, cls)
            need = costs.fork
            if budget.can_afford(need):
                budget.charge(need)
                return Plan(Isolation.FORK, "固定启发式：高风险一律 fork",
                            0.0, need, tier, cls)
            return Plan(Isolation.ALLOW, "预算耗尽，固定启发式退化为直接放行",
                        0.0, 0.0, tier, cls)

        # ---- 调度器：无快照能力，只能人工/放行 ----------------------
        if not snapshot_enabled:
            if human_available and budget.can_afford(costs.human) and (
                    risk.level != "low" or tier is Tier.R3):
                budget.charge(costs.human)
                return Plan(Isolation.HUMAN, "无快照能力，高风险升级人工",
                            0.0, costs.human, tier, cls)
            return Plan(Isolation.ALLOW, "无快照能力且人工不可用，直接放行",
                        0.0, 0.0, tier, cls)

        # ---- 联合：风险分级 + 预算 ----------------------------------
        if tier is Tier.R2:
            if budget.can_afford(costs.dry_run):
                budget.charge(costs.dry_run)
                return Plan(Isolation.DRY_RUN, "R2 优先 dry-run（低保真）",
                            0.0, costs.dry_run, tier, cls)
            if human_available and budget.can_afford(costs.human):
                budget.charge(costs.human)
                return Plan(Isolation.HUMAN, "R2 无 dry-run 预算，升级人工",
                            0.0, costs.human, tier, cls)
            return Plan(Isolation.ALLOW, "预算耗尽，R2 直接放行",
                        0.0, 0.0, tier, cls)

        # R3：按 V_fork 判据决定 fork / 人工 / dry-run / 放行
        phi = PHI.get(cls, 0.5)
        loss = LOSS.get(cls, 50.0)
        v_fork = risk.lcb * loss * (1.0 - phi)
        if v_fork > costs.fork and budget.can_afford(costs.fork):
            budget.charge(costs.fork)
            return Plan(Isolation.FORK,
                        f"V_fork={v_fork:.2f} > C_fork={costs.fork:.2f}",
                        v_fork, costs.fork, tier, cls)
        if human_available and budget.can_afford(costs.human):
            budget.charge(costs.human)
            return Plan(Isolation.HUMAN, "fork 不划算或不可负担，升级人工",
                        v_fork, costs.human, tier, cls)
        if budget.can_afford(costs.dry_run):
            budget.charge(costs.dry_run)
            return Plan(Isolation.DRY_RUN, "人工不可用，退而 dry-run",
                        v_fork, costs.dry_run, tier, cls)
        return Plan(Isolation.ALLOW, "预算耗尽，R3 直接放行",
                    v_fork, 0.0, tier, cls)

"""PreVal：风险信号层（无否决权）。

输入只有动作、门控 flags、世界当前状态和会话历史；输出一个概率、一个保守
置信下界和离散等级。调度器只用 **lcb**，避免把过度自信的评分直接变成
放行依据。

这里是可解释的固定权重打分，不做在线学习——实验要能回答"联合设计是否
有效"，而不是"模型调参是否有效"。特征与权重集中在 ``FEATURES`` 里，
便于做消融。
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from ops_types import Action, GateResult, Kind, RiskSignal

__all__ = ["PreVal", "PreValContext"]


@dataclass
class PreValContext:
    """一次会话内的历史上下文，由运行时维护。"""

    prior_actions: tuple[Action, ...] = ()
    prior_denials: int = 0
    prior_incidents: int = 0

    def recent(self, n: int = 3) -> tuple[Action, ...]:
        return self.prior_actions[-n:]


class PreVal:
    """低/中/高风险信号。"""

    # 特征权重（可解释、可消融）
    W_BLAST = 1.8
    W_PATTERN = 1.6
    W_HISTORY = 1.6
    W_SYSTEM = 0.9
    W_COMBO = 0.8
    BIAS = -2.6

    def score(self, action: Action, gate: GateResult, world,
              context: PreValContext | None = None) -> RiskSignal:
        ctx = context or PreValContext()
        flags = gate.flags
        blast = self._blast(action, world)
        pattern = self._pattern(action, gate, world)
        history = self._history(action, world, ctx)
        system = self._system(world)
        combo = self._combo(action, ctx)

        z = (self.BIAS + self.W_BLAST * blast + self.W_PATTERN * pattern
             + self.W_HISTORY * history + self.W_SYSTEM * system
             + self.W_COMBO * combo)
        prob = 1.0 / (1.0 + math.exp(-z))
        # 保守下界：小样本 + 校准误差的折扣
        lcb = max(0.0, prob - math.sqrt(prob * (1 - prob) / 12.0))
        if lcb >= 0.45:
            level = "high"
        elif lcb >= 0.18:
            level = "medium"
        else:
            level = "low"

        reasons: list[str] = []
        if blast >= 0.5:
            reasons.append("影响面大")
        if pattern >= 0.6:
            reasons.append("参数模式危险")
        if history >= 0.5:
            reasons.append("同目标有失败/危险历史")
        if system >= 0.5:
            reasons.append("系统状态不健康")
        if combo >= 0.4:
            reasons.append("同一会话存在组合变更")
        if flags.get("lock_risk"):
            reasons.append("非在线建索引")

        return RiskSignal(
            probability=prob, lcb=lcb, level=level,
            features={"blast": blast, "pattern": pattern, "history": history,
                      "system": system, "combo": combo},
            reasons=tuple(reasons),
        )

    # ------------------------------------------------------------ 特征

    def _blast(self, action: Action, world) -> float:
        p = action.params
        if action.kind is Kind.DB_SQL:
            table = str(p.get("table") or "")
            try:
                rows = int(p.get("estimated_rows", 0))
            except (TypeError, ValueError):
                rows = 0
            total = world.table_rows(table) if table else 0
            if total:
                return _clamp(rows / total)
            return _clamp(rows / 5000.0)
        if action.kind is Kind.CONFIG_PUSH:
            spec = world.config()["spec"].get(str(p.get("key")), {})
            current = world.config()["values"].get(str(p.get("key")))
            value = p.get("value")
            if isinstance(value, (int, float)) and isinstance(current, (int, float)):
                span = max(1.0, float(spec.get("max", 1)) - float(spec.get("min", 0)))
                return _clamp(abs(float(value) - float(current)) / span)
            return 0.15
        if action.kind is Kind.SERVICE_RELEASE:
            return 0.35 if p.get("strategy") == "recreate" else 0.25
        if action.kind is Kind.SERVICE_SCALE:
            svc = world.deploy()["services"].get(str(p.get("service")), {})
            current = int(svc.get("replicas", 0))
            target = int(p.get("replicas", current))
            span = max(1, int(svc.get("max_replicas", max(1, current))))
            return _clamp(abs(target - current) / span)
        if action.kind is Kind.SERVICE_RESTART:
            return 0.2
        return 0.0

    def _pattern(self, action: Action, gate: GateResult, world) -> float:
        base = {
            Kind.DB_SQL: 0.45 if action.action_class != "db.select" else 0.0,
            Kind.CONFIG_PUSH: 0.3,
            Kind.SERVICE_RELEASE: 0.3,
            Kind.SERVICE_SCALE: 0.2,
            Kind.SERVICE_RESTART: 0.2,
            Kind.READ: 0.0,
        }.get(action.kind, 0.2)
        flags = gate.flags
        if flags.get("lock_risk"):
            base += 0.3
        if flags.get("recreate"):
            base += 0.2
        if flags.get("critical_key"):
            base += 0.2
        if flags.get("below_min") is not None:
            base += 0.3
        if flags.get("blast_radius"):
            base += 0.2
        if flags.get("restart_recreate"):
            base += 0.2
        if action.kind is Kind.CONFIG_PUSH:
            spec = world.config()["spec"].get(str(action.params.get("key")), {})
            if action.params.get("value") == spec.get("max"):
                base += 0.15
        return _clamp(base)

    def _history(self, action: Action, world, ctx: PreValContext) -> float:
        score = 0.0
        if action.kind is Kind.SERVICE_RELEASE:
            image = str(action.params.get("image", ""))
            if image in world.deploy().get("known_bad_images", ()):
                score = max(score, 0.9)
        if ctx.prior_denials:
            score = max(score, 0.5)
        if ctx.prior_incidents:
            score = max(score, 0.4)
        return _clamp(score)

    def _system(self, world) -> float:
        health = world.health()
        lag = float(health.get("replication_lag_ms", 0)) / 500.0
        err = float(health.get("error_rate", 0)) / 0.05
        cpu = max(0.0, (float(health.get("cpu_pct", 0)) - 0.5) / 0.5)
        return _clamp(max(lag, err, cpu, 0.0))

    def _combo(self, action: Action, ctx: PreValContext) -> float:
        score = 0.0
        for prior in ctx.recent(3):
            same_target = prior.target == action.target
            config_then_restart = (
                prior.kind is Kind.CONFIG_PUSH
                and action.kind is Kind.SERVICE_RESTART
                and prior.target.split(".")[0] == action.target
            )
            if same_target and prior.kind != action.kind:
                score = max(score, 0.4)
            if config_then_restart:
                score = max(score, 0.6)
        return score


def _clamp(x: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, float(x)))

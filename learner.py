"""学习组件：从交互日志估计有效审查容量与疲劳速率。

这是开题报告 §3"计算智能的最小化引入"的落地：在确定性规则之上增加一个
**轻量学习组件**——从用户交互日志（展开/折叠、快速批准、撤销行为、审查停留
时间）估计该用户的**有效审查容量**和**疲劳速率**，据此动态调整后半会话的
``DEFER`` 触发阈值与 ``BATCH_REVIEW`` 合并粒度。

约束（与提案一致）：学习**只作用于低/中风险动作的分配策略**；高风险动作的
``INDIVIDUAL_REVIEW`` 是硬约束，不进入学习范围。学习组件不替代确定性安全
规则，而是在"何时可以便宜地处理低/中风险动作"这个空间内做自适应。

模型刻意做成**可解释的移动平均**而非黑盒：每个输出都能追到输入事件，便于
在机制性分析里画出"自适应阈值随会话推进的变化曲线"并与用户行为做相关。
"""

from __future__ import annotations

from fstypes import InteractionEvent

__all__ = ["FatigueModel"]

# 基线：一个不疲劳的用户的典型审查停留时间（毫秒）
BASE_DWELL_MS = 1200.0


class FatigueModel:
    """有效审查容量 + 疲劳速率的移动平均估计。"""

    def __init__(self) -> None:
        self.events: list[InteractionEvent] = []
        self.threshold_history: list[tuple[int, float, int, float, float]] = []
        # 说明：threshold_history = (step, defer_threshold, batch_granularity,
        #                            capacity, fatigue)

    # ------------------------------------------------------------ 观测

    def observe(self, event: InteractionEvent) -> None:
        self.events.append(event)
        self.threshold_history.append(
            (event.step, self.defer_threshold(), self.batch_granularity(),
             self.capacity(), self.fatigue()))

    # ------------------------------------------------------------ 统计

    def _recent(self, n: int = 20) -> list[InteractionEvent]:
        return self.events[-n:]

    def dwell_mean(self) -> float:
        dwells = [e.ms for e in self._recent() if e.kind == "dwell" and e.ms > 0]
        return sum(dwells) / len(dwells) if dwells else BASE_DWELL_MS

    def quick_approve_rate(self) -> float:
        reviews = [e for e in self._recent()
                   if e.kind in ("quick_approve", "approve", "reject")]
        if not reviews:
            return 0.0
        return sum(1 for e in reviews if e.kind == "quick_approve") / len(reviews)

    def collapse_rate(self) -> float:
        toggles = [e for e in self._recent() if e.kind in ("expand", "collapse")]
        if not toggles:
            return 0.0
        return sum(1 for e in toggles if e.kind == "collapse") / len(toggles)

    # ------------------------------------------------------------ 输出

    def capacity(self) -> float:
        """有效审查容量 0..1：越高说明用户越有余力逐条审查。"""
        dwell = self.dwell_mean()
        dwell_bonus = max(-0.3, min(0.3, (dwell / BASE_DWELL_MS - 1.0)))
        qar = self.quick_approve_rate()
        col = self.collapse_rate()
        value = 0.7 + dwell_bonus - 0.4 * qar - 0.2 * col
        return max(0.0, min(1.0, value))

    def fatigue(self) -> float:
        """疲劳速率 0..1：越高说明用户越累、越倾向于跳过审查。"""
        dwell = self.dwell_mean()
        dwell_deficit = max(0.0, 1.0 - dwell / BASE_DWELL_MS)
        qar = self.quick_approve_rate()
        col = self.collapse_rate()
        value = 0.1 + 0.6 * qar + 0.3 * col + 0.1 * dwell_deficit
        return max(0.0, min(1.0, value))

    def defer_threshold(self) -> float:
        """DEFER 触发阈值：剩余预算比例低于它时，中风险动作转 DEFER。

        疲劳越高阈值越高 → 越早把审查延后，把有限的注意力留给高风险动作。
        """
        return 0.2 + 0.5 * self.fatigue()

    def batch_granularity(self) -> int:
        """BATCH_REVIEW 合并粒度：一次摘要合并多少个中风险动作。

        疲劳越高粒度越大 → 用更少的摘要覆盖更多动作。
        """
        return max(1, min(6, round(1 + 3 * self.fatigue())))

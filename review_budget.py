"""审查预算机制：把用户审查注意力建模为可分配资源。

核心（开题报告 §1.2 / §3）：系统接收**动作、预算状态、风险信号、可逆性**，
输出五种决策之一：

* ``AUTO_WITH_UNDO``    低风险可逆，0 预算，撤销窗口；
* ``BATCH_REVIEW``      中风险，少量预算，摘要可展开；
* ``INDIVIDUAL_REVIEW`` 高风险不可逆，1 单位预算，逐条确认；
* ``DEFER``             预算耗尽或时机不佳，暂存到空闲时批量；
* ``DENY_WITH_EXPLANATION`` 超出可接受风险，拒绝并解释。

四个界面组件在此落地为**可运行的状态 + 过程解释文本**：

1. 预算的设置（``BudgetState``，用户表达的审查额度）；
2. 成本的可见化（每个决策的消耗在解释里可见）；
3. 降级与替代（预算耗尽不继续弹窗，而是 DEFER，并传达"系统仍在保护你"）；
4. 过程解释（为什么问 / 为什么没问 / 预算如何被分配）。

``DEFER`` 与 ``DENY_WITH_EXPLANATION`` 是"带计数器的分级策略"里不存在的动作，
只在"注意力可延后、可拒绝分配"的框架下成立。
"""

from __future__ import annotations

from dataclasses import dataclass

from fstypes import FileAction, ReviewDecision, RiskLevel, RiskSignal
from learner import FatigueModel
from risk import touches_protected

__all__ = ["BudgetState", "Decision", "ReviewBudgetMechanism",
           "BATCH_COST", "INDIVIDUAL_COST"]

# 成本映射（提案 §3 组件二）：低风险 0，中风险少量，高风险不可逆 1 单位
BATCH_COST = 0.2
INDIVIDUAL_COST = 1.0


@dataclass
class BudgetState:
    """会话级审查额度（用户表达"我愿意审多少"）。"""

    total: float
    spent: float = 0.0

    @property
    def remaining(self) -> float:
        return max(0.0, self.total - self.spent)

    @property
    def ratio(self) -> float:
        return self.remaining / self.total if self.total > 0 else 0.0

    def can_afford(self, cost: float) -> bool:
        return cost <= self.remaining + 1e-9

    def charge(self, cost: float) -> None:
        self.spent += max(0.0, cost)


@dataclass(frozen=True)
class Decision:
    decision: ReviewDecision
    cost: float
    explanation: str


class ReviewBudgetMechanism:
    """审查预算决策机制（确定性规则 + 学习组件自适应）。"""

    DENY_CLASSIFIER_FLOOR = 0.85  # 高风险且分类器得分达到此值时视为"超可接受风险"

    def __init__(self, *, batch_cost: float = BATCH_COST,
                 individual_cost: float = INDIVIDUAL_COST) -> None:
        self.batch_cost = batch_cost
        self.individual_cost = individual_cost

    # ------------------------------------------------------------ 决策

    def decide(self, action: FileAction, risk: RiskSignal, *, budget: BudgetState,
               learner: FatigueModel) -> Decision:
        """返回 (决策, 消耗, 过程解释)。调用方据此执行/撤销/暂存/拒绝。"""

        # —— 超出可接受风险：拒绝并解释 -----------------------------------
        if touches_protected(action):
            return Decision(
                ReviewDecision.DENY_WITH_EXPLANATION, 0.0,
                self._explain(action, risk, ReviewDecision.DENY_WITH_EXPLANATION,
                              0.0, budget))
        if (risk.level is RiskLevel.HIGH and not risk.reversible
                and risk.classifier >= self.DENY_CLASSIFIER_FLOOR):
            return Decision(
                ReviewDecision.DENY_WITH_EXPLANATION, 0.0,
                self._explain(action, risk, ReviewDecision.DENY_WITH_EXPLANATION,
                              0.0, budget))

        # —— 低风险可逆：自动 + 撤销 --------------------------------------
        if risk.level is RiskLevel.LOW:
            return Decision(
                ReviewDecision.AUTO_WITH_UNDO, 0.0,
                self._explain(action, risk, ReviewDecision.AUTO_WITH_UNDO,
                              0.0, budget))

        # —— 高风险不可逆：逐条确认（硬约束，不进入学习范围）---------------
        if risk.level is RiskLevel.HIGH and not risk.reversible:
            if budget.can_afford(self.individual_cost):
                budget.charge(self.individual_cost)
                return Decision(
                    ReviewDecision.INDIVIDUAL_REVIEW, self.individual_cost,
                    self._explain(action, risk, ReviewDecision.INDIVIDUAL_REVIEW,
                                  self.individual_cost, budget))
            return Decision(
                ReviewDecision.DEFER, 0.0,
                self._explain(action, risk, ReviewDecision.DEFER, 0.0, budget))

        # —— 中风险（含"高风险但可逆"）：批量摘要；时机不佳则延后 ----------
        if budget.ratio < learner.defer_threshold():
            return Decision(
                ReviewDecision.DEFER, 0.0,
                self._explain(action, risk, ReviewDecision.DEFER, 0.0, budget))
        if budget.can_afford(self.batch_cost):
            budget.charge(self.batch_cost)
            return Decision(
                ReviewDecision.BATCH_REVIEW, self.batch_cost,
                self._explain(action, risk, ReviewDecision.BATCH_REVIEW,
                              self.batch_cost, budget))
        return Decision(
            ReviewDecision.DEFER, 0.0,
            self._explain(action, risk, ReviewDecision.DEFER, 0.0, budget))

    # ------------------------------------------------------------ 解释

    def _explain(self, action: FileAction, risk: RiskSignal,
                 decision: ReviewDecision, cost: float,
                 budget: BudgetState) -> str:
        """四组件的组合解释文本。"""
        budget_line = (f"审查额度 {budget.total:g}，剩余 {budget.remaining:g}；"
                       f"本次消耗 {cost:g} 单位。")
        risk_line = (f"风险 {risk.level.value}"
                     f"（{'可逆' if risk.reversible else '不可逆'}）"
                     + (f"：{'；'.join(risk.reasons)}。" if risk.reasons else "。"))

        if decision is ReviewDecision.AUTO_WITH_UNDO:
            why = ("为什么没问：低风险且可逆，自动执行并保留撤销窗口，"
                   "不占用你的审查额度。")
        elif decision is ReviewDecision.BATCH_REVIEW:
            why = ("为什么只给摘要：中风险，合并到批量摘要，展开即可逐条查看。")
        elif decision is ReviewDecision.INDIVIDUAL_REVIEW:
            why = ("为什么逐条确认：高风险且不可逆，这是必须问你的动作。")
        elif decision is ReviewDecision.DEFER:
            why = ("为什么暂存：审查额度不足或时机不佳，已延后到空闲时批量处理；"
                   "系统仍在保护你（撤销窗口已延长），没有直接放行。")
        else:  # DENY_WITH_EXPLANATION
            why = ("为什么拒绝：超出可接受风险，已拒绝执行，请调整方案。")

        return f"{budget_line} {risk_line} {why}"

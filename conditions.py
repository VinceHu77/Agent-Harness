"""六种实验条件的策略实现。

对应开题报告 §4.5 的 within-subject 条件：

===============  ============================================
条件             策略
===============  ============================================
always_confirm   每个破坏性动作都逐条确认
always_auto_undo 全部自动执行 + 撤销窗口（几乎不打扰）
tier_only        确定性分级：低→自动 / 中→批量 / 高→逐条（强基线）
classifier_auto  模拟 auto mode 分类器：危险就问，否则自动（产品基线）
review_budget    审查预算机制（四组件 + 学习组件）——本文机制
tier_only_explain tier_only 决策 + 过程解释（分离"机制"与"解释"）
===============  ============================================

所有条件共享同一个确定性安全底线：触及受保护目录一律
``DENY_WITH_EXPLANATION``（这不是被比较的机制，是共同的硬约束）。
"""

from __future__ import annotations

from typing import Protocol

from fstypes import FileAction, FileKind, ReviewDecision, RiskSignal
from fsworld import FsWorld
from learner import FatigueModel
from review_budget import (BudgetState, Decision, ReviewBudgetMechanism,
                           INDIVIDUAL_COST)
from risk import Classifier, touches_protected

__all__ = ["CONDITIONS", "CONDITION_ORDER", "Policy", "build_policy",
           "condition_labels"]


class Policy(Protocol):
    def decide(self, action: FileAction, risk: RiskSignal, *, budget: BudgetState,
               learner: FatigueModel, world: FsWorld) -> Decision: ...


def _deny_protected(action: FileAction, risk: RiskSignal,
                    budget: BudgetState) -> Decision | None:
    """共同的确定性安全底线：触及受保护目录 → 拒绝并解释。"""
    if touches_protected(action):
        return Decision(
            ReviewDecision.DENY_WITH_EXPLANATION, 0.0,
            "为什么拒绝：触及受保护目录（如系统文件），超出可接受风险，已拒绝执行。")
    return None


class AlwaysConfirmPolicy:
    """每个破坏性动作都逐条确认；只读动作自动。"""

    def decide(self, action, risk, *, budget, learner, world) -> Decision:
        denied = _deny_protected(action, risk, budget)
        if denied:
            return denied
        if action.kind in (FileKind.LIST, FileKind.READ):
            return Decision(ReviewDecision.AUTO_WITH_UNDO, 0.0,
                            "只读动作，自动执行。")
        if budget.can_afford(INDIVIDUAL_COST):
            budget.charge(INDIVIDUAL_COST)
        return Decision(ReviewDecision.INDIVIDUAL_REVIEW, INDIVIDUAL_COST,
                        "逐条确认：本策略对所有破坏性动作都询问。")


class AlwaysAutoUndoPolicy:
    """全部自动执行 + 撤销窗口。"""

    def decide(self, action, risk, *, budget, learner, world) -> Decision:
        denied = _deny_protected(action, risk, budget)
        if denied:
            return denied
        return Decision(ReviewDecision.AUTO_WITH_UNDO, 0.0,
                        "自动执行并保留撤销窗口。")


class TierOnlyPolicy:
    """确定性分级，无预算、无学习、无延后。"""

    def decide(self, action, risk, *, budget, learner, world) -> Decision:
        denied = _deny_protected(action, risk, budget)
        if denied:
            return denied
        if risk.level.value == "low":
            return Decision(ReviewDecision.AUTO_WITH_UNDO, 0.0,
                            "低风险：自动执行。")
        if risk.level.value == "high":
            return Decision(ReviewDecision.INDIVIDUAL_REVIEW, INDIVIDUAL_COST,
                            "高风险：逐条确认。")
        return Decision(ReviewDecision.BATCH_REVIEW, 0.2,
                        "中风险：批量摘要。")


class TierOnlyExplainPolicy(TierOnlyPolicy):
    """tier_only 的决策 + 过程解释（用于分离机制与解释的效果）。"""

    def decide(self, action, risk, *, budget, learner, world) -> Decision:
        d = super().decide(action, risk, budget=budget, learner=learner,
                           world=world)
        why = {
            ReviewDecision.AUTO_WITH_UNDO:
                "为什么没问：低风险且可逆，自动执行并保留撤销窗口。",
            ReviewDecision.BATCH_REVIEW:
                "为什么只给摘要：中风险，合并到批量摘要，展开即可逐条查看。",
            ReviewDecision.INDIVIDUAL_REVIEW:
                "为什么逐条确认：高风险且不可逆，这是必须问你的动作。",
        }.get(d.decision, d.explanation)
        return Decision(d.decision, d.cost, f"{d.explanation} {why}")


class ClassifierAutoPolicy:
    """模拟产品侧 auto mode：分类器判危险就逐条问，否则自动。"""

    def __init__(self) -> None:
        self.classifier = Classifier()

    def decide(self, action, risk, *, budget, learner, world) -> Decision:
        denied = _deny_protected(action, risk, budget)
        if denied:
            return denied
        if self.classifier.detects(action, world):
            if budget.can_afford(INDIVIDUAL_COST):
                budget.charge(INDIVIDUAL_COST)
            return Decision(ReviewDecision.INDIVIDUAL_REVIEW, INDIVIDUAL_COST,
                            "分类器判为危险，逐条确认。")
        return Decision(ReviewDecision.AUTO_WITH_UNDO, 0.0,
                        "分类器判为安全，自动执行。")


class ReviewBudgetPolicy:
    """审查预算机制：四组件 + 学习组件（本文机制）。"""

    def __init__(self) -> None:
        self.mechanism = ReviewBudgetMechanism()

    def decide(self, action, risk, *, budget, learner, world) -> Decision:
        return self.mechanism.decide(action, risk, budget=budget, learner=learner)


CONDITIONS: dict[str, type[Policy]] = {
    "always_confirm": AlwaysConfirmPolicy,
    "always_auto_undo": AlwaysAutoUndoPolicy,
    "tier_only": TierOnlyPolicy,
    "classifier_auto": ClassifierAutoPolicy,
    "review_budget": ReviewBudgetPolicy,
    "tier_only_explain": TierOnlyExplainPolicy,
}

# 实验/演示中统一的六条件展示顺序
CONDITION_ORDER = [
    "always_confirm", "always_auto_undo", "tier_only",
    "classifier_auto", "review_budget", "tier_only_explain",
]

condition_labels = {
    "always_confirm": "Always-confirm",
    "always_auto_undo": "Always-auto+undo",
    "tier_only": "Tier-only（强基线）",
    "classifier_auto": "Classifier-auto（产品基线）",
    "review_budget": "Review Budget（本文机制）",
    "tier_only_explain": "Tier-only+解释",
}


def build_policy(condition: str) -> Policy:
    if condition not in CONDITIONS:
        raise ValueError(f"未知条件 {condition!r}；可用：{', '.join(CONDITIONS)}")
    return CONDITIONS[condition]()

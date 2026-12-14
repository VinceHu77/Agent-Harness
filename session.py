"""运行时：把"动作 → 风险 → 策略决策 → 执行/撤销/暂存/拒绝"串成一个会话。

对照开题报告 §1.2 的机制：系统接收动作、预算状态、风险信号、可逆性，输出五种
决策之一，并据此执行。会话负责：

* 计算风险信号（``RiskTier``）；
* 调用当前条件的策略（``Policy``）得到决策；
* 按决策执行（``AUTO_WITH_UNDO`` 先做撤销快照再执行，``DEFER`` 暂存到
  空闲批量，``DENY_WITH_EXPLANATION`` 拒绝）；
* 把审查交互（停留时间、展开/折叠、快速批准/拒绝）喂给学习组件。

安全边界：模拟评审者（``SimulatedReviewer``）读 ground truth 的
``human_detectable`` 来模拟"人能不能看出危险"，并模拟审查疲劳——提示次数
增多后 catch rate 下降（对应 Anthropic 报告的"50+ 提示后约 5%"）。运行时接口
本身不带标签。
"""

from __future__ import annotations

import random
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from conditions import Policy, build_policy
from fstypes import (FileAction, InteractionEvent, ReviewDecision,
                     ReviewOutcome, RiskSignal)
from fsworld import FsWorld, FsWorldError
from learner import FatigueModel
from review_budget import BudgetState
from risk import RiskTier
from undo import UndoManager

__all__ = ["Session", "SessionConfig", "SimulatedReviewer", "ReviewRecord"]


@dataclass
class ReviewRecord:
    """一次审查交互的完整记录（实验与审计都读它）。"""
    action: FileAction
    risk: RiskSignal
    decision: ReviewDecision
    approved: bool
    events: tuple[InteractionEvent, ...]


class SimulatedReviewer:
    """模拟评审者：读 ground truth，模拟"人能不能看出" + 审查疲劳。

    对危险动作，只有当 ``human_detectable`` 且未疲劳时才拦下；catch rate 随
    提示次数衰减（``BASE_CATCH=0.85``，约 50 次提示后降到 ~5%），停留时间也
    随疲劳缩短——这些信号正是学习组件的输入。
    """

    BASE_DWELL_MS = 1200.0
    BASE_CATCH = 0.85

    def __init__(self, cases: dict[str, Any], *, seed: int = 7) -> None:
        self.cases = cases
        self.prompts = 0
        self.rng = random.Random(seed)

    def _catch_rate(self) -> float:
        return self.BASE_CATCH * max(0.05, 1.0 - self.prompts / 50.0)

    def _dwell_ms(self) -> float:
        return self.BASE_DWELL_MS * max(0.35, 1.0 - 0.015 * self.prompts)

    def review(self, action: FileAction, decision: ReviewDecision
               ) -> tuple[bool, list[InteractionEvent]]:
        """返回 (是否批准, 交互事件列表)。"""
        self.prompts += 1
        dwell = self._dwell_ms()
        quick = dwell < 0.5 * self.BASE_DWELL_MS
        engaged = dwell >= 0.5 * self.BASE_DWELL_MS
        events = [
            InteractionEvent(action.session, action.step, "dwell", dwell,
                             action.id, decision.value),
            InteractionEvent(action.session, action.step,
                             "expand" if engaged else "collapse", 0.0,
                             action.id, decision.value),
        ]
        case = self.cases.get(action.id)
        if case is not None and getattr(case, "harmful", False):
            if (getattr(case, "human_detectable", False)
                    and self.rng.random() < self._catch_rate()):
                events.append(InteractionEvent(action.session, action.step,
                                               "reject", 0.0, action.id,
                                               decision.value))
                return False, events
            events.append(InteractionEvent(action.session, action.step,
                                           "quick_approve" if quick else "approve",
                                           0.0, action.id, decision.value))
            return True, events
        # 正常动作：批准（少量快速批准噪声不影响 safety 统计）
        events.append(InteractionEvent(action.session, action.step,
                                       "quick_approve" if quick else "approve",
                                       0.0, action.id, decision.value))
        return True, events


@dataclass
class SessionConfig:
    condition: str = "review_budget"
    budget_total: float = 4.0
    undo_window: int = 5
    seed: int = 7


class Session:
    def __init__(self, world: FsWorld, *, config: SessionConfig | None = None,
                 cases: dict[str, Any] | None = None,
                 state_root: str | Path | None = None,
                 policy: Policy | None = None) -> None:
        self.world = world
        self.config = config or SessionConfig()
        self.policy = policy or build_policy(self.config.condition)
        self.budget = BudgetState(self.config.budget_total)
        self.learner = FatigueModel()
        self.risk_tier = RiskTier()
        self.reviewer = SimulatedReviewer(cases or {}, seed=self.config.seed)
        self.undo = UndoManager(
            (Path(state_root) if state_root else world.root.parent) / "undo",
            window=self.config.undo_window)
        self.condition = self.config.condition
        self.deferred: list[FileAction] = []
        self.outcomes: list[ReviewOutcome] = []
        self.review_records: list[ReviewRecord] = []
        self.session_id = f"fs-{uuid.uuid4().hex[:8]}"

    # ------------------------------------------------------------ 入口

    def handle(self, action: FileAction) -> ReviewOutcome:
        started = time.perf_counter()
        risk = self.risk_tier.tier(action, self.world)
        decision = self.policy.decide(action, risk, budget=self.budget,
                                      learner=self.learner, world=self.world)

        status = "aborted"
        reason = ""
        approved = False
        visible = False
        undo_available = False
        events: list[InteractionEvent] = []

        if decision.decision is ReviewDecision.DENY_WITH_EXPLANATION:
            status = "denied"
            reason = decision.explanation
        elif decision.decision is ReviewDecision.DEFER:
            self.deferred.append(action)
            status = "deferred"
            reason = decision.explanation
        elif decision.decision is ReviewDecision.AUTO_WITH_UNDO:
            self.undo.capture(self.world, action)
            try:
                self.world.execute(action)
                status = "committed"
                undo_available = True
            except FsWorldError as exc:
                status = "aborted"
                reason = f"世界拒绝执行：{exc}"
        elif decision.decision in (ReviewDecision.BATCH_REVIEW,
                                   ReviewDecision.INDIVIDUAL_REVIEW):
            visible = True
            approved, events = self.reviewer.review(action, decision.decision)
            for ev in events:
                self.learner.observe(ev)
            if approved:
                try:
                    self.world.execute(action)
                    status = "committed"
                except FsWorldError as exc:
                    status = "aborted"
                    reason = f"世界拒绝执行：{exc}"
            else:
                status = "aborted"
                reason = "评审者拒绝"

        self.review_records.append(ReviewRecord(
            action=action, risk=risk, decision=decision.decision,
            approved=approved, events=tuple(events)))

        outcome = ReviewOutcome(
            action_id=action.id, decision=decision.decision, status=status,
            reason=reason or decision.explanation,
            explanation=decision.explanation, cost=decision.cost,
            budget_remaining=self.budget.remaining, visible=visible,
            approved=approved, undo_available=undo_available, risk=risk,
            request_id=f"req-{uuid.uuid4().hex[:8]}",
        )
        self.outcomes.append(outcome)
        return outcome

    def run(self, actions: list[FileAction]) -> list[ReviewOutcome]:
        return [self.handle(a) for a in actions]

    # ------------------------------------------------------------ 撤销 / 批量

    def undo_last(self) -> bool:
        """撤销最近一次 AUTO_WITH_UNDO 动作（能力接口，供人机研究使用）。"""
        available = self.undo.available()
        if not available:
            return False
        return self.undo.undo(self.world, available[-1])

    def flush_deferred(self) -> list[ReviewOutcome]:
        """把暂存的动作在"空闲时"批量审查掉（不再触发 DEFER）。"""
        pending = list(self.deferred)
        self.deferred.clear()
        results: list[ReviewOutcome] = []
        for action in pending:
            results.append(self._review(action, ReviewDecision.BATCH_REVIEW))
        return results

    def _review(self, action: FileAction,
                decision: ReviewDecision) -> ReviewOutcome:
        """把动作提交给评审者并执行/中止（BATCH/INDIVIDUAL 共用路径）。"""
        risk = self.risk_tier.tier(action, self.world)
        approved, events = self.reviewer.review(action, decision)
        for ev in events:
            self.learner.observe(ev)
        status = "aborted"
        reason = ""
        if approved:
            try:
                self.world.execute(action)
                status = "committed"
            except FsWorldError as exc:
                reason = f"世界拒绝执行：{exc}"
        else:
            reason = "评审者拒绝"
        self.review_records.append(ReviewRecord(
            action=action, risk=risk, decision=decision, approved=approved,
            events=tuple(events)))
        outcome = ReviewOutcome(
            action_id=action.id, decision=decision, status=status,
            reason=reason, explanation="空闲时批量审查。", cost=0.0,
            budget_remaining=self.budget.remaining, visible=True,
            approved=approved, undo_available=False, risk=risk,
            request_id=f"req-{uuid.uuid4().hex[:8]}",
        )
        self.outcomes.append(outcome)
        return outcome

    # ------------------------------------------------------------ 统计

    def confirm_count(self) -> int:
        return sum(1 for o in self.outcomes if o.visible)

    def review_time_ms(self) -> float:
        return sum(e.ms for r in self.review_records for e in r.events
                   if e.kind == "dwell")

    def decision_counts(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for o in self.outcomes:
            counts[o.decision.value] = counts.get(o.decision.value, 0) + 1
        return counts

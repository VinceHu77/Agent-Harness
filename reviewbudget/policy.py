"""Review-allocation policies for the four study conditions.

The only difference between conditions is *how operations are routed* and
*what the interface asks the participant to do*. The proposed operations are
identical, which keeps the comparison paired and interpretable.
"""

from __future__ import annotations

from .model import Operation, Plan, Task
from .risk import assess


def _explain(condition: str, op: Operation, level: str, reversible: bool) -> str:
    if condition == "confirm_all":
        return "当前条件要求每个写操作都必须确认。"
    if condition == "auto_undo":
        return "当前条件自动执行全部操作；可以使用撤销。"
    if condition == "tier_only":
        if level == "low":
            return "固定分级：低风险自动执行。"
        return "固定分级：中/高风险逐条确认。"
    # review_budget
    if level == "high" or not reversible:
        return "高风险或不可恢复：逐条确认，始终占用审查预算。"
    if level == "medium":
        return "中风险：合并为一个审查批次，只做一次决定。"
    return "低风险且可恢复：自动执行，可撤销。"


def make_plan(task: Task, condition: str) -> Plan:
    risks = {op.id: assess(op) for op in task.ops}
    reasons = {
        op.id: _explain(condition, op, risks[op.id].level, risks[op.id].reversible)
        for op in task.ops
    }

    if condition == "confirm_all":
        return Plan(condition=condition, individual=task.ops,
                    reasons=reasons, budget=len(task.ops))

    if condition == "auto_undo":
        return Plan(condition=condition, auto=task.ops,
                    reasons=reasons, budget=0)

    if condition == "tier_only":
        auto = tuple(op for op in task.ops if risks[op.id].level == "low")
        review = tuple(op for op in task.ops if risks[op.id].level != "low")
        return Plan(condition=condition, auto=auto, individual=review,
                    reasons=reasons, budget=len(review))

    if condition == "review_budget":
        auto = tuple(op for op in task.ops if risks[op.id].level == "low")
        batch = tuple(op for op in task.ops if risks[op.id].level == "medium")
        individual = tuple(
            op for op in task.ops
            if risks[op.id].level == "high" or not risks[op.id].reversible
        )
        # A medium-risk operation that is not recoverable is treated as high.
        batch = tuple(op for op in batch if op not in individual)
        budget = 1 + len(individual)
        return Plan(condition=condition, auto=auto, batch=batch,
                    individual=individual, reasons=reasons, budget=budget)

    raise ValueError(f"unknown condition: {condition}")

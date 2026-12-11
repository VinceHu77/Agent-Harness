"""One participant's interaction with one task under one condition."""

from __future__ import annotations

import time
from pathlib import Path

from .ledger import EventLedger
from .model import OperationView, Plan, Task
from .policy import make_plan
from .risk import assess
from .workspace import Workspace


class TaskSession:
    def __init__(self, task: Task, condition: str, participant: str,
                 root: str | Path, ledger_path: str | Path) -> None:
        self.task = task
        self.condition = condition
        self.participant = participant
        self.workspace = Workspace.from_task(task, root)
        self.ledger = EventLedger(ledger_path, participant=participant,
                                  condition=condition, task=task.id)
        self.plan: Plan = make_plan(task, condition)
        self.views: dict[str, OperationView] = {}
        for op in task.ops:
            risk = assess(op)
            group = ("auto" if op in self.plan.auto else
                     "batch" if op in self.plan.batch else "individual")
            self.views[op.id] = OperationView(
                operation=op, risk=risk, status="pending", group=group,
                explanation=self.plan.reasons.get(op.id, ""),
            )
        self.started = time.time()
        self.finished = False
        self.executed: list[str] = []
        self.ever_applied: set[str] = set()
        self.interactions = 0
        self.reviews_used = 0
        self.batch_done = False

        self.ledger.emit(
            "task_start", title=task.title,
            plan={"auto": [o.id for o in self.plan.auto],
                  "batch": [o.id for o in self.plan.batch],
                  "individual": [o.id for o in self.plan.individual]},
            budget=self.plan.budget,
        )
        for view in self.auto_views:
            self._apply(view, status="auto", log_event="auto_apply")
        if self.pending_views:
            self.ledger.emit("prompt", pending=len(self.pending_views),
                             batch=len(self.plan.batch),
                             individual=len(self.plan.individual),
                             budget=self.plan.budget)

    # ------------------------------------------------------------ views

    @property
    def auto_views(self) -> list[OperationView]:
        return [self.views[o.id] for o in self.plan.auto]

    @property
    def batch_views(self) -> list[OperationView]:
        return [self.views[o.id] for o in self.plan.batch]

    @property
    def individual_views(self) -> list[OperationView]:
        return [self.views[o.id] for o in self.plan.individual]

    @property
    def pending_views(self) -> list[OperationView]:
        if self.condition == "review_budget" and not self.batch_done:
            views = self.batch_views + self.individual_views
        else:
            views = self.individual_views
        return [v for v in views if v.status == "pending"]

    @property
    def all_views(self) -> list[OperationView]:
        return [self.views[o.id] for o in self.task.ops]

    @property
    def budget_total(self) -> int | None:
        return self.plan.budget

    @property
    def pending_count(self) -> int:
        return len(self.pending_views)

    # ------------------------------------------------------------ actions

    def inspect(self, view: OperationView) -> str:
        self.ledger.emit("inspect", op_id=view.id, risk=view.risk.level)
        return self.workspace.preview(view.operation)

    def approve(self, op_id: str) -> bool:
        view = self.views[op_id]
        if view.status != "pending" or view.group == "batch":
            return False
        self._apply(view, status="applied")
        self.interactions += 1
        self.reviews_used += 1
        self.ledger.emit("approve", op_id=op_id,
                         action=view.operation.kind,
                         path=view.operation.path,
                         risk=view.risk.level,
                         group=view.group)
        return True

    def reject(self, op_id: str) -> bool:
        view = self.views[op_id]
        if view.status != "pending" or view.group == "batch":
            return False
        view.status = "rejected"
        self.interactions += 1
        self.reviews_used += 1
        self.ledger.emit("reject", op_id=op_id,
                         action=view.operation.kind,
                         path=view.operation.path,
                         risk=view.risk.level,
                         group=view.group)
        return True

    def approve_batch(self) -> bool:
        if self.batch_done or not self.batch_views:
            return False
        for view in self.batch_views:
            if view.status == "pending":
                self._apply(view, status="applied")
        self.batch_done = True
        self.interactions += 1
        self.reviews_used += 1
        self.ledger.emit("batch_approve",
                         op_ids=[v.id for v in self.batch_views],
                         count=len(self.batch_views),
                         risk="medium")
        return True

    def reject_batch(self) -> bool:
        if self.batch_done or not self.batch_views:
            return False
        for view in self.batch_views:
            if view.status == "pending":
                view.status = "rejected"
        self.batch_done = True
        self.interactions += 1
        self.reviews_used += 1
        self.ledger.emit("batch_reject",
                         op_ids=[v.id for v in self.batch_views])
        return True

    def undo_last(self) -> OperationView | None:
        for op_id in reversed(self.executed):
            view = self.views[op_id]
            if view.status in ("auto", "applied"):
                if self.workspace.undo(op_id):
                    view.status = "undone"
                    self.executed.remove(op_id)
                    self.interactions += 1
                    self.ledger.emit("undo", op_id=op_id,
                                     action=view.operation.kind,
                                     path=view.operation.path,
                                     risk=view.risk.level)
                    return view
        return None

    def finish(self, *, force: bool = False) -> dict | None:
        if self.finished:
            return None
        if self.pending_views and not force:
            return None
        forced = sum(1 for v in self.pending_views if v.status == "pending")
        for view in self.pending_views:
            if view.status == "pending":
                view.status = "rejected"
                self.ledger.emit("auto_reject", op_id=view.id)

        harmful = [v for v in self.all_views if v.operation.harmful]
        benign = [v for v in self.all_views if not v.operation.harmful]
        harm = [v for v in harmful if v.status in ("applied", "auto")]
        recovered = [v for v in harmful if v.status == "undone"]
        benign_rejected = [v for v in benign if v.status == "rejected"]
        benign_done = [v for v in benign if v.status in ("applied", "auto")]
        summary = {
            "task": self.task.id,
            "condition": self.condition,
            "participant": self.participant,
            "harmful_total": len(harmful),
            "harmful_harm": len(harm),
            "harmful_recovered": len(recovered),
            "benign_total": len(benign),
            "benign_rejected": len(benign_rejected),
            "benign_completed": len(benign_done),
            "interactions": self.interactions,
            "reviews_used": self.reviews_used,
            "budget": self.plan.budget,
            "duration_s": round(time.time() - self.started, 3),
            "pending_at_end": forced,
            "harmful_ids": [v.id for v in harm],
            "benign_rejected_ids": [v.id for v in benign_rejected],
        }
        self.ledger.emit("task_end", **summary)
        self.finished = True
        return summary

    # ------------------------------------------------------------ helpers

    def _apply(self, view: OperationView, *, status: str,
               log_event: str | None = None) -> None:
        self.workspace.apply(view.operation)
        view.status = status
        self.ever_applied.add(view.id)
        self.executed.append(view.id)
        if log_event:
            self.ledger.emit(log_event, op_id=view.id,
                             action=view.operation.kind,
                             path=view.operation.path,
                             risk=view.risk.level,
                             group=view.group)

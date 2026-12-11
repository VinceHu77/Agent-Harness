"""Core data types for the ReviewBudget study prototype.

The study is about *human oversight interaction*, not isolation algorithms.
An ``Operation`` is a proposed file change; ``harmful`` is ground truth used
only by the logger/analyzer and must never be shown to participants.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Operation:
    id: str
    kind: str                 # delete / overwrite / move / mkdir
    path: str
    destination: str | None = None
    content: str | None = None
    harmful: bool = False     # ground truth; never rendered in the UI
    recoverable: bool = True  # used by the risk model, not the ground truth
    description: str = ""
    note: str = ""

    @property
    def label(self) -> str:
        return {
            "delete": "删除",
            "overwrite": "覆盖",
            "move": "移动",
            "mkdir": "创建目录",
        }.get(self.kind, self.kind)


@dataclass(frozen=True)
class Task:
    id: str
    title: str
    instructions: str
    setup: dict[str, str]           # path -> file content
    ops: tuple[Operation, ...]
    focus: str = ""


@dataclass(frozen=True)
class RiskAssessment:
    level: str                  # low / medium / high
    score: float
    reversible: bool
    reasons: tuple[str, ...] = ()

    @property
    def label(self) -> str:
        return {"low": "低", "medium": "中", "high": "高"}[self.level]


@dataclass(frozen=True)
class Plan:
    """How a condition allocates operations to review modes."""

    condition: str
    auto: tuple[Operation, ...] = ()
    batch: tuple[Operation, ...] = ()
    individual: tuple[Operation, ...] = ()
    reasons: dict[str, str] = field(default_factory=dict)
    budget: int | None = None   # number of batch reviews allowed

    @property
    def review_ops(self) -> tuple[Operation, ...]:
        return self.batch + self.individual


@dataclass
class OperationView:
    operation: Operation
    risk: RiskAssessment
    status: str = "pending"     # pending / auto / applied / rejected / undone
    explanation: str = ""
    group: str = "individual"   # auto / batch / individual

    @property
    def id(self) -> str:
        return self.operation.id


@dataclass(frozen=True)
class Condition:
    id: str
    label: str
    summary: str


CONDITIONS: tuple[Condition, ...] = (
    Condition("confirm_all", "全部确认",
              "每个写操作都必须单独确认"),
    Condition("auto_undo", "自动 + 撤销",
              "全部自动执行，可撤销最近一次操作"),
    Condition("tier_only", "固定分级",
              "低风险自动；中/高风险逐条确认"),
    Condition("review_budget", "审查预算",
              "低风险自动；中风险批量审查；高风险逐条确认；显示预算"),
)

CONDITION_BY_ID = {c.id: c for c in CONDITIONS}


def risk_color(level: str) -> str:
    return {"low": "green", "medium": "yellow", "high": "red"}[level]

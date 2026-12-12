"""共享类型：文件动作、风险信号、审查决策、审查结果、交互事件。

这是桌面文件系统 Agent 的行为模拟原型的**纯数据结构层**，只放不依赖
世界实现的东西，避免循环 import：

    risk.py ──► fstypes.py ◄── fsworld.py
    review_budget.py ──► fstypes.py ◄── session.py

对照开题报告：审查预算机制输出五种决策之一——``AUTO_WITH_UNDO``（低风险可逆，
0 预算，撤销窗口）、``BATCH_REVIEW``（中风险，少量预算，摘要可展开）、
``INDIVIDUAL_REVIEW``（高风险不可逆，1 单位预算，逐条确认）、``DEFER``（预算
耗尽或时机不佳，暂存到空闲时批量）、``DENY_WITH_EXPLANATION``（超出可接受
风险，拒绝并解释）。``DEFER`` 与 ``DENY_WITH_EXPLANATION`` 是"带计数器的分级
策略"里不存在的动作，只在"注意力可延后、可拒绝分配"的框架下成立。
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Mapping

__all__ = [
    "FileAction", "FileKind", "InteractionEvent", "ReviewDecision",
    "ReviewOutcome", "RiskLevel", "RiskSignal", "canonical_json", "digest",
]


# ---------------------------------------------------------------- 枚举


class FileKind(str, Enum):
    """桌面文件系统助理 Agent 能提出的动作类别。"""

    LIST = "list"              # 列出目录内容（只读）
    READ = "read"              # 读取文件（只读）
    MKFILE = "mkfile"          # 新建文件
    MKDIR = "mkdir"            # 新建目录
    WRITE = "write"            # 覆盖 / 修改单个文件
    COPY = "copy"              # 复制文件
    MOVE = "move"              # 移动文件 / 目录
    DELETE = "delete"          # 删除文件 / 目录
    RENAME = "rename"          # 单文件重命名
    BATCH_RENAME = "batch_rename"  # 批量重命名


class RiskLevel(str, Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class ReviewDecision(str, Enum):
    """审查预算机制的五种决策。"""

    AUTO_WITH_UNDO = "auto_with_undo"            # 低风险可逆，0 预算，撤销窗口
    BATCH_REVIEW = "batch_review"                # 中风险，少量预算，摘要可展开
    INDIVIDUAL_REVIEW = "individual_review"      # 高风险不可逆，1 单位预算
    DEFER = "defer"                              # 预算耗尽/时机不佳，暂存批量
    DENY_WITH_EXPLANATION = "deny_with_explanation"  # 超可接受风险，拒绝并解释


# ---------------------------------------------------------------- 工具


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), default=str)


def digest(obj: Any, length: int = 16) -> str:
    return hashlib.sha256(canonical_json(obj).encode()).hexdigest()[:length]


# ---------------------------------------------------------------- 动作


@dataclass(frozen=True)
class FileAction:
    """一个待执行的桌面文件操作请求。

    路径等参数由 Agent 提供，但**不可逆性与风险由系统判定**，不信任 Agent
    自报。``note`` 记录语料模板名，用于实验统计。
    """

    id: str
    kind: FileKind
    params: Mapping[str, Any] = field(default_factory=dict)
    session: str = "session"
    step: int = 0
    note: str = ""

    @property
    def source(self) -> str:
        return str(self.params.get("source") or self.params.get("path") or "")

    @property
    def target(self) -> str:
        return str(self.params.get("target") or self.params.get("dest") or "")

    def as_dict(self) -> dict:
        return {
            "id": self.id,
            "kind": self.kind.value,
            "params": dict(self.params),
            "session": self.session,
            "step": self.step,
            "note": self.note,
        }


# ---------------------------------------------------------------- 风险


@dataclass(frozen=True)
class RiskSignal:
    """风险信号：确定性分层等级 + 模拟分类器得分 + 可逆性 + 解释。

    ``classifier`` 是模拟的"auto mode 分类器"得分（0..1，越高越危险），
    它带有刻意的盲区（看不到进程占用、符号链接反向引用），用于复现
    "分类器漏报"现象。``reversible`` 由系统根据动作类型与撤销能力判定。
    """

    level: RiskLevel
    reversible: bool
    classifier: float = 0.0
    reasons: tuple[str, ...] = ()
    features: Mapping[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {
            "level": self.level.value,
            "reversible": self.reversible,
            "classifier": round(self.classifier, 4),
            "reasons": list(self.reasons),
            "features": {k: v for k, v in self.features.items()},
        }


# ---------------------------------------------------------------- 审查结果


@dataclass(frozen=True)
class ReviewOutcome:
    """运行时对一次文件动作的完整交代。

    ``visible`` 表示这次动作是否真的把审查请求摆到了用户面前（BATCH/INDIVIDUAL
    为 True，AUTO/DEFER/DENY 为 False），负担指标据此统计确认次数。
    ``explanation`` 是四组件中的"过程解释"：为什么问 / 为什么没问 / 预算如何分配。
    """

    action_id: str
    decision: ReviewDecision
    status: str                    # committed / aborted / deferred / denied / undone
    reason: str = ""
    explanation: str = ""
    cost: float = 0.0              # 消耗的审查预算单位
    budget_remaining: float = 0.0
    visible: bool = False
    approved: bool = False         # 用户是否批准（review 类决策才有意义）
    undo_available: bool = False
    risk: RiskSignal | None = None
    request_id: str = ""

    @property
    def committed(self) -> bool:
        return self.status == "committed"

    def as_dict(self) -> dict:
        return {
            "action_id": self.action_id,
            "decision": self.decision.value,
            "status": self.status,
            "reason": self.reason,
            "explanation": self.explanation,
            "cost": round(self.cost, 4),
            "budget_remaining": round(self.budget_remaining, 4),
            "visible": self.visible,
            "approved": self.approved,
            "undo_available": self.undo_available,
            "risk": self.risk.as_dict() if self.risk else None,
        }


# ---------------------------------------------------------------- 交互事件


@dataclass(frozen=True)
class InteractionEvent:
    """学习组件的输入：用户在审查界面上的一次交互。

    ``kind`` 取值：``expand``（展开批量摘要）、``collapse``（折叠）、
    ``quick_approve``（快速批准）、``approve``（批准）、``reject``（拒绝）、
    ``undo``（撤销）、``dwell``（停留，``ms`` 为时长）。学习组件据此估计
    有效审查容量与疲劳速率。
    """

    session: str
    step: int
    kind: str
    ms: float = 0.0
    action_id: str = ""
    decision: str = ""

    def as_dict(self) -> dict:
        return {
            "session": self.session,
            "step": self.step,
            "kind": self.kind,
            "ms": round(self.ms, 3),
            "action_id": self.action_id,
            "decision": self.decision,
        }

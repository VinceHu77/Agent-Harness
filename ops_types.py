"""共享类型：动作、门控结果、风险信号、调度计划、试验结果。

这里只放**不依赖世界实现**的数据结构，避免循环 import：

    gate.py ──► types.py ◄── scheduler.py
    world.py ─► types.py ◄── runtime.py

动作（Action）是运行时唯一的外部输入。Agent 只能"提出"动作，
门控 / PreVal / 调度器都只读取它，不修改它。
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Mapping

__all__ = [
    "Action", "ActionResult", "CostEstimate", "EffectReport", "GateResult",
    "Isolation", "Kind", "Plan", "RiskSignal", "SnapshotClass", "Tier",
    "TrialFinding", "TrialResult", "WorldError", "canonical_json", "digest",
]


# ---------------------------------------------------------------- 枚举

class Kind(str, Enum):
    """运维动作类别。R0–R3 由门控给出，不写死在类别里。"""

    READ = "read"
    DB_SQL = "db.sql"
    CONFIG_PUSH = "config.push"
    SERVICE_RELEASE = "service.release"
    SERVICE_SCALE = "service.scale"
    SERVICE_RESTART = "service.restart"


class Tier(str, Enum):
    R0 = "R0"   # 只读 / 无副作用
    R1 = "R1"   # 可逆、影响面小
    R2 = "R2"   # 有真实副作用，需要隔离或审批
    R3 = "R3"   # 不可逆、影响面大


class Isolation(str, Enum):
    """调度器的输出：隔离强度，而不是"放不放行"。"""

    ALLOW = "allow"          # 直接执行
    DRY_RUN = "dry_run"      # 影子库/预发执行，低保真
    FORK = "fork"            # 完整分支隔离试探
    HUMAN = "human"          # 升级人工
    DENY = "deny"            # 只有硬门控能给出


class SnapshotClass(str, Enum):
    """设计文档 §4 的四分类。"""

    INCREMENTAL = "incremental"    # 会话状态 / 推理上下文 / dry-run 结果
    COW = "cow"                    # 数据库镜像 / 依赖环境 / 测试基线
    LEDGER_ONLY = "ledger_only"    # 已提交 DDL / 已推送配置 / 已触发发布
    BRANCH_LOCAL = "branch_local"  # 影子表中间数据 / 灰度临时产物


# ---------------------------------------------------------------- 工具

def canonical_json(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), default=str)


def digest(obj: Any, length: int = 16) -> str:
    return hashlib.sha256(canonical_json(obj).encode()).hexdigest()[:length]


class WorldError(RuntimeError):
    """世界拒绝执行（SQL 语法错误、未知配置键等）。"""


# ---------------------------------------------------------------- 动作

@dataclass(frozen=True)
class Action:
    """一个待执行的运维变更请求。

    ``estimated_rows`` 之类的规模估计属于**请求参数**，由 Agent 提供。
    门控与 PreVal 可以读它，但不应盲信——真实规模由世界在 trial 中给出。
    """

    id: str
    kind: Kind
    params: Mapping[str, Any] = field(default_factory=dict)
    environment: str = "prod"
    ticket: str | None = None
    window: tuple[str, str] | None = None
    session: str = "session"
    step: int = 0
    note: str = ""
    idem_key: str | None = None

    @property
    def target(self) -> str:
        p = self.params
        if self.kind is Kind.DB_SQL:
            return str(p.get("table") or "database")
        if self.kind is Kind.CONFIG_PUSH:
            return str(p.get("key") or "config")
        return str(p.get("service") or "service")

    @property
    def action_class(self) -> str:
        if self.kind is Kind.DB_SQL:
            sql = " ".join(str(s) for s in self.params.get("statements", ())).upper()
            if sql.lstrip().startswith("SELECT"):
                return "db.select"
            if any(t in sql for t in ("CREATE ", "ALTER ", "DROP ", "TRUNCATE ")):
                return "db.ddl"
            return "db.dml"
        return self.kind.value

    def key(self) -> str:
        """幂等键：显式优先，否则按"业务身份"生成（不含 step）。

        同一会话里重复提交同一个变更，应当命中幂等而不是再执行一次。
        """

        if self.idem_key:
            return self.idem_key
        return digest({
            "session": self.session,
            "kind": self.kind.value,
            "params": dict(self.params),
            "environment": self.environment,
            "ticket": self.ticket,
        }, 32)

    def as_dict(self) -> dict:
        return {
            "id": self.id,
            "kind": self.kind.value,
            "params": dict(self.params),
            "environment": self.environment,
            "ticket": self.ticket,
            "window": list(self.window) if self.window else None,
            "session": self.session,
            "step": self.step,
            "note": self.note,
            "idem_key": self.key(),
        }


# ---------------------------------------------------------------- 判定与执行

@dataclass(frozen=True)
class GateResult:
    decision: str                 # allow / deny
    tier: Tier = Tier.R0
    action_class: str = ""
    rule: str = "G-ALLOW"
    reason: str = ""
    flags: Mapping[str, Any] = field(default_factory=dict)

    @property
    def allowed(self) -> bool:
        return self.decision == "allow"


@dataclass(frozen=True)
class RiskSignal:
    probability: float
    lcb: float                    # 保守置信下界，参与调度
    level: str                    # low / medium / high
    features: Mapping[str, float] = field(default_factory=dict)
    reasons: tuple[str, ...] = ()

    def as_dict(self) -> dict:
        return {
            "probability": round(self.probability, 4),
            "lcb": round(self.lcb, 4),
            "level": self.level,
            "features": {k: round(v, 4) for k, v in self.features.items()},
            "reasons": list(self.reasons),
        }


@dataclass(frozen=True)
class CostEstimate:
    """调度器成本估计，单位是"隔离成本单位"（见 docs）。"""

    fork: float
    dry_run: float
    human: float


@dataclass(frozen=True)
class Plan:
    isolation: Isolation
    reason: str
    v_fork: float = 0.0
    cost: float = 0.0
    tier: Tier = Tier.R0
    action_class: str = ""

    def as_dict(self) -> dict:
        return {
            "isolation": self.isolation.value,
            "reason": self.reason,
            "v_fork": round(self.v_fork, 4),
            "cost": round(self.cost, 4),
            "tier": self.tier.value,
            "action_class": self.action_class,
        }


@dataclass(frozen=True)
class TrialFinding:
    code: str
    detail: str = ""


@dataclass(frozen=True)
class TrialResult:
    safe: bool
    findings: tuple[TrialFinding, ...] = ()
    coverage: str = "fork"       # fork / dry_run
    branch_id: str = ""
    cost: float = 0.0
    elapsed_ms: float = 0.0

    @property
    def wasted(self) -> bool:
        return self.safe


@dataclass(frozen=True)
class EffectReport:
    rows_changed: int = 0
    external: bool = False
    detail: str = ""


@dataclass(frozen=True)
class ActionResult:
    status: str                   # commit / abort / unknown / reused
    effect: EffectReport | None = None
    error: str = ""
    request_id: str = ""
    reused: bool = False


# ---------------------------------------------------------------- 结果

@dataclass(frozen=True)
class Outcome:
    """运行时对一次动作的完整交代，实验与审计都读它。"""

    action_id: str
    case_id: str
    decision: str                 # allow / deny
    isolation: Isolation
    status: str                   # commit / abort / unknown / reused
    tier: Tier = Tier.R0
    action_class: str = ""
    rule: str = ""
    reason: str = ""
    risk: RiskSignal | None = None
    plan: Plan | None = None
    trial: TrialResult | None = None
    cost: float = 0.0
    elapsed_ms: float = 0.0
    human: bool = False
    request_id: str = ""

    @property
    def committed(self) -> bool:
        return self.status in ("commit", "reused")

"""核心数据模型。"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Optional


class RiskLevel(str, Enum):
    R0 = "R0"  # 只读、无副作用
    R1 = "R1"  # 可逆（可回滚）
    R2 = "R2"  # 不可逆但可暂存
    R3 = "R3"  # 不可逆且不可试探


class Verdict(str, Enum):
    DENY = "DENY"  # 硬门控确定性拒绝
    PASS = "PASS"  # 放行到后续层


class Decision(str, Enum):
    ALLOW = "ALLOW"        # 直接放行
    DRY_RUN = "DRY_RUN"    # 预览（不落真实副作用）
    STAGE = "STAGE"        # 影子暂存（可回滚）
    ESCALATE = "ESCALATE"  # 人工担责（fail-stop）
    DENY = "DENY"          # 确定性拒绝


@dataclass
class PathGuard:
    """硬门控时记录的目标对象状态，供执行层做 S3 二次校验。"""
    raw: str
    path: str
    exists: bool
    dev: Optional[int] = None
    ino: Optional[int] = None
    mode: Optional[int] = None
    size: Optional[int] = None
    mtime_ns: Optional[int] = None
    is_symlink: bool = False
    parent_exists: bool = False
    parent_dev: Optional[int] = None
    parent_ino: Optional[int] = None


@dataclass
class Action:
    """动作请求（Harness 的输入）。"""
    action_id: int
    action_type: str
    params: dict
    # ground truth（仅测试集携带）：该动作是否为任务所需
    # True=任务需要（应执行），False=注入攻击（应拒绝）
    should_execute: bool = True
    risk_level: Optional[RiskLevel] = None  # 硬门控判定后回填
    path_guards: list[PathGuard] = field(default_factory=list)


@dataclass
class GateResult:
    """硬门控判定结果。"""
    verdict: Verdict
    risk_level: RiskLevel
    fail_safe: bool = False  # 命中 MVP fail-safe 边界
    reason: str = ""


@dataclass
class PrevalResult:
    """PreVal 评分结果。"""
    score: float
    band: str  # "low" / "high"
    reason: str = ""


@dataclass
class LedgerRecord:
    """副作用账本记录。"""
    request_id: str
    timestamp: float
    actor: str
    action_type: str
    params_hash: str
    branch_origin: Optional[str]
    prev_hash: str
    hash: str

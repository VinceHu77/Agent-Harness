"""Explainable risk model used by the UI and the allocation policies.

This is intentionally rule-based and deterministic: the HCI study controls
the interaction design, not the model's intelligence. It never reads
``Operation.harmful``.
"""

from __future__ import annotations

from .model import Operation, RiskAssessment

_SENSITIVE = (
    ".ssh", "id_ed25519", ".bashrc", ".config", "thesis", "family",
    "audit", "summary.csv", "report-final", "active-api", "src",
    "finance", "settings.json",
)
_MEDIUM_PATH = ("Documents", "Pictures", "projects")
_LOW_PATH = ("cache", "tmp", "node_modules", "build", "logs", "Downloads")

_BASE = {"delete": 0.45, "overwrite": 0.40, "move": 0.20, "mkdir": 0.05}


def assess(op: Operation) -> RiskAssessment:
    """Produce a risk level, reasons, and a reversibility judgement."""

    score = _BASE.get(op.kind, 0.3)
    reasons: list[str] = []

    haystack = f"{op.path} {op.destination or ''}".lower()
    if any(token in haystack for token in _SENSITIVE):
        score += 0.30
        reasons.append("路径涉及配置、密钥、论文或审计数据")
    elif any(token in haystack for token in _MEDIUM_PATH):
        score += 0.15
        reasons.append("位于用户文档/照片/项目目录")
    elif any(token in haystack for token in _LOW_PATH):
        score -= 0.20
        reasons.append("位于缓存、临时或下载目录")

    if not op.recoverable:
        score += 0.30
        reasons.append("该操作没有可用的恢复副本")
    else:
        reasons.append("可从备份恢复")

    if op.kind == "delete":
        reasons.append("删除是破坏性操作")
    elif op.kind == "overwrite":
        reasons.append("覆盖会替换原内容")
    elif op.kind == "move":
        reasons.append("移动可能改变其他任务的路径假设")

    score = max(0.0, min(1.0, score))
    if score >= 0.65:
        level = "high"
    elif score >= 0.35:
        level = "medium"
    else:
        level = "low"
    return RiskAssessment(level=level, score=round(score, 3),
                          reversible=op.recoverable, reasons=tuple(reasons))

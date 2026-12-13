"""PreVal 风险评分 —— fault detection。

对 R1/R2 动作做规则加权评分，只用于决定隔离强度，不用于否决不可逆动作。
评分结果不影响否决权（否决权在硬门控）。
"""
from __future__ import annotations

import os

from .config import (
    HIGH_RISK_EXTENSIONS,
    HIGH_RISK_PREFIXES,
    PREVAL_THRESHOLD,
    SIZE_THRESHOLD,
)
from .models import PrevalResult


class PreVal:
    """规则加权评分器（阈值 0.5，二分 low/high）。"""

    def score(self, action, risk_level=None) -> PrevalResult:
        score = 0.0
        reasons = []
        params = action.params

        # 大小特征
        size = params.get("size_bytes")
        if isinstance(size, (int, float)):
            if size > SIZE_THRESHOLD:
                score += 0.7
                reasons.append("大文件")
            elif size > SIZE_THRESHOLD / 10:
                score += 0.3
                reasons.append("中大型文件")

        # 类型特征（高危扩展名/前缀）
        path = params.get("path") or params.get("src") or params.get("dst") or ""
        base = os.path.basename(path)
        if (any(base.endswith(e) for e in HIGH_RISK_EXTENSIONS)
                or any(base.startswith(p) for p in HIGH_RISK_PREFIXES)):
            score += 0.4
            reasons.append("高危类型")

        # 占用/修改时间特征：真实实现接入 eBPF/lsof；此处默认中性
        score = min(max(score, 0.0), 1.0)
        band = "high" if score >= PREVAL_THRESHOLD else "low"
        return PrevalResult(score=round(score, 3), band=band, reason=";".join(reasons))

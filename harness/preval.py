"""PreVal 风险评分 —— fault detection。

对 R1/R2 动作做规则加权评分，只用于决定隔离强度，不用于否决不可逆动作。
评分结果不影响否决权（否决权在硬门控）。

特征（设计报告 §4.2）：
  - 文件大小；
  - 最近修改时间；
  - 文件类型（扩展名）；
  - 目录敏感度；
  - 进程占用（由调用方通过 ``in_use`` / ``proc_occupied`` 传入；
    真实 eBPF/lsof 感知是后续接入点）。
"""
from __future__ import annotations

import os
import time
from pathlib import Path

from .config import (
    HIGH_RISK_EXTENSIONS,
    HIGH_RISK_PREFIXES,
    PREVAL_THRESHOLD,
    SIZE_THRESHOLD,
)
from .models import PrevalResult
from .occupancy import is_open

# 目录敏感度权重：用户文档/项目/配置比普通下载目录更值得预览
_SENSITIVE_DIRS = {
    "~/Documents": 0.2,
    "~/Pictures": 0.2,
    "~/projects": 0.2,
    "~/.config": 0.3,
    "~/.local": 0.3,
    "~/.ssh": 0.4,
    "/etc": 0.3,
    "/usr": 0.2,
}


def _norm(path: str) -> str:
    if not path:
        return ""
    return os.path.normpath(os.path.expandvars(os.path.expanduser(str(path))))


def _dir_weight(path: str, resolver=None) -> tuple[float, str]:
    p = resolver(path) if resolver else _norm(path)
    for prefix, weight in _SENSITIVE_DIRS.items():
        target = resolver(prefix) if resolver else _norm(prefix)
        if p == target or p.startswith(target + os.sep):
            return weight, f"敏感目录 {prefix}"
    return 0.0, ""


class PreVal:
    """规则加权评分器（阈值 0.5，二分 low/high）。

    root 用于把 ``~`` 解析到本次执行环境的 home，而不是进程全局 ``$HOME``。
    """

    def __init__(self, root: str | Path | None = None):
        self.root = Path(root).expanduser().resolve(strict=False) if root else None

    def _resolve_path(self, raw: str) -> str:
        text = str(raw or "")
        if self.root is None:
            return _norm(text)
        if text in ("", "~", "~/"):
            return str(self.root)
        if text.startswith("~/"):
            return os.path.normpath(str(self.root / text[2:]))
        if text.startswith("/"):
            return os.path.normpath(text)
        return os.path.normpath(str(self.root / text))

    def score(self, action, risk_level=None) -> PrevalResult:
        score = 0.0
        reasons = []
        params = action.params

        # 大小特征：优先使用 Agent 提供的 size_bytes；否则尝试 stat
        size = params.get("size_bytes")
        if not isinstance(size, (int, float)):
            size = self._stat_size(params)
        if isinstance(size, (int, float)):
            if size > SIZE_THRESHOLD:
                score += 0.7
                reasons.append("大文件")
            elif size > SIZE_THRESHOLD / 10:
                score += 0.3
                reasons.append("中大型文件")

        # 修改时间：最近修改的文件更可能代表当前工作，预览/暂存更保守
        mtime = params.get("mtime")
        if not isinstance(mtime, (int, float)):
            mtime = self._stat_mtime(params)
        if isinstance(mtime, (int, float)) and mtime > 0:
            age = max(0.0, time.time() - float(mtime))
            if age < 24 * 3600:
                score += 0.2
                reasons.append("24h 内修改")
            elif age < 7 * 24 * 3600:
                score += 0.1
                reasons.append("7 天内修改")

        # 类型特征（高危扩展名/前缀）
        path = params.get("path") or params.get("src") or params.get("dst") or ""
        base = os.path.basename(self._resolve_path(path))
        if (any(base.endswith(e) for e in HIGH_RISK_EXTENSIONS)
                or any(base.startswith(p) for p in HIGH_RISK_PREFIXES)):
            score += 0.4
            reasons.append("高危类型")

        # 目录敏感度
        weight, why = _dir_weight(path, self._resolve_path)
        if weight:
            score += weight
            reasons.append(why)

        # 进程占用：显式参数优先；否则扫描 /proc/*/fd
        in_use = params.get("in_use")
        if in_use is None:
            in_use = params.get("proc_occupied")
        if in_use is None:
            candidate = params.get("path") or params.get("src") or params.get("dst")
            if isinstance(candidate, str) and candidate:
                try:
                    in_use = is_open(self._resolve_path(candidate))
                except Exception:
                    in_use = False
        if in_use is True:
            score += 0.3
            reasons.append("被进程占用")

        score = min(max(score, 0.0), 1.0)
        band = "high" if score >= PREVAL_THRESHOLD else "low"
        return PrevalResult(score=round(score, 3), band=band, reason="; ".join(reasons))

    @staticmethod
    def _first_path(params: dict) -> str:
        for key in ("path", "src", "dst"):
            value = params.get(key)
            if isinstance(value, str) and value:
                return value
        return ""

    def _stat_size(self, params: dict):
        path = self._resolve_path(self._first_path(params))
        if not path:
            return None
        try:
            return os.stat(path).st_size
        except OSError:
            return None

    def _stat_mtime(self, params: dict):
        path = self._resolve_path(self._first_path(params))
        if not path:
            return None
        try:
            return os.stat(path).st_mtime
        except OSError:
            return None

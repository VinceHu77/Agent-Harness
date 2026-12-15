"""PreVal 风险评分 —— fault detection。

对 R1/R2 动作做规则加权评分，只用于决定隔离强度，不用于否决不可逆动作。
评分结果不影响否决权（否决权在硬门控）。

只使用与硬门控不重复的**对象状态**特征（设计报告 §4.2）：
  - 中大型文件（100MB–1GB 区间；>1GB 由硬门控 R3/fail-safe 处理）；
  - 最近修改时间；
  - 目录敏感度（只保留用户工作区，不重复硬门控的敏感凭据/系统路径）；
  - 进程占用（由调用方通过 ``in_use`` / ``proc_occupied`` 传入；
    /proc 扫描或可选 lsof 后端）。

高危文件类型、系统路径、>1GB 大文件、敏感凭据路径由硬门控直接处理，
PreVal 不再重复计分，避免“看起来 5 个特征、实际 2 个是死特征”。
"""
from __future__ import annotations

import os
import time
from pathlib import Path

from .config import PREVAL_THRESHOLD, SIZE_THRESHOLD
from .models import PrevalResult
from .occupancy import is_open

# 目录敏感度权重：用户文档/项目/配置比普通下载目录更值得预览
# 只保留硬门控未覆盖的用户工作区；~/.ssh、/etc、/usr 等由硬门控处理。
_SENSITIVE_DIRS = {
    "~/Documents": 0.2,
    "~/Pictures": 0.2,
    "~/projects": 0.2,
    "~/Desktop": 0.2,
    "~/.config": 0.3,
    "~/.local": 0.3,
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
        if isinstance(size, (int, float)) and size > SIZE_THRESHOLD / 10:
            # >1GB 由硬门控 R3/fail-safe 处理；这里只覆盖 100MB–1GB 区间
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

        # 目录敏感度（高危凭据路径已由硬门控 DENY，这里只做用户工作区）
        path = params.get("path") or params.get("src") or params.get("dst") or ""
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

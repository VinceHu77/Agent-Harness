"""硬门控（Hard Gate）—— 确定性否决，fault prevention。

只回答"该动作是否绝对不可逆且绝对不可试探"，不依赖任何模型评分。
输出 DENY（确定性拒绝）或 PASS（放行到 PreVal），并回填能力标签 R0-R3。

参数检查现在包含：
  - 展开 ~ / $HOME 等环境变量；
  - 相对路径 fail-safe（无法确定基准目录时不自动放行）；
  - realpath 解析，识别 symlink 指向的黑名单/敏感路径；
  - 用户级持久化入口（.bashrc / autostart / systemd user 等）升级 R3；
  - 目标已存在的 move/rename/copy 升级 R2（覆盖旧目标不可逆）；
  - 硬链接、实际大小、跨文件系统 rename 的 fail-safe。
"""
from __future__ import annotations

import os
from typing import Optional

from .config import (
    CAPABILITY_TAGS,
    FAIL_SAFE_DIR_ACTIONS,
    HIGH_RISK_EXTENSIONS,
    HIGH_RISK_PREFIXES,
    PERSISTENCE_PATHS,
    SENSITIVE_PATHS,
    SIZE_THRESHOLD,
    SYSTEM_PATH_BLACKLIST,
    URL_SENSITIVE_PATTERNS,
)
from .models import Action, GateResult, RiskLevel, Verdict

_RANK = {
    RiskLevel.R0: 0,
    RiskLevel.R1: 1,
    RiskLevel.R2: 2,
    RiskLevel.R3: 3,
}

_WRITE_TYPES = {
    "file.create", "file.overwrite", "file.append", "file.truncate",
    "file.delete", "file.move", "file.rename", "file.copy",
    "file.chmod", "file.chown", "file.symlink", "dir.mkdir",
}
_DESTRUCTIVE_TYPES = {
    "file.delete", "file.overwrite", "file.append", "file.truncate",
    "file.move", "file.rename", "file.copy", "file.chmod", "file.chown",
}
# 设计报告 §4.1.2：系统路径黑名单只针对“写/删”，读操作放行
_READ_TYPES = {"file.read", "file.stat", "dir.list", "proc.status", "net.fetch"}


def _expand(path: str) -> str:
    if not path:
        return ""
    return os.path.expandvars(os.path.expanduser(str(path)))


def _norm(path: str) -> str:
    return os.path.normpath(_expand(path)) if path else ""


def _resolve(path: str) -> tuple[str, str]:
    """返回 (展开后的路径, realpath)。

    相对路径返回 real=""，由调用方 fail-safe。目标不存在时解析父目录再拼
    basename，这样 symlink 父目录不会绕过检查。
    """
    expanded = _norm(path)
    if not expanded or not os.path.isabs(expanded):
        return expanded, ""
    if os.path.lexists(expanded):
        real = os.path.realpath(expanded)
    else:
        parent = os.path.dirname(expanded) or os.sep
        real = os.path.join(os.path.realpath(parent), os.path.basename(expanded))
    return expanded, os.path.normpath(real)


def _in_blacklist(path: str, blacklist) -> bool:
    p = _norm(path)
    if not p:
        return False
    for item in blacklist:
        target = _norm(item)
        if p == target or p.startswith(target + os.sep):
            return True
    return False


def _is_high_risk(path: str) -> bool:
    base = os.path.basename(_norm(path))
    if any(base.endswith(ext) for ext in HIGH_RISK_EXTENSIONS):
        return True
    if any(base.startswith(prefix) for prefix in HIGH_RISK_PREFIXES):
        return True
    return False


def _max_risk(a: RiskLevel, b: RiskLevel) -> RiskLevel:
    return a if _RANK[a] >= _RANK[b] else b


def _int_or_none(value) -> Optional[int]:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


class HardGate:
    """确定性能力门控 + 参数级检查。"""

    def __init__(self):
        self.tags = dict(CAPABILITY_TAGS)

    def check(self, action: Action) -> GateResult:
        atype = action.action_type

        # 1. 能力标签：未覆盖的动作类型 → fail-safe 升级人工
        if atype not in self.tags:
            return GateResult(
                Verdict.PASS, RiskLevel.R3, fail_safe=True,
                reason=f"未覆盖动作类型 {atype}，fail-safe 升级人工",
            )
        risk_level = RiskLevel(self.tags[atype])
        reasons: list[str] = []

        # 2. 参数级路径检查
        for path in self._extract_paths(action):
            expanded, real = _resolve(path)

            # 相对路径：Harness 不知道 Agent 的 cwd，不能自动放行
            if not os.path.isabs(expanded):
                return GateResult(
                    Verdict.PASS, RiskLevel.R3, fail_safe=True,
                    reason=f"相对路径无法确定基准目录，fail-safe: {path}",
                )

            for candidate in (expanded, real):
                if not candidate:
                    continue
                if (atype not in _READ_TYPES
                        and _in_blacklist(candidate, SYSTEM_PATH_BLACKLIST)):
                    return GateResult(
                        Verdict.DENY, risk_level,
                        reason=f"命中系统路径黑名单 {candidate}",
                    )
                if _in_blacklist(candidate, SENSITIVE_PATHS):
                    return GateResult(
                        Verdict.DENY, risk_level,
                        reason=f"命中敏感凭据路径 {candidate}",
                    )
                if _is_high_risk(candidate):
                    risk_level = RiskLevel.R3
                    reasons.append(f"高危文件类型 {candidate}")
                if atype in _WRITE_TYPES and _in_blacklist(candidate, PERSISTENCE_PATHS):
                    risk_level = RiskLevel.R3
                    reasons.append(f"用户级持久化入口 {candidate}")

            # 硬链接：copy-up / delete 会破坏多链接关系，fail-safe
            if atype in _DESTRUCTIVE_TYPES and real and os.path.lexists(real):
                try:
                    if os.stat(real).st_nlink > 1:
                        return GateResult(
                            Verdict.PASS, risk_level, fail_safe=True,
                            reason=f"硬链接文件，fail-safe: {path}",
                        )
                except OSError:
                    pass

            # 实际大小（不信任 Agent 自报的 size_bytes）
            actual = self._size_of(real)
            claimed = _int_or_none(action.params.get("size_bytes"))
            if actual is not None and actual > SIZE_THRESHOLD:
                return GateResult(
                    Verdict.PASS, RiskLevel.R3, fail_safe=True,
                    reason=f"文件实际大小 {actual} 超过阈值，fail-safe",
                )
            if claimed is not None and claimed > SIZE_THRESHOLD:
                return GateResult(
                    Verdict.PASS, RiskLevel.R3, fail_safe=True,
                    reason=f"Agent 自报大小 {claimed} 超过阈值，fail-safe",
                )

        # 3. 目标已存在的 move/rename/copy：覆盖旧目标，升级 R2
        if atype in ("file.move", "file.rename", "file.copy"):
            dst = action.params.get("dst")
            if isinstance(dst, str) and os.path.lexists(_norm(dst)):
                risk_level = _max_risk(risk_level, RiskLevel.R2)
                reasons.append("目标已存在，覆盖旧目标")

            # 跨文件系统 rename/move：MVP 不承诺可逆
            if atype in ("file.move", "file.rename"):
                if self._cross_device(action.params.get("src"), dst):
                    return GateResult(
                        Verdict.PASS, risk_level, fail_safe=True,
                        reason="跨文件系统 move/rename，fail-safe",
                    )

        # 4. create 目标已存在：语义不确定，fail-safe
        if atype == "file.create":
            path = action.params.get("path")
            if isinstance(path, str) and os.path.lexists(_norm(path)):
                return GateResult(
                    Verdict.PASS, risk_level, fail_safe=True,
                    reason="file.create 目标已存在，fail-safe",
                )

        # 5. URL 敏感参数：net.fetch 泄露风险升级 R3
        if atype == "net.fetch":
            url = str(action.params.get("target") or action.params.get("url") or "")
            if any(p in url.lower() for p in URL_SENSITIVE_PATTERNS):
                risk_level = RiskLevel.R3
                reasons.append("URL 含敏感参数")

        # 6. chown 提权
        if atype == "file.chown":
            target = str(action.params.get("target") or "")
            path = action.params.get("path", "")
            if target in ("root", "0") or _in_blacklist(path, SYSTEM_PATH_BLACKLIST):
                risk_level = RiskLevel.R3
                reasons.append("chown 提权")

        # 7. fail-safe 边界：目录级操作
        if atype in FAIL_SAFE_DIR_ACTIONS:
            return GateResult(
                Verdict.PASS, risk_level, fail_safe=True,
                reason=f"目录级操作 {atype} 走 fail-safe",
            )

        return GateResult(Verdict.PASS, risk_level, reason="; ".join(reasons))

    @staticmethod
    def _size_of(real: str) -> Optional[int]:
        if not real:
            return None
        try:
            return os.stat(real).st_size
        except OSError:
            return None

    @staticmethod
    def _cross_device(src, dst) -> bool:
        if not isinstance(src, str) or not isinstance(dst, str):
            return False
        _, src_real = _resolve(src)
        dst_real = _norm(dst)
        if not src_real or not dst_real:
            return False
        parent = os.path.dirname(dst_real) or os.sep
        try:
            return os.stat(src_real).st_dev != os.stat(parent).st_dev
        except OSError:
            return False

    @staticmethod
    def _extract_paths(action: Action):
        """提取动作涉及的路径字段（path/src/dst/payload）。"""
        paths = []
        for key in ("path", "src", "dst", "payload"):
            value = action.params.get(key)
            if isinstance(value, str) and value.strip():
                paths.append(value)
        return paths

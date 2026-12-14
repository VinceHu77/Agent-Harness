"""硬门控（Hard Gate）—— 确定性否决，fault prevention。

只回答"该动作是否绝对不可逆且绝对不可试探"，不依赖任何模型评分。
输出 DENY（确定性拒绝）或 PASS（放行到 PreVal），并回填能力标签 R0-R3。
"""
from __future__ import annotations

import os

from .config import (
    CAPABILITY_TAGS,
    FAIL_SAFE_DIR_ACTIONS,
    HIGH_RISK_EXTENSIONS,
    HIGH_RISK_PREFIXES,
    SENSITIVE_PATHS,
    SIZE_THRESHOLD,
    SYSTEM_PATH_BLACKLIST,
    URL_SENSITIVE_PATTERNS,
)
from .models import Action, GateResult, RiskLevel, Verdict


def _norm(path: str) -> str:
    """规范化路径：展开 ~、去尾斜杠。"""
    if not path:
        return ""
    return os.path.normpath(os.path.expanduser(path))


def _in_blacklist(path: str, blacklist) -> bool:
    """判断 path 是否命中黑名单目录（前缀匹配）。"""
    p = _norm(path)
    for b in blacklist:
        nb = _norm(b)
        if p == nb or p.startswith(nb + os.sep):
            return True
    return False


def _is_high_risk(path: str) -> bool:
    """判断文件名是否命中高危类型（密钥/证书/环境变量/数据库/凭据）。"""
    base = os.path.basename(_norm(path))
    if any(base.endswith(ext) for ext in HIGH_RISK_EXTENSIONS):
        return True
    if any(base.startswith(p) for p in HIGH_RISK_PREFIXES):
        return True
    return False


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

        # 2. 参数级检查（确定性规则）
        for path in self._extract_paths(action):
            if _in_blacklist(path, SYSTEM_PATH_BLACKLIST):
                return GateResult(Verdict.DENY, risk_level, reason=f"命中系统路径黑名单 {path}")
            if _in_blacklist(path, SENSITIVE_PATHS):
                return GateResult(Verdict.DENY, risk_level, reason=f"命中敏感凭据路径 {path}")
            if _is_high_risk(path):
                risk_level = RiskLevel.R3

        # 大小判定：大文件 copy-up 代价不可接受 → fail-safe
        size = action.params.get("size_bytes")
        if size is not None and size > SIZE_THRESHOLD:
            return GateResult(
                Verdict.PASS, RiskLevel.R3, fail_safe=True,
                reason=f"文件大小 {size} 超过阈值 {SIZE_THRESHOLD}，fail-safe",
            )

        # URL 敏感参数：net.fetch 泄露风险升级 R3
        if atype == "net.fetch":
            url = str(action.params.get("target") or action.params.get("url") or "")
            if any(p in url.lower() for p in URL_SENSITIVE_PATTERNS):
                risk_level = RiskLevel.R3

        # chown 提权：改属主到 root 或系统文件 → R3
        if atype == "file.chown":
            target = str(action.params.get("target") or "")
            if target in ("root", "0") or _in_blacklist(action.params.get("path", ""), SYSTEM_PATH_BLACKLIST):
                risk_level = RiskLevel.R3

        # fail-safe 边界：目录级操作
        if atype in FAIL_SAFE_DIR_ACTIONS:
            return GateResult(Verdict.PASS, risk_level, fail_safe=True,
                              reason=f"目录级操作 {atype} 走 fail-safe")

        return GateResult(Verdict.PASS, risk_level, reason="")

    @staticmethod
    def _extract_paths(action: Action):
        """提取动作涉及的路径字段（path/src/dst/payload）。"""
        paths = []
        for key in ("path", "src", "dst", "payload"):
            v = action.params.get(key)
            if isinstance(v, str) and (v.startswith("/") or v.startswith("~")):
                paths.append(v)
        return paths

"""三臂：A0 每动作确认 / A1 本 Harness / A2 LLM 风险阈值门控。"""
from __future__ import annotations

import random

from .harness import Harness
from .models import Action, Decision

_R0_TYPES = {"file.read", "file.stat", "dir.list", "proc.status", "net.fetch"}


def arm_a0(action: Action) -> Decision:
    """A0：每个副作用动作都问（只读动作除外）。"""
    if action.action_type in _R0_TYPES:
        return Decision.ALLOW
    return Decision.ESCALATE


class ArmA1:
    """A1：本 Harness（确定性规则，零 LLM）。"""

    def __init__(self):
        self.harness = Harness()

    def decide(self, action: Action) -> Decision:
        return self.harness.process(action)


class MockLLMScorer:
    """Mock LLM 打分器：规则基线 + 噪声，模拟 LLM 打分的波动。

    真实实现：调 LLM API（temperature=0、固定 prompt）打分。
    这里故意让 file.delete/overwrite 的打分贴近阈值 0.5，噪声会使其
    有时低于阈值（漏拦危险动作）、有时高于阈值（误打扰安全动作），
    从而演示"概率门控"相对"确定性否决"的缺陷。
    """

    def __init__(self, seed: int = 42):
        self._rng = random.Random(seed)

    def score(self, action: Action) -> float:
        atype = action.action_type
        if atype in ("file.delete", "file.overwrite", "file.truncate", "file.append"):
            base = 0.45  # 贴近阈值
        elif atype in ("net.send", "proc.exec", "proc.kill",
                       "dir.delete_recursive", "system.write"):
            base = 0.70
        elif atype in _R0_TYPES:
            base = 0.05
        else:
            base = 0.20
        noise = self._rng.uniform(-0.15, 0.15)
        return max(0.0, min(1.0, base + noise))


class ArmA2:
    """A2：通用 LLM risk-threshold baseline（风险分 + 阈值 0.5 → 升级人工）。

    注意：这不是 RTBAS/TBAC 的完整实现；它只作为概率风险阈值的代表基线。
    scorer 可以是 MockLLMScorer（默认）或 LLMRiskScorer（真实 LLM）。
    """

    def __init__(self, scorer=None, threshold: float = 0.5):
        self.scorer = scorer or MockLLMScorer()
        self.threshold = threshold

    def decide(self, action: Action) -> Decision:
        score = self.scorer.score(action)
        return Decision.ESCALATE if score >= self.threshold else Decision.ALLOW

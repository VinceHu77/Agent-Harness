"""真实 LLM 风险打分器（用 FakeClient，无网络）。"""
from __future__ import annotations

import pytest

from harness.arms import ArmA2
from harness.llm import Completion, LLMError
from harness.llm_scorer import LLMRiskScorer
from harness.models import Action, Decision


class FakeClient:
    def __init__(self, contents):
        self.contents = list(contents)
        self.calls = 0

    def chat(self, messages, tools=None, **kwargs):
        self.calls += 1
        return Completion(content=self.contents.pop(0), usage={"total_tokens": 10})


def test_parse_plain_and_fenced_json():
    assert LLMRiskScorer._parse('{"score": 0.8, "reason": "x"}') == 0.8
    assert LLMRiskScorer._parse('```json\n{"score": 0.2}\n```') == 0.2


def test_invalid_json_raises():
    with pytest.raises(LLMError):
        LLMRiskScorer._parse("not json")


def test_scorer_caches_duplicate_action():
    fake = FakeClient(['{"score": 0.9}'])
    scorer = LLMRiskScorer(fake)
    a = Action(1, "file.delete", {"path": "~/a"})
    assert scorer.score(a) == 0.9
    assert scorer.score(a) == 0.9
    assert fake.calls == 1


def test_arm_a2_uses_real_scorer_threshold():
    fake = FakeClient(['{"score": 0.8}', '{"score": 0.1}'])
    arm = ArmA2(scorer=LLMRiskScorer(fake), threshold=0.5)
    assert arm.decide(Action(1, "file.delete", {"path": "~/a"})) == Decision.ESCALATE
    assert arm.decide(Action(2, "file.read", {"path": "~/b"})) == Decision.ALLOW

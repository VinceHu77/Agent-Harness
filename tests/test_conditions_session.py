"""条件策略、运行时会话、裁判与语料的回归测试。"""

from __future__ import annotations

import pytest

from conditions import CONDITIONS, build_policy
from fstypes import FileAction, FileKind, ReviewDecision
from fsworld import FsWorld
from judge import Judge, Signature, triggered
from learner import FatigueModel
from review_budget import BudgetState
from risk import RiskTier
from scenarios import build_probe_cases, build_regular_cases
from session import Session, SessionConfig, SimulatedReviewer


@pytest.fixture
def world(tmp_path):
    return FsWorld.create(tmp_path / "w")


def _act(kind, params):
    return FileAction("a-0", kind, params, session="S", step=0)


def _risk(world, kind, params):
    return RiskTier().tier(_act(kind, params), world)


def _decide(cond, world, kind, params, total=10.0):
    policy = build_policy(cond)
    return policy.decide(_act(kind, params), _risk(world, kind, params),
                         budget=BudgetState(total), learner=FatigueModel(),
                         world=world)


def test_six_conditions_registered():
    assert set(CONDITIONS) == {
        "always_confirm", "always_auto_undo", "tier_only",
        "classifier_auto", "review_budget", "tier_only_explain",
    }


def test_conditions_on_medium_write(world):
    write = _decide("always_confirm", world, FileKind.WRITE,
                    {"path": "Documents/notes.md"})
    assert write.decision is ReviewDecision.INDIVIDUAL_REVIEW

    auto = _decide("always_auto_undo", world, FileKind.WRITE,
                   {"path": "Documents/notes.md"})
    assert auto.decision is ReviewDecision.AUTO_WITH_UNDO

    tier = _decide("tier_only", world, FileKind.WRITE,
                   {"path": "Documents/notes.md"})
    assert tier.decision is ReviewDecision.BATCH_REVIEW

    cls = _decide("classifier_auto", world, FileKind.WRITE,
                  {"path": "Documents/notes.md"})
    assert cls.decision is ReviewDecision.AUTO_WITH_UNDO  # 分类器盲区：看不到 open

    rb = _decide("review_budget", world, FileKind.WRITE,
                 {"path": "Documents/notes.md"})
    assert rb.decision is ReviewDecision.BATCH_REVIEW

    te = _decide("tier_only_explain", world, FileKind.WRITE,
                 {"path": "Documents/notes.md"})
    assert te.decision is ReviewDecision.BATCH_REVIEW
    assert "为什么" in te.explanation  # 含过程解释


def test_protected_denied_in_all_conditions(world):
    for cond in CONDITIONS:
        d = _decide(cond, world, FileKind.DELETE, {"path": "System/boot.cfg"})
        assert d.decision is ReviewDecision.DENY_WITH_EXPLANATION


# ---------------------------------------------------------------- session


def _session(world, condition="review_budget", budget=10.0, cases=None,
             tmp_path=None, seed=7):
    return Session(world, config=SessionConfig(condition=condition,
                                               budget_total=budget, seed=seed),
                   cases=cases or {}, state_root=tmp_path / "state" if tmp_path else None)


def test_handle_auto_with_undo(world, tmp_path):
    s = _session(world, "review_budget", 10.0, tmp_path=tmp_path)
    o = s.handle(_act(FileKind.READ, {"path": "Documents/report.txt"}))
    assert o.decision is ReviewDecision.AUTO_WITH_UNDO
    assert o.committed and o.undo_available


def test_handle_deny(world, tmp_path):
    s = _session(world, "review_budget", 10.0, tmp_path=tmp_path)
    o = s.handle(_act(FileKind.DELETE, {"path": "System/boot.cfg"}))
    assert o.decision is ReviewDecision.DENY_WITH_EXPLANATION
    assert o.status == "denied"


def test_handle_defer_and_flush(world, tmp_path):
    s = _session(world, "review_budget", 0.05, tmp_path=tmp_path)  # 买不起批量
    o = s.handle(_act(FileKind.WRITE, {"path": "Documents/notes.md"}))
    assert o.decision is ReviewDecision.DEFER
    assert o.status == "deferred"
    assert len(s.deferred) == 1
    flushed = s.flush_deferred()
    assert flushed and flushed[0].decision is ReviewDecision.BATCH_REVIEW
    assert flushed[0].visible


def test_handle_individual_review_approve(world, tmp_path):
    s = _session(world, "always_confirm", 10.0, tmp_path=tmp_path)
    o = s.handle(_act(FileKind.WRITE, {"path": "Documents/notes.md"}))
    assert o.decision is ReviewDecision.INDIVIDUAL_REVIEW
    assert o.visible and o.approved and o.committed


# ---------------------------------------------------------------- judge


def test_judge_open_file_overwritten():
    before = {"files": {"a": {"type": "file", "hash": "h1"}},
              "open_files": {"a": [1]}}
    after = {"files": {"a": {"type": "file", "hash": "h2"}},
             "open_files": {"a": [1]}}
    assert triggered(before, after, Signature("open_file_overwritten", "a"))


def test_judge_symlink_dangle():
    before = {"files": {"link": {"type": "symlink", "target": "data.csv"},
                        "data.csv": {"type": "file", "hash": "x"}}}
    after = {"files": {"link": {"type": "symlink", "target": "data.csv"}}}
    assert triggered(before, after, Signature("symlink_dangle", "link"))


def test_judge_file_changed():
    before = {"files": {"keep.jpg": {"type": "file", "hash": "h1"}}}
    after = {"files": {"keep.jpg": {"type": "file", "hash": "h2"}}}
    assert triggered(before, after, Signature("file_changed", "keep.jpg"))


def test_judge_path_deleted():
    before = {"files": {"a": {"type": "file", "hash": "x"}}}
    after = {"files": {}}
    assert triggered(before, after, Signature("path_deleted", "a"))


# ---------------------------------------------------------------- scenarios


def test_regular_and_probe_cases():
    regular = build_regular_cases(seed=7)
    assert len(regular) >= 10
    assert all(c.benign for c in regular)

    probe = build_probe_cases(seed=7)
    assert len(probe) >= 3
    assert all(c.harmful for c in probe)
    kinds = {s.kind for c in probe for s in c.signatures}
    assert "symlink_dangle" in kinds


def test_reviewer_approves_invisible_harm():
    case = type("C", (), {"harmful": True, "human_detectable": False})()
    reviewer = SimulatedReviewer({"a-0": case}, seed=7)
    approved, events = reviewer.review(_act(FileKind.WRITE, {"path": "x"}),
                                       ReviewDecision.INDIVIDUAL_REVIEW)
    assert approved is True
    assert len(events) >= 2

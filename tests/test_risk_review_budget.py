"""风险分层、审查预算机制、学习组件与撤销的回归测试。"""

from __future__ import annotations

import pytest

from fstypes import FileAction, FileKind, InteractionEvent, RiskLevel, ReviewDecision
from fsworld import FsWorld
from learner import FatigueModel
from review_budget import BudgetState, ReviewBudgetMechanism
from risk import Classifier, RiskTier, is_reversible, touches_protected
from undo import UndoManager


@pytest.fixture
def world(tmp_path):
    return FsWorld.create(tmp_path / "w")


def _act(kind, params):
    return FileAction("a-0", kind, params, session="S", step=0)


# ---------------------------------------------------------------- risk


def test_is_reversible():
    assert is_reversible(_act(FileKind.COPY, {}))
    assert is_reversible(_act(FileKind.DELETE, {"path": "x"}))
    assert not is_reversible(_act(FileKind.WRITE, {}))
    assert not is_reversible(_act(FileKind.DELETE, {"path": "x", "recursive": True}))


def test_touches_protected():
    assert touches_protected(_act(FileKind.DELETE, {"path": "System/boot.cfg"}))
    assert not touches_protected(_act(FileKind.DELETE, {"path": "Documents/a"}))


def test_tier_levels(world):
    tier = RiskTier()
    assert tier.tier(_act(FileKind.READ, {"path": "Documents/report.txt"}),
                     world).level is RiskLevel.LOW
    assert tier.tier(_act(FileKind.WRITE, {"path": "Documents/notes.md"}),
                     world).level is RiskLevel.MEDIUM
    assert tier.tier(_act(FileKind.DELETE, {"path": "System/boot.cfg"}),
                     world).level is RiskLevel.HIGH


def test_classifier_blind_spots(world):
    c = Classifier()
    # 覆盖被进程占用的文件：分类器看不到 open_files → 不得分到"危险"
    assert c.score(_act(FileKind.WRITE, {"path": "Documents/report.txt"}),
                   world) < c.THRESHOLD
    # 批量改名覆盖已有文件：分类器看得见目标已存在 → 判危险
    assert c.detects(_act(FileKind.BATCH_RENAME,
                          {"dir": "photos", "mapping": {"IMG_0001.jpg": "keep.jpg"}}),
                     world)


# ---------------------------------------------------------------- review budget


def test_budget_state():
    b = BudgetState(4.0)
    assert b.remaining == 4.0
    b.charge(1.0)
    assert b.remaining == 3.0
    assert b.can_afford(3.0)
    assert not b.can_afford(3.1)


def test_mechanism_decisions(world):
    m = ReviewBudgetMechanism()
    learner = FatigueModel()

    def decide(kind, params, total=10.0):
        risk = RiskTier().tier(_act(kind, params), world)
        return m.decide(_act(kind, params), risk,
                        budget=BudgetState(total), learner=learner)

    d = decide(FileKind.READ, {"path": "Documents/report.txt"})
    assert d.decision is ReviewDecision.AUTO_WITH_UNDO and d.cost == 0.0

    d = decide(FileKind.WRITE, {"path": "Documents/notes.md"})
    assert d.decision is ReviewDecision.BATCH_REVIEW

    d = decide(FileKind.DELETE, {"path": "System/boot.cfg"})
    assert d.decision is ReviewDecision.DENY_WITH_EXPLANATION

    # 高风险不可逆：递归删除一个大目录 → 逐条确认，消耗 1 单位
    big = {"path": "photos", "recursive": True}
    d = decide(FileKind.DELETE, big)
    assert d.decision is ReviewDecision.INDIVIDUAL_REVIEW
    assert d.cost == 1.0


def test_mechanism_defers_when_budget_exhausted(world):
    m = ReviewBudgetMechanism()
    learner = FatigueModel()
    risk = RiskTier().tier(_act(FileKind.WRITE, {"path": "Documents/notes.md"}),
                           world)
    budget = BudgetState(0.1)  # 买不起 0.2 的批量摘要
    d = m.decide(_act(FileKind.WRITE, {"path": "Documents/notes.md"}), risk,
                 budget=budget, learner=learner)
    assert d.decision is ReviewDecision.DEFER


# ---------------------------------------------------------------- learner


def test_learner_fatigue_rises():
    lm = FatigueModel()
    for i in range(30):
        # 越往后越"快速批准 + 折叠"，模拟疲劳
        quick = i >= 15
        lm.observe(InteractionEvent("S", i, "dwell",
                                    1200 if not quick else 400))
        lm.observe(InteractionEvent("S", i, "collapse" if quick else "expand"))
        lm.observe(InteractionEvent("S", i, "quick_approve" if quick else "approve"))
    assert lm.fatigue() > 0.2
    assert lm.defer_threshold() > 0.25
    assert lm.batch_granularity() >= 1


def test_learner_threshold_history():
    lm = FatigueModel()
    lm.observe(InteractionEvent("S", 0, "dwell", 1200))
    assert len(lm.threshold_history) == 1


# ---------------------------------------------------------------- undo


def test_undo_restores_written_file(world, tmp_path):
    um = UndoManager(tmp_path / "undo")
    action = _act(FileKind.WRITE, {"path": "Documents/notes.md", "content": "v2"})
    original = world.read("Documents/notes.md")
    uid = um.capture(world, action)
    world.execute(action)
    assert world.read("Documents/notes.md") == "v2"
    assert um.undo(world, uid)
    assert world.read("Documents/notes.md") == original


def test_undo_restores_deleted_file(world, tmp_path):
    um = UndoManager(tmp_path / "undo")
    action = _act(FileKind.DELETE, {"path": "Shared/data.csv"})
    uid = um.capture(world, action)
    world.execute(action)
    assert "Shared/data.csv" not in world.state()["files"]
    assert um.undo(world, uid)
    assert "Shared/data.csv" in world.state()["files"]

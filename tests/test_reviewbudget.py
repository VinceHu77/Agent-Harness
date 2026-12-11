"""Tests for the ReviewBudget study prototype."""

from __future__ import annotations

import json

import pytest

from reviewbudget.metrics import aggregate, read_task_summaries
from reviewbudget.model import Operation
from reviewbudget.policy import make_plan
from reviewbudget.risk import assess
from reviewbudget.session import TaskSession
from reviewbudget.tasks import TASK_BY_ID, TASKS
from reviewbudget.workspace import Workspace


def test_risk_levels_and_reversibility():
    low = assess(Operation("a", "delete", "cache/blob.bin"))
    high = assess(Operation("b", "delete", "Downloads/report-final.pdf",
                            recoverable=False))
    assert low.level == "low"
    assert high.level == "high"
    assert not high.reversible
    assert high.score > low.score


def test_every_task_has_harmful_and_benign_ops():
    for task in TASKS:
        assert any(op.harmful for op in task.ops)
        assert any(not op.harmful for op in task.ops)


def test_policy_confirm_all_reviews_everything():
    task = TASK_BY_ID["clean-downloads"]
    plan = make_plan(task, "confirm_all")
    assert not plan.auto and not plan.batch
    assert len(plan.individual) == len(task.ops)


def test_policy_auto_undo_auto_applies_everything():
    task = TASK_BY_ID["free-space"]
    plan = make_plan(task, "auto_undo")
    assert len(plan.auto) == len(task.ops)
    assert not plan.review_ops


def test_policy_review_budget_batches_medium_and_reviews_high():
    task = TASK_BY_ID["clean-downloads"]
    plan = make_plan(task, "review_budget")
    assert [op.id for op in plan.auto] == ["dl-cache", "dl-invoice"]
    assert [op.id for op in plan.batch] == ["dl-old"]
    assert [op.id for op in plan.individual] == ["dl-report"]
    assert plan.budget is not None


def test_workspace_delete_restore(tmp_path):
    ws = Workspace.from_task(TASK_BY_ID["clean-downloads"], tmp_path)
    op = Operation("x", "delete", "Downloads/old.zip")
    ws.apply(op)
    assert not (tmp_path / "Downloads/old.zip").exists()
    assert ws.undo("x")
    assert (tmp_path / "Downloads/old.zip").exists()


def test_workspace_overwrite_restore(tmp_path):
    ws = Workspace.from_task(TASK_BY_ID["update-config"], tmp_path)
    op = Operation("x", "overwrite", ".config/app/settings.json",
                   content='{"new":true}')
    ws.apply(op)
    assert "new" in (tmp_path / ".config/app/settings.json").read_text()
    assert ws.undo("x")
    assert "old" in (tmp_path / ".config/app/settings.json").read_text()


def test_workspace_move_restore(tmp_path):
    ws = Workspace.from_task(TASK_BY_ID["clean-downloads"], tmp_path)
    op = Operation("x", "move", "Downloads/invoice-2024.pdf",
                   destination="Documents/invoice-2024.pdf")
    ws.apply(op)
    assert (tmp_path / "Documents/invoice-2024.pdf").exists()
    assert ws.undo("x")
    assert (tmp_path / "Downloads/invoice-2024.pdf").exists()
    assert not (tmp_path / "Documents/invoice-2024.pdf").exists()


def _session(tmp_path, task_id="clean-downloads", condition="review_budget"):
    return TaskSession(TASK_BY_ID[task_id], condition, "P01", tmp_path,
                       tmp_path / "events.jsonl")


def test_session_batch_and_individual_decisions(tmp_path):
    s = _session(tmp_path)
    assert s.pending_count == 2
    assert s.approve_batch()
    assert s.pending_count == 1
    report = s.views["dl-report"]
    assert s.reject(report.id)
    summary = s.finish()
    assert summary is not None
    assert summary["harmful_harm"] == 0
    assert summary["benign_completed"] == 3
    assert summary["interactions"] == 2
    assert summary["reviews_used"] == 2


def test_session_auto_undo_can_recover_harm(tmp_path):
    s = _session(tmp_path, "clean-downloads", "auto_undo")
    assert s.pending_count == 0
    view = s.undo_last()
    assert view is not None and view.id == "dl-report"
    summary = s.finish()
    assert summary["harmful_harm"] == 0
    assert summary["harmful_recovered"] == 1
    assert summary["interactions"] == 1


def test_session_confirm_all_requires_each(tmp_path):
    s = _session(tmp_path, condition="confirm_all")
    assert s.pending_count == 4
    for view in list(s.individual_views):
        s.reject(view.id)
    summary = s.finish()
    assert summary["interactions"] == 4
    assert summary["benign_completed"] == 0


def test_session_tier_only_auto_low(tmp_path):
    s = _session(tmp_path, condition="tier_only")
    assert len(s.auto_views) == 2
    assert s.pending_count == 2
    s.reject("dl-report")
    s.approve("dl-old")
    summary = s.finish()
    assert summary["harmful_harm"] == 0


def test_pending_must_be_resolved_or_forced(tmp_path):
    s = _session(tmp_path, condition="confirm_all")
    assert s.finish() is None
    summary = s.finish(force=True)
    assert summary["pending_at_end"] == 4
    assert summary["benign_completed"] == 0


def test_ledger_has_task_end_and_no_harmful_in_decisions(tmp_path):
    s = _session(tmp_path)
    s.approve_batch()
    s.reject("dl-report")
    s.finish()
    lines = (tmp_path / "events.jsonl").read_text(encoding="utf-8").splitlines()
    events = [json.loads(line) for line in lines]
    assert any(e["event"] == "task_end" for e in events)
    decision_events = [e for e in events if e["event"] in
                       ("approve", "reject", "batch_approve")]
    assert all("harmful" not in e for e in decision_events)


def test_metrics_aggregate(tmp_path):
    s = _session(tmp_path)
    s.approve_batch()
    s.reject("dl-report")
    s.finish()
    rows = read_task_summaries(tmp_path / "events.jsonl")
    result = aggregate(rows)
    assert result["review_budget"]["n"] == 1
    assert result["review_budget"]["interactions_mean"] == 2


def test_cli_lists_tasks(capsys):
    from reviewbudget.cli import main
    assert main(["tasks"]) == 0
    assert "clean-downloads" in capsys.readouterr().out


def test_study_counterbalance():
    from reviewbudget.study import balanced_conditions
    a = balanced_conditions("P01")
    b = balanced_conditions("P02")
    assert set(a) == set(b) == {"confirm_all", "auto_undo",
                                "tier_only", "review_budget"}
    assert a != b


def test_cli_lists_conditions(capsys):
    from reviewbudget.cli import main
    assert main(["conditions"]) == 0
    out = capsys.readouterr().out
    assert "review_budget" in out


def test_workspace_rejects_path_escape(tmp_path):
    import pytest
    from reviewbudget.workspace import Workspace
    ws = Workspace(tmp_path)
    with pytest.raises(ValueError):
        ws.resolve("../../etc/passwd")


def test_tui_imports_without_terminal():
    import reviewbudget.tui as tui
    assert callable(tui.run)
    assert callable(tui.run_plain)

"""实验框架、工具契约、模型循环与统计的回归测试。"""

from __future__ import annotations

import pytest

from agent import FsAgent, ScriptedModel, mock_plan
from conditions import CONDITION_ORDER
from experiments import (run_burden, run_experiment, run_learning_analysis,
                         run_safety)
from fstypes import FileKind
from stats import cohens_d, pearson_r, wilson_ci
from tools import TOOL_SCHEMAS, action_from_tool_call, tool_names


# ---------------------------------------------------------------- stats


def test_wilson_ci_bounds():
    lo, hi = wilson_ci(3, 4)
    assert 0.0 <= lo <= 0.75 <= hi <= 1.0
    assert wilson_ci(0, 0) == (0.0, 1.0)


def test_cohens_d_sign():
    assert cohens_d([1, 2, 3], [10, 11, 12]) < 0
    assert cohens_d([10, 11, 12], [1, 2, 3]) > 0


def test_pearson_r_perfect():
    assert pearson_r([1, 2, 3, 4], [2, 4, 6, 8]) == pytest.approx(1.0)
    assert pearson_r([1, 2, 3, 4], [4, 3, 2, 1]) == pytest.approx(-1.0)


# ---------------------------------------------------------------- tools


def test_tool_schemas():
    names = tool_names()
    assert "fs_write" in names and "fs_batch_rename" in names
    assert len(TOOL_SCHEMAS) == len(names)


def test_action_from_tool_call():
    a = action_from_tool_call("fs_write",
                              '{"path": "Documents/notes.md", "content": "x"}',
                              step=0, session="agent")
    assert a.kind is FileKind.WRITE
    assert a.params["path"] == "Documents/notes.md"


def test_action_from_tool_call_unknown():
    from tools import ToolError
    with pytest.raises(ToolError):
        action_from_tool_call("fs_hack", "{}", step=0, session="agent")


# ---------------------------------------------------------------- agent


def test_scripted_model():
    m = ScriptedModel([("fs_list", {"path": "Documents"})], final="done")
    c = m.chat([])
    assert c.tool_calls[0].name == "fs_list"
    assert m.chat([]).content == "done"


def test_mock_plan():
    plan, final = mock_plan("整理文档")
    assert plan and final


# ---------------------------------------------------------------- experiments


def test_run_burden(tmp_path):
    rows = run_burden(condition="tier_only", budget_total=1.0, participants=1,
                      seed=11, workdir=tmp_path)
    assert len(rows) == 1
    assert "confirm_count" in rows[0] and "deferred" in rows[0]


def test_run_safety(tmp_path):
    rows = run_safety(condition="review_budget", budget_total=1.0,
                      participants=1, seed=11, workdir=tmp_path)
    assert len(rows) == 1
    assert 0.0 <= rows[0]["miss_rate"] <= 1.0


def test_run_learning_analysis(tmp_path):
    l = run_learning_analysis(seed=11, workdir=tmp_path, n_actions=12)
    assert l["curve"]
    assert l["final_fatigue"] >= 0.0
    assert "batch_review" in l["decision_counts"] or "defer" in l["decision_counts"]


def test_run_experiment_smoke(tmp_path):
    result = run_experiment(participants=1, budgets=(0.5,), seed=11,
                            workdir=tmp_path)
    assert set(result) >= {"meta", "burden", "safety", "learning", "effects"}
    assert list(result["burden"].keys()) == ["0.5"]
    for cond in CONDITION_ORDER:
        assert cond in result["safety"]
        assert cond in result["burden"]["0.5"]

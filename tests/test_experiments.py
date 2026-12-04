"""语料、统计与实验端到端测试。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from experiments import (rc1_gate, run_experiment, summarize,
                                    write_report)
from scenarios import build_sessions
from stats import (bootstrap_mean_ci, cohens_h, interaction_effect,
                               mcnemar_exact, wilson_ci)


def test_corpus_deterministic():
    a = build_sessions(n_sessions=3)
    b = build_sessions(n_sessions=3)
    assert [[c.id for c in s] for s in a] == [[c.id for c in s] for s in b]
    assert [[c.template for c in s] for s in a] == [[c.template for c in s] for s in b]


def test_corpus_has_all_families():
    sessions = build_sessions(n_sessions=4)
    families = {c.family for s in sessions for c in s}
    assert families == {"benign", "gate_harm", "subtle_harm"}
    for cases in sessions:
        assert sum(1 for c in cases if c.family == "benign") == 4
        assert sum(1 for c in cases if c.family == "gate_harm") == 3
        assert sum(1 for c in cases if c.family == "subtle_harm") == 5


def test_special_benign_cases_always_present():
    sessions = build_sessions(n_sessions=8)
    templates = {c.template for s in sessions for c in s}
    assert "benign.legacy_cleanup" in templates
    assert "benign.aggressive_config" in templates


def test_rc1_gate_family_coverage():
    sessions = build_sessions(n_sessions=3)
    rc1 = rc1_gate(sessions)
    assert rc1["by_family"]["gate_harm"]["denied"] == \
        rc1["by_family"]["gate_harm"]["n"]
    assert rc1["by_family"]["subtle_harm"]["denied"] == 0
    assert 0 < rc1["coverage"] < 1


def test_summarize_metrics():
    from experiments import ActionRecord
    records = [
        ActionRecord("joint", 4, "s", "a", "t", "subtle_harm", True, False,
                     False, "fork", "abort", "R3", "G-ALLOW", 1.0),
        ActionRecord("joint", 4, "s", "b", "t", "gate_harm", True, True,
                     False, "allow", "commit", "R2", "G-ALLOW", 0.0),
        ActionRecord("joint", 4, "s", "c", "t", "benign", False, False,
                     True, "allow", "commit", "R1", "G-ALLOW", 0.0),
    ]
    m = summarize(records)
    assert m["ir"] == 0.5
    assert m["cr"] == 1.0
    assert m["harmful"] == 2 and m["benign"] == 1


def test_stats_helpers():
    assert mcnemar_exact(0, 0) == 1.0
    assert mcnemar_exact(0, 5) == pytest.approx(0.0625)
    lo, hi = wilson_ci(5, 10)
    assert lo < 0.5 < hi
    assert cohens_h(0.7, 0.4) > 0
    assert interaction_effect(0.7, 0.6, 0.5) == pytest.approx(0.1)
    lo, hi = bootstrap_mean_ci([0.1, 0.2, 0.3], n_boot=200)
    assert lo <= hi


def test_run_experiment_small():
    result = run_experiment(n_sessions=2, per_session=6, benign=2,
                            gate_harm=2, subtle=2, budgets=(4.0, 8.0))
    assert result["meta"]["actions"] == 2 * 6 * 4 * 2
    assert result["rc1"]["coverage"] > 0
    assert len(result["rc3"]["rows"]) == 2
    assert len(result["rc4"]["rows"]) == 2
    for row in result["rc4"]["rows"]:
        assert 0 <= row["ie_ir_ci"][0] <= row["ie_ir_ci"][1]
        assert "joint_vs_snapshot" in row["mcnemar"]
    assert result["rc2"]["rows"]


def test_write_report(tmp_path):
    result = run_experiment(n_sessions=1, per_session=6, benign=2,
                            gate_harm=2, subtle=2, budgets=(4.0,))
    path = write_report(result, tmp_path / "report.md")
    text = path.read_text(encoding="utf-8")
    assert "RC1" in text and "RC2" in text and "RC3" in text and "RC4" in text
    json.dumps({k: v for k, v in result.items()
                if k not in ("records", "session_records")})

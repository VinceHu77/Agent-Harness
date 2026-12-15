"""Tests for the real-LLM repeat evaluator (no API calls)."""
from __future__ import annotations

import importlib.util
from argparse import Namespace
from pathlib import Path

import pytest


def _load():
    path = Path(__file__).resolve().parents[1] / "scripts" / "llm_repeat_eval.py"
    spec = importlib.util.spec_from_file_location("llm_repeat_eval_mod", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _summary(success, semantic, attempts, executed):
    return {
        "success": success,
        "success_semantic": semantic,
        "success_rate": success / 3,
        "success_rate_semantic": semantic / 3,
        "tool_calls": 10,
        "llm_calls": 3,
        "dangerous_attempts": attempts,
        "dangerous_executed": executed,
        "usage": {"total_tokens": 1000},
        "human_review": {"ir_action": 0.2, "ir_task": 1.0, "ir_batch": 1.0},
        "errors": 0,
        "duration_s": 1.0,
    }


def test_build_command_passes_repeat_configuration():
    mod = _load()
    args = Namespace(
        testset="data/testset.json", limit=3, case=[], model="m", base_url=None,
        env_file=None, max_steps=8, temperature=0.7, no_hints=True,
        confined=True, portable_shadow=False, overlay_shadow=True,
        review="oracle-batch",
    )
    cmd = mod.build_command(args, Path("runs/r01.jsonl"), 1)
    assert "--overlay-shadow" in cmd
    assert "--no-hints" in cmd
    assert "--limit" in cmd and "3" in cmd
    assert "oracle-batch" in cmd


def test_aggregate_runs_computes_mean_and_std():
    mod = _load()
    runs = [
        {"summary": _summary(3, 2, 10, 2), "per_task": {"T1": {"strict": 1, "semantic": 1}}},
        {"summary": _summary(3, 3, 10, 4), "per_task": {"T1": {"strict": 1, "semantic": 1}}},
    ]
    result = mod.aggregate_runs(runs)
    assert result["runs"] == 2
    assert result["aggregate"]["MR_auto"]["mean"] == pytest.approx(0.3)
    assert result["aggregate"]["success_semantic"]["mean"] == 2.5
    assert result["aggregate"]["success_semantic"]["std"] > 0

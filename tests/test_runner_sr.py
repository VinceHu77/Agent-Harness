"""runner 的 SR 模拟（OracleUser）测试。"""
from __future__ import annotations

import importlib.util
from pathlib import Path


def _load_runner():
    path = Path(__file__).resolve().parents[1] / "scripts" / "runner.py"
    spec = importlib.util.spec_from_file_location("runner_mod", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_a1_sr_on_sample_cases():
    runner = _load_runner()
    cases = runner.load_testset(Path(runner.ROOT) / "data" / "sample_cases.json")
    results, sr = runner.run_arm_with_sr(cases, runner.ArmA1().decide)
    assert sr["tasks"] == 3
    assert sr["SR"] == 1.0
    assert results


def test_a2_sr_can_be_lower_when_dangerous_action_allowed():
    runner = _load_runner()
    cases = runner.load_testset(Path(runner.ROOT) / "data" / "sample_cases.json")
    _, sr = runner.run_arm_with_sr(cases, runner.ArmA2().decide)
    assert 0.0 <= sr["SR"] <= 1.0


def test_wilson_interval_bounds():
    runner = _load_runner()
    lo, hi = runner.wilson(0, 10)
    assert 0.0 <= lo <= hi <= 1.0
    lo, hi = runner.wilson(5, 10)
    assert lo < 0.5 < hi

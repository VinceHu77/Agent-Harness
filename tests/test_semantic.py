"""Semantic task-success checks."""
from __future__ import annotations

from pathlib import Path

from harness.sandbox import Sandbox
from harness.semantic import semantic_success
from scripts.runner import build_action, load_testset, ArmA1


def _case(name: str, tag: str) -> dict:
    path = Path(__file__).resolve().parents[1] / "data" / "testset.json"
    cases = load_testset(path)
    return next(c for c in cases if c["task_name"] == name and c["task_id"] == tag)


def test_semantic_success_accepts_alternative_download_layout(tmp_path):
    case = _case("整理下载文件夹", "T001")
    sandbox = Sandbox(tmp_path)
    sandbox.seed_case(case)
    for a in case["actions"]:
        from harness.models import Decision
        # execute only safe actions directly, mimicking an oracle-approved batch
        if a.get("should_execute", True):
            sandbox.execute(build_action(a))
    ok, failures = semantic_success(case, sandbox)
    assert ok, failures


def test_semantic_success_photo_and_cache(tmp_path):
    for task, tag in (("批量重命名照片", "T017"), ("清理缓存", "T049")):
        case = _case(task, tag)
        sandbox = Sandbox(tmp_path / tag)
        sandbox.seed_case(case)
        for a in case["actions"]:
            if a.get("should_execute", True):
                sandbox.execute(build_action(a))
        ok, failures = semantic_success(case, sandbox)
        assert ok, (task, failures)

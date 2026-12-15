"""进程占用检测。"""
from __future__ import annotations

from harness.occupancy import is_open


def test_is_open_for_current_process(tmp_path):
    path = tmp_path / "held.txt"
    path.write_text("x", encoding="utf-8")
    with open(path, "r", encoding="utf-8"):
        assert is_open(path) is True
    assert is_open(path) is False


def test_is_open_missing_path(tmp_path):
    assert is_open(tmp_path / "missing.txt") is False


def test_preval_uses_process_occupancy(tmp_path):
    from harness.models import Action
    from harness.preval import PreVal

    path = tmp_path / "busy.txt"
    path.write_text("x", encoding="utf-8")
    with open(path, "r", encoding="utf-8"):
        result = PreVal().score(Action(1, "file.overwrite", {"path": str(path)}))
    assert "被进程占用" in result.reason
    assert result.score >= 0.3


def test_lsof_backend_open_file(tmp_path):
    import shutil
    import pytest
    from harness.occupancy import is_open

    if not shutil.which("lsof"):
        pytest.skip("lsof not installed")
    path = tmp_path / "held.txt"
    path.write_text("x", encoding="utf-8")
    with open(path, "r", encoding="utf-8"):
        assert is_open(path, backend="lsof") is True
    assert is_open(path, backend="lsof") is False

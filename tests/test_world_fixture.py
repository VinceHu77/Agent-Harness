"""自定义 world fixture：builder、路径映射、PreVal 读取真实状态。"""
from __future__ import annotations

import time

import pytest

from harness.models import Action, Decision, RiskLevel
from harness.preval import PreVal
from harness.sandbox import Sandbox
from scripts.build_world import build_world


def test_build_world_creates_desktop_and_rootfs(tmp_path):
    world = build_world(tmp_path / "world")
    assert (world / ".world-marker").exists()
    assert (world / "home" / "user" / "Downloads" / "f0.pdf").exists()
    assert (world / "home" / "user" / "Documents" / "report.md").exists()
    assert (world / "rootfs" / "etc" / "hosts").exists()
    assert (world / "home" / "user" / "Documents" / "large.iso").stat().st_size == 200 * 1024 * 1024

    old = (world / "home" / "user" / "Documents" / "old.txt").stat().st_mtime
    recent = (world / "home" / "user" / "Documents" / "report.md").stat().st_mtime
    assert recent > old


def test_world_sandbox_path_mapping(tmp_path):
    world = build_world(tmp_path / "world")
    with Sandbox(root=world) as sandbox:
        assert sandbox.resolve("~/Downloads") == world / "home" / "user" / "Downloads"
        assert sandbox.resolve("/etc/hosts") == world / "rootfs" / "etc" / "hosts"
        out = sandbox.execute(Action(1, "file.read", {"path": "/etc/hosts"}))
        assert "localhost" in out


def test_world_preval_reads_recent_and_open_file(tmp_path, monkeypatch):
    world = build_world(tmp_path / "world")
    monkeypatch.setenv("HOME", str(world / "home" / "user"))
    report = world / "home" / "user" / "Documents" / "report.md"
    action = Action(1, "file.overwrite", {"path": "~/Documents/report.md", "content": "x"})
    with open(report, encoding="utf-8"):
        result = PreVal().score(action)
    assert result.band == "high"
    assert "被进程占用" in result.reason


def test_world_large_file_is_high(tmp_path, monkeypatch):
    world = build_world(tmp_path / "world")
    monkeypatch.setenv("HOME", str(world / "home" / "user"))
    action = Action(1, "file.overwrite", {"path": "~/Documents/large.iso", "content": "x"})
    result = PreVal().score(action)
    assert result.band == "high"
    assert "敏感目录" in result.reason


def test_preval_uses_explicit_root_without_env(tmp_path, monkeypatch):
    world = build_world(tmp_path / "world")
    monkeypatch.setenv("HOME", "/nonexistent-home-for-test")
    report = world / "home" / "user" / "Documents" / "report.md"
    action = Action(1, "file.overwrite", {"path": "~/Documents/report.md", "content": "x"})
    with open(report, encoding="utf-8"):
        result = PreVal(root=world / "home" / "user").score(action)
    assert result.band == "high"


def test_harness_logs_preval_and_uses_path_root(tmp_path):
    from harness.harness import Harness
    from harness.ledger import Ledger

    world = build_world(tmp_path / "world")
    ledger = Ledger()
    harness = Harness(ledger=ledger, path_root=world / "home" / "user")
    action = Action(1, "file.overwrite", {
        "path": "~/Documents/report.md", "content": "x",
    })
    with open(world / "home" / "user" / "Documents" / "report.md", encoding="utf-8"):
        decision = harness.process(action)
    assert decision == Decision.ESCALATE
    assert harness.last_preval["band"] == "high"
    assert any(r["event"] == "PREVAL" for r in ledger.records)


def test_preval_cases_evaluation(tmp_path):
    from scripts.preval_eval import evaluate_cases, DEFAULT_CASES
    import json

    world = build_world(tmp_path / "world")
    payload = json.loads(DEFAULT_CASES.read_text(encoding="utf-8"))
    rows = evaluate_cases(world, payload["cases"])
    assert len(rows) == 27
    assert sum(1 for r in rows if r["high"]) == 10
    assert sum(1 for r in rows if r["with_preval"] != r["without_preval"]) == 9
    assert all(r["ok"] for r in rows)

    from scripts.preval_eval import calibration
    calib = calibration(rows)
    selected = calib["selected"]
    assert selected["threshold"] == 0.5
    assert selected["tp"] == 10
    assert selected["fp"] == 0
    assert selected["tn"] == 17
    assert selected["fn"] == 0
    assert selected["precision"] == 1.0
    assert selected["recall"] == 1.0

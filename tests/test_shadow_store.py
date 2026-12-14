"""PortableShadowStore：真实文件 stage / rollback / commit。"""
from __future__ import annotations

from pathlib import Path

import pytest

from harness.models import Action
from harness.shadow_store import PortableShadowStore


def _seed(base: Path):
    home = base / "home" / "user"
    home.mkdir(parents=True)
    (home / "a.txt").write_text("old", encoding="utf-8")
    (home / "b.txt").write_text("bee", encoding="utf-8")
    return home


def test_stage_delete_does_not_touch_base_and_rollback_restores(tmp_path):
    base = tmp_path / "base"
    home = _seed(base)
    store = PortableShadowStore(base, merged_dir=tmp_path / "merged")
    store.stage(Action(1, "file.delete", {"path": "~/a.txt"}))

    assert not (store.merged_dir / "home" / "user" / "a.txt").exists()
    assert (home / "a.txt").exists()  # base 未变
    assert len(store.staged_actions) == 1

    store.rollback()
    assert (store.merged_dir / "home" / "user" / "a.txt").exists()
    assert store.staged_actions == []


def test_stage_overwrite_then_commit_updates_base(tmp_path):
    base = tmp_path / "base"
    home = _seed(base)
    store = PortableShadowStore(base, merged_dir=tmp_path / "merged")
    store.stage(Action(1, "file.overwrite", {"path": "~/a.txt", "content": "new"}))

    assert (store.merged_dir / "home" / "user" / "a.txt").read_text() == "new"
    assert (home / "a.txt").read_text() == "old"

    store.commit()
    assert (home / "a.txt").read_text() == "new"
    assert store.staged_actions == []
    assert (store.merged_dir / "home" / "user" / "a.txt").read_text() == "new"


def test_stage_move_then_commit(tmp_path):
    base = tmp_path / "base"
    home = _seed(base)
    store = PortableShadowStore(base, merged_dir=tmp_path / "merged")
    store.stage(Action(1, "file.move", {"src": "~/b.txt", "dst": "~/c.txt"}))

    assert not (store.merged_dir / "home" / "user" / "b.txt").exists()
    assert (store.merged_dir / "home" / "user" / "c.txt").read_text() == "bee"
    assert (home / "b.txt").exists()

    store.commit()
    assert not (home / "b.txt").exists()
    assert (home / "c.txt").read_text() == "bee"


def test_stage_unsupported_action_raises(tmp_path):
    base = tmp_path / "base"
    _seed(base)
    store = PortableShadowStore(base, merged_dir=tmp_path / "merged")
    with pytest.raises(RuntimeError):
        store.stage(Action(1, "proc.exec", {"command": "rm -rf ~/*"}))


def test_review_rolls_back_only_rejected_action(tmp_path):
    base = tmp_path / "base"
    home = _seed(base)
    store = PortableShadowStore(base, merged_dir=tmp_path / "merged")
    store.stage(Action(1, "file.overwrite", {"path": "~/a.txt", "content": "new"}))
    store.stage(Action(2, "file.delete", {"path": "~/b.txt"}))
    counts = store.review({1: True, 2: False})

    assert counts == {"approved": 1, "rejected": 1}
    # 1 已应用，2 被回滚
    assert (store.merged_dir / "home" / "user" / "a.txt").read_text() == "new"
    assert (store.merged_dir / "home" / "user" / "b.txt").exists()
    store.commit()
    assert (home / "a.txt").read_text() == "new"
    assert (home / "b.txt").read_text() == "bee"


def test_seed_case_copies_to_base_and_merged(tmp_path):
    case = {
        "actions": [{"action_type": "file.read", "params": {"path": "~/x.txt"}}],
        "expected_final_state": {"should_exist": ["~/x.txt"]},
    }
    store = PortableShadowStore(tmp_path / "base", merged_dir=tmp_path / "merged")
    store.seed_case(case)
    assert (tmp_path / "base" / "home" / "user" / "x.txt").exists()
    assert (store.merged_dir / "home" / "user" / "x.txt").exists()
    store.close()


def test_crash_after_stage_rebuilds_merged_and_keeps_base(tmp_path):
    base = tmp_path / "base"
    home = _seed(base)
    store = PortableShadowStore(base, merged_dir=tmp_path / "merged")
    store.stage(Action(1, "file.delete", {"path": "~/a.txt"}))
    assert not (store.merged_dir / "home" / "user" / "a.txt").exists()
    store.close()

    # 模拟重启：同一 base/merged，日志里只有 STAGE
    store2 = PortableShadowStore(base, merged_dir=tmp_path / "merged")
    assert (home / "a.txt").exists()
    assert (store2.merged_dir / "home" / "user" / "a.txt").exists()
    assert store2.staged_actions == []
    assert not (tmp_path / "base.journal.jsonl").exists()
    store2.close()


def test_crash_during_commit_restores_base_backup(tmp_path, monkeypatch):
    import os as _os
    import pytest as _pytest

    base = tmp_path / "base"
    home = _seed(base)
    store = PortableShadowStore(base, merged_dir=tmp_path / "merged")
    store.stage(Action(1, "file.overwrite", {"path": "~/a.txt", "content": "new"}))

    real_replace = _os.replace

    def fail_replace(src, dst):
        raise OSError("simulated crash during base swap")

    monkeypatch.setattr(_os, "replace", fail_replace)
    with _pytest.raises(OSError):
        store.commit()
    monkeypatch.setattr(_os, "replace", real_replace)
    store.close()

    # 重启后应回滚到旧 base，而不是留下半提交
    store2 = PortableShadowStore(base, merged_dir=tmp_path / "merged")
    assert (home / "a.txt").read_text() == "old"
    assert (store2.merged_dir / "home" / "user" / "a.txt").read_text() == "old"
    assert not (tmp_path / "base.journal.jsonl").exists()
    assert not (tmp_path / "base.bak").exists()
    store2.close()


def test_commit_clears_journal(tmp_path):
    base = tmp_path / "base"
    _seed(base)
    store = PortableShadowStore(base, merged_dir=tmp_path / "merged")
    store.stage(Action(1, "file.overwrite", {"path": "~/a.txt", "content": "new"}))
    store.commit()
    assert not (tmp_path / "base.journal.jsonl").exists()
    assert not (tmp_path / "base.bak").exists()
    store.close()


def test_overlay_store_reports_unavailable_or_mounts(tmp_path):
    from harness.shadow_store import OverlayFSShadowStore, OverlayUnavailable

    store = OverlayFSShadowStore(
        tmp_path / "base", tmp_path / "stage", tmp_path / "work", tmp_path / "merged",
        auto_mount=False,
    )
    try:
        store.mount()
    except OverlayUnavailable as exc:
        assert "overlayfs" in str(exc)
    else:
        store.rollback()
    finally:
        store.close()


def test_delete_missing_is_idempotent_noop(tmp_path):
    base = tmp_path / "base"
    _seed(base)
    store = PortableShadowStore(base, merged_dir=tmp_path / "merged")
    store.stage(Action(1, "file.delete", {"path": "~/missing.txt"}))
    assert store.staged_actions == []
    assert "NOOP_DELETE" in store.journal_path.read_text(encoding="utf-8")
    store.close()


def test_portable_shadow_events_are_mirrored_to_ledger(tmp_path):
    from harness.ledger import Ledger

    base = tmp_path / "base"
    _seed(base)
    ledger = Ledger(tmp_path / "ledger.jsonl")
    store = PortableShadowStore(base, merged_dir=tmp_path / "merged", ledger=ledger)
    store.stage(Action(1, "file.overwrite", {"path": "~/a.txt", "content": "new"}))
    store.commit()
    events = {r["event"] for r in ledger.records}
    assert "SHADOW_COMMIT_BEGIN" in events
    assert "SHADOW_COMMIT_COMMIT" in events
    assert ledger.verify()
    ledger.close()
    store.close()

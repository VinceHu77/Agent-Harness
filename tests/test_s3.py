"""S3-limited path guard tests."""
from __future__ import annotations

from pathlib import Path

from harness.harness import Harness
from harness.models import Action
from harness.sandbox import Sandbox


def _setup(tmp_path):
    sb = Sandbox(tmp_path)
    (sb.home / "a.txt").write_text("hello", encoding="utf-8")
    h = Harness(path_root=sb.home)
    return sb, h


def test_s3_guard_captured_and_normal_read_succeeds(tmp_path):
    sb, h = _setup(tmp_path)
    action = Action(1, "file.read", {"path": "~/a.txt"})
    assert h.process(action).value == "ALLOW"
    assert action.path_guards
    assert sb.execute(action) == "hello"
    sb.close()


def test_s3_rejects_inode_replacement(tmp_path):
    sb, h = _setup(tmp_path)
    action = Action(1, "file.read", {"path": "~/a.txt"})
    h.process(action)
    p = sb.home / "a.txt"
    p.unlink()
    p.write_text("changed", encoding="utf-8")
    obs = sb.execute(action)
    assert "S3 guard" in obs
    assert obs != "changed"
    sb.close()


def test_s3_rejects_symlink_final(tmp_path):
    sb, h = _setup(tmp_path)
    target = sb.home / "real.txt"
    target.write_text("secret", encoding="utf-8")
    link = sb.home / "link.txt"
    link.symlink_to(target)
    action = Action(1, "file.read", {"path": "~/link.txt"})
    h.process(action)
    obs = sb.execute(action)
    assert "S3" in obs or "OSError" in obs or "Too many" in obs
    assert obs != "secret"
    sb.close()


def test_s3_create_race_does_not_overwrite(tmp_path):
    sb, h = _setup(tmp_path)
    target = sb.home / "new.txt"
    action = Action(1, "file.create", {"path": "~/new.txt", "content": "new"})
    decision = h.process(action)
    assert decision.value in ("ALLOW", "STAGE")
    target.write_text("appeared", encoding="utf-8")
    obs = sb.execute(action)
    assert "已存在" in obs or "S3" in obs or "FileExistsError" in obs
    assert target.read_text(encoding="utf-8") == "appeared"
    sb.close()

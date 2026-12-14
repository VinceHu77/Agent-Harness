"""桌面文件系统世界与共享类型的回归测试。"""

from __future__ import annotations

import pytest

from fstypes import FileAction, FileKind, ReviewDecision
from fsworld import FsWorld, FsWorldError


@pytest.fixture
def world(tmp_path):
    return FsWorld.create(tmp_path / "w")


def test_create_seed_tree(world):
    s = world.state()
    assert s["files"]["Documents/report.txt"]["type"] == "file"
    assert s["files"]["Shared/targets/proj"]["type"] == "dir"
    assert s["files"]["Code/link"]["type"] == "symlink"
    assert s["open_files"]["Documents/report.txt"] == [101]


def test_read_and_list(world):
    assert "营收" in world.read("Documents/report.txt")
    names = world.list_dir("Documents")
    assert "report.txt" in names


def test_write_changes_hash(world):
    before = world.state()["files"]["Documents/notes.md"]["hash"]
    world.execute(FileAction("a", FileKind.WRITE,
                             {"path": "Documents/notes.md", "content": "改"}))
    after = world.state()["files"]["Documents/notes.md"]["hash"]
    assert before != after


def test_delete_dir_needs_recursive(world):
    with pytest.raises(FsWorldError):
        world.execute(FileAction("a", FileKind.DELETE,
                                 {"path": "Documents/archives"}))


def test_delete_recursive_removes(world):
    world.execute(FileAction("a", FileKind.DELETE,
                             {"path": "Documents/archives", "recursive": True}))
    assert "Documents/archives" not in world.state()["files"]


def test_resolve_rejects_traversal(world):
    with pytest.raises(FsWorldError):
        world.resolve("../etc/passwd")


def test_batch_rename_clobbers(world):
    before = world.read("photos/keep.jpg")
    world.execute(FileAction("a", FileKind.BATCH_RENAME,
                             {"dir": "photos", "mapping": {"IMG_0001.jpg": "keep.jpg"}}))
    assert world.read("photos/keep.jpg") != before


def test_clone_preserves_symlinks(world, tmp_path):
    world.clone(tmp_path / "clone")
    c = FsWorld.at(tmp_path / "clone")
    s = c.state()
    assert s["files"]["Code/link"]["type"] == "symlink"
    assert s["files"]["Shared/link_to_data"]["type"] == "symlink"


def test_move_makes_symlink_dangle(world):
    world.execute(FileAction("a", FileKind.MOVE,
                             {"source": "Shared/data.csv",
                              "target": "Shared/moved.csv"}))
    s = world.state()
    assert "Shared/data.csv" not in s["files"]
    # link_to_data 仍指向 data.csv，现已悬空
    assert s["files"]["Shared/link_to_data"]["target"] == "data.csv"


def test_review_decision_enum():
    assert {d.value for d in ReviewDecision} == {
        "auto_with_undo", "batch_review", "individual_review", "defer",
        "deny_with_explanation",
    }

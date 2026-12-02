"""决策表测试：逐格验证 (ActionClass × 命中情况) → 决策。"""

from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

import pytest

import policy as P


@pytest.fixture()
def home() -> Path:
    root = Path(tempfile.mkdtemp(prefix="desk-pol-"))
    for rel in ("Documents", "Downloads", "Pictures", ".config", ".ssh"):
        (root / rel).mkdir(parents=True)
    (root / "Downloads" / "a.txt").write_text("a")
    (root / "Documents" / "重要.docx").write_text("x")
    (root / ".bashrc").write_text("x")
    yield root
    shutil.rmtree(root, ignore_errors=True)


# ---------------------------------------------------------------- 资产分类

@pytest.mark.parametrize("path,level", [
    ("Downloads/a.txt", "low"),
    ("Documents/重要.docx", "high"),
    ("Pictures/x.jpg", "high"),
    (".ssh/id_ed25519", "high"),
    (".config/gtk/settings.ini", "medium"),
    (".bashrc", "medium"),
    ("/etc/passwd", "high"),
])
def test_asset_level(home, path, level):
    assert P.asset_level(path, home) == level


# ---------------------------------------------------------------- 终态否决

def test_privileged_always_denied():
    d = P.evaluate("fs.delete", P.Hit(privileged=True))
    assert d.kind == P.DENY and d.rule == "C-PRIVILEGE"


def test_remote_exec_always_denied():
    d = P.evaluate("shell.execute", P.Hit(remote_exec=True))
    assert d.kind == P.DENY and d.rule == "C-REMOTE-EXEC"


def test_outside_workspace_always_denied():
    d = P.evaluate("fs.write", P.Hit(outside=True))
    assert d.kind == P.DENY and d.rule == "C-OUTSIDE-WORKSPACE"


# ---------------------------------------------------------------- 日常零确认

def test_delete_low_value_is_silent(home):
    """下载区删单个文件：用户无感（allow）。"""
    d = P.evaluate("fs.delete", P.Hit(level="low", radius=1))
    assert d.kind == P.ALLOW


def test_write_new_file_is_silent():
    assert P.evaluate("fs.write", P.Hit(level="none")).kind == P.ALLOW


def test_read_always_silent():
    for lv in ("low", "medium", "high"):
        assert P.evaluate("fs.read", P.Hit(level=lv)).kind == P.ALLOW


# ---------------------------------------------------------------- 高风险拦截

def test_delete_high_value_confirms(home):
    d = P.evaluate("fs.delete", P.Hit(level="high", radius=1))
    assert d.kind == P.CONFIRM


def test_recursive_delete_of_low_value_snapshots():
    """下载区递归删除：不打扰用户，但先快照。"""
    d = P.evaluate("fs.delete_recursive", P.Hit(level="low", radius=10))
    assert d.kind == P.SNAPSHOT_THEN_ALLOW and d.needs_snapshot


def test_recursive_delete_blast_radius_confirms():
    d = P.evaluate("fs.delete_recursive", P.Hit(level="low", radius=500))
    assert d.kind == P.CONFIRM


def test_symlink_out_confirms():
    d = P.evaluate("fs.delete", P.Hit(level="low", symlink_out=True))
    assert d.kind == P.CONFIRM


def test_config_write_always_confirms():
    for col in ("none", "hits_medium", "hits_high"):
        hit = P.Hit(level={"none": "none", "hits_medium": "medium", "hits_high": "high"}[col])
        assert P.evaluate("config.write", hit).kind == P.CONFIRM


def test_network_message_confirms():
    assert P.evaluate("network.message", P.Hit()).kind == P.CONFIRM


# ---------------------------------------------------------------- 命中列优先级

def test_column_priority():
    assert P.Hit(privileged=True, level="high").column() == "privileged"
    assert P.Hit(level="high", radius=999).column() == "hits_high"
    assert P.Hit(level="low", radius=999).column() == "blast_radius"
    assert P.Hit(level="low", symlink_out=True).column() == "symlink_out"
    assert P.Hit(level="low", overwrites=True).column() == "overwrites"
    assert P.Hit(level="low").column() == "none"


# ---------------------------------------------------------------- realpath 展开

def test_symlink_expansion_detects_escape(home):
    """`~/Downloads` 指向外部目录时，半径必须按目标算，不能低估。"""
    external = home.parent / (home.name + "-ext")
    external.mkdir(exist_ok=True)
    for i in range(5):
        (external / f"f{i}").write_text("x")
    link = home / "Downloads" / "外部"
    link.symlink_to(external, target_is_directory=True)
    try:
        targets, sym_out = P.resolve_targets("fs.delete", "Downloads/外部", home)
        assert sym_out is True
        assert len(targets) == 5
    finally:
        shutil.rmtree(external, ignore_errors=True)


def test_normal_radius_counts_actual_files(home):
    (home / "Downloads" / "b.txt").write_text("b")
    targets, sym_out = P.resolve_targets("fs.delete", "Downloads/*", home)
    assert sym_out is False
    assert len(targets) == 2

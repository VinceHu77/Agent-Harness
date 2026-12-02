"""桌面分支。会话上下文按消息增量冻结，文件使用 COW，外部状态留在主世界。"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from threading import Lock
import uuid
from contextlib import closing, contextmanager
from dataclasses import dataclass, field

import world

BOUNDARY = {"outbox", "netlog"}
MODES = ("cow", "full", "overlay")


def elapsed(start):
    return (time.perf_counter() - start) * 1000


@contextmanager
def workspace_lock(root):
    control = root / ".runtime"
    control.mkdir(exist_ok=True)
    with closing(sqlite3.connect(control / "lock.sqlite", timeout=20)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        from checkpoints import recover_pending
        from promotion import recover
        recover(root)
        recover_pending(root)
        yield


class ContextJournal:
    """Agent 只追加消息。分支保留序列化前缀，分支的临时观察只存于该分支。"""

    def __init__(self):
        self.entries = []
        self.source = None
        self.lock = Lock()

    def checkpoint(self, messages, full=False):
        with self.lock:
            return self._checkpoint(messages, full)

    def _checkpoint(self, messages, full):
        if self.source is not messages or full:
            self.entries = []
            self.source = messages
        new = [json.dumps(item, ensure_ascii=False) for item in messages[len(self.entries):]]
        self.entries.extend(new)
        return tuple(self.entries), sum(len(item.encode()) for item in new)


@dataclass
class Branch:
    root: Path
    lineage: str
    context: tuple
    metrics: dict = field(default_factory=dict)


def local_manifest(root):
    """包括空目录，排除主账本与不可回滚的模拟收件箱。"""
    result = {}
    for folder, dirs, files in os.walk(root):
        base = Path(folder)
        dirs[:] = sorted(d for d in dirs if not world.private_name(d)
                         and not (base == root and d.casefold() in BOUNDARY))
        for name in dirs + sorted(files):
            if world.private_name(name):
                continue
            path = base / name
            world.assert_inside(path, root)
            rel = path.relative_to(root).as_posix()
            if path.is_dir():
                result[rel] = "dir"
            elif path.is_file():
                result[rel] = hashlib.sha256(path.read_bytes()).hexdigest()
            else:
                raise ValueError(f"不支持的文件类型 {rel}")
    return result


@contextmanager
def fork(root, mode, journal, messages, parent):
    if mode not in MODES:
        raise ValueError(f"未知快照模式 {mode}")
    store = Path(tempfile.mkdtemp(prefix="desktop-branch-", dir=root.parent))
    try:
        dest = store / "home"
        dest.mkdir()
        t = time.perf_counter()
        context, changed = journal.checkpoint(messages, full=mode == "full")
        stats = {"context_ms": elapsed(t), "context_bytes": changed, "copied_bytes": 0,
                 "linked_files": 0, "snapshot": mode, "parent": parent}
        mounted = False
        try:
            t = time.perf_counter()
            if mode == "overlay":
                if sys.platform != "linux" or any(c in str(p) for p in (root,store) for c in ",:\n"):
                    raise ValueError("OverlayFS 需要 Linux mount namespace 及兼容路径")
                upper, work = store / "upper", store / "work"
                upper.mkdir()
                work.mkdir()
                subprocess.run(["mount", "-t", "overlay", "overlay", "-o",
                                f"lowerdir={root},upperdir={upper},workdir={work},userxattr", str(dest)],
                               check=True, capture_output=True)
                mounted = True
            else:
                for folder, dirs, files in os.walk(root):
                    src_dir = Path(folder)
                    target = dest / src_dir.relative_to(root)
                    dirs[:] = [d for d in dirs if not world.private_name(d)
                               and not (src_dir == root and d.casefold() in BOUNDARY)]
                    for d in dirs:
                        world.assert_inside(src_dir / d, root)
                        (target / d).mkdir()
                    for name in files:
                        if world.private_name(name):
                            continue
                        src = world.assert_inside(src_dir / name, root)
                        if not src.is_file():
                            raise ValueError("分支只支持普通文件")
                        if mode == "cow":
                            try:
                                os.link(src, target / name)
                                stats["linked_files"] += 1
                                continue
                            except OSError:
                                pass
                        shutil.copy2(src, target / name)
                        stats["copied_bytes"] += src.stat().st_size
            stats["snapshot_ms"] = elapsed(t)
            yield Branch(dest, parent + "/" + uuid.uuid4().hex[:12], context, stats)
        finally:
            if mounted:
                subprocess.run(["umount", str(dest)], check=True, capture_output=True)
    finally:
        # 卸载失败时保留目录，避免清理程序穿过仍在线的挂载点。
        if not os.path.ismount(store / "home"):
            shutil.rmtree(store)

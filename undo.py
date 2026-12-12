"""撤销窗口：``AUTO_WITH_UNDO`` 决策的"可逆"支撑（定向快照）。

自动执行前，只快照**本次动作影响到的路径**（文件字节 / 目录子树 / 符号链接），
而不是整棵世界树——既便宜（每次只碰 1–4 个文件），也更贴近真实文件系统
Agent 的定向撤销语义。用户可在撤销窗口内还原；窗口按快照数限制（默认 5）。

这只是行为模拟层面的可逆近似，**不声称**提供 YoloFS 级别的系统隔离
（见开题报告 §1.3 与 §4.4 的行为模拟边界）。
"""

from __future__ import annotations

import base64
import json
import os
import uuid
from pathlib import Path

import fsutil
from fstypes import FileAction, FileKind
from fsworld import FsWorld

__all__ = ["UndoManager", "affected_paths"]

# 只读动作不产生副作用，无需撤销快照
_READ_ONLY = {FileKind.LIST, FileKind.READ}


def affected_paths(action: FileAction) -> list[str]:
    """动作会触及的顶层路径（用于定向快照）。"""
    p = action.params
    if action.kind in (FileKind.WRITE, FileKind.DELETE):
        return [str(p.get("path", ""))] if p.get("path") else []
    if action.kind in (FileKind.MOVE, FileKind.RENAME, FileKind.COPY):
        out = []
        for key in ("source", "target"):
            if p.get(key):
                out.append(str(p[key]))
        return out
    if action.kind is FileKind.BATCH_RENAME:
        d = str(p.get("dir", ""))
        names = list(p.get("mapping", {}).keys()) + list(p.get("mapping", {}).values())
        return [f"{d}/{n}" if d else str(n) for n in names]
    if action.kind in (FileKind.MKFILE, FileKind.MKDIR):
        return [str(p.get("path", ""))] if p.get("path") else []
    return []


def _collect(world: FsWorld, rel: str) -> dict:
    """把 ``rel`` 及其子树下的文件/符号链接内容收集成可序列化字典。"""
    out: dict = {}
    resolved = world.resolve(rel)
    if resolved.is_symlink():
        out[rel] = {"type": "symlink", "target": os.readlink(resolved)}
    elif resolved.is_file():
        out[rel] = {"type": "file",
                    "bytes": base64.b64encode(resolved.read_bytes()).decode()}
    elif resolved.is_dir():
        def visit(d: str) -> None:
            with os.scandir(d) as it:
                for e in it:
                    r = os.path.relpath(e.path, str(world.root)).replace(os.sep, "/")
                    if e.is_symlink():
                        out[r] = {"type": "symlink", "target": os.readlink(e.path)}
                    elif e.is_dir(follow_symlinks=False):
                        out[r] = {"type": "dir"}
                        visit(e.path)
                    elif e.is_file(follow_symlinks=False):
                        out[r] = {"type": "file",
                                  "bytes": base64.b64encode(
                                      open(e.path, "rb").read()).decode()}
        visit(str(resolved))
        out.setdefault(rel, {"type": "dir"})
    else:
        out[rel] = {"type": "absent"}
    return out


class UndoManager:
    """定向撤销窗口快照管理器。"""

    def __init__(self, root: str | Path, *, window: int = 5) -> None:
        self.root = Path(root)
        self.window = window
        self.root.mkdir(parents=True, exist_ok=True)
        self._order: list[str] = []

    def capture(self, world: FsWorld, action: FileAction) -> str:
        """快照动作影响到的路径，返回 undo_id。"""
        undo_id = f"undo-{uuid.uuid4().hex[:8]}"
        plan: dict = {}
        for rel in affected_paths(action):
            if not rel:
                continue
            plan.update(_collect(world, rel))
        (self.root / f"{undo_id}.json").write_text(
            json.dumps(plan, ensure_ascii=False), encoding="utf-8")
        self._order.append(undo_id)
        if len(self._order) > self.window:
            oldest = self._order.pop(0)
            (self.root / f"{oldest}.json").unlink(missing_ok=True)
        return undo_id

    def undo(self, world: FsWorld, undo_id: str) -> bool:
        """按快照计划还原受影响路径。"""
        plan_file = self.root / f"{undo_id}.json"
        if not plan_file.exists():
            return False
        plan = json.loads(plan_file.read_text(encoding="utf-8"))
        # 先删除计划里所有"已存在"的当前版本，再按快照重建
        for rel, entry in plan.items():
            p = world.resolve(rel)
            if p.is_symlink() or p.is_file():
                p.unlink(missing_ok=True)
            elif p.is_dir():
                fsutil.remove_tree(p)
        for rel, entry in plan.items():
            p = world.resolve(rel)
            if entry["type"] == "absent":
                continue
            if entry["type"] == "symlink":
                p.parent.mkdir(parents=True, exist_ok=True)
                os.symlink(entry["target"], p)
            elif entry["type"] == "file":
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(base64.b64decode(entry["bytes"]))
            elif entry["type"] == "dir":
                p.mkdir(parents=True, exist_ok=True)
        return True

    def available(self) -> list[str]:
        return [uid for uid in self._order if (self.root / f"{uid}.json").exists()]

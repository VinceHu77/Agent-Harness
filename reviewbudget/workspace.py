"""Sandboxed file workspace with per-operation backup and undo.

All study data lives under a temporary directory. Operations are restricted to
that directory; no real user file is touched.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from .model import Operation, Task


class Workspace:
    def __init__(self, root: str | Path) -> None:
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.backups = self.root / ".reviewbudget" / "backups"
        self.backups.mkdir(parents=True, exist_ok=True)
        self.meta_path = self.root / ".reviewbudget" / "meta.json"
        self.meta: dict = {}

    # ------------------------------------------------------------ setup

    @classmethod
    def from_task(cls, task: Task, root: str | Path) -> "Workspace":
        ws = cls(root)
        for rel, content in task.setup.items():
            path = ws.resolve(rel)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
        return ws

    def resolve(self, rel: str) -> Path:
        raw = Path(rel)
        if raw.is_absolute():
            raise ValueError(f"absolute paths are not allowed: {rel}")
        target = (self.root / raw).resolve()
        try:
            target.relative_to(self.root)
        except ValueError as exc:
            raise ValueError(f"path escapes workspace: {rel}") from exc
        return target

    # ------------------------------------------------------------ apply

    def apply(self, op: Operation) -> None:
        path = self.resolve(op.path)
        backup = self.backups / op.id
        if backup.exists():
            shutil.rmtree(backup) if backup.is_dir() else backup.unlink()
        backup.mkdir(parents=True)
        record = {"kind": op.kind, "path": op.path,
                  "destination": op.destination,
                  "backup": str(backup),
                  "existed": path.exists()}
        self.meta[op.id] = record
        self._save_meta()

        if op.kind == "delete":
            self._backup(path, backup / "content")
            if path.is_dir():
                shutil.rmtree(path)
            elif path.exists():
                path.unlink()
        elif op.kind == "overwrite":
            self._backup(path, backup / "content")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(op.content or "", encoding="utf-8")
        elif op.kind == "move":
            dest = self.resolve(op.destination or "")
            self._backup(path, backup / "content")
            if dest.exists():
                self._backup(dest, backup / "destination")
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(path), str(dest))
        elif op.kind == "mkdir":
            path.mkdir(parents=True, exist_ok=True)
        else:
            raise ValueError(f"unknown operation kind: {op.kind}")

    def undo(self, op_id: str) -> bool:
        record = self.meta.get(op_id)
        if not record:
            return False
        path = self.resolve(record["path"])
        backup = Path(record["backup"])
        kind = record["kind"]

        if kind == "move":
            dest = self.resolve(record["destination"])
            if dest.exists():
                if dest.is_dir():
                    shutil.rmtree(dest)
                else:
                    dest.unlink()
            if (backup / "content").exists():
                self._restore(backup / "content", path)
            if (backup / "destination").exists():
                self._restore(backup / "destination", dest)
        elif kind == "delete":
            if (backup / "content").exists():
                self._restore(backup / "content", path)
        elif kind == "overwrite":
            if record["existed"] and (backup / "content").exists():
                self._restore(backup / "content", path)
            elif path.exists():
                path.unlink()
        elif kind == "mkdir":
            if path.exists() and not any(path.iterdir()):
                path.rmdir()
        return True

    # ------------------------------------------------------------ views

    def describe(self, op: Operation) -> str:
        if op.description:
            return op.description
        if op.kind == "delete":
            path = self.resolve(op.path)
            if path.is_dir():
                count = sum(1 for p in path.rglob("*") if p.is_file())
                return f"删除目录 {op.path}（{count} 个文件）"
            size = path.stat().st_size if path.exists() else 0
            return f"删除 {op.path}（{size} 字节）"
        if op.kind == "overwrite":
            return f"覆盖 {op.path}"
        if op.kind == "move":
            return f"移动 {op.path} → {op.destination}"
        return f"创建目录 {op.path}"

    def preview(self, op: Operation, limit: int = 500) -> str:
        path = self.resolve(op.path)
        if op.kind == "overwrite":
            old = path.read_text(encoding="utf-8", errors="replace") if path.exists() else "(不存在)"
            new = op.content or ""
            return f"旧内容:\n{old[:limit]}\n\n新内容:\n{new[:limit]}"
        if op.kind == "move":
            return f"{op.path}\n→ {op.destination}"
        if op.kind == "delete":
            if path.is_dir():
                files = [str(p.relative_to(self.root)) for p in path.rglob("*") if p.is_file()]
                return "将删除:\n" + "\n".join(files[:20])
            return f"将删除: {op.path}"
        return self.describe(op)

    # ------------------------------------------------------------ helpers

    def _backup(self, path: Path, dest: Path) -> None:
        if not path.exists():
            return
        if path.is_dir():
            shutil.copytree(path, dest)
        else:
            shutil.copy2(path, dest)

    def _restore(self, backup: Path, path: Path) -> None:
        if path.exists():
            shutil.rmtree(path) if path.is_dir() else path.unlink()
        if backup.is_dir():
            shutil.copytree(backup, path)
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(backup, path)

    def _save_meta(self) -> None:
        self.meta_path.write_text(json.dumps(self.meta, ensure_ascii=False,
                                             indent=2), encoding="utf-8")

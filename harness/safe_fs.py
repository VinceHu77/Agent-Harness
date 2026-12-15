"""S3-limited path guards.

The hard gate records a target snapshot; the execution layer verifies the same
object immediately before/after opening it.  This closes the check-to-open
window for fd-based operations.  Path-based delete/rename still have a residual
race and are handled separately.
"""
from __future__ import annotations

import os
import stat
from pathlib import Path

from .models import Action, PathGuard

__all__ = ["capture_action_guards", "guard_for", "stat_matches"]

_PATH_KEYS = ("path", "src", "dst")


def _guard_path(raw: str, root: Path) -> Path | None:
    text = str(raw or "").strip()
    if not text:
        return None
    if text in ("~", "~/"):
        candidate = root
    elif text.startswith("~/"):
        candidate = root / text[2:]
    elif text.startswith("/"):
        candidate = Path(text)
        if not candidate.is_relative_to(root):
            # Absolute paths outside the execution root (e.g. /etc in a
            # sandbox rootfs) are not guarded here; hard-gate rules still apply.
            return None
    else:
        candidate = root / text
    candidate = Path(os.path.normpath(str(candidate)))
    if not candidate.is_relative_to(root):
        return None
    return candidate


def _snapshot(raw: str, path: Path) -> PathGuard:
    parent = path.parent
    try:
        pst = os.lstat(parent)
        parent_exists, pdev, pino = True, pst.st_dev, pst.st_ino
    except OSError:
        parent_exists, pdev, pino = False, None, None
    try:
        st = os.lstat(path)
        return PathGuard(
            raw=raw, path=str(path), exists=True,
            dev=st.st_dev, ino=st.st_ino, mode=st.st_mode,
            size=st.st_size, mtime_ns=st.st_mtime_ns,
            is_symlink=stat.S_ISLNK(st.st_mode),
            parent_exists=parent_exists,
            parent_dev=pdev, parent_ino=pino,
        )
    except FileNotFoundError:
        return PathGuard(
            raw=raw, path=str(path), exists=False,
            parent_exists=parent_exists,
            parent_dev=pdev, parent_ino=pino,
        )


def capture_action_guards(action: Action, root: str | Path | None) -> list[PathGuard]:
    if root is None:
        return []
    root_path = Path(root).expanduser().resolve(strict=False)
    seen = set()
    guards: list[PathGuard] = []
    for key in _PATH_KEYS:
        raw = action.params.get(key)
        if not isinstance(raw, str) or not raw.strip():
            continue
        path = _guard_path(raw, root_path)
        if path is None or str(path) in seen:
            continue
        seen.add(str(path))
        guards.append(_snapshot(raw, path))
    return guards


def guard_for(action: Action, raw: str) -> PathGuard | None:
    for guard in action.path_guards:
        if guard.raw == raw:
            return guard
    return None


def stat_matches(st: os.stat_result, guard: PathGuard) -> tuple[bool, str]:
    """Compare an lstat/fstat result with a guard."""
    if not guard.exists:
        return False, "guard 记录目标不存在，但实际目标存在"
    if st.st_dev != guard.dev or st.st_ino != guard.ino:
        return False, "inode/设备已变化"
    if stat.S_IFMT(st.st_mode) != stat.S_IFMT(guard.mode or 0):
        return False, "文件类型已变化"
    if st.st_size != guard.size or st.st_mtime_ns != guard.mtime_ns:
        return False, "文件大小或修改时间已变化"
    if stat.S_ISLNK(st.st_mode) != bool(guard.is_symlink):
        return False, "symlink 状态已变化"
    return True, ""

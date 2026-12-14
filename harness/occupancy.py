"""进程占用感知：扫描 /proc/*/fd，判断文件是否被进程打开。"""
from __future__ import annotations

import os
from pathlib import Path

__all__ = ["is_open"]


def is_open(path: str | Path, *, max_processes: int = 512) -> bool:
    """返回 path 是否被任一可读进程打开；无权限的进程会被跳过。"""
    try:
        target = str(Path(path).expanduser().resolve())
    except OSError:
        return False
    try:
        pids = [p for p in os.listdir("/proc") if p.isdigit()]
    except OSError:
        return False
    for pid in pids[:max_processes]:
        fd_dir = f"/proc/{pid}/fd"
        try:
            fds = os.listdir(fd_dir)
        except OSError:
            continue
        for fd in fds:
            try:
                link = os.readlink(f"{fd_dir}/{fd}")
            except OSError:
                continue
            if link == target:
                return True
    return False

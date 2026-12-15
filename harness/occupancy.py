"""进程占用感知：默认扫描 /proc/*/fd；可选 lsof 后端。

后端选择：
  - 默认 ``proc``：纯 Python 扫描 /proc，不依赖外部工具；
  - ``lsof``：调用系统 lsof，覆盖部分 /proc 扫描看不到的进程；
  - 也可用环境变量 ``HARNESS_OCCUPANCY_BACKEND=lsof`` 切换。
lsof 不可用或失败时回退到 /proc。
"""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

__all__ = ["is_open", "proc_is_open", "lsof_is_open"]


def _proc_is_open(target: str, max_processes: int = 512) -> bool:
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


def lsof_is_open(path: str | Path, *, timeout: float = 3.0) -> bool | None:
    """用 lsof 检查文件是否被打开；工具不可用/失败时返回 None。"""
    if shutil.which("lsof") is None:
        return None
    try:
        target = str(Path(path).expanduser().resolve())
    except OSError:
        return None
    try:
        proc = subprocess.run(
            ["lsof", "-F", "n", "--", target],
            capture_output=True, text=True, timeout=timeout,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode not in (0, 1):
        return None
    return any(line.strip() == f"n{target}" for line in proc.stdout.splitlines())


def proc_is_open(path: str | Path, *, max_processes: int = 512) -> bool:
    try:
        target = str(Path(path).expanduser().resolve())
    except OSError:
        return False
    return _proc_is_open(target, max_processes=max_processes)


def is_open(path: str | Path, *, max_processes: int = 512,
            backend: str | None = None) -> bool:
    """返回 path 是否被任一可读进程打开。

    ``backend`` 可为 ``"proc"``（默认）或 ``"lsof"``；未指定时读取
    HARNESS_OCCUPANCY_BACKEND。lsof 不可用/失败时回退到 /proc。
    """
    chosen = (backend or os.environ.get("HARNESS_OCCUPANCY_BACKEND", "proc")).lower()
    try:
        target = str(Path(path).expanduser().resolve())
    except OSError:
        return False
    if chosen == "lsof":
        result = lsof_is_open(target)
        if result is not None:
            return result
    return _proc_is_open(target, max_processes=max_processes)

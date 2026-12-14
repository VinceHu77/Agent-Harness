"""在 Landlock 受限的子进程中执行一个函数。

父进程（Harness/Agent）保持不受限；子进程只能写 ``write_paths`` 下的路径。
用 fork + pipe 返回 JSON 结果，避免把 Landlock 的不可逆限制施加到主进程。
"""
from __future__ import annotations

import json
import os
import select
import signal
from pathlib import Path
from typing import Callable

from .landlock import LandlockError, is_supported, restrict
from .seccomp import install_default_deny

__all__ = ["ConfinedError", "run_confined"]


class ConfinedError(RuntimeError):
    pass


def run_confined(
    func: Callable[[], object],
    write_paths: list[str | Path],
    *,
    timeout: float = 10.0,
) -> object:
    """fork 子进程 → Landlock 限制 → 执行 func() → 返回 JSON 结果。"""
    if not is_supported():
        raise ConfinedError("当前内核不支持 Landlock")

    read_fd, write_fd = os.pipe()
    pid = os.fork()
    if pid == 0:  # 子进程
        os.close(read_fd)
        payload: dict
        try:
            abi = restrict(write_paths)
            install_default_deny()
            result = func()
            payload = {"ok": True, "abi": abi, "result": result}
        except BaseException as exc:  # noqa: BLE001 - 需要把错误传回父进程
            payload = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        try:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            os.write(write_fd, data)
        finally:
            try:
                os.close(write_fd)
            except OSError:
                pass
            os._exit(0)

    # 父进程
    os.close(write_fd)
    chunks = []
    timed_out = False
    try:
        while True:
            ready, _, _ = select.select([read_fd], [], [], timeout)
            if not ready:
                timed_out = True
                break
            chunk = os.read(read_fd, 65536)
            if not chunk:
                break
            chunks.append(chunk)
            if sum(len(c) for c in chunks) > 8 * 1024 * 1024:
                break
    finally:
        os.close(read_fd)
        if timed_out:
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        _, status = os.waitpid(pid, 0)

    if timed_out:
        raise ConfinedError(f"受限执行超时（{timeout}s）")
    if not chunks:
        raise ConfinedError(f"受限执行子进程没有返回结果（status={status}）")
    try:
        payload = json.loads(b"".join(chunks).decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ConfinedError(f"受限执行返回无效 JSON: {exc}") from exc
    if not payload.get("ok"):
        error = payload.get("error", "unknown")
        if error.startswith("LandlockError"):
            raise ConfinedError(error) from LandlockError(error)
        raise ConfinedError(error)
    return payload.get("result")

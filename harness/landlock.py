"""Landlock 最小封装（Linux ≥ 5.13，ABI 1–8）。

用途：给受控执行子进程加内核级“只能写指定目录”的下界。
当前只处理文件系统写类权限；读/执行不限制，避免破坏 Python 运行时。

注意：``restrict()`` 是不可逆的，只能对即将执行动作的子进程调用，
绝不能在 Harness 主进程里调用。
"""
from __future__ import annotations

import ctypes
import os
import platform
from pathlib import Path

__all__ = ["LandlockError", "abi_version", "is_supported", "restrict"]

_NR_LANDLOCK_CREATE_RULESET = 444
_NR_LANDLOCK_ADD_RULE = 445
_NR_LANDLOCK_RESTRICT_SELF = 446

_CREATE_RULESET_VERSION = 1
_RULE_PATH_BENEATH = 1
_PR_SET_NO_NEW_PRIVS = 38

# landlock_access_fs
_EXECUTE = 1 << 0
_WRITE_FILE = 1 << 1
_READ_FILE = 1 << 2
_READ_DIR = 1 << 3
_REMOVE_DIR = 1 << 4
_REMOVE_FILE = 1 << 5
_MAKE_CHAR = 1 << 6
_MAKE_DIR = 1 << 7
_MAKE_REG = 1 << 8
_MAKE_SOCK = 1 << 9
_MAKE_FIFO = 1 << 10
_MAKE_BLOCK = 1 << 11
_MAKE_SYM = 1 << 12
_REFER = 1 << 13
_TRUNCATE = 1 << 14


class LandlockError(RuntimeError):
    pass


def _libc():
    return ctypes.CDLL(None, use_errno=True)


def _syscall(number: int, *args):
    libc = _libc()
    result = libc.syscall(number, *args)
    if result < 0:
        errno = ctypes.get_errno()
        raise LandlockError(f"syscall {number} 失败: {os.strerror(errno)} (errno={errno})")
    return result


def abi_version() -> int:
    """返回 Landlock ABI 版本；0 表示不支持。"""
    if platform.system() != "Linux":
        return 0
    try:
        libc = _libc()
        result = libc.syscall(_NR_LANDLOCK_CREATE_RULESET, None, 0, _CREATE_RULESET_VERSION)
    except Exception:
        return 0
    return int(result) if result > 0 else 0


def is_supported() -> bool:
    return abi_version() > 0


def _write_access(abi: int) -> int:
    access = (
        _WRITE_FILE | _REMOVE_DIR | _REMOVE_FILE
        | _MAKE_CHAR | _MAKE_DIR | _MAKE_REG | _MAKE_SOCK
        | _MAKE_FIFO | _MAKE_BLOCK | _MAKE_SYM
    )
    if abi >= 2:
        access |= _REFER
    if abi >= 3:
        access |= _TRUNCATE
    return access


class _PathBeneath(ctypes.Structure):
    _pack_ = 1
    _layout_ = "ms"  # 与内核 12 字节布局一致；显式声明避免 Python 3.14 警告
    _fields_ = [
        ("allowed_access", ctypes.c_uint64),
        ("parent_fd", ctypes.c_int32),
    ]


def restrict(write_paths: list[str | Path], *, abi: int | None = None) -> int:
    """限制当前进程：只允许在 write_paths 下产生写类副作用。

    返回 ABI 版本。调用前会自动设置 PR_SET_NO_NEW_PRIVS。
    该函数不可逆，且会限制调用进程本身；只在 fork 出来的执行子进程里调用。
    """
    version = abi if abi is not None else abi_version()
    if version <= 0:
        raise LandlockError("当前内核不支持 Landlock")

    access = _write_access(version)
    ruleset_attr = ctypes.c_uint64(access)
    ruleset_fd = _syscall(
        _NR_LANDLOCK_CREATE_RULESET,
        ctypes.byref(ruleset_attr),
        ctypes.sizeof(ruleset_attr),
        0,
    )

    try:
        for raw in write_paths:
            path = Path(raw).expanduser().resolve()
            if not path.exists():
                raise LandlockError(f"允许写入的路径不存在: {path}")
            if not path.is_dir():
                raise LandlockError(f"允许写入的路径必须是目录: {path}")
            parent_fd = os.open(str(path), os.O_PATH | os.O_CLOEXEC)
            try:
                rule = _PathBeneath(allowed_access=access, parent_fd=parent_fd)
                _syscall(
                    _NR_LANDLOCK_ADD_RULE,
                    ruleset_fd,
                    _RULE_PATH_BENEATH,
                    ctypes.byref(rule),
                    0,
                )
            finally:
                os.close(parent_fd)

        libc = _libc()
        if libc.prctl(_PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) != 0:
            errno = ctypes.get_errno()
            raise LandlockError(f"prctl(PR_SET_NO_NEW_PRIVS) 失败: {os.strerror(errno)}")
        _syscall(_NR_LANDLOCK_RESTRICT_SELF, ruleset_fd, 0)
    finally:
        os.close(ruleset_fd)
    return version

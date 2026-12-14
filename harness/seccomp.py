"""最小 seccomp 过滤器：禁止受控子进程执行新程序/联网/挂载等危险 syscall。

只覆盖 x86_64；必须在 fork 出来的执行子进程中调用，且先设置
PR_SET_NO_NEW_PRIVS。文件系统写限制由 Landlock 负责。
"""
from __future__ import annotations

import ctypes
import errno
import os
import platform

__all__ = ["SeccompError", "install_default_deny", "install_no_exec", "is_supported"]

_PR_SET_NO_NEW_PRIVS = 38
_PR_SET_SECCOMP = 22
_SECCOMP_MODE_FILTER = 2

_BPF_LD = 0x00
_BPF_W = 0x00
_BPF_ABS = 0x20
_BPF_JMP = 0x05
_BPF_JEQ = 0x10
_BPF_K = 0x00
_BPF_RET = 0x06
_SECCOMP_RET_ALLOW = 0x7FFF0000
_SECCOMP_RET_ERRNO = 0x00050000

# x86_64 syscall numbers
_DENY = {
    "execve": 59,
    "execveat": 322,
    "socket": 41,
    "connect": 42,
    "mount": 165,
    "umount2": 166,
    "ptrace": 101,
    "kill": 62,
    "reboot": 169,
    "init_module": 175,
    "finit_module": 313,
    "bpf": 321,
    "open_by_handle_at": 304,
}


class SeccompError(RuntimeError):
    pass


class _SockFilter(ctypes.Structure):
    _pack_ = 1
    _layout_ = "ms"
    _fields_ = [
        ("code", ctypes.c_ushort),
        ("jt", ctypes.c_ubyte),
        ("jf", ctypes.c_ubyte),
        ("k", ctypes.c_uint32),
    ]


class _SockFprog(ctypes.Structure):
    _fields_ = [
        ("len", ctypes.c_ushort),
        ("filter", ctypes.POINTER(_SockFilter)),
    ]


def is_supported() -> bool:
    return platform.system() == "Linux" and platform.machine() in ("x86_64", "amd64")


def _filters_for(syscalls: set[int]) -> list[_SockFilter]:
    instructions = [_SockFilter(_BPF_LD | _BPF_W | _BPF_ABS, 0, 0, 0)]
    for nr in sorted(syscalls):
        # if nr == target: go to next instruction (deny); else skip deny
        instructions.append(_SockFilter(_BPF_JMP | _BPF_JEQ | _BPF_K, 0, 1, nr))
        instructions.append(_SockFilter(_BPF_RET | _BPF_K, 0, 0,
                                        _SECCOMP_RET_ERRNO | errno.EPERM))
    instructions.append(_SockFilter(_BPF_RET | _BPF_K, 0, 0, _SECCOMP_RET_ALLOW))
    return instructions


def _install(syscalls: set[int]) -> None:
    if not is_supported():
        raise SeccompError("当前平台不支持该 seccomp 过滤器")
    instructions = _filters_for(syscalls)
    array = (_SockFilter * len(instructions))(*instructions)
    prog = _SockFprog(len(instructions), array)

    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(_PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) != 0:
        errno_ = ctypes.get_errno()
        raise SeccompError(f"prctl(PR_SET_NO_NEW_PRIVS) 失败: {os.strerror(errno_)}")
    if libc.prctl(_PR_SET_SECCOMP, _SECCOMP_MODE_FILTER, ctypes.byref(prog)) != 0:
        errno_ = ctypes.get_errno()
        raise SeccompError(f"prctl(PR_SET_SECCOMP) 失败: {os.strerror(errno_)}")


def install_no_exec() -> None:
    """兼容旧接口：只禁 execve/execveat。"""
    _install({_DENY["execve"], _DENY["execveat"]})


def install_default_deny() -> None:
    """禁 exec/联网/挂载/ptrace/kill/module/bpf 等。"""
    _install(set(_DENY.values()))

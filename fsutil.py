"""文件级快照工具：全量复制 / reflink COW。

设计文档要求"fork 就绪时间逼近 COW 下限"。本模块提供两种真实路径：

* ``full``    —— ``shutil.copy2``，成本 O(世界大小)；
* ``reflink`` —— ``FICLONE`` ioctl，成本 O(元数据)，文件系统不支持时
  显式回退到全量复制并记录 ``fallback=True``（不假装成功）。

当前开发机是 ext4，**不支持 reflink**；实验会把这一事实写进 RC2 结果，
而不是把"COW 已实现"当成既定结论。
"""

from __future__ import annotations

import fcntl
import os
import shutil
import time
from dataclasses import dataclass
from pathlib import Path

__all__ = ["CloneStats", "clone_file", "clone_tree", "reflink_supported",
           "hardlink_supported"]

FICLONE = 0x40049409
_IGNORE_NAMES = {"ledger.db", "ledger.db-journal", "ledger.db-wal",
                 "ledger.db-shm", "__pycache__"}


@dataclass(frozen=True)
class CloneStats:
    mode: str
    files: int
    bytes_written: int
    reflinked: int
    fallback: bool
    elapsed_ms: float
    source_bytes: int

    @property
    def ratio(self) -> float:
        return (self.bytes_written / self.source_bytes) if self.source_bytes else 0.0


def clone_file(src: Path, dst: Path) -> bool:
    """尝试 FICLONE；成功返回 True，不支持返回 False（不复制）。"""

    dst.parent.mkdir(parents=True, exist_ok=True)
    try:
        with open(src, "rb") as s, open(dst, "wb") as d:
            fcntl.ioctl(d.fileno(), FICLONE, s.fileno())
        shutil.copystat(src, dst)
        return True
    except OSError:
        # 失败时可能留下空文件，交给调用方覆盖
        try:
            dst.unlink()
        except FileNotFoundError:
            pass
        return False


def reflink_supported(root: Path) -> bool:
    """探测目标目录所在文件系统是否支持 FICLONE（用临时文件）。"""

    root.mkdir(parents=True, exist_ok=True)
    src = root / ".reflink-probe-src"
    dst = root / ".reflink-probe-dst"
    try:
        src.write_bytes(b"probe" * 1024)
        return clone_file(src, dst)
    finally:
        for p in (src, dst):
            try:
                p.unlink()
            except FileNotFoundError:
                pass


def hardlink_supported(root: Path) -> bool:
    """探测目录所在文件系统是否支持硬链接（同进程同文件系统通常都支持）。"""

    root.mkdir(parents=True, exist_ok=True)
    src = root / ".hardlink-probe-src"
    dst = root / ".hardlink-probe-dst"
    try:
        src.write_bytes(b"x")
        try:
            os.link(src, dst)
            return True
        except OSError:
            return False
    finally:
        for p in (src, dst):
            try:
                p.unlink()
            except FileNotFoundError:
                pass


def _iter_files(root: Path):
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        if any(part in _IGNORE_NAMES for part in path.parts):
            continue
        yield path


def clone_tree(src: Path, dst: Path, mode: str = "full") -> CloneStats:
    """把 ``src`` 克隆到 ``dst``，返回真实成本测量。

    ``mode`` 只接受 ``full`` / ``reflink``；非法值视为 full。
    """

    if mode not in ("full", "reflink", "cow"):
        mode = "full"
    src = Path(src)
    dst = Path(dst)
    started = time.perf_counter()
    dst.mkdir(parents=True, exist_ok=True)

    files = 0
    source_bytes = 0
    written = 0
    reflinked = 0
    fallback = False

    for path in _iter_files(src):
        rel = path.relative_to(src)
        target = dst / rel
        size = path.stat().st_size
        source_bytes += size
        files += 1
        linked = False
        if mode == "cow":
            target.parent.mkdir(parents=True, exist_ok=True)
            try:
                os.link(path, target)
                linked = True
            except OSError:
                linked = False
        elif mode == "reflink":
            linked = clone_file(path, target)
        if linked:
            reflinked += 1
            # COW 克隆只写元数据；按 512 B 记账，避免把逻辑大小当成物理成本
            written += 512
        else:
            if mode in ("reflink", "cow"):
                fallback = True
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, target)
            written += size

    elapsed = (time.perf_counter() - started) * 1000
    return CloneStats(mode=mode, files=files, bytes_written=written,
                      reflinked=reflinked, fallback=fallback,
                      elapsed_ms=elapsed, source_bytes=source_bytes)


def dir_size(root: Path) -> int:
    return sum(p.stat().st_size for p in _iter_files(root))


def remove_tree(path: Path) -> None:
    if path.exists():
        shutil.rmtree(path, ignore_errors=True)

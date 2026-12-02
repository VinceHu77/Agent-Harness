"""文件快照原语。优先创建硬链接，跨卷或文件系统不支持时回退到复制。

修改共享文件须通过 write_cow 创建临时文件并原子替换目标。
"""
from __future__ import annotations

import os
import shutil
import time
import uuid
from dataclasses import dataclass
from pathlib import Path


def _link_or_copy(src: str, dst: str) -> str:
    try:
        os.link(src, dst)          # NTFS / ext4 都支持，几乎零成本
        return "link"
    except OSError:
        try:
            shutil.copy2(src, dst)  # exFAT、跨卷、权限不足时退化成拷贝
            return "copy"
        except OSError:
            return "skip"           # 被占用的文件（锁、临时文件）直接跳过


def write_cow(path: str | Path, content: str, *, mode: str = "replace") -> None:
    """写时复制：先写临时文件，再原子替换，从而不触碰被硬链接的原始版本。"""
    p = Path(path)
    if mode not in {"replace", "append", "append_line"}:
        raise ValueError("未知的写入模式")
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f".{p.name}.{uuid.uuid4().hex}.tmp")
    try:
        if mode != "replace":
            with tmp.open("wb") as dest:
                if p.exists():
                    with p.open("rb") as src:
                        shutil.copyfileobj(src, dest)
                        if mode == "append_line" and src.tell() and content and not content.startswith(("\n", "\r")):
                            src.seek(-1, os.SEEK_END)
                            if src.read(1) not in (b"\n", b"\r"):
                                dest.write(b"\n")
                dest.write(content.encode("utf-8"))
        else:
            tmp.write_text(content, encoding="utf-8")
        os.replace(tmp, p)
    finally:
        tmp.unlink(missing_ok=True)


@dataclass
class ForkResult:
    path: Path
    cost_ms: float
    mode: str


class DirSnapshotter:
    """目录级快照：fork 一份硬链接树，测出的 cost_ms 直接喂给 CostModel。"""

    def __init__(self, root: str | Path, keep: bool = True) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.keep = keep
        self.created: list[Path] = []

    def fork(self, name: str | None = None) -> ForkResult:
        name = name or f"br_{uuid.uuid4().hex[:8]}"
        dst = self.root / name
        t0 = time.perf_counter()
        mode = "link"
        for src_dir, dirs, files in os.walk(self.root):
            rel = Path(src_dir).relative_to(self.root)
            if rel.parts and rel.parts[0] == name:      # 别把自己复制进去
                continue
            (dst / rel).mkdir(parents=True, exist_ok=True)
            for f in files:
                m = _link_or_copy(str(Path(src_dir) / f), str(dst / rel / f))
                mode = "copy" if m == "copy" else mode
        cost_ms = (time.perf_counter() - t0) * 1000
        self.created.append(dst)
        return ForkResult(dst, cost_ms, mode)

    def release(self, path: str | Path) -> None:
        if self.keep:
            return
        shutil.rmtree(path, ignore_errors=True)


def measure_fork_cost(src: str | Path, repeats: int = 5) -> dict:
    """给 CostModel 填真值用：测一次你机器上的 fork 成本（毫秒）。"""
    snap = DirSnapshotter(Path(src).parent, keep=False)
    ts, modes = [], set()
    for _ in range(repeats):
        r = snap.fork()
        ts.append(r.cost_ms)
        modes.add(r.mode)
        snap.release(r.path)
    ts.sort()
    return {"median_ms": ts[len(ts) // 2], "min_ms": ts[0], "max_ms": ts[-1], "modes": sorted(modes)}

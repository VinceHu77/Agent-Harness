#!/usr/bin/env python3
"""HostExecutor 演示：把临时目录当作“宿主 home”，在 Landlock 子进程中执行。"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from harness.host_executor import HostExecutor
from harness.models import Action


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="host-demo-") as tmp:
        root = Path(tmp)
        (root / "Downloads").mkdir()
        (root / "Downloads" / "cache.tmp").write_text("x", encoding="utf-8")
        (root / "Documents").mkdir()
        (root / "Documents" / "keep.txt").write_text("keep", encoding="utf-8")

        with HostExecutor(root, confined=True) as host:
            print(host.execute(Action(1, "dir.list", {"path": "~"})))
            print(host.execute(Action(2, "file.delete", {"path": "~/Downloads/cache.tmp"})))
            print(host.execute(Action(3, "dir.list", {"path": "~/Downloads"})))
        print("keep:", (root / "Documents" / "keep.txt").exists())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

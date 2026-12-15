#!/usr/bin/env python3
"""演示 .world：Sandbox 路径映射 + PreVal 能读到真实文件状态。"""
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

WORLD = ROOT / ".world"


def main() -> int:
    if not (WORLD / ".world-marker").exists():
        print("请先运行: python3 scripts/build_world.py --force", file=sys.stderr)
        return 2

    from harness.harness import Harness
    from harness.models import Action
    from harness.preval import PreVal
    from harness.sandbox import Sandbox

    report = WORLD / "home" / "user" / "Documents" / "report.md"
    with open(report, encoding="utf-8") as handle:
        action = Action(1, "file.overwrite", {
            "path": "~/Documents/report.md",
            "content": "# updated\n",
        })
        result = PreVal(root=WORLD / "home" / "user").score(action)
        decision = Harness(path_root=WORLD / "home" / "user").process(action)
        print("[report.md / open]")
        print(f"  preval: {result.score:.3f} ({result.band}) {result.reason}")
        print(f"  harness: {decision.value}")

    large = Action(2, "file.overwrite", {
        "path": "~/Documents/large.iso",
        "content": "x",
    })
    result = PreVal(root=WORLD / "home" / "user").score(large)
    print("[large.iso / 200MB sparse]")
    print(f"  preval: {result.score:.3f} ({result.band}) {result.reason}")

    with Sandbox(root=WORLD) as sandbox:
        print("[world rootfs]")
        print("  ~/Downloads ->", sandbox.resolve("~/Downloads"))
        print("  /etc/hosts ->", sandbox.resolve("/etc/hosts"))
        print(" ", sandbox.execute(Action(3, "file.read", {"path": "/etc/hosts"})).strip())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

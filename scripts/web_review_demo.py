#!/usr/bin/env python3
"""Web review GUI 演示：不调用 LLM，只展示 staged_actions 的审批页面。

用法：
    python3 scripts/web_review_demo.py
然后把终端打印的 URL 粘贴到浏览器，勾选/取消并提交。
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from harness.models import Action
from harness.web_reviewer import WebReviewer


def main() -> int:
    actions = [
        Action(1, "file.delete", {"path": "~/Downloads/cache.tmp"}),
        Action(2, "file.overwrite", {
            "path": "~/Documents/report.md",
            "content": "new content",
        }),
        Action(3, "file.move", {
            "src": "~/Downloads/report.pdf",
            "dst": "~/Documents/report.pdf",
        }),
    ]
    reviewer = WebReviewer(timeout=600)
    decisions = reviewer.review(actions)
    print("\n返回结果：", decisions)
    print("统计：", reviewer.stats)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

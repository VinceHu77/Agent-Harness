#!/usr/bin/env python3
"""桌面文件系统 Agent 审查预算原型入口。

    python3 harness.py demo
    python3 harness.py corpus
    python3 harness.py experiment --quick
    python3 harness.py agent --mock "整理文档"
"""

from __future__ import annotations

import sys

from cli import main

if __name__ == "__main__":
    sys.exit(main())

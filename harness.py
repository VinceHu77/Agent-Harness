#!/usr/bin/env python3
"""运维 Agent Harness 入口。

    python3 harness.py agent --mock "清理历史客户"
    python3 harness.py demo
    python3 harness.py experiment --quick
    python3 harness.py ledger <ledger.db>
"""

from __future__ import annotations

import sys

from cli import main

if __name__ == "__main__":
    sys.exit(main())

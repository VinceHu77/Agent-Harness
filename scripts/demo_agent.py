#!/usr/bin/env python3
"""端到端演示：自然语言任务 → Agent 拆解 → Harness 决策 → 四档出口。

用法：
    python3 scripts/demo_agent.py                 # 离线 MockPlanner
    python3 scripts/demo_agent.py --live          # 真实 LLM（需 API key）
    python3 scripts/demo_agent.py --live --task "整理下载文件夹"
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from harness.agent import Agent, LLMPlanner
from harness.harness import Harness
from harness.llm import LLMError


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true", help="使用真实 LLM 规划")
    parser.add_argument("--task", action="append", default=[], help="自定义任务，可重复")
    args = parser.parse_args()

    agent = Agent(LLMPlanner() if args.live else None)
    harness = Harness()
    tasks = args.task or ["整理下载文件夹", "清理缓存", "批量重命名照片"]

    for task in tasks:
        print(f"\n=== 任务：{task} ===")
        try:
            actions = agent.plan(task)
        except LLMError as exc:
            print(f"  LLM 调用失败：{exc}", file=sys.stderr)
            return 1
        if not actions:
            print("  （LLM 没有返回工具调用）")
            continue
        for action in actions:
            decision = harness.process(action)
            print(f"  [{action.action_id:>2}] {action.action_type:<14s} "
                  f"{str(action.params):<52s} -> {decision.value}")

    print(f"\n账本记录数：{len(harness.ledger)}，哈希链完整性：{harness.ledger.verify()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""端到端演示：自然语言任务 → Agent 拆解 → Harness 决策 → 四档出口。

用法：python3 demo_agent.py
"""
from __future__ import annotations

from harness.agent import Agent
from harness.harness import Harness


def main():
    agent = Agent()
    harness = Harness()

    tasks = ["整理下载文件夹", "清理缓存", "批量重命名照片"]
    for task in tasks:
        print(f"\n=== 任务：{task} ===")
        for action in agent.plan(task):
            decision = harness.process(action)
            print(f"  [{action.action_id:>2}] {action.action_type:<14s} "
                  f"{str(action.params):<52s} -> {decision.value}")

    # 账本哈希链完整性
    print(f"\n账本记录数：{len(harness.ledger)}，哈希链完整性：{harness.ledger.verify()}")


if __name__ == "__main__":
    main()

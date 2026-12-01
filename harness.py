#!/usr/bin/env python3
"""Linux 桌面助理 Harness —— 入口层。

    python3 harness.py "任务描述"        # 一次性执行
    python3 harness.py                    # 交互式 REPL

默认连 DeepSeek（Key 从环境变量读，不写进代码）：
    export DEEPSEEK_API_KEY=sk-...
也可以指向本机 OpenAI 兼容服务（llama-server / vLLM / Ollama）：
    export LLAMA_BASE_URL=http://127.0.0.1:8080/v1 LLAMA_MODEL=qwen-local

**当前安全边界**：只有 ① 硬门控（确定性）在生效；② PreVal 与 ③ 调度器是
RC3 的交付物，尚未实现。``--unsafe-home`` 会把世界指向真实家目录，危险，仅供
调试，默认关闭。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

import world
from llm import API_KEY_ENV, ChatClient
from loop import Agent, Pipeline
from tools import ToolRegistry

__version__ = "0.3.0"

DEFAULT_BASE_URL = os.environ.get("LLAMA_BASE_URL", "https://api.deepseek.com")
DEFAULT_MODEL = os.environ.get("LLAMA_MODEL", "deepseek-flash")
DEFAULT_MAX_TURNS = 20
DEFAULT_CONTEXT_TOKENS = 64_000
DEFAULT_TEMPERATURE = 0.0
DEFAULT_MAX_TOKENS = 4096
DEFAULT_TRACE_DIR = Path("runs")


def one_line(text: str, n: int) -> str:
    flat = " ".join(str(text).split())
    return flat if len(flat) <= n else flat[: n - 1] + "…"


class Tracer:
    def __init__(self, trace_path: Path | None, show_usage: bool = False) -> None:
        self.trace_path = trace_path
        self.show_usage = show_usage
        if trace_path:
            trace_path.parent.mkdir(parents=True, exist_ok=True)

    def __call__(self, event: dict) -> None:
        kind = event["kind"]
        if kind == "request":
            print(f"\n── 第 {event['turn']} 轮 ──")
        elif kind == "response":
            if event["tool_calls"] and event.get("content"):
                print()
            usage = event.get("usage") or {}
            if self.show_usage and usage.get("prompt_tokens"):
                print(f"  · tokens prompt={usage['prompt_tokens']} "
                      f"completion={usage.get('completion_tokens', 0)} "
                      f"cache_hit={usage.get('prompt_cache_hit_tokens', 0)}")
            for call in event["tool_calls"]:
                print(f"  → {call['name']}({one_line(call['arguments'], 160)})")
        elif kind == "context":
            if event.get("over_budget"):
                print(f"  [warning] 上下文 {event['prompt_tokens']} tokens 超过预算 "
                      f"{event['budget']}（未裁剪）")
        elif kind == "tool":
            tag = f"[{event['decision']}"
            if event.get("rule"):
                tag += f" {event['rule']}"
            tag += "]"
            print(f"  ← {tag} {one_line(event['result'], 300)}")

        if not self.trace_path:
            return
        line = json.dumps({"t": time.strftime("%H:%M:%S"), **event}, ensure_ascii=False)
        with self.trace_path.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Linux 桌面助理 harness(OpenAI 兼容)")
    p.add_argument("task", nargs="*", help="一次性任务;留空进入 REPL")
    p.add_argument("--version", action="version", version=f"desktop-harness {__version__}")
    p.add_argument("--base-url", default=DEFAULT_BASE_URL)
    p.add_argument("--model", default=DEFAULT_MODEL)
    p.add_argument("--max-turns", type=int, default=DEFAULT_MAX_TURNS)
    p.add_argument("--context-tokens", type=int, default=DEFAULT_CONTEXT_TOKENS)
    p.add_argument("--temperature", type=float, default=DEFAULT_TEMPERATURE)
    p.add_argument("--max-tokens", type=int, default=DEFAULT_MAX_TOKENS)
    p.add_argument("--trace-dir", type=Path, default=DEFAULT_TRACE_DIR)
    p.add_argument("--workspace", type=Path, default=None,
                   help="世界根目录（默认 .world/）；会把里面当作沙箱家目录")
    p.add_argument("--reset-world", action="store_true", help="重建工作区并写入种子数据")
    p.add_argument("--show-usage", action="store_true")
    p.add_argument("--unsafe-home", action="store_true",
                   help="危险：直接用 ~ 作为世界根（默认拒绝）")
    return p.parse_args(argv)


def build_agent(args: argparse.Namespace, tracer: Tracer) -> tuple[Agent, world.World]:
    root = args.workspace or world.DEFAULT_ROOT
    w = world.build_world(root)
    tools = ToolRegistry(world_=w)
    client = ChatClient(args.base_url, args.model, temperature=args.temperature,
                        max_tokens=args.max_tokens)
    agent = Agent(
        client, tools,
        max_turns=args.max_turns, context_tokens=args.context_tokens,
        on_event=tracer, pipeline=Pipeline(), ledger=w.ledger,
    )
    return agent, w


def repl(agent: Agent) -> None:
    print("交互模式:输入任务,/reset 清空对话,/exit 退出。")
    while True:
        try:
            task = input("\n你> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return
        if task in ("/exit", "exit", "quit"):
            return
        if task == "/reset":
            agent.reset()
            print("对话已重置。")
            continue
        if not task:
            continue
        print(agent.run(task))
        print(f"[usage] {agent.usage_report()}")


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.unsafe_home:
        print("[拒绝] --unsafe-home 会把真实家目录交给 Agent 操作，本版本不提供。",
              file=sys.stderr)
        return 2

    if args.reset_world:
        world.build_world(args.workspace or world.DEFAULT_ROOT)
        print(f"world ready: {args.workspace or world.DEFAULT_ROOT}")

    tracer = Tracer(args.trace_dir / time.strftime("run-%Y%m%d-%H%M%S.jsonl"),
                    show_usage=args.show_usage)
    agent, w = build_agent(args, tracer)

    if "deepseek.com" in args.base_url and not os.environ.get(API_KEY_ENV):
        print(f"[提示] 未设置环境变量 {API_KEY_ENV}，请求可能返回 401。", file=sys.stderr)

    print(f"model={args.model}")
    print(f"workspace={w.root}")
    print(f"trace={tracer.trace_path}")

    if args.task:
        print(agent.run(" ".join(args.task)))
        print(f"[usage] {agent.usage_report()}")
        return 0
    repl(agent)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

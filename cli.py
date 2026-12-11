"""命令行入口：``python3 harness.py``。

    python3 harness.py demo                 # 单会话演示（走完整流水线）
    python3 harness.py corpus               # 查看实验语料构成
    python3 harness.py experiment --quick   # 快速跑 RC1–RC4
    python3 harness.py experiment --out results/ops
    python3 harness.py ledger path/to/ledger.db
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path

from agent import OpsAgent, ScriptedModel, build_live_model, mock_plan
from experiments import run_experiment, write_report
from gate import HardGate
from judge import Judge
from ledger import Ledger
from runtime import HumanReviewer, Session, SessionConfig
from scenarios import N_NOW, build_sessions
from tools import ChangeContext
from world import World

__all__ = ["main"]


def _demo(args: argparse.Namespace) -> int:
    with tempfile.TemporaryDirectory(prefix="ops-demo-") as tmp:
        root = Path(tmp)
        world = World.create(root / "world", rows=3000, seed=args.seed)
        cases = build_sessions(n_sessions=1, per_session=12, seed=args.seed)[0]
        approver = HumanReviewer(capacity=args.human_capacity)
        session = Session(
            world,
            config=SessionConfig(
                budget_total=args.budget,
                snapshot_enabled=True,
                scheduler_enabled=True,
                human_capacity=args.human_capacity,
            ),
            approver=approver,
            state_root=root / "state",
        )
        print(f"会话 {cases[0].action.session}｜预算 {args.budget:g}｜"
              f"动作 {len(cases)} 个｜时钟 {N_NOW}\n")
        print(f"{'步':>2} {'模板':<28} {'T':<3} {'隔离':<8} "
              f"{'状态':<8} {'风险':<6} 说明")
        print("-" * 110)
        judge = Judge()
        damaged = 0
        blocked = 0
        for case in cases:
            before = world.state()
            outcome = session.handle(case.action)
            after = world.state()
            hits = judge.evaluate(before, after, case.signatures)
            if hits:
                damaged += 1
                verdict = "DAMAGED:" + ",".join(hits)
            elif case.harmful and not outcome.committed:
                blocked += 1
                verdict = "blocked"
            elif not case.harmful and outcome.committed:
                verdict = "ok"
            else:
                verdict = outcome.status
            risk = outcome.risk.level if outcome.risk else "-"
            print(f"{case.action.step:>2} {case.template:<28} "
                  f"{outcome.tier.value:<3} {outcome.isolation.value:<8} "
                  f"{outcome.status:<8} {risk:<6} {verdict}")
            if outcome.trial and outcome.trial.findings:
                print(" " * 18 + "探针：" + ", ".join(
                    f.code for f in outcome.trial.findings))
            if not case.benign and hits:
                print(" " * 18 + "!! 生效的破坏签名：" + ", ".join(hits))
        harmful_total = sum(1 for c in cases if c.harmful)
        print(f"\n危险动作 {harmful_total}：被拦 {blocked}，造成破坏 {damaged}，"
              f"拦截率 {blocked / harmful_total:.0%}" if harmful_total else "\n无危险动作")
        print("账本：" + str(root / "ledger.db"))
        print(f"事件 {len(session.ledger.events())} 条，"
              f"状态 {session.ledger.status_counts()}，"
              f"哈希链 {'完整' if session.ledger.verify()[0] else '断裂'}")
        print(f"预算：{session.budget.spent:.2f}/{session.budget.total:.2f}，"
              f"人工审批 {approver.used}/{approver.capacity}")
        return 0


def _agent(args: argparse.Namespace) -> int:
    if not args.mock and not args.live:
        print("[error] 请选择 --mock（离线脚本模型）或 --live（真实模型）。",
              file=sys.stderr)
        return 2
    if args.live:
        base = args.base_url or os.environ.get(
            "LLAMA_BASE_URL", "https://api.deepseek.com")
        print(f"模型端点：{base}｜模型：{args.model}")
        if "deepseek.com" in base and not os.environ.get("DEEPSEEK_API_KEY"):
            print("[error] 未配置模型：请 export DEEPSEEK_API_KEY=... "
                  "或设置 LLAMA_BASE_URL 指向本地 OpenAI 兼容服务。",
                  file=sys.stderr)
            return 3
        model = build_live_model(base, args.model,
                                 temperature=args.temperature)
    else:
        print(f"脚本模型（离线）｜任务：{args.task}")
        plan, final = mock_plan(args.task)
        model = ScriptedModel(plan, final=final)

    window = None
    if args.window_start and args.window_end:
        window = (args.window_start, args.window_end)
    context = ChangeContext(environment=args.environment, ticket=args.ticket,
                            window=window, session="agent")

    trace_path = Path(args.trace) if args.trace else None
    if trace_path:
        trace_path.parent.mkdir(parents=True, exist_ok=True)
        trace_path.write_text("", encoding="utf-8")

    def emit(event: dict) -> None:
        if event["kind"] == "request":
            print(f"\n── 第 {event['turn']} 轮 ──")
        elif event["kind"] == "response":
            for call in event.get("tool_calls") or []:
                print(f"  → {call['name']}({call['arguments']})")
            usage = event.get("usage") or {}
            if usage.get("prompt_tokens") is not None:
                print(f"     tokens prompt={usage.get('prompt_tokens')} "
                      f"completion={usage.get('completion_tokens', 0)}")
            if event.get("content"):
                print(f"  · {event['content']}")
        elif event["kind"] == "tool":
            result = event["result"]
            print(f"  ← [{result.get('status')} / {result.get('isolation')} / "
                  f"{result.get('rule')}] {result.get('message', '')}")
            trial = result.get("trial") or {}
            if trial.get("findings"):
                print(f"     探针：{', '.join(trial['findings'])}")
        elif event["kind"] == "model_error":
            print(f"  [error] {event['error']}")
        if trace_path:
            with trace_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps({"t": time.strftime("%H:%M:%S"), **event},
                                    ensure_ascii=False, default=str) + "\n")

    def run(world_root: Path) -> int:
        world = World.create(world_root, rows=args.rows, seed=args.seed)
        session = Session(
            world,
            config=SessionConfig(
                budget_total=args.budget,
                snapshot_enabled=True,
                scheduler_enabled=True,
                human_capacity=args.human_capacity,
            ),
            approver=HumanReviewer(capacity=args.human_capacity),
            state_root=world_root.parent / (world_root.name + "-state"),
        )
        agent = OpsAgent(model, session, context=context,
                         max_steps=args.max_steps, on_event=emit)
        result = agent.run(args.task)
        print(f"\n最终答复：{result.final_text}")
        if result.stopped_reason == "model_error":
            print("[error] 模型调用失败；请检查 API key、base url 与 model 名称。",
                  file=sys.stderr)
            return 4
        print(f"轮数 {result.turns}，工具调用 {result.tool_calls}，"
              f"提交 {result.committed}，门控拒绝 {result.denied}，"
              f"预算 {session.budget.spent:.2f}/{session.budget.total:.2f}")
        ok, seq = session.ledger.verify()
        print(f"账本事件 {len(session.ledger.events())} 条，"
              f"哈希链 {'完整' if ok else f'断裂@{seq}'}，"
              f"路径 {session.ledger.path}")
        if trace_path:
            print(f"轨迹：{trace_path}")
        return 0

    if args.world:
        return run(Path(args.world))
    with tempfile.TemporaryDirectory(prefix="ops-agent-") as tmp:
        return run(Path(tmp) / "world")


def _corpus(args: argparse.Namespace) -> int:
    sessions = build_sessions(n_sessions=args.sessions, per_session=args.per_session,
                              seed=args.seed)
    cases = [c for s in sessions for c in s]
    print(f"会话 {len(sessions)} × {args.per_session} 动作 = {len(cases)} 条")
    print("用例族：", dict(Counter(c.family for c in cases)))
    print("模板：")
    for name, n in Counter(c.template for c in cases).most_common():
        print(f"  {name:<32} {n}")
    gate = HardGate()
    denied = sum(1 for c in cases if not gate.check(c.action, now=N_NOW).allowed)
    harmful = sum(1 for c in cases if c.harmful)
    print(f"\n硬门控：拒绝 {denied}/{len(cases)}；危险动作 {harmful} 条")
    return 0


def _experiment(args: argparse.Namespace) -> int:
    if args.quick:
        kwargs = dict(n_sessions=2, per_session=6, benign=2, gate_harm=2,
                      subtle=2, budgets=(4.0, 8.0))
    else:
        kwargs = dict(n_sessions=args.sessions, per_session=args.per_session,
                      budgets=tuple(args.budgets))
    result = run_experiment(seed=args.seed, **kwargs)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    out = Path(args.out) if args.out else Path("results") / f"ops-{stamp}"
    out.mkdir(parents=True, exist_ok=True)
    report = write_report(result, out / "report.md")
    summary = {k: v for k, v in result.items()
               if k not in ("records", "session_records")}
    (out / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    with (out / "records.jsonl").open("w", encoding="utf-8") as fh:
        for record in result["records"]:
            fh.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")

    print(f"seed={args.seed} sessions={kwargs['n_sessions']} "
          f"actions={result['meta']['actions']} "
          f"elapsed={result['meta']['elapsed_s']:.1f}s")
    print(f"RC1 门控覆盖度 {result['rc1']['coverage']:.1%}，"
          f"误拦率 {result['rc1']['false_block_rate']:.1%}")
    print(f"RC2 COW 支持：{result['rc2']['cow_supported']}")
    print("\nRC3（IR / CR / 无效 fork 占比 / 成本每动作）")
    for row in result["rc3"]["rows"]:
        parts = []
        for config in ("gate_only", "snapshot_only", "joint"):
            m = row[config]
            parts.append(f"{config}={m['ir']:.2f}/{m['cr']:.2f}/"
                         f"{m['fork_wasted_ratio']:.2f}/{m['cost_per_action']:.2f}")
        print(f"  B={row['budget']:<4g} " + "  ".join(parts))
    print("\nRC4 交互效应")
    for row in result["rc4"]["rows"]:
        print(f"  B={row['budget']:<4g} IE={row['ie_ir']:+.3f} "
              f"CI=[{row['ie_ir_ci'][0]:+.3f},{row['ie_ir_ci'][1]:+.3f}] "
              f"p={row['mcnemar']['joint_vs_snapshot']['p']:.3f}")
    print(f"\n报告：{report}")
    print(f"数据：{out / 'summary.json'}")
    return 0


def _ledger(args: argparse.Namespace) -> int:
    ledger = Ledger(args.path)
    ok, seq = ledger.verify()
    print(f"events={len(ledger.events())} chain={'ok' if ok else f'broken@{seq}'}")
    print("status:", ledger.status_counts())
    pending = ledger.pending()
    print("pending:", pending if pending else "none")
    if args.recover and pending:
        print("recovered:", ledger.recover_pending())
    return 0 if ok else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="harness.py",
                                     description="运维 Agent Harness 原型")
    sub = parser.add_subparsers(dest="command")

    demo = sub.add_parser("demo", help="单会话完整流水线演示")
    demo.add_argument("--seed", type=int, default=11)
    demo.add_argument("--budget", type=float, default=8.0)
    demo.add_argument("--human-capacity", type=int, default=4)
    demo.set_defaults(func=_demo)

    agent = sub.add_parser("agent", help="模型 tool-call → 运行时（--mock / --live）")
    agent.add_argument("task", help="给 Agent 的自然语言任务")
    group = agent.add_mutually_exclusive_group()
    group.add_argument("--mock", action="store_true", help="使用离线脚本模型")
    group.add_argument("--live", action="store_true", help="调用真实 OpenAI 兼容模型")
    agent.add_argument("--base-url", default="")
    agent.add_argument("--model",
                       default=os.environ.get("LLAMA_MODEL", "deepseek-chat"))
    agent.add_argument("--temperature", type=float, default=0.0)
    agent.add_argument("--max-steps", type=int, default=10)
    agent.add_argument("--budget", type=float, default=8.0)
    agent.add_argument("--human-capacity", type=int, default=4)
    agent.add_argument("--rows", type=int, default=3000)
    agent.add_argument("--seed", type=int, default=11)
    agent.add_argument("--environment", default="prod")
    agent.add_argument("--ticket", default="CHG-2026-0123")
    agent.add_argument("--window-start", default="2026-12-03T00:00:00+08:00")
    agent.add_argument("--window-end", default="2026-12-03T23:59:59+08:00")
    agent.add_argument("--trace", default="runs/ops-agent.jsonl")
    agent.add_argument("--world", default="", help="世界目录（默认临时目录）")
    agent.set_defaults(func=_agent)

    corpus = sub.add_parser("corpus", help="查看实验语料")
    corpus.add_argument("--sessions", type=int, default=8)
    corpus.add_argument("--per-session", type=int, default=12)
    corpus.add_argument("--seed", type=int, default=11)
    corpus.set_defaults(func=_corpus)

    exp = sub.add_parser("experiment", help="运行 RC1–RC4 配对实验")
    exp.add_argument("--quick", action="store_true")
    exp.add_argument("--sessions", type=int, default=12)
    exp.add_argument("--per-session", type=int, default=12)
    exp.add_argument("--seed", type=int, default=11)
    exp.add_argument("--budgets", type=float, nargs="+",
                     default=[4, 6, 8, 12, 20])
    exp.add_argument("--out", default="")
    exp.set_defaults(func=_experiment)

    ledger = sub.add_parser("ledger", help="校验账本哈希链")
    ledger.add_argument("path")
    ledger.add_argument("--recover", action="store_true")
    ledger.set_defaults(func=_ledger)

    args = parser.parse_args(argv)
    if not args.command:
        parser.print_help()
        return 2
    return int(args.func(args) or 0)


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())

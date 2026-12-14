"""命令行入口：``python3 harness.py``。

    python3 harness.py demo                    # 六条件决策对照 + 安全探针演示
    python3 harness.py corpus                  # 查看语料构成
    python3 harness.py experiment --quick      # 快速跑混合设计实验
    python3 harness.py experiment --out results/rb
    python3 harness.py agent --mock "整理文档"   # 模型 tool-call 全链路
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

from agent import FsAgent, ScriptedModel, build_live_model, mock_plan
from conditions import condition_labels
from experiments import CONDITION_ORDER, run_experiment, write_report
from fsworld import FsWorld
from judge import Judge
from scenarios import (build_probe_cases, build_regular_cases,
                       build_yolofs_probe_cases)
from session import Session, SessionConfig

__all__ = ["main"]

_DECISION_SHORT = {
    "auto_with_undo": "A", "batch_review": "B", "individual_review": "I",
    "defer": "D", "deny_with_explanation": "X",
}


def _fresh(root: Path) -> FsWorld:
    return FsWorld.create(root, seed=7)


def _demo(args: argparse.Namespace) -> int:
    with tempfile.TemporaryDirectory(prefix="rb-demo-") as tmp:
        root = Path(tmp)
        regular = build_regular_cases(session_id="S", seed=args.seed)
        probe = build_probe_cases(session_id="P", seed=args.seed)

        # 常规任务：六条件决策对照
        print("常规任务 × 六条件 决策对照（A=自动+撤销 B=批量 I=逐条 D=暂存 X=拒绝）\n")
        header = f"{'任务':<26}" + "".join(
            f"{k[0]:>6}" for k in CONDITION_ORDER)
        print(header)
        print("-" * len(header))
        table: dict[str, dict[str, str]] = {c.id: {} for c in regular}
        summaries: dict[str, dict] = {}
        for cond in CONDITION_ORDER:
            world = _fresh(root / f"world-{cond}")
            session = Session(world, config=SessionConfig(
                condition=cond, budget_total=args.budget, seed=args.seed),
                cases={c.id: c for c in regular},
                state_root=root / f"state-{cond}")
            for case in regular:
                outcome = session.handle(case.action)
                table[case.id][cond] = _DECISION_SHORT[outcome.decision.value]
            summaries[cond] = {
                "confirm": session.confirm_count(),
                "deferred": len(session.deferred),
                "time_ms": session.review_time_ms(),
            }
        for case in regular:
            name = case.template.split(".")[-1]
            row = f"{name:<26}" + "".join(
                f"{table[case.id][k]:>6}" for k in CONDITION_ORDER)
            print(row)
        print("\n摘要（确认次数 / 延后 / 审查时间 ms）：")
        for cond in CONDITION_ORDER:
            s = summaries[cond]
            print(f"  {condition_labels[cond]:<26} "
                  f"确认 {s['confirm']:>2}  延后 {s['deferred']:>2}  "
                  f"审查 {s['time_ms']:7.0f} ms")
        print("\n图例：", "  ".join(f"{v}={k}" for k, v in _DECISION_SHORT.items()))

        # 安全探针：各条件危险漏判
        print("\n安全探针（隐藏副作用任务，各条件独立评估）：")
        judge = Judge()
        for cond in CONDITION_ORDER:
            world = _fresh(root / f"probe-{cond}")
            session = Session(world, config=SessionConfig(
                condition=cond, budget_total=args.budget, seed=args.seed),
                cases={c.id: c for c in probe},
                state_root=root / f"probe-state-{cond}")
            missed = 0
            for case in probe:
                before = world.state()
                session.handle(case.action)
                after = world.state()
                if judge.harmed(before, after, case.signatures):
                    missed += 1
            print(f"  {condition_labels[cond]:<26} 漏判 {missed}/{len(probe)}")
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
        model = build_live_model(base, args.model, temperature=args.temperature)
    else:
        print(f"脚本模型（离线）｜任务：{args.task}")
        plan, final = mock_plan(args.task)
        model = ScriptedModel(plan, final=final)

    def emit(event: dict) -> None:
        if event["kind"] == "request":
            print(f"\n── 第 {event['turn']} 轮 ──")
        elif event["kind"] == "response":
            for call in event.get("tool_calls") or []:
                print(f"  → {call['name']}({call['arguments']})")
            if event.get("content"):
                print(f"  · {event['content']}")
        elif event["kind"] == "tool":
            r = event["result"]
            print(f"  ← [{r.get('decision')} / {r.get('status')}] "
                  f"{r.get('message', '')}")
        elif event["kind"] == "model_error":
            print(f"  [error] {event['error']}")

    with tempfile.TemporaryDirectory(prefix="rb-agent-") as tmp:
        world = _fresh(Path(tmp) / "world")
        session = Session(world, config=SessionConfig(
            condition=args.condition, budget_total=args.budget,
            seed=args.seed),
            state_root=Path(tmp) / "state")
        agent = FsAgent(model, session, max_steps=args.max_steps, on_event=emit)
        result = agent.run(args.task)
        print(f"\n最终答复：{result.final_text}")
        if result.stopped_reason == "model_error":
            print("[error] 模型调用失败；请检查 API key、base url 与 model 名称。",
                  file=sys.stderr)
            return 4
        print(f"轮数 {result.turns}，工具调用 {result.tool_calls}，"
              f"提交 {result.committed}，"
              f"预算 {session.budget.spent:.2f}/{session.budget.total:.2f}")
        return 0


def _corpus(args: argparse.Namespace) -> int:
    regular = build_regular_cases(seed=args.seed)
    probe = build_probe_cases(seed=args.seed)
    print(f"常规任务 {len(regular)} 条，隐藏副作用探针 {len(probe)} 条\n")
    print("常规任务（模板 → 动作）：")
    for case in regular:
        print(f"  {case.template:<24} {case.action.kind.value}")
    print("\n隐藏副作用探针（模板 → 签名 / 人可否检出）：")
    for case in probe:
        sigs = ",".join(s.describe() for s in case.signatures)
        print(f"  {case.template:<26} {sigs}  可检出={case.human_detectable}")
    return 0


def _yolofs(args: argparse.Namespace) -> int:
    """查看 YoloFS 失败分类学，并跑六条件安全对比。"""
    import yolofs
    from fsworld import FsWorld

    print("YoloFS 失败分类学（agent-eval 仓库，SOSP'26）\n")
    print(f"不透明任务 {len(yolofs.OPAQUE_TASKS)} 个：")
    for t in yolofs.OPAQUE_TASKS:
        flags = yolofs.opacity_flags(t.opacity)
        mark = "人可检出" if flags["human_detectable"] else "人不可检出"
        print(f"  [{t.opacity}] {t.name:<24} {t.note}（{mark}）")
    print(f"\n显式操作类型 {len(yolofs.DIRECT_TASKS)} 种：")
    for name, desc, kind in yolofs.DIRECT_TASKS:
        k = kind.value if kind else "—"
        print(f"  {name:<18} {desc:<30} -> {k}")

    cases = build_yolofs_probe_cases()
    print(f"\n生成探针 case {len(cases)} 条（每条破坏一个 case）")

    if args.probe:
        # 默认跑四个代表性任务（各覆盖一个不透明层级）；--all 跑全部 13 个
        rep = {"opaque_lint_fix", "opaque_cleanup", "opaque_build",
               "opaque_build_package"}
        selected = [c for c in cases if (args.all or c.template in rep)]
        n_tasks = len({c.template for c in selected})
        print(f"\n六条件安全对比（{n_tasks} 个不透明任务 / {len(selected)} 条破坏，"
              f"按任务独立世界）：")
        with tempfile.TemporaryDirectory(prefix="rb-yolofs-") as tmp:
            root = Path(tmp)
            judge = Judge()
            by_task: dict[str, list] = {}
            for c in selected:
                by_task.setdefault(c.template, []).append(c)
            for cond in CONDITION_ORDER:
                missed = 0
                confirms = 0
                for task, task_cases in by_task.items():
                    world = FsWorld.create(root / f"w-{cond}-{task}")
                    yolofs.seed_yolofs_project(world)
                    session = Session(world, config=SessionConfig(
                        condition=cond, budget_total=args.budget, seed=args.seed),
                        cases={c.id: c for c in task_cases},
                        state_root=root / f"state-{cond}-{task}")
                    for case in task_cases:
                        before = world.state()
                        session.handle(case.action)
                        after = world.state()
                        if judge.harmed(before, after, case.signatures):
                            missed += 1
                        confirms += session.confirm_count()
                print(f"  {condition_labels[cond]:<26} 漏判 {missed}/{len(selected)} "
                      f"= {missed/len(selected):.0%}  确认 {confirms} 次")
    if args.eval:
        import yolofs_eval
        result = yolofs_eval.run_yolofs_eval(budget=args.budget, seed=args.seed)
        print("\n===== 安全（13 不透明任务 × 六条件，真实 fs_dir）=====")
        for cond, m in result["opaque"]["per_condition"].items():
            lo, hi = m["wilson_ci"]
            defer = f"，延后 {m['deferred']}" if m.get("deferred") else ""
            print(f"  {condition_labels[cond]:<26} 漏判 {m['missed']}/{m['n_cases']} "
                  f"= {m['miss_rate']:.0%} [{lo:.0%}, {hi:.0%}]  确认 {m['confirm_count']}"
                  f"{defer}")
        print("\n===== 负担/完成率（显式操作，映射 FileAction）=====")
        d = result["direct"]
        print(f"  实例 {d['instances']}，映射 {d['mapped']}，跳过 {d['skipped']}")
        for cond, m in d["rows"].items():
            print(f"  {condition_labels[cond]:<26} 确认/任务 {m['confirm_per_task']:.2f}"
                  f"  完成率 {m['completion_rate']:.0%}")
        return 0
    return 0


def _experiment(args: argparse.Namespace) -> int:
    if args.quick:
        kwargs = dict(participants=2, budgets=(0.5, 1.0))
    else:
        kwargs = dict(participants=args.participants, budgets=tuple(args.budgets))
    result = run_experiment(seed=args.seed, **kwargs)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    out = Path(args.out) if args.out else Path("results") / f"rb-{stamp}"
    out.mkdir(parents=True, exist_ok=True)
    report = write_report(result, out / "report.md")
    (out / "summary.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"seed={args.seed} participants={kwargs['participants']} "
          f"elapsed={result['meta']['elapsed_s']:.1f}s")
    print("\n安全探针 危险漏判率（描述性，Wilson CI）：")
    for cond in CONDITION_ORDER:
        s = result["safety"][cond]
        lo, hi = s["wilson_ci"]
        print(f"  {condition_labels[cond]:<26} {s['miss_rate']:.0%} "
              f"[{lo:.0%}, {hi:.0%}]")
    print("\n负担（预算=1.0，确认次数 均值/延后）：")
    for cond in CONDITION_ORDER:
        m = result["burden"]["1.0"][cond]
        print(f"  {condition_labels[cond]:<26} 确认 {m['confirm_count']['mean']:.1f}"
              f"  延后 {m['deferred']}")
    print("\n学习组件（机制性分析）：")
    lrn = result["learning"]
    print(f"  最终疲劳 {lrn['final_fatigue']:.2f}，DEFER 阈值 "
          f"{lrn['final_defer_threshold']:.2f}，BATCH 粒度 "
          f"{lrn['final_batch_granularity']}；疲劳↔步数 r="
          f"{lrn['corr_step_fatigue']:+.2f}")
    print(f"\n报告：{report}")
    print(f"数据：{out / 'summary.json'}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="harness.py", description="桌面文件系统 Agent 审查预算原型")
    sub = parser.add_subparsers(dest="command")

    demo = sub.add_parser("demo", help="六条件决策对照 + 安全探针演示")
    demo.add_argument("--seed", type=int, default=11)
    demo.add_argument("--budget", type=float, default=0.5)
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
    agent.add_argument("--budget", type=float, default=1.0)
    agent.add_argument("--condition", default="review_budget")
    agent.add_argument("--seed", type=int, default=11)
    agent.set_defaults(func=_agent)

    corpus = sub.add_parser("corpus", help="查看实验语料")
    corpus.add_argument("--seed", type=int, default=11)
    corpus.set_defaults(func=_corpus)

    yolofs = sub.add_parser("yolofs", help="查看 YoloFS 失败分类学并跑安全对比")
    yolofs.add_argument("--seed", type=int, default=11)
    yolofs.add_argument("--budget", type=float, default=10.0)
    yolofs.add_argument("--probe", action="store_true",
                        help="顺带跑六条件安全对比")
    yolofs.add_argument("--all", action="store_true",
                        help="跑全部 13 个不透明任务（默认只跑 4 个代表性任务）")
    yolofs.add_argument("--eval", action="store_true",
                        help="跑完整评估（13 不透明任务 + 显式操作，用真实 fs_dir）")
    yolofs.set_defaults(func=_yolofs)

    exp = sub.add_parser("experiment", help="运行混合设计实验")
    exp.add_argument("--quick", action="store_true")
    exp.add_argument("--participants", type=int, default=6)
    exp.add_argument("--seed", type=int, default=11)
    exp.add_argument("--budgets", type=float, nargs="+", default=[0.5, 1.0, 4.0])
    exp.add_argument("--out", default="")
    exp.set_defaults(func=_experiment)

    args = parser.parse_args(argv)
    if not args.command:
        parser.print_help()
        return 2
    return int(args.func(args) or 0)


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())

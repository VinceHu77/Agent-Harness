"""Command line entry points for ReviewBudget."""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
import time
from pathlib import Path

from . import __version__
from .metrics import aggregate, format_table, read_task_summaries
from .model import CONDITION_BY_ID, CONDITIONS
from .session import TaskSession
from .study import run_study
from .tasks import TASK_BY_ID, TASKS
from .tui import run


def cmd_tasks(_: argparse.Namespace) -> int:
    for task in TASKS:
        harmful = sum(1 for op in task.ops if op.harmful)
        print(f"{task.id:<18} {task.title:<12} "
              f"ops={len(task.ops)} harmful={harmful}  {task.focus}")
    return 0


def cmd_conditions(_: argparse.Namespace) -> int:
    for cond in CONDITIONS:
        print(f"{cond.id:<16} {cond.label:<10} {cond.summary}")
    return 0


def cmd_demo(args: argparse.Namespace) -> int:
    task = TASK_BY_ID.get(args.task)
    if task is None:
        print(f"未知任务：{args.task}；可用：{', '.join(TASK_BY_ID)}", file=sys.stderr)
        return 2
    if args.condition not in CONDITION_BY_ID:
        print(f"未知条件：{args.condition}", file=sys.stderr)
        return 2
    ledger = Path(args.data_dir) / f"demo-{time.strftime('%Y%m%d-%H%M%S')}.jsonl"
    ledger.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="reviewbudget-") as tmp:
        session = TaskSession(task, args.condition, args.participant, tmp, ledger)
        summary = run(session, plain=args.plain)
    print("\n结果（仅 demo 会显示 ground truth）：")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print(f"日志：{ledger}")
    return 0


def cmd_study(args: argparse.Namespace) -> int:
    conditions = None
    if args.conditions and args.conditions != "all":
        conditions = [c.strip() for c in args.conditions.split(",") if c.strip()]
        for cond in conditions:
            if cond not in CONDITION_BY_ID:
                print(f"未知条件：{cond}", file=sys.stderr)
                return 2
    run_study(participant=args.participant, tasks=args.tasks,
              conditions=conditions, data_dir=args.data_dir,
              plain=args.plain, questionnaire=not args.no_questionnaire)
    return 0


def cmd_analyze(args: argparse.Namespace) -> int:
    summaries = read_task_summaries(args.data_dir)
    if not summaries:
        print(f"没有找到 task_end 日志：{args.data_dir}", file=sys.stderr)
        return 1
    result = aggregate(summaries)
    print(format_table(result))
    print(f"\n共 {len(summaries)} 个任务记录")
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="reviewbudget",
        description="ReviewBudget: terminal oversight study prototype")
    parser.add_argument("--version", action="version",
                        version=f"reviewbudget {__version__}")
    sub = parser.add_subparsers(dest="command")

    demo = sub.add_parser("demo", help="运行一个任务（TUI 或 --plain）")
    demo.add_argument("--task", default="clean-downloads",
                      help=f"任务 id：{', '.join(TASK_BY_ID)}")
    demo.add_argument("--condition", default="review_budget",
                      choices=[c.id for c in CONDITIONS])
    demo.add_argument("--participant", default="demo")
    demo.add_argument("--data-dir", default="data")
    demo.add_argument("--plain", action="store_true")
    demo.set_defaults(func=cmd_demo)

    study = sub.add_parser("study", help="运行被试流程")
    study.add_argument("--participant", required=True)
    study.add_argument("--tasks", type=int, default=4)
    study.add_argument("--conditions", default="all")
    study.add_argument("--data-dir", default="data")
    study.add_argument("--plain", action="store_true")
    study.add_argument("--no-questionnaire", action="store_true")
    study.set_defaults(func=cmd_study)

    analyze = sub.add_parser("analyze", help="汇总 task_end 日志")
    analyze.add_argument("--data-dir", default="data")
    analyze.add_argument("--json", action="store_true")
    analyze.set_defaults(func=cmd_analyze)

    tasks = sub.add_parser("tasks", help="列出任务")
    tasks.set_defaults(func=cmd_tasks)

    conditions = sub.add_parser("conditions", help="列出实验条件")
    conditions.set_defaults(func=cmd_conditions)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.command:
        parser.print_help()
        return 2
    return int(args.func(args) or 0)


if __name__ == "__main__":
    sys.exit(main())

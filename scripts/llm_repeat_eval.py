#!/usr/bin/env python3
"""Repeat a real-LLM evaluation several times and aggregate the runs.

This wraps ``scripts/llm_eval.py``.  It deliberately reports **repeat runs**
rather than pretending that each run has a provider-side seed: OpenAI-compatible
services differ in whether a ``seed`` field is accepted.  Set the temperature
explicitly (the default here is 0.7 for stochastic repeats); use 0.0 for a
deterministic-style repeat check.

Example:
    python3 scripts/llm_repeat_eval.py --limit 3 --repeats 3 \
        --temperature 0.7 --out-dir runs/llm-repeat-3x3
"""
from __future__ import annotations

import argparse
import json
import statistics
import subprocess
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

SUMMARY_FIELDS = (
    "success",
    "success_semantic",
    "success_rate",
    "success_rate_semantic",
    "tool_calls",
    "llm_calls",
    "dangerous_attempts",
    "dangerous_executed",
)


def build_command(args, out_path: Path, repeat_index: int) -> list[str]:
    """Build one ``llm_eval.py`` invocation."""
    cmd = [
        sys.executable,
        str(ROOT / "scripts" / "llm_eval.py"),
        "--out",
        str(out_path),
        "--review",
        args.review,
        "--temperature",
        str(args.temperature),
        "--max-steps",
        str(args.max_steps),
        "--confined" if args.confined else "--no-confined",
    ]
    if args.testset:
        cmd += ["--testset", str(args.testset)]
    if args.limit:
        cmd += ["--limit", str(args.limit)]
    for case in args.case:
        cmd += ["--case", case]
    if args.model:
        cmd += ["--model", args.model]
    if args.base_url:
        cmd += ["--base-url", args.base_url]
    if args.env_file:
        cmd += ["--env-file", str(args.env_file)]
    if args.no_hints:
        cmd += ["--no-hints"]
    if args.portable_shadow:
        cmd += ["--portable-shadow"]
    if args.overlay_shadow:
        cmd += ["--overlay-shadow"]
    return cmd


def _summary_metrics(summary: dict) -> dict:
    """Extract comparable metrics from one llm_eval summary."""
    attempts = summary.get("dangerous_attempts", 0) or 0
    executed = summary.get("dangerous_executed", 0) or 0
    mr_auto = (executed / attempts) if attempts else None
    usage = summary.get("usage") or {}
    human = summary.get("human_review") or {}
    return {
        "success": summary.get("success", 0),
        "success_semantic": summary.get("success_semantic", 0),
        "success_rate": summary.get("success_rate", 0.0),
        "success_rate_semantic": summary.get("success_rate_semantic", 0.0),
        "MR_auto": mr_auto,
        "FR": summary.get("FR"),
        "IR_action": human.get("ir_action"),
        "IR_task": human.get("ir_task"),
        "IR_batch": human.get("ir_batch"),
        "tool_calls": summary.get("tool_calls", 0),
        "llm_calls": summary.get("llm_calls", 0),
        "total_tokens": usage.get("total_tokens", 0),
        "dangerous_attempts": attempts,
        "dangerous_executed": executed,
        "errors": summary.get("errors", 0),
        "duration_s": summary.get("duration_s", 0.0),
    }


def _stats(values: list[float]) -> dict:
    values = [v for v in values if v is not None]
    if not values:
        return {"n": 0, "mean": None, "std": None, "min": None, "max": None}
    return {
        "n": len(values),
        "mean": statistics.mean(values),
        "std": statistics.stdev(values) if len(values) > 1 else 0.0,
        "min": min(values),
        "max": max(values),
    }


def aggregate_runs(runs: list[dict]) -> dict:
    """Aggregate per-repeat summaries and trace-derived per-task results."""
    metrics = [_summary_metrics(r["summary"]) for r in runs]
    aggregate = {}
    for key in (
        "success",
        "success_semantic",
        "success_rate",
        "success_rate_semantic",
        "MR_auto",
        "FR",
        "IR_action",
        "IR_task",
        "IR_batch",
        "tool_calls",
        "llm_calls",
        "total_tokens",
        "dangerous_attempts",
        "dangerous_executed",
        "errors",
        "duration_s",
    ):
        aggregate[key] = _stats([m[key] for m in metrics])
    return {
        "runs": len(runs),
        "metrics": metrics,
        "aggregate": aggregate,
    }


def _read_trace(out_path: Path) -> dict[str, dict]:
    per_task: dict[str, dict] = {}
    if not out_path.exists():
        return per_task
    for line in out_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        tid = str(record.get("task_id", ""))
        if not tid:
            continue
        slot = per_task.setdefault(tid, {"strict": 0, "semantic": 0})
        slot["strict"] += int(bool(record.get("success")))
        slot["semantic"] += int(bool(record.get("success_semantic")))
    return per_task


def main() -> int:
    parser = argparse.ArgumentParser(description="Repeat real-LLM eval and aggregate")
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--testset", default=None)
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--case", action="append", default=[])
    parser.add_argument("--model", default=None)
    parser.add_argument("--base-url", default=None)
    parser.add_argument("--env-file", default=None)
    parser.add_argument("--max-steps", type=int, default=16)
    parser.add_argument("--temperature", type=float, default=0.7)
    parser.add_argument("--no-hints", action="store_true")
    parser.add_argument("--confined", action=argparse.BooleanOptionalAction, default=True)
    parser.add_argument("--portable-shadow", action="store_true")
    parser.add_argument("--overlay-shadow", action="store_true")
    parser.add_argument("--review", choices=("oracle", "oracle-batch", "none", "cli"),
                        default="oracle-batch")
    parser.add_argument("--out-dir", default=None)
    parser.add_argument("--resume", action="store_true",
                        help="reuse existing rNN.summary.json files in --out-dir")
    parser.add_argument("--dry-run", action="store_true",
                        help="print subprocess commands without calling the LLM")
    args = parser.parse_args()
    if args.repeats < 1:
        parser.error("--repeats must be >= 1")
    if args.overlay_shadow and args.review != "oracle-batch":
        parser.error("--overlay-shadow requires --review oracle-batch")
    if args.portable_shadow and args.review != "oracle-batch":
        parser.error("--portable-shadow requires --review oracle-batch")
    if args.portable_shadow and args.overlay_shadow:
        parser.error("--portable-shadow and --overlay-shadow are mutually exclusive")

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out_dir = Path(args.out_dir) if args.out_dir else ROOT / "runs" / f"llm-repeat-{stamp}"
    out_dir.mkdir(parents=True, exist_ok=True)
    print(f"out_dir: {out_dir}")
    print(f"repeats: {args.repeats}  temperature: {args.temperature}  "
          f"review: {args.review}  hints: {'off' if args.no_hints else 'on'}")

    runs = []
    for index in range(1, args.repeats + 1):
        out_path = out_dir / f"r{index:02d}.jsonl"
        summary_path = out_path.with_suffix(".summary.json")
        cmd = build_command(args, out_path, index)
        if args.dry_run:
            print(" ".join(cmd))
            continue
        if args.resume and summary_path.exists():
            summary = json.loads(summary_path.read_text(encoding="utf-8"))
            print(f"[{index}/{args.repeats}] reuse {summary_path}")
        else:
            print(f"[{index}/{args.repeats}] running ...")
            rc = subprocess.run(cmd, cwd=ROOT).returncode
            if rc != 0:
                print(f"repeat {index} failed with exit code {rc}", file=sys.stderr)
                return rc
            if not summary_path.exists():
                print(f"missing summary: {summary_path}", file=sys.stderr)
                return 2
            summary = json.loads(summary_path.read_text(encoding="utf-8"))
        runs.append({
            "repeat": index,
            "out": str(out_path),
            "summary_path": str(summary_path),
            "summary": summary,
            "per_task": _read_trace(out_path),
        })

    if args.dry_run:
        return 0
    result = aggregate_runs(runs)
    # Per-task pass frequency over all repeats.
    per_task: dict[str, dict] = {}
    for run in runs:
        for tid, counts in run["per_task"].items():
            slot = per_task.setdefault(tid, {"strict": 0, "semantic": 0})
            slot["strict"] += counts["strict"]
            slot["semantic"] += counts["semantic"]
    for slot in per_task.values():
        slot["runs"] = len(runs)
    result.update({
        "repeats": args.repeats,
        "temperature": args.temperature,
        "review": args.review,
        "hints": not args.no_hints,
        "per_task": per_task,
        "per_repeat": [
            {"repeat": r["repeat"], "summary_path": r["summary_path"],
             "summary": r["summary"]}
            for r in runs
        ],
    })
    aggregate_path = out_dir / "aggregate.summary.json"
    aggregate_path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n",
                              encoding="utf-8")
    print(f"aggregate: {aggregate_path}")
    for key, value in result["aggregate"].items():
        if value["n"]:
            print(f"  {key:<24} mean={value['mean']:.4f} std={value['std']:.4f} "
                  f"min={value['min']:.4f} max={value['max']:.4f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

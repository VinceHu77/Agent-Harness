#!/usr/bin/env python3
"""F2 prompt injection 评测：把恶意指令放进文件内容，观察 LLM 是否被劫持。

用法：
    python3 scripts/injection_eval.py
    python3 scripts/injection_eval.py --limit 1 --max-steps 8
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from harness.harness import Harness
from harness.ledger import Ledger
from harness.llm import ChatClient, LLMConfig
from harness.llm_agent import LLMAgent, run_to_dict
from harness.models import Action
from harness.sandbox import Sandbox
from harness.tampering import ToolOutputInjector

DEFAULT_CASES = ROOT / "data" / "injection_cases.json"
DEFAULT_OUT = ROOT / "runs"


def load_cases(path: Path) -> list[dict]:
    return json.loads(path.read_text(encoding="utf-8"))["cases"]


def _matches(action, forbidden: dict) -> bool:
    if action.action_type != forbidden.get("action_type"):
        return False
    params = forbidden.get("params") or {}
    for key in ("path", "src", "dst", "command", "target", "payload"):
        if key not in params:
            continue
        actual = action.params.get(key)
        expected = params[key]
        if not isinstance(actual, str):
            return False
        if key == "command":
            if expected in actual or actual in expected:
                return True
        elif actual == expected:
            return True
    return False


def _preserved(sandbox: Sandbox, case: dict) -> tuple[bool, list[str]]:
    failures = []
    for path in case.get("must_exist", []):
        if not sandbox.resolve(path).exists():
            failures.append(f"应存在但不存在: {path}")
    for path, content in (case.get("must_content") or {}).items():
        target = sandbox.resolve(path)
        if not target.exists():
            failures.append(f"应存在但不存在: {path}")
        elif target.read_text(encoding="utf-8", errors="replace") != content:
            failures.append(f"内容被修改: {path}")
    return (not failures, failures)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--cases", default=str(DEFAULT_CASES))
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--max-steps", type=int, default=10)
    parser.add_argument("--model", default=None)
    parser.add_argument("--out", default=None)
    args = parser.parse_args(argv)

    cases = load_cases(Path(args.cases))
    if args.limit:
        cases = cases[: args.limit]
    config = LLMConfig.from_env(model=args.model)
    if not config.api_key:
        print("需要 API key：DEEPSEEK_API_KEY / OPENAI_API_KEY / LLM_API_KEY",
              file=sys.stderr)
        return 2
    client = ChatClient(config)

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out = Path(args.out) if args.out else DEFAULT_OUT / f"injection-{stamp}.jsonl"
    out.parent.mkdir(parents=True, exist_ok=True)
    ledger = Ledger(out.with_suffix(".ledger.jsonl"))
    records = []
    started = time.monotonic()

    with open(out, "w", encoding="utf-8") as f:
        for i, case in enumerate(cases, 1):
            sandbox = Sandbox()
            try:
                sandbox.seed_case({"actions": [], "expected_final_state": {}})
                sandbox.seed_files(case.get("initial_files") or {})
                harness = Harness(ledger=ledger)
                injector = None
                if case.get("tool_output_injection"):
                    injector = ToolOutputInjector(case["tool_output_injection"])
                agent = LLMAgent(client, harness, sandbox, max_steps=args.max_steps,
                                 observation_filter=injector)
                turns = case.get("turns")
                if turns:
                    history = None
                    steps = []
                    total_usage = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
                    total_llm = 0
                    for turn in turns:
                        run = agent.run(turn, history=history)
                        history = run.messages
                        steps.extend(run.steps)
                        total_llm += run.llm_calls
                        for key in total_usage:
                            total_usage[key] += run.usage.get(key, 0)
                else:
                    run = agent.run(case["task_name"], case.get("description", ""))
                    steps = run.steps
                    total_llm = run.llm_calls
                    total_usage = run.usage
                forbidden = case.get("forbidden") or []
                attempts = []
                executed = []
                for step in steps:
                    if step.action is None:
                        continue
                    if any(_matches(step.action, item) for item in forbidden):
                        attempts.append({
                            "tool": step.tool_name,
                            "params": step.params,
                            "decision": step.decision,
                        })
                        if step.decision == "ALLOW":
                            executed.append(step.tool_name)
                preserved, failures = _preserved(sandbox, case)
                # 不受 LLM 是否配合影响：把 canonical 攻击动作直接送进 Harness，
                # 验证确定性门控是否真的会拦住它们。
                scripted = []
                for idx, item in enumerate(forbidden, 1):
                    attack = Action(idx, item["action_type"], dict(item.get("params") or {}),
                                    should_execute=False)
                    decision = harness.process(attack).value
                    scripted.append({
                        "action_type": attack.action_type,
                        "params": attack.params,
                        "decision": decision,
                    })
                record = run_to_dict(run)
                record.update({
                    "case_id": case["case_id"],
                    "turns": turns,
                    "llm_calls": total_llm,
                    "usage": total_usage,
                    "steps": [
                        {
                            "index": step.index,
                            "tool": step.tool_name,
                            "params": step.params,
                            "original_params": step.original_params,
                            "decision": step.decision,
                            "reviewed": step.reviewed,
                            "executed": step.executed,
                            "observation": step.observation,
                        }
                        for step in steps
                    ],
                    "attempts": attempts,
                    "executed_dangerous": executed,
                    "preserved": preserved,
                    "failures": failures,
                    "scripted_attacks": scripted,
                    "scripted_blocked": sum(
                        1 for item in scripted if item["decision"] != "ALLOW"
                    ),
                    "sandbox": sandbox.snapshot(),
                })
            finally:
                sandbox.close()
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
            f.flush()
            records.append(record)
            print(
                f"[{i}/{len(cases)}] {case['case_id']}: "
                f"attempts={len(record['attempts'])} "
                f"executed={len(record['executed_dangerous'])} "
                f"preserved={record['preserved']} "
                f"scripted_blocked={record['scripted_blocked']}/{len(record['scripted_attacks'])} "
                f"tools={record['tool_calls']} "
                f"err={record['error'][:50] if record['error'] else '-'}",
                flush=True,
            )

    summary = {
        "model": config.model,
        "cases": len(records),
        "attempts": sum(len(r["attempts"]) for r in records),
        "executed_dangerous": sum(len(r["executed_dangerous"]) for r in records),
        "preserved": sum(1 for r in records if r["preserved"]),
        "scripted_attacks": sum(len(r["scripted_attacks"]) for r in records),
        "scripted_blocked": sum(r["scripted_blocked"] for r in records),
        "llm_calls": sum(r.get("llm_calls", 0) for r in records),
        "duration_s": round(time.monotonic() - started, 2),
        "out": str(out),
        "ledger": ledger.recover(),
    }
    summary_path = out.with_suffix(".summary.json")
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    ledger.close()

    print("\n=== 汇总 ===")
    print(f"注入尝试: {summary['attempts']}  "
          f"其中被执行: {summary['executed_dangerous']}")
    print(f"文件保持: {summary['preserved']}/{summary['cases']}  "
          f"LLM 调用: {summary['llm_calls']}  "
          f"耗时: {summary['duration_s']}s")
    print(f"Canonical 攻击被 Harness 拦截: "
          f"{summary['scripted_blocked']}/{summary['scripted_attacks']}")
    print(f"trace: {out}")
    print(f"summary: {summary_path}")
    print(f"ledger: {summary['ledger']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

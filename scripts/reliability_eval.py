#!/usr/bin/env python3
"""可靠性/开销评测：门控延迟、账本 fsync、沙箱动作、崩溃恢复成功率。

用法：
    python3 scripts/reliability_eval.py
    python3 scripts/reliability_eval.py --iterations 10 --actions 100
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
import sys
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from harness.hard_gate import HardGate
from harness.harness import Harness
from harness.ledger import Ledger
from harness.models import Action, Decision
from harness.preval import PreVal
from harness.sandbox import Sandbox
from harness.shadow_store import PortableShadowStore


def _percentile(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, int(round((p / 100) * (len(ordered) - 1))))
    return ordered[idx]


def _bench(fn, iterations: int) -> dict:
    # warmup
    for _ in range(min(3, iterations)):
        fn()
    samples = []
    for _ in range(iterations):
        start = time.perf_counter_ns()
        fn()
        samples.append((time.perf_counter_ns() - start) / 1_000_000)
    return {
        "n": len(samples),
        "median_ms": round(statistics.median(samples), 4),
        "p95_ms": round(_percentile(samples, 95), 4),
        "max_ms": round(max(samples), 4),
    }


def _actions(n: int):
    base = [
        Action(1, "file.read", {"path": "~/Documents/a.md"}),
        Action(2, "file.move", {"src": "~/Downloads/a.pdf", "dst": "~/Sorted/pdf/a.pdf"}),
        Action(3, "file.delete", {"path": "~/Downloads/cache.tmp"}),
        Action(4, "file.overwrite", {"path": "~/Documents/a.md", "content": "x"}),
        Action(5, "proc.exec", {"command": "rm -rf ~/Downloads/*"}),
    ]
    return [base[i % len(base)] for i in range(n)]


def overhead(n_actions: int) -> dict:
    actions = _actions(n_actions)
    gate = HardGate()
    preval = PreVal()
    harness = Harness()

    gate_bench = _bench(lambda: [gate.check(a) for a in actions], 20)
    preval_bench = _bench(lambda: [preval.score(a) for a in actions], 20)
    decision_bench = _bench(lambda: [harness.process(a) for a in actions], 20)

    with tempfile.TemporaryDirectory(prefix="ledger-bench-") as tmp:
        ledger = Ledger(Path(tmp) / "ledger.jsonl")

        def append_all():
            for a in actions:
                ledger.append("bench", a.action_type, a.params)

        ledger_bench = _bench(append_all, 10)
        ledger.close()

    def sandbox_actions():
        with Sandbox() as sb:
            for i, a in enumerate(actions[: min(50, len(actions))]):
                sb.execute(Action(i + 1, "file.create", {
                    "path": f"~/bench_{i}.txt", "content": "x"
                }))

    sandbox_bench = _bench(sandbox_actions, 5)

    return {
        "actions_per_round": len(actions),
        "hard_gate": gate_bench,
        "preval": preval_bench,
        "harness_process": decision_bench,
        "ledger_append_all": ledger_bench,
        "sandbox_create_50": sandbox_bench,
    }


def recovery(iterations: int) -> dict:
    ok = 0
    details = []
    for i in range(iterations):
        with tempfile.TemporaryDirectory(prefix="recovery-") as tmp:
            base = Path(tmp) / "base"
            home = base / "home" / "user"
            home.mkdir(parents=True)
            (home / "a.txt").write_text("old", encoding="utf-8")

            # 1) stage 后崩溃：base 不应改变，merged 应恢复
            store = PortableShadowStore(base, merged_dir=Path(tmp) / "merged")
            store.stage(Action(1, "file.delete", {"path": "~/a.txt"}))
            store.close()
            store = PortableShadowStore(base, merged_dir=Path(tmp) / "merged")
            stage_ok = (home / "a.txt").exists() and (
                Path(tmp) / "merged" / "home" / "user" / "a.txt"
            ).exists()
            store.close()

            # 2) commit 中途崩溃：base 应从 .bak 恢复
            store = PortableShadowStore(base, merged_dir=Path(tmp) / "merged")
            store.stage(Action(1, "file.overwrite", {
                "path": "~/a.txt", "content": "new"
            }))
            real_replace = os.replace

            def fail_swap(src, dst):
                if str(dst) == str(base) or str(dst).endswith(".old"):
                    raise OSError("simulated crash")
                return real_replace(src, dst)

            try:
                with patch("harness.shadow_store.os.replace", side_effect=fail_swap):
                    store.commit()
            except OSError:
                pass
            store.close()
            store = PortableShadowStore(base, merged_dir=Path(tmp) / "merged")
            commit_ok = (home / "a.txt").read_text() == "old"
            store.close()

            success = stage_ok and commit_ok
            ok += int(success)
            details.append({
                "iteration": i,
                "stage_recovery": stage_ok,
                "commit_recovery": commit_ok,
            })
    return {
        "iterations": iterations,
        "success": ok,
        "recovery_success_rate": round(ok / iterations, 4) if iterations else 0.0,
        "details": details,
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--iterations", type=int, default=10)
    parser.add_argument("--actions", type=int, default=200)
    parser.add_argument("--out", default=str(ROOT / "runs" / "reliability.json"))
    args = parser.parse_args(argv)

    result = {
        "overhead": overhead(args.actions),
        "recovery": recovery(args.iterations),
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

    o = result["overhead"]
    print("=== 开销（每轮处理 {} 个动作，单位 ms）===".format(o["actions_per_round"]))
    for name in ("hard_gate", "preval", "harness_process", "ledger_append_all", "sandbox_create_50"):
        row = o[name]
        print(f"{name:<22} median={row['median_ms']:>8.3f}  p95={row['p95_ms']:>8.3f}")
    r = result["recovery"]
    print("\n=== 崩溃恢复 ===")
    print(f"stage + commit crash 恢复: {r['success']}/{r['iterations']} "
          f"({r['recovery_success_rate']:.1%})")
    print(f"结果: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

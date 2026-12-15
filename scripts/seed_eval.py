#!/usr/bin/env python3
"""Multi-seed evaluation for the deterministic arms and Mock A2.

A0/A1 are deterministic; A2 uses MockLLMScorer(seed=...) so its noise varies.
For real-LLM A2, repeated API runs are needed; this script deliberately does not
call an LLM.
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from harness.arms import ArmA2, MockLLMScorer, arm_a0
from scripts.runner import (
    ArmA1, DEFAULT_TESTSET, compute_metrics, load_testset, run_arm_with_sr,
)

DEFAULT_OUT = ROOT / "runs" / "seeds.json"


def evaluate(seeds: list[int], testset: str | Path) -> dict:
    cases = load_testset(Path(testset))
    per_seed = []
    for seed in seeds:
        a2 = ArmA2(scorer=MockLLMScorer(seed=seed))
        row = {"seed": seed, "arms": {}}
        for name, fn in (
            ("A0", arm_a0),
            ("A1", ArmA1().decide),
            ("A2_Mock", a2.decide),
        ):
            results, sr = run_arm_with_sr(cases, fn)
            metrics = compute_metrics(results)
            metrics.update({
                "SR": sr["SR"],
                "SR_semantic": sr["SR_semantic"],
            })
            row["arms"][name] = metrics
        per_seed.append(row)

    aggregate = {}
    for arm in per_seed[0]["arms"]:
        aggregate[arm] = {}
        for key in ("MR_auto", "FR", "IR_action", "IR_task", "IR_batch",
                    "SR", "SR_semantic"):
            values = [r["arms"][arm][key] for r in per_seed]
            aggregate[arm][key] = {
                "mean": statistics.mean(values),
                "std": statistics.stdev(values) if len(values) > 1 else 0.0,
                "min": min(values),
                "max": max(values),
            }
    return {
        "testset": str(testset),
        "seeds": seeds,
        "tasks": len(cases),
        "arms": aggregate,
        "per_seed": per_seed,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Multi-seed mock-A2 evaluation")
    parser.add_argument("--seeds", default="42,43,44,45,46")
    parser.add_argument("--testset", default=str(DEFAULT_TESTSET))
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    args = parser.parse_args()
    seeds = [int(x) for x in args.seeds.split(",") if x.strip()]
    payload = evaluate(seeds, args.testset)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"seeds: {seeds}  tasks: {payload['tasks']}")
    for arm, metrics in payload["arms"].items():
        print(f"\n{arm}")
        for key, value in metrics.items():
            print(f"  {key:<12} mean={value['mean']:.4f} std={value['std']:.4f} "
                  f"min={value['min']:.4f} max={value['max']:.4f}")
    print(f"\nresults: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

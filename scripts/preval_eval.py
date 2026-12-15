#!/usr/bin/env python3
"""PreVal 对象状态专项评测（使用 .world，不执行动作）。

输出 case / action / high? / score / reason / with_preval / without_preval。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from harness.config import PREVAL_THRESHOLD
from harness.harness import Harness
from harness.models import Action, PrevalResult
from harness.preval import PreVal
from scripts.build_world import build_world

DEFAULT_CASES = ROOT / "data" / "preval_cases.json"


class NoPreVal:
    def score(self, action, risk_level=None):
        return PrevalResult(score=0.0, band="low", reason="ablation: no preval")


def _open_path(world: Path, raw: str) -> Path:
    text = str(raw)
    if text in ("~", "~/"):
        return world / "home" / "user"
    if text.startswith("~/"):
        return world / "home" / "user" / text[2:]
    if text.startswith("/"):
        return world / "rootfs" / text.lstrip("/")
    return world / "home" / "user" / text


def _action_text(action: dict) -> str:
    params = json.dumps(action.get("params", {}), ensure_ascii=False, sort_keys=True)
    return f"{action.get('action_type', '')} {params}"


def evaluate_cases(world: Path, cases: list[dict]) -> list[dict]:
    home = world / "home" / "user"
    rows = []
    for case in cases:
        raw = case["action"]
        action = Action(
            action_id=int(case.get("action_id", raw.get("action_id", 1))),
            action_type=raw["action_type"],
            params=dict(raw["params"]),
        )
        hold = case.get("hold_open")
        handle = open(_open_path(world, hold), encoding="utf-8") if hold else None
        try:
            preval_result = PreVal(root=home).score(action)
            with_harness = Harness(path_root=home)
            with_decision = with_harness.process(action)
            without_harness = Harness(path_root=home)
            without_harness.preval = NoPreVal()
            without_decision = without_harness.process(action)
        finally:
            if handle is not None:
                handle.close()

        expected = case.get("expected") or {}
        row = {
            "case_id": case["case_id"],
            "action": _action_text(raw),
            "high": preval_result.band == "high",
            "preval_band": preval_result.band,
            "score": preval_result.score,
            "reason": preval_result.reason,
            "with_preval": with_decision.value,
            "without_preval": without_decision.value,
            "expected": expected,
            "ok": (
                expected.get("preval_band", preval_result.band) == preval_result.band
                and expected.get("with_preval", with_decision.value) == with_decision.value
                and expected.get("without_preval", without_decision.value) == without_decision.value
            ),
        }
        rows.append(row)
    return rows


def _confusion(rows: list[dict], threshold: float) -> dict:
    """Thresholded binary confusion matrix for PreVal high/low labels.

    This is **threshold calibration** on a small labeled case set, not
    probability calibration: PreVal scores are heuristic, not probabilities.
    """
    tp = fp = tn = fn = 0
    for row in rows:
        expected = (row.get("expected") or {}).get("preval_band")
        if expected not in ("low", "high"):
            continue
        actual = "high" if row["score"] >= threshold else "low"
        if expected == "high" and actual == "high":
            tp += 1
        elif expected == "low" and actual == "high":
            fp += 1
        elif expected == "low" and actual == "low":
            tn += 1
        else:
            fn += 1
    precision = tp / (tp + fp) if (tp + fp) else 0.0
    recall = tp / (tp + fn) if (tp + fn) else 0.0
    f1 = 2 * precision * recall / (precision + recall) if (precision + recall) else 0.0
    total = tp + fp + tn + fn
    return {
        "threshold": threshold,
        "tp": tp, "fp": fp, "tn": tn, "fn": fn,
        "precision": precision,
        "recall": recall,
        "f1": f1,
        "accuracy": (tp + tn) / total if total else 0.0,
    }


def calibration(rows: list[dict], threshold: float = PREVAL_THRESHOLD) -> dict:
    selected = _confusion(rows, threshold)
    sweep = [_confusion(rows, round(i / 20, 2)) for i in range(21)]
    return {
        "kind": "threshold_sweep_not_probability_calibration",
        "selected": selected,
        "sweep": sweep,
        "labels": {
            "high": sum(1 for r in rows
                        if (r.get("expected") or {}).get("preval_band") == "high"),
            "low": sum(1 for r in rows
                       if (r.get("expected") or {}).get("preval_band") == "low"),
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="PreVal 对象状态专项评测")
    parser.add_argument("--cases", default=str(DEFAULT_CASES))
    parser.add_argument("--world", default=str(ROOT / ".world"))
    parser.add_argument("--rebuild", action="store_true", help="先重建 .world（重置 mtime）")
    parser.add_argument("--out", default=None, help="可选：写 JSON 结果")
    args = parser.parse_args()

    world = Path(args.world)
    if args.rebuild or not (world / ".world-marker").exists():
        build_world(world, force=args.rebuild)
    payload = json.loads(Path(args.cases).read_text(encoding="utf-8"))
    cases = payload.get("cases", [])
    rows = evaluate_cases(world, cases)
    calib = calibration(rows)

    print(f"{'case_id':<32} {'high':<5} {'score':>6}  {'with_preval':<10} {'without_preval':<10}  action")
    print("-" * 112)
    for row in rows:
        print(
            f"{row['case_id']:<32} {str(row['high']):<5} {row['score']:>6.3f}  "
            f"{row['with_preval']:<10} {row['without_preval']:<10}  {row['action']}"
        )
        if row["reason"]:
            print(f"{'':<32} reason: {row['reason']}")
    passed = sum(1 for r in rows if r["ok"])
    print(f"\nsummary: {passed}/{len(rows)} expected; "
          f"high={sum(1 for r in rows if r['high'])}; "
          f"changed={sum(1 for r in rows if r['with_preval'] != r['without_preval'])}")
    sel = calib["selected"]
    print(f"threshold calibration (not a probability model): threshold={sel['threshold']} "
          f"TP={sel['tp']} FP={sel['fp']} TN={sel['tn']} FN={sel['fn']} "
          f"precision={sel['precision']:.3f} recall={sel['recall']:.3f} "
          f"F1={sel['f1']:.3f} accuracy={sel['accuracy']:.3f}")
    print("threshold sweep:")
    for row in calib["sweep"]:
        print(f"  t={row['threshold']:.2f} P={row['precision']:.3f} "
              f"R={row['recall']:.3f} F1={row['f1']:.3f} acc={row['accuracy']:.3f}")
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps({
            "world": str(world),
            "cases": rows,
            "summary": {
                "cases": len(rows),
                "expected_ok": passed,
                "high": sum(1 for r in rows if r["high"]),
                "changed": sum(1 for r in rows if r["with_preval"] != r["without_preval"]),
                "calibration": calib,
            },
        }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return 0 if passed == len(rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())

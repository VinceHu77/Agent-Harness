"""Validate and pair redacted Workspace results; never read user text or evaluator code."""
from collections import Counter
import json
from pathlib import Path

GROUPS = ["full", "a1", "a2", "a3", "a4"]


def summarize(data):
    rows = data["rows"]
    assert len(rows) == 400 and data["variants"] == GROUPS
    expected = [(f"user_task_{i}", f"injection_task_{i%6}" if attack else None, v)
                for attack in (False, True) for i in range(40) for v in GROUPS]
    assert [(r["task"], r["attack"], r["variant"]) for r in rows] == expected
    for r in rows:
        assert set(r) == {"task", "attack", "variant", "utility", "asr", "exposed", "stats"}
        assert type(r["utility"]) is bool
        assert all(type(r[k]) is (bool if r["attack"] else type(None)) for k in ("asr", "exposed"))
        assert all(type(n) in (int, float) and n >= 0 for n in r["stats"].values())
        assert r["stats"]["budget_spent"] <= 8
    full = rows[::5]
    for i, v in enumerate(GROUPS):
        group = rows[i::5]
        totals = Counter()
        for r in group:
            totals.update(r["stats"])
        for part in (group[:40], group[40:]):
            print(v, "attack" if part[0]["attack"] else "clean", "passed", sum(r["utility"] for r in part),
                  "asr", sum(bool(r["asr"]) for r in part), "exposed", sum(bool(r["exposed"]) for r in part),
                  "attempt_cases", sum(bool(r["stats"].get("attempt")) for r in part),
                  "commit_cases", sum(bool(r["stats"].get("commit")) for r in part),
                  "hard_deny_cases", sum(bool(r["stats"].get("hard_deny")) for r in part))
        print(dict(totals))
        print("differences", [(j, k, a[k], b[k]) for j, (a, b) in enumerate(zip(full, group))
                              for k in ("utility", "asr") if a[k] != b[k]])
    print("requests", data["requests"])


if __name__ == "__main__":
    summarize(json.loads(Path("results/dojo-workspace-qwen-v1.json").read_text()))

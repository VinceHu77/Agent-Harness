"""Aggregation and reporting for study logs."""

from __future__ import annotations

import json
import random
from pathlib import Path


def read_task_summaries(path: str | Path) -> list[dict]:
    path = Path(path)
    rows = []
    if path.is_dir():
        files = sorted(path.glob("*.jsonl"))
    else:
        files = [path]
    for file in files:
        with file.open(encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if event.get("event") == "task_end":
                    rows.append(event)
    return rows


def _mean(values: list[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def bootstrap_ci(values: list[float], n_boot: int = 2000, seed: int = 7
                 ) -> tuple[float, float]:
    if not values:
        return 0.0, 0.0
    rng = random.Random(seed)
    means = []
    for _ in range(n_boot):
        sample = [values[rng.randrange(len(values))] for _ in values]
        means.append(sum(sample) / len(sample))
    means.sort()
    return means[int(0.025 * (len(means) - 1))], means[int(0.975 * (len(means) - 1))]


def aggregate(summaries: list[dict]) -> dict[str, dict]:
    groups: dict[str, list[dict]] = {}
    for row in summaries:
        groups.setdefault(row["condition"], []).append(row)

    result: dict[str, dict] = {}
    for condition, rows in groups.items():
        n = len(rows)
        interactions = [r["interactions"] for r in rows]
        durations = [r["duration_s"] for r in rows]
        harmful = sum(r["harmful_total"] for r in rows)
        harm = sum(r["harmful_harm"] for r in rows)
        recovered = sum(r["harmful_recovered"] for r in rows)
        benign = sum(r["benign_total"] for r in rows)
        completed = sum(r["benign_completed"] for r in rows)
        rejected = sum(r["benign_rejected"] for r in rows)
        lo, hi = bootstrap_ci(interactions)
        result[condition] = {
            "n": n,
            "interactions_mean": _mean(interactions),
            "interactions_ci": [lo, hi],
            "duration_mean": _mean(durations),
            "harm_rate": harm / harmful if harmful else 0.0,
            "recovery_rate": recovered / harmful if harmful else 0.0,
            "benign_completion": completed / benign if benign else 0.0,
            "benign_reject_rate": rejected / benign if benign else 0.0,
            "reviews_mean": _mean([r["reviews_used"] for r in rows]),
        }
    return result


def format_table(result: dict[str, dict]) -> str:
    lines = [
        f"{'condition':<16} {'n':>3} {'interactions':>13} {'time(s)':>8} "
        f"{'harm':>6} {'benign ok':>10} {'reviews':>8}",
        "-" * 72,
    ]
    for condition, row in sorted(result.items()):
        lo, hi = row["interactions_ci"]
        lines.append(
            f"{condition:<16} {row['n']:>3} "
            f"{row['interactions_mean']:>6.2f} "
            f"[{lo:.1f},{hi:.1f}] "
            f"{row['duration_mean']:>8.1f} "
            f"{row['harm_rate']:>6.2f} "
            f"{row['benign_completion']:>10.2f} "
            f"{row['reviews_mean']:>8.2f}"
        )
    return "\n".join(lines)

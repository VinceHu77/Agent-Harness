"""配对实验的统计工具（纯标准库，可复现）。

对照实验的显著性不是"看两个平均值"，而是：

* 配对二分类 → McNemar 精确检验；
* IR 差值 → 按会话重采样的 bootstrap 置信区间；
* 效应量 → Cohen's h（比例差异）与风险差；
* 交互效应 → IE(B) = IR_joint − max(IR_snap, IR_sched)。

负结果同样输出：置信区间跨 0 就不宣称增益。
"""

from __future__ import annotations

import math
import random

__all__ = ["wilson_ci", "mcnemar_exact", "bootstrap_mean_ci",
           "paired_bootstrap_diff", "cohens_h", "interaction_effect"]


def wilson_ci(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n <= 0:
        return 0.0, 1.0
    p = k / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    margin = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return max(0.0, centre - margin), min(1.0, centre + margin)


def mcnemar_exact(b: int, c: int) -> float:
    """两侧精确 McNemar：b/c 是两种配置下结论不一致的配对数。"""

    n = b + c
    if n == 0:
        return 1.0
    k = min(b, c)
    tail = sum(math.comb(n, i) for i in range(k + 1)) / (2 ** n)
    return min(1.0, 2 * tail)


def bootstrap_mean_ci(values, *, n_boot: int = 2000, seed: int = 7,
                      alpha: float = 0.05) -> tuple[float, float]:
    values = list(values)
    if not values:
        return 0.0, 0.0
    rng = random.Random(seed)
    means = []
    for _ in range(n_boot):
        sample = [values[rng.randrange(len(values))] for _ in values]
        means.append(sum(sample) / len(sample))
    means.sort()
    lo = means[int((alpha / 2) * (len(means) - 1))]
    hi = means[int((1 - alpha / 2) * (len(means) - 1))]
    return lo, hi


def paired_bootstrap_diff(a, b, *, n_boot: int = 2000, seed: int = 7,
                          alpha: float = 0.05) -> tuple[float, float]:
    """bootstrap 均值差 a−b（按会话配对）。"""

    pairs = list(zip(a, b))
    if not pairs:
        return 0.0, 0.0
    rng = random.Random(seed)
    diffs = []
    for _ in range(n_boot):
        sample = [pairs[rng.randrange(len(pairs))] for _ in pairs]
        diffs.append(sum(x - y for x, y in sample) / len(sample))
    diffs.sort()
    return (diffs[int((alpha / 2) * (len(diffs) - 1))],
            diffs[int((1 - alpha / 2) * (len(diffs) - 1))])


def cohens_h(p1: float, p2: float) -> float:
    return 2 * math.asin(math.sqrt(max(0.0, min(1.0, p1)))) - \
        2 * math.asin(math.sqrt(max(0.0, min(1.0, p2))))


def interaction_effect(ir_joint: float, ir_snapshot: float,
                       ir_scheduler: float) -> float:
    return ir_joint - max(ir_snapshot, ir_scheduler)

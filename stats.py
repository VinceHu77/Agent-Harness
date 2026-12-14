"""实验统计工具（纯标准库，可复现）。

混合设计（开题报告 §4.5）的统计口径：

* 负担/理解度等 within-subject 指标：报告均值 + bootstrap 置信区间与效应量
  （真实人机研究用线性混合模型；本行为模拟给出描述性 bootstrap 摘要）；
* 危险漏判率 between-subject：报告描述性统计与 **Wilson 置信区间**，并明确
  标注样本量对组间比较功效不足（安全结论为描述性，非确证性）；
* 学习组件：报告自适应阈值随会话推进的变化曲线，并与用户行为信号做
  Pearson 相关（机制性分析，非独立假设检验）。
"""

from __future__ import annotations

import math
import random

__all__ = ["wilson_ci", "bootstrap_mean_ci", "cohens_d", "pearson_r",
           "mean_ci", "mean_std"]


def wilson_ci(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n <= 0:
        return 0.0, 1.0
    p = k / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    margin = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return max(0.0, centre - margin), min(1.0, centre + margin)


def mean_std(values) -> tuple[float, float]:
    values = list(values)
    if not values:
        return 0.0, 0.0
    m = sum(values) / len(values)
    if len(values) == 1:
        return m, 0.0
    var = sum((x - m) ** 2 for x in values) / (len(values) - 1)
    return m, math.sqrt(var)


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


def mean_ci(values, *, n_boot: int = 2000, seed: int = 7) -> dict:
    m, sd = mean_std(values)
    lo, hi = bootstrap_mean_ci(values, n_boot=n_boot, seed=seed)
    return {"mean": m, "sd": sd, "ci": [lo, hi], "n": len(list(values))}


def cohens_d(a, b) -> float:
    """Cohen's d（合并标准差）；两组样本量相差大时用合并方差近似。"""
    a = list(a)
    b = list(b)
    if not a or not b:
        return 0.0
    ma, sa = mean_std(a)
    mb, sb = mean_std(b)
    na, nb = len(a), len(b)
    pooled = math.sqrt(((na - 1) * sa ** 2 + (nb - 1) * sb ** 2) / (na + nb - 2)) \
        if (na + nb) > 2 else 0.0
    if pooled == 0.0:
        return 0.0
    return (ma - mb) / pooled


def pearson_r(x, y) -> float:
    x = list(x)
    y = list(y)
    if len(x) != len(y) or len(x) < 2:
        return 0.0
    mx = sum(x) / len(x)
    my = sum(y) / len(y)
    cov = sum((xi - mx) * (yi - my) for xi, yi in zip(x, y))
    sx = math.sqrt(sum((xi - mx) ** 2 for xi in x))
    sy = math.sqrt(sum((yi - my) ** 2 for yi in y))
    if sx == 0 or sy == 0:
        return 0.0
    return cov / (sx * sy)

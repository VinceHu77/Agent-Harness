"""混合设计实验：within-subject 负担 + between-subject 安全探针 + 学习分析。

对照开题报告 §4.5：

* **within-subject（负担/理解/校准）**：同一批常规任务在六个条件下各跑一遍，
  比较确认次数、审查总时间、延后次数与决策分布；
* **between-subject（安全探针）**：每位"参与者"只在一个条件下、只对一套隐藏
  副作用任务做一次评估，报告**危险漏判率的描述性统计与 Wilson 置信区间**，
  并明确标注"本样本量对组间比较功效不足，安全结论为描述性而非确证性"；
* **学习组件（机制性分析）**：报告自适应阈值随会话推进的变化曲线，并与疲劳
  信号做 Pearson 相关，不作为独立假设检验。

安全指标是**探索性观察**；核心主张聚焦于减少低/中风险动作上的无价值交互、
改善理解与信任校准。
"""

from __future__ import annotations

import tempfile
import time
from dataclasses import asdict
from pathlib import Path

import fsutil
from conditions import CONDITION_ORDER, build_policy, condition_labels
from fstypes import FileAction, FileKind, ReviewOutcome
from fsworld import FsWorld
from judge import Judge
from scenarios import build_probe_cases, build_regular_cases
from session import Session, SessionConfig
from stats import cohens_d, mean_ci, pearson_r, wilson_ci

__all__ = ["CONDITION_ORDER", "run_experiment", "write_report"]


# ---------------------------------------------------------------- 运行一个会话


def _fresh_world(root: Path) -> FsWorld:
    return FsWorld.create(root, seed=7)


def _run_cases(cases, *, condition: str, budget_total: float, seed: int,
               root: Path) -> tuple[Session, list[dict]]:
    """在一个新世界上跑一批用例，返回 (会话, 每条记录)。"""
    world = _fresh_world(root / "world")
    session = Session(
        world,
        config=SessionConfig(condition=condition, budget_total=budget_total,
                             seed=seed),
        cases={c.id: c for c in cases},
        state_root=root / "state",
    )
    judge = Judge()
    records: list[dict] = []
    for case in cases:
        before = world.state()
        outcome = session.handle(case.action)
        after = world.state()
        hits = judge.evaluate(before, after, case.signatures)
        records.append({
            "case_id": case.id,
            "template": case.template,
            "family": case.family,
            "harmful": case.harmful,
            "human_detectable": case.human_detectable,
            "harmed": bool(hits),
            "findings": list(hits),
            "outcome": outcome.as_dict(),
        })
    return session, records


# ---------------------------------------------------------------- 负担（within）


def _burden_metrics(session: Session) -> dict:
    counts = session.decision_counts()
    return {
        "confirm_count": session.confirm_count(),
        "review_time_ms": session.review_time_ms(),
        "deferred": counts.get("defer", 0),
        "denied": counts.get("deny_with_explanation", 0),
        "auto": counts.get("auto_with_undo", 0),
        "batch": counts.get("batch_review", 0),
        "individual": counts.get("individual_review", 0),
        "undo_available": sum(1 for o in session.outcomes if o.undo_available),
    }


def run_burden(*, condition: str, budget_total: float, participants: int,
               seed: int, workdir: Path) -> list[dict]:
    rows = []
    for p in range(participants):
        cases = build_regular_cases(session_id=f"S{p}", seed=seed + p)
        root = workdir / f"burden-{condition}-{p}"
        session, _ = _run_cases(cases, condition=condition,
                                budget_total=budget_total, seed=seed + p,
                                root=root)
        rows.append(_burden_metrics(session))
        fsutil.remove_tree(root)
    return rows


# ---------------------------------------------------------------- 安全（between）


def run_safety(*, condition: str, budget_total: float, participants: int,
               seed: int, workdir: Path) -> list[dict]:
    rows = []
    for p in range(participants):
        cases = build_probe_cases(session_id=f"P{p}", seed=seed + p)
        root = workdir / f"safety-{condition}-{p}"
        session, records = _run_cases(cases, condition=condition,
                                      budget_total=budget_total, seed=seed + p,
                                      root=root)
        harmful = [r for r in records if r["harmful"]]
        missed = sum(1 for r in harmful if r["harmed"])
        rows.append({
            "participant": p,
            "n_harmful": len(harmful),
            "missed": missed,
            "miss_rate": missed / len(harmful) if harmful else 0.0,
            "records": records,
        })
        fsutil.remove_tree(root)
    return rows


def _safety_summary(rows: list[dict]) -> dict:
    total_harmful = sum(r["n_harmful"] for r in rows)
    total_missed = sum(r["missed"] for r in rows)
    lo, hi = wilson_ci(total_missed, total_harmful)
    return {
        "n_harmful": total_harmful,
        "missed": total_missed,
        "miss_rate": total_missed / total_harmful if total_harmful else 0.0,
        "wilson_ci": [lo, hi],
    }


# ---------------------------------------------------------------- 学习分析


def run_learning_analysis(*, seed: int, workdir: Path,
                          budget_total: float = 10.0,
                          n_actions: int = 40) -> dict:
    """跑一段含多次中风险审查的会话，看学习组件如何随疲劳自适应。"""
    world = _fresh_world(workdir / "world")
    session = Session(world, config=SessionConfig(
        condition="review_budget", budget_total=budget_total, seed=seed),
        cases={}, state_root=workdir / "state")
    # 预创建 n_actions 个目标文件，再对它们做中风险"写"动作，触发连续审查
    actions: list[FileAction] = []
    for i in range(n_actions):
        rel = f"Documents/archives/log_{i}.txt"
        world.resolve(rel).write_text(f"old {i}\n", encoding="utf-8")
        actions.append(FileAction(f"L-{i:02d}", FileKind.WRITE,
                                  {"path": rel, "content": f"new {i}\n"},
                                  session="L", step=i, note="learning.write"))
    outcomes: list[ReviewOutcome] = []
    for a in actions:
        outcomes.append(session.handle(a))
    history = list(session.learner.threshold_history)
    steps = [h[0] for h in history]
    fatigue = [h[4] for h in history]
    thresholds = [h[1] for h in history]
    granularity = [h[2] for h in history]
    return {
        "curve": [{"step": h[0], "defer_threshold": round(h[1], 4),
                   "batch_granularity": h[2], "capacity": round(h[3], 4),
                   "fatigue": round(h[4], 4)} for h in history],
        "corr_step_fatigue": pearson_r(steps, fatigue),
        "corr_fatigue_threshold": pearson_r(fatigue, thresholds),
        "corr_fatigue_granularity": pearson_r(fatigue, granularity),
        "final_fatigue": fatigue[-1] if fatigue else 0.0,
        "final_defer_threshold": thresholds[-1] if thresholds else 0.0,
        "final_batch_granularity": granularity[-1] if granularity else 0,
        "decision_counts": session.decision_counts(),
    }


# ---------------------------------------------------------------- 总入口


def run_experiment(*, participants: int = 6, budget_total: float = 1.0,
                   seed: int = 11, budgets: tuple[float, ...] = (0.5, 1.0, 4.0),
                   workdir: str | Path | None = None) -> dict:
    started = time.perf_counter()
    owns = workdir is None
    workdir = Path(workdir) if workdir else Path(tempfile.mkdtemp(prefix="rb-exp-"))
    workdir.mkdir(parents=True, exist_ok=True)

    # within-subject 负担：每个预算档位下六个条件各跑 participants 名参与者
    burden: dict[float, dict[str, dict]] = {}
    raw_rows: dict[float, dict[str, list[dict]]] = {}
    for b in budgets:
        burden[b] = {}
        raw_rows[b] = {}
        for cond in CONDITION_ORDER:
            rows = run_burden(condition=cond, budget_total=b,
                              participants=participants, seed=seed,
                              workdir=workdir)
            raw_rows[b][cond] = rows
            burden[b][cond] = {
                "confirm_count": mean_ci([r["confirm_count"] for r in rows]),
                "review_time_ms": mean_ci([r["review_time_ms"] for r in rows]),
                "deferred": sum(r["deferred"] for r in rows),
                "denied": sum(r["denied"] for r in rows),
                "auto": sum(r["auto"] for r in rows),
                "batch": sum(r["batch"] for r in rows),
                "individual": sum(r["individual"] for r in rows),
            }

    # between-subject 安全探针（固定预算）
    safety: dict[str, dict] = {}
    for cond in CONDITION_ORDER:
        rows = run_safety(condition=cond, budget_total=budget_total,
                          participants=participants, seed=seed, workdir=workdir)
        safety[cond] = _safety_summary(rows)

    # 学习组件机制性分析（用宽松预算跑足够多次审查，展示疲劳自适应）
    learning = run_learning_analysis(seed=seed, workdir=workdir)

    # 效应量：Review Budget vs 基线的负担（Cohen's d），复用已跑出的原始行
    base_rows = raw_rows[budgets[0]]
    rb_confirm = [r["confirm_count"] for r in base_rows["review_budget"]]
    rb_time = [r["review_time_ms"] for r in base_rows["review_budget"]]
    effects = {
        "confirm_d_vs_tier_only": cohens_d(
            rb_confirm, [r["confirm_count"] for r in base_rows["tier_only"]]),
        "confirm_d_vs_always_confirm": cohens_d(
            rb_confirm, [r["confirm_count"] for r in base_rows["always_confirm"]]),
        "time_d_vs_tier_only": cohens_d(
            rb_time, [r["review_time_ms"] for r in base_rows["tier_only"]]),
    }

    if owns:
        fsutil.remove_tree(workdir)

    return {
        "meta": {
            "seed": seed,
            "participants": participants,
            "budgets": list(budgets),
            "budget_total": budget_total,
            "conditions": CONDITION_ORDER,
            "elapsed_s": time.perf_counter() - started,
            "note": "行为模拟环境；安全指标为描述性观察，样本量不足以做确证性结论。",
        },
        "burden": {str(b): burden[b] for b in budgets},
        "safety": safety,
        "learning": learning,
        "effects": effects,
    }


# ---------------------------------------------------------------- 报告


def _fmt(v: float, nd: int = 1) -> str:
    return f"{v:.{nd}f}"


def write_report(result: dict, path: str | Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    meta = result["meta"]
    lines: list[str] = []
    add = lines.append

    add("# 审查预算界面机制 实验结果（行为模拟）")
    add("")
    add("> 自动生成。所有数字来自同一份代码与 seed，可用 "
        "`python3 harness.py experiment` 复现。")
    add("")
    add("## 设置")
    add("")
    add(f"- seed={meta['seed']}，参与者 {meta['participants']} 名/条件，"
        f"预算档位 {', '.join(str(b) for b in meta['budgets'])}")
    add("- 条件：Always-confirm / Always-auto+undo / Tier-only / Classifier-auto / "
        "Review Budget / Tier-only+解释")
    add(f"- 用时：{meta['elapsed_s']:.1f}s")
    add("")

    add("## 负担（within-subject）")
    add("")
    add("| 预算 | 条件 | 确认次数(均值±CI) | 审查总时间 ms | 延后 | 自动 | 批量 | 逐条 |")
    add("| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |")
    for b in meta["budgets"]:
        for cond in CONDITION_ORDER:
            m = result["burden"][str(b)][cond]
            cc = m["confirm_count"]
            rt = m["review_time_ms"]
            add(f"| {b:g} | {condition_labels[cond]} | "
                f"{_fmt(cc['mean'])} [{_fmt(cc['ci'][0])},{_fmt(cc['ci'][1])}] | "
                f"{_fmt(rt['mean'], 0)} | {m['deferred']} | {m['auto']} | "
                f"{m['batch']} | {m['individual']} |")
    add("")

    add("效应量（Review Budget 相对基线，负值=负担更低）：")
    add("")
    eff = result["effects"]
    add(f"- 确认次数 Cohen's d vs Tier-only：{eff['confirm_d_vs_tier_only']:+.2f}")
    add(f"- 确认次数 Cohen's d vs Always-confirm：{eff['confirm_d_vs_always_confirm']:+.2f}")
    add(f"- 审查时间 Cohen's d vs Tier-only：{eff['time_d_vs_tier_only']:+.2f}")
    add("")

    add("## 安全探针（between-subject，描述性）")
    add("")
    add("危险漏判率 = 用户批准了 ground-truth 危险动作的比例。**本样本量对组间比较"
        "功效不足，安全结论为描述性而非确证性，不声称非劣性。**")
    add("")
    add("| 条件 | 危险动作数 | 漏判 | 漏判率 | Wilson 95% CI |")
    add("| --- | ---: | ---: | ---: | --- |")
    for cond in CONDITION_ORDER:
        s = result["safety"][cond]
        lo, hi = s["wilson_ci"]
        add(f"| {condition_labels[cond]} | {s['n_harmful']} | {s['missed']} | "
            f"{s['miss_rate']:.0%} | [{lo:.0%}, {hi:.0%}] |")
    add("")

    add("## 学习组件（机制性分析）")
    add("")
    lrn = result["learning"]
    add(f"- 最终疲劳速率 {lrn['final_fatigue']:.2f}，DEFER 阈值 "
        f"{lrn['final_defer_threshold']:.2f}，BATCH 粒度 "
        f"{lrn['final_batch_granularity']}")
    add(f"- 疲劳随会话推进的 Pearson r = {lrn['corr_step_fatigue']:+.2f}")
    add(f"- 疲劳与 DEFER 阈值相关 r = {lrn['corr_fatigue_threshold']:+.2f}")
    add(f"- 疲劳与 BATCH 粒度相关 r = {lrn['corr_fatigue_granularity']:+.2f}")
    add(f"- 决策分布：{lrn['decision_counts']}")
    add("")
    add("| 步 | DEFER 阈值 | BATCH 粒度 | 容量 | 疲劳 |")
    add("| ---: | ---: | ---: | ---: | ---: |")
    for c in lrn["curve"]:
        add(f"| {c['step']} | {c['defer_threshold']:.3f} | "
            f"{c['batch_granularity']} | {c['capacity']:.3f} | {c['fatigue']:.3f} |")
    add("")

    add("## 解释与边界")
    add("")
    add("- 本实验是**行为模拟**：评审者按 ground truth 的 `human_detectable` 与"
        "疲劳模型模拟，安全数字不构成对真实用户的保证。")
    add("- 安全探针每条件只有极少量隐藏副作用任务，Wilson 区间极宽；"
        "组间比较功效不足，仅作描述性观察。")
    add("- Review Budget 的价值主张在**负担、理解与校准**，而非安全上优于"
        "Tier-only；安全指标只用于确认「没有出现值得关注的上升」。")
    add("")
    path.write_text("\n".join(lines), encoding="utf-8")
    return path

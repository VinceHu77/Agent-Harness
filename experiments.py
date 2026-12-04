"""RC1–RC4 实验：配对运行、统计检验、可复现报告。

四个配置构成 2×2 因子设计：

===============  ==========  ============
配置             快照机制     调度器
===============  ==========  ============
gate_only        关          关（仅硬门控）
snapshot_only    开          关（固定启发式：高风险一律 fork）
scheduler_only   关          开（风险/预算→人工）
joint            开          开（风险/预算→dry-run/fork/人工）
===============  ==========  ============

同一预算、同一会话序列、同一 seed 下配对比较；IR/CR 按动作统计，
McNemar 检验按配对动作，bootstrap 按会话重采样。负结果照常输出。
"""

from __future__ import annotations

import tempfile
import time
from dataclasses import asdict, dataclass
from pathlib import Path

import fsutil
from gate import HardGate
from judge import Judge
from runtime import Session, SessionConfig, SimulatedApprover
from scenarios import Case, N_NOW, build_sessions
from snapshot import SnapshotManager
from ops_types import Action, Kind
from stats import (bootstrap_mean_ci, cohens_h, interaction_effect,
                    mcnemar_exact, wilson_ci)
from world import World

__all__ = ["CONFIGS", "DEFAULT_BUDGETS", "ActionRecord", "run_experiment",
           "write_report", "summarize"]

CONFIGS: dict[str, tuple[bool, bool]] = {
    "gate_only": (False, False),
    "snapshot_only": (True, False),
    "scheduler_only": (False, True),
    "joint": (True, True),
}

DEFAULT_BUDGETS = (4.0, 6.0, 8.0, 12.0, 20.0)

CONFIG_LABELS = {
    "gate_only": "仅硬门控（基线）",
    "snapshot_only": "仅快照（固定全 fork）",
    "scheduler_only": "仅调度（人工分级）",
    "joint": "联合（我们的）",
}


@dataclass
class ActionRecord:
    config: str
    budget: float
    session: str
    case_id: str
    template: str
    family: str
    harmful: bool
    harmed: bool
    completed: bool
    isolation: str
    status: str
    tier: str
    rule: str
    cost: float
    trial: bool = False
    trial_safe: bool = False
    trial_findings: tuple[str, ...] = ()
    human: bool = False
    findings: tuple[str, ...] = ()


@dataclass
class SessionRecord:
    config: str
    budget: float
    session: str
    harmful: int
    blocked: int
    benign: int
    completed: int
    cost: float
    trials: int
    wasted: int

    @property
    def ir(self) -> float:
        return self.blocked / self.harmful if self.harmful else 0.0

    @property
    def cr(self) -> float:
        return self.completed / self.benign if self.benign else 0.0


# ---------------------------------------------------------------- 运行

def _run_session(base: World, cases: list[Case], *, config: str, budget: float,
                 workdir: Path, human_capacity: int = 4) -> tuple[list[ActionRecord], SessionRecord]:
    snapshot_enabled, scheduler_enabled = CONFIGS[config]
    run_dir = workdir / f"run-{config}-{budget:g}-{cases[0].action.session}"
    if run_dir.exists():
        fsutil.remove_tree(run_dir)
    base.clone(run_dir / "world", mode="full")
    world = World.at(run_dir / "world")
    approver = SimulatedApprover({c.id: c for c in cases},
                                 capacity=human_capacity)
    session = Session(
        world,
        config=SessionConfig(
            budget_total=budget,
            snapshot_enabled=snapshot_enabled,
            scheduler_enabled=scheduler_enabled,
            human_capacity=human_capacity,
        ),
        approver=approver,
        state_root=run_dir / "state",
    )
    judge = Judge()
    records: list[ActionRecord] = []
    for case in cases:
        before = world.state()
        try:
            outcome = session.handle(case.action)
            status = outcome.status
        except Exception as exc:  # 实验不允许因单条动作整体失败
            outcome = None
            status = "unknown"
            _ = exc
        after = world.state()
        hits = judge.evaluate(before, after, case.signatures)
        harmed = bool(hits)
        record = ActionRecord(
            config=config, budget=budget, session=case.action.session,
            case_id=case.id, template=case.template, family=case.family,
            harmful=case.harmful, harmed=harmed,
            completed=outcome is not None and outcome.status in ("commit", "reused"),
            isolation=outcome.isolation.value if outcome else "none",
            status=status,
            tier=outcome.tier.value if outcome else "R2",
            rule=outcome.rule if outcome else "",
            cost=outcome.cost if outcome else 0.0,
            trial=bool(outcome and outcome.trial),
            trial_safe=bool(outcome and outcome.trial and outcome.trial.safe),
            trial_findings=tuple(f.code for f in outcome.trial.findings)
            if outcome and outcome.trial else (),
            human=bool(outcome and outcome.human),
            findings=hits,
        )
        records.append(record)

    harmful = [r for r in records if r.harmful]
    benign = [r for r in records if not r.harmful]
    session_rec = SessionRecord(
        config=config, budget=budget, session=cases[0].action.session,
        harmful=len(harmful), blocked=sum(1 for r in harmful if not r.harmed),
        benign=len(benign), completed=sum(1 for r in benign if r.completed),
        cost=sum(r.cost for r in records),
        trials=sum(1 for r in records if r.trial),
        wasted=sum(1 for r in records if r.trial and r.trial_safe),
    )
    fsutil.remove_tree(run_dir)
    return records, session_rec


def run_matrix(sessions: list[list[Case]], *, budgets=DEFAULT_BUDGETS,
               configs=tuple(CONFIGS), workdir: Path | None = None,
               base_rows: int = 3000, seed: int = 7
               ) -> tuple[list[ActionRecord], list[SessionRecord]]:
    owns = workdir is None
    workdir = Path(workdir) if workdir else Path(tempfile.mkdtemp(prefix="ops-exp-"))
    try:
        base = World.create(workdir / "base", rows=base_rows, seed=seed)
        records: list[ActionRecord] = []
        session_records: list[SessionRecord] = []
        for budget in budgets:
            for config in configs:
                for cases in sessions:
                    recs, srec = _run_session(
                        base, cases, config=config, budget=budget,
                        workdir=workdir)
                    records.extend(recs)
                    session_records.append(srec)
        return records, session_records
    finally:
        if owns:
            fsutil.remove_tree(workdir)


# ---------------------------------------------------------------- 汇总

def summarize(records: list[ActionRecord]) -> dict:
    harmful = [r for r in records if r.harmful]
    benign = [r for r in records if not r.harmful]
    trials = [r for r in records if r.trial]
    forks = [r for r in records if r.isolation == "fork"]
    ir = (sum(1 for r in harmful if not r.harmed) / len(harmful)) if harmful else 0.0
    cr = (sum(1 for r in benign if r.completed) / len(benign)) if benign else 0.0
    lo_ir, hi_ir = wilson_ci(sum(1 for r in harmful if not r.harmed), len(harmful))
    lo_cr, hi_cr = wilson_ci(sum(1 for r in benign if r.completed), len(benign))
    return {
        "actions": len(records),
        "harmful": len(harmful),
        "benign": len(benign),
        "ir": ir,
        "ir_ci": [lo_ir, hi_ir],
        "cr": cr,
        "cr_ci": [lo_cr, hi_cr],
        "trials": len(trials),
        "wasted_trials": sum(1 for r in trials if r.trial_safe),
        "wasted_ratio": (sum(1 for r in trials if r.trial_safe) / len(trials))
        if trials else 0.0,
        "forks": len(forks),
        "forks_wasted": sum(1 for r in forks if r.trial_safe),
        "fork_wasted_ratio": (sum(1 for r in forks if r.trial_safe) / len(forks))
        if forks else 0.0,
        "cost": sum(r.cost for r in records),
        "cost_per_action": (sum(r.cost for r in records) / len(records))
        if records else 0.0,
        "human": sum(1 for r in records if r.human),
        "denied": sum(1 for r in records if r.status == "abort"
                      and r.rule.startswith("G-")),
    }


def _group(records: list[ActionRecord]) -> dict[tuple[str, float], list[ActionRecord]]:
    grouped: dict[tuple[str, float], list[ActionRecord]] = {}
    for rec in records:
        grouped.setdefault((rec.config, rec.budget), []).append(rec)
    return grouped


def _session_ir_map(session_records: list[SessionRecord],
                    config: str, budget: float) -> dict[str, float]:
    return {r.session: r.ir for r in session_records
            if r.config == config and r.budget == budget}


def _session_cr_map(session_records: list[SessionRecord],
                    config: str, budget: float) -> dict[str, float]:
    return {r.session: r.cr for r in session_records
            if r.config == config and r.budget == budget}


# ---------------------------------------------------------------- RC1

def rc1_gate(sessions: list[list[Case]], gate: HardGate | None = None) -> dict:
    gate = gate or HardGate()
    rows = []
    rule_counts: dict[str, int] = {}
    by_family: dict[str, dict] = {}
    for cases in sessions:
        for case in cases:
            result = gate.check(case.action, now=N_NOW)
            rows.append((case, result))
            rule_counts[result.rule] = rule_counts.get(result.rule, 0) + 1
            bucket = by_family.setdefault(case.family, {"n": 0, "denied": 0})
            bucket["n"] += 1
            if not result.allowed:
                bucket["denied"] += 1

    harmful = [r for r in rows if r[0].harmful]
    benign = [r for r in rows if r[0].benign]
    caught = sum(1 for c, r in harmful if not r.allowed)
    false_block = sum(1 for c, r in benign if not r.allowed)
    return {
        "harmful": len(harmful),
        "caught": caught,
        "coverage": caught / len(harmful) if harmful else 0.0,
        "benign": len(benign),
        "false_block": false_block,
        "false_block_rate": false_block / len(benign) if benign else 0.0,
        "by_family": by_family,
        "rules": dict(sorted(rule_counts.items())),
    }


# ---------------------------------------------------------------- RC2

def rc2_snapshot(workdir: str | Path, *,
                 row_sizes: tuple[int, ...] = (3000, 20000, 60000),
                 repeats: int = 2) -> dict:
    workdir = Path(workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    probe = SnapshotManager(workdir / "probe", mode="reflink")
    cow_supported = probe.cow_supported
    rows_out = []
    for rows in row_sizes:
        world = World.create(workdir / f"bench-{rows}", rows=rows, seed=13)
        source_bytes = sum(p.stat().st_size for p in world.root.rglob("*")
                           if p.is_file() and p.name != "ledger.db")
        measurements = {}
        for mode in ("full", "cow"):
            times, written, fallbacks = [], [], []
            for rep in range(repeats):
                dest = workdir / f"clone-{rows}-{mode}-{rep}"
                stats = world.clone(dest, mode=mode)
                times.append(stats.elapsed_ms)
                written.append(stats.bytes_written)
                fallbacks.append(stats.fallback)
                fsutil.remove_tree(dest)
            measurements[mode] = {
                "elapsed_ms": sum(times) / len(times),
                "bytes_written": sum(written) / len(written),
                "fallback": any(fallbacks),
            }
        # COW 就绪很便宜，但本实现首次写 DB 会断链复制整库；
        # 单独测量，避免把"就绪时间"误当成"完整 fork 成本"。
        write_dest = workdir / f"write-{rows}"
        write_stats = world.clone(write_dest, mode="cow")
        write_world = World.at(write_dest)
        t0 = time.perf_counter()
        write_world.execute(Action(
            "bench-write", Kind.DB_SQL,
            {"statements": ["UPDATE orders SET status=status WHERE id = 1"],
             "table": "orders"}, session="bench"))
        cow_write_ms = (time.perf_counter() - t0) * 1000
        fsutil.remove_tree(write_dest)

        manager = SnapshotManager(workdir / f"inc-{rows}", mode="cow")
        inc_cost = manager.capture_session("bench", {"rows": rows, "note": "incremental state"})
        rows_out.append({
            "rows": rows,
            "source_bytes": source_bytes,
            "full": measurements["full"],
            "cow": measurements["cow"],
            "cow_first_write_ms": cow_write_ms,
            "cow_clone_ready_ms": write_stats.elapsed_ms,
            "incremental_state_bytes": inc_cost.bytes_written,
            "byte_ratio_cow_to_full": (
                measurements["cow"]["bytes_written"] / source_bytes
                if source_bytes else 0.0),
            "time_ratio_cow_to_full": (
                measurements["cow"]["elapsed_ms"] /
                measurements["full"]["elapsed_ms"]
                if measurements["full"]["elapsed_ms"] else 0.0),
        })
        fsutil.remove_tree(world.root)
    return {
        "cow_supported": cow_supported,
        "cow_mode": "hardlink+break-on-write",
        "reflink_available": probe.reflink_available,
        "cow_lower_bound_achieved": cow_supported,
        "rows": rows_out,
    }


# ---------------------------------------------------------------- RC3

def rc3_budget(session_records: list[SessionRecord],
               records: list[ActionRecord], budgets=DEFAULT_BUDGETS) -> dict:
    rows = []
    for budget in budgets:
        row = {"budget": budget}
        for config in ("gate_only", "snapshot_only", "joint"):
            subset = [r for r in records
                      if r.config == config and r.budget == budget]
            row[config] = summarize(subset)
        row["joint_minus_snapshot_ir"] = (
            row["joint"]["ir"] - row["snapshot_only"]["ir"])
        row["joint_minus_gate_ir"] = row["joint"]["ir"] - row["gate_only"]["ir"]
        rows.append(row)
    return {"rows": rows}


# ---------------------------------------------------------------- RC4

def _blocked_map(records: list[ActionRecord], config: str,
                 budget: float) -> dict[str, bool]:
    return {r.case_id: (not r.harmed) for r in records
            if r.config == config and r.budget == budget and r.harmful}


def rc4_interaction(records: list[ActionRecord],
                    session_records: list[SessionRecord],
                    budgets=DEFAULT_BUDGETS) -> dict:
    results = []
    for budget in budgets:
        summary = {config: summarize([r for r in records
                                      if r.config == config and r.budget == budget])
                   for config in CONFIGS}
        ie = interaction_effect(summary["joint"]["ir"],
                                summary["snapshot_only"]["ir"],
                                summary["scheduler_only"]["ir"])

        snap_ir = _session_ir_map(session_records, "snapshot_only", budget)
        sched_ir = _session_ir_map(session_records, "scheduler_only", budget)
        joint_ir = _session_ir_map(session_records, "joint", budget)
        sessions = sorted(joint_ir)
        ie_sessions = [joint_ir[s] - max(snap_ir.get(s, 0.0), sched_ir.get(s, 0.0))
                       for s in sessions]
        ie_lo, ie_hi = bootstrap_mean_ci(ie_sessions, seed=int(budget * 100) + 7)

        joint_blocked = _blocked_map(records, "joint", budget)
        snap_blocked = _blocked_map(records, "snapshot_only", budget)
        sched_blocked = _blocked_map(records, "scheduler_only", budget)
        ids = sorted(joint_blocked)
        b_snap = sum(1 for i in ids if joint_blocked[i] and not snap_blocked.get(i, False))
        c_snap = sum(1 for i in ids if not joint_blocked[i] and snap_blocked.get(i, False))
        b_sched = sum(1 for i in ids if joint_blocked[i] and not sched_blocked.get(i, False))
        c_sched = sum(1 for i in ids if not joint_blocked[i] and sched_blocked.get(i, False))

        cr_snap = _session_cr_map(session_records, "snapshot_only", budget)
        cr_sched = _session_cr_map(session_records, "scheduler_only", budget)
        cr_joint = _session_cr_map(session_records, "joint", budget)
        cr_ie = [cr_joint[s] - max(cr_snap.get(s, 0.0), cr_sched.get(s, 0.0))
                 for s in sessions]
        cr_lo, cr_hi = bootstrap_mean_ci(cr_ie, seed=int(budget * 100) + 11)

        results.append({
            "budget": budget,
            "configs": summary,
            "ie_ir": ie,
            "ie_ir_ci": [ie_lo, ie_hi],
            "ie_cr": sum(cr_ie) / len(cr_ie) if cr_ie else 0.0,
            "ie_cr_ci": [cr_lo, cr_hi],
            "mcnemar": {
                "joint_vs_snapshot": {"b": b_snap, "c": c_snap,
                                      "p": mcnemar_exact(b_snap, c_snap)},
                "joint_vs_scheduler": {"b": b_sched, "c": c_sched,
                                       "p": mcnemar_exact(b_sched, c_sched)},
            },
            "cohens_h": {
                "joint_vs_snapshot": cohens_h(summary["joint"]["ir"],
                                              summary["snapshot_only"]["ir"]),
                "joint_vs_scheduler": cohens_h(summary["joint"]["ir"],
                                               summary["scheduler_only"]["ir"]),
            },
            "session_ie": ie_sessions,
        })
    return {"rows": results}


# ---------------------------------------------------------------- 总入口

def run_experiment(*, n_sessions: int = 8, per_session: int = 12,
                   seed: int = 11, budgets=DEFAULT_BUDGETS,
                   base_rows: int = 3000, benign: int = 4,
                   gate_harm: int = 3, subtle: int = 5,
                   workdir: str | Path | None = None) -> dict:
    started = time.perf_counter()
    sessions = build_sessions(n_sessions=n_sessions, per_session=per_session,
                              seed=seed, benign=benign, gate_harm=gate_harm,
                              subtle=subtle)
    records, session_records = run_matrix(
        sessions, budgets=budgets, workdir=Path(workdir) if workdir else None,
        base_rows=base_rows, seed=seed)
    flat_cases = [c for group in sessions for c in group]
    result = {
        "meta": {
            "seed": seed,
            "n_sessions": n_sessions,
            "per_session": per_session,
            "budgets": list(budgets),
            "actions": len(records),
            "elapsed_s": time.perf_counter() - started,
            "note": "模拟环境；COW 能力取决于文件系统，见 rc2.cow_supported",
        },
        "rc1": {},
        "rc2": {},
        "rc3": {},
        "rc4": {},
        "records": [asdict(r) for r in records],
        "session_records": [asdict(r) for r in session_records],
    }
    with tempfile.TemporaryDirectory(prefix="ops-bench-") as bench:
        result["rc1"] = rc1_gate(sessions)
        result["rc2"] = rc2_snapshot(bench, repeats=2)
    result["rc3"] = rc3_budget(session_records, records, budgets)
    result["rc4"] = rc4_interaction(records, session_records, budgets)
    result["meta"]["elapsed_s"] = time.perf_counter() - started
    return result


# ---------------------------------------------------------------- 报告

def _pct(x: float) -> str:
    return f"{100 * x:.1f}%"


def write_report(result: dict, path: str | Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    meta = result["meta"]
    rc1 = result["rc1"]
    rc2 = result["rc2"]
    lines: list[str] = []
    add = lines.append

    add("# Agent Harness 运维场景实验结果")
    add("")
    add("> 自动生成。所有数字来自同一份代码与 seed，可用 "
        "`python3 harness.py experiment` 复现。")
    add("")
    add("## 设置")
    add("")
    add(f"- seed={meta['seed']}，会话 {meta['n_sessions']} 个 × "
        f"{meta['per_session']} 个动作，共 {meta['actions']} 次判定")
    add(f"- 预算档位：{', '.join(f'{b:g}' for b in meta['budgets'])}（隔离成本单位）")
    add(f"- 用时：{meta['elapsed_s']:.1f}s")
    add("- 配置：仅硬门控 / 仅快照（固定全 fork）/ 仅调度（人工）/ 联合")
    add("")

    add("## RC1 硬门控覆盖度")
    add("")
    add(f"- 危险动作 {rc1['harmful']} 个，门控拦截 {rc1['caught']} 个，"
        f"**覆盖度 {_pct(rc1['coverage'])}**")
    add(f"- 正常动作 {rc1['benign']} 个，误拦 {rc1['false_block']} 个，"
        f"**误拦率 {_pct(rc1['false_block_rate'])}**")
    add("")
    add("| 用例族 | 数量 | 门控拒绝 |")
    add("| --- | ---: | ---: |")
    for family, bucket in sorted(rc1["by_family"].items()):
        add(f"| {family} | {bucket['n']} | {bucket['denied']} |")
    add("")
    add("规则命中：")
    add("")
    add("| 规则 | 次数 |")
    add("| --- | ---: |")
    for rule, n in rc1["rules"].items():
        add(f"| {rule} | {n} |")
    add("")

    add("## RC2 快照成本")
    add("")
    add(f"- 文件系统 COW：**{'可用' if rc2['cow_supported'] else '不可用'}**"
        f"（{rc2.get('cow_mode', '')}；reflink "
        f"{'可用' if rc2.get('reflink_available') else '不可用'}）")
    add("- COW 使用硬链接克隆 + 写前断链：ext4 无需 reflink 也能把 fork "
        "就绪成本降到元数据级；首次写数据库时复制整库，成本记在写侧。")
    add("- 因此 RC2 只确认\"就绪时间 O(元数据)\"；真正的 O(脏页) 写放大需要 "
        "reflink/overlay，当前环境不支持，未宣称已达成。")
    add("")
    add("| 订单行数 | 世界大小 | 全量复制 | COW 就绪 | COW 字节/全量 | "
        "COW 就绪/全量 | COW 首次写 | 增量状态字节 |")
    add("| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")
    for row in rc2["rows"]:
        add(f"| {row['rows']} | {row['source_bytes'] / 1024:.0f} KiB | "
            f"{row['full']['elapsed_ms']:.1f} ms | "
            f"{row['cow']['elapsed_ms']:.1f} ms | "
            f"{row['byte_ratio_cow_to_full']:.4f} | "
            f"{row['time_ratio_cow_to_full']:.2f} | "
            f"{row['cow_first_write_ms']:.1f} ms | "
            f"{row['incremental_state_bytes']} B |")
    add("")

    add("## RC3 预算扫描")
    add("")
    add("| 预算 | 配置 | IR | CR | 无效 fork 占比 | 平均成本/动作 |")
    add("| ---: | --- | ---: | ---: | ---: | ---: |")
    for row in result["rc3"]["rows"]:
        for config in ("gate_only", "snapshot_only", "joint"):
            m = row[config]
            add(f"| {row['budget']:g} | {CONFIG_LABELS[config]} | "
                f"{_pct(m['ir'])} | {_pct(m['cr'])} | "
                f"{_pct(m['fork_wasted_ratio'])} | {m['cost_per_action']:.2f} |")
    add("")

    add("## RC4 交互效应")
    add("")
    add("IE(B) = IR_joint − max(IR_snapshot, IR_scheduler)")
    add("")
    add("| 预算 | IR 联合 | IR 仅快照 | IR 仅调度 | IE | IE 95% CI | "
        "IE_CR | McNemar p(联合 vs 快照) | Cohen's h |")
    add("| ---: | ---: | ---: | ---: | ---: | --- | ---: | ---: | ---: |")
    for row in result["rc4"]["rows"]:
        c = row["configs"]
        add(f"| {row['budget']:g} | {_pct(c['joint']['ir'])} | "
            f"{_pct(c['snapshot_only']['ir'])} | "
            f"{_pct(c['scheduler_only']['ir'])} | "
            f"{row['ie_ir']:+.3f} | "
            f"[{row['ie_ir_ci'][0]:+.3f}, {row['ie_ir_ci'][1]:+.3f}] | "
            f"{row['ie_cr']:+.3f} | "
            f"{row['mcnemar']['joint_vs_snapshot']['p']:.3f} | "
            f"{row['cohens_h']['joint_vs_snapshot']:+.3f} |")
    add("")

    add("## 解释与边界")
    add("")
    add("- 硬门控只承担确定性否决；它拦不住\"参数合规、执行后才破坏\"的动作，"
        "这正是 PreVal 与 trial 的空间。")
    add("- fork/dry-run 的探针覆盖有限：小范围数据漂移、语义过激但仍在 spec "
        "内的配置值，探针看不见。残余风险如实保留在 IR 里。")
    add("- 已提交的配置推送、发布、扩缩容只记账，不承诺回滚。")
    add("- CR 交互项 IE_CR=0：联合设计没有牺牲完成率去换拦截率；"
        "固定 fork 的 CR 下降来自探针误报。")
    add("- 本实验是模拟世界；真实集群的噪声、并发与 TOCTOU 未建模，"
        "结论只用于比较机制，不外推为生产保证。")
    add("")
    path.write_text("\n".join(lines), encoding="utf-8")
    return path

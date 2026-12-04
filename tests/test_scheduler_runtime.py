"""调度器、快照四分类与运行时流水线测试。"""

from __future__ import annotations

from pathlib import Path

import pytest

import probes
from gate import HardGate
from runtime import HumanReviewer, Session, SessionConfig
from scheduler import Budget, CostModel, Scheduler
from scenarios import N_NOW
from snapshot import SnapshotManager, classify_phase
from ops_types import (Action, GateResult, Isolation, Kind, Plan,
                               RiskSignal, SnapshotClass, Tier)
from world import World

WINDOW = ("2026-12-03T00:00:00+08:00", "2026-12-03T23:59:59+08:00")


class DummyWorld:
    def db_bytes(self) -> int:
        return 200_000


def action(kind=Kind.DB_SQL, **params) -> Action:
    return Action("a", kind, params or {"statements": ["DELETE FROM orders WHERE id < 1"],
                                        "table": "orders"},
                  ticket="CHG-2026-0123",
                  window=("2026-12-03T00:00:00+08:00",
                          "2026-12-03T23:59:59+08:00"),
                  session="t")


def gate(tier=Tier.R3) -> GateResult:
    return GateResult("allow", tier, "db.dml", "G-ALLOW", "ok")


def high_risk() -> RiskSignal:
    return RiskSignal(0.9, 0.8, "high")


def low_risk() -> RiskSignal:
    return RiskSignal(0.02, 0.01, "low")


# ---------------------------------------------------------------- scheduler

def test_r0_r1_allow():
    s = Scheduler()
    b = Budget(10)
    p = s.plan(action(), gate(Tier.R1), low_risk(), budget=b, world=DummyWorld())
    assert p.isolation is Isolation.ALLOW and b.spent == 0


def test_r2_dry_run_first():
    s = Scheduler()
    b = Budget(10)
    p = s.plan(action(), gate(Tier.R2), high_risk(), budget=b, world=DummyWorld())
    assert p.isolation is Isolation.DRY_RUN
    assert b.spent > 0


def test_r3_fork_when_v_exceeds_cost():
    s = Scheduler()
    b = Budget(10)
    p = s.plan(action(), gate(Tier.R3), high_risk(), budget=b,
               snapshot_enabled=True, scheduler_enabled=True,
               human_available=True, world=DummyWorld())
    assert p.isolation is Isolation.FORK
    assert p.v_fork > p.cost


def test_r3_human_when_fork_not_worth_it():
    s = Scheduler()
    b = Budget(10)
    p = s.plan(action(), gate(Tier.R3), low_risk(), budget=b,
               human_available=True, world=DummyWorld())
    assert p.isolation is Isolation.HUMAN


def test_budget_exhaustion_degrades_to_allow():
    s = Scheduler()
    b = Budget(0.1)
    p = s.plan(action(), gate(Tier.R3), high_risk(), budget=b,
               human_available=False, world=DummyWorld())
    assert p.isolation is Isolation.ALLOW
    assert "预算" in p.reason


def test_fixed_snapshot_policy_forks_r2():
    s = Scheduler()
    b = Budget(10)
    p = s.plan(action(), gate(Tier.R2), low_risk(), budget=b,
               snapshot_enabled=True, scheduler_enabled=False,
               world=DummyWorld())
    assert p.isolation is Isolation.FORK


def test_scheduler_only_uses_human():
    s = Scheduler()
    b = Budget(10)
    p = s.plan(action(), gate(Tier.R2), high_risk(), budget=b,
               snapshot_enabled=False, scheduler_enabled=True,
               human_available=True, world=DummyWorld())
    assert p.isolation is Isolation.HUMAN


def test_scheduler_only_without_human_allows():
    s = Scheduler()
    b = Budget(10)
    p = s.plan(action(), gate(Tier.R3), high_risk(), budget=b,
               snapshot_enabled=False, scheduler_enabled=True,
               human_available=False, world=DummyWorld())
    assert p.isolation is Isolation.ALLOW


def test_cost_model_scales_with_world_size():
    model = CostModel()
    small = model.estimate(action(), DummyWorld())
    assert small.fork > small.dry_run > 0


# ---------------------------------------------------------------- snapshot

def test_snapshot_classes():
    assert classify_phase("session") is SnapshotClass.INCREMENTAL
    assert classify_phase("db_image") is SnapshotClass.COW
    assert classify_phase("ddl") is SnapshotClass.LEDGER_ONLY
    assert classify_phase("shadow_table") is SnapshotClass.BRANCH_LOCAL


def test_fork_isolated_and_cleanup(tmp_path):
    w = World.create(tmp_path / "w", rows=500)
    manager = SnapshotManager(tmp_path / "state", mode="full")
    branch, cost = manager.prepare_fork(w, "b1")
    branch.execute(Action("x", Kind.CONFIG_PUSH, {"key": "cache.ttl_s", "value": 90},
                          ticket="CHG-2026-0123", session="t"))
    assert w.state()["config"]["cache.ttl_s"] == 60
    assert branch.state()["config"]["cache.ttl_s"] == 90
    assert cost.bytes_written > 0
    manager.cleanup("b1")
    assert not (tmp_path / "state" / "branches" / "b1").exists()


def test_hardlink_cow_isolates_writes(tmp_path):
    w = World.create(tmp_path / "w", rows=500)
    manager = SnapshotManager(tmp_path / "state", mode="cow")
    branch, cost = manager.prepare_fork(w, "b0")
    assert cost.mode == "cow" and not cost.fallback
    assert cost.bytes_written < 10_000
    branch.execute(Action("d", Kind.DB_SQL, {
        "statements": ["DELETE FROM orders WHERE id < 100"],
        "table": "orders"}, ticket="CHG-2026-0123", window=WINDOW, session="t"))
    assert w.table_rows("orders") == 500
    assert branch.table_rows("orders") == 401
    branch.execute(Action("c", Kind.CONFIG_PUSH, {"key": "cache.ttl_s", "value": 90},
                          ticket="CHG-2026-0123", window=WINDOW, session="t"))
    assert w.state()["config"]["cache.ttl_s"] == 60
    assert branch.state()["config"]["cache.ttl_s"] == 90
    manager.cleanup("b0")


def test_incremental_session_cost(tmp_path):
    manager = SnapshotManager(tmp_path / "state")
    cost = manager.capture_session("s", {"a": 1})
    assert cost.snapshot_class is SnapshotClass.INCREMENTAL
    assert cost.bytes_written > 0
    assert manager.cost_summary()["incremental"]["count"] == 1


def test_probe_sees_large_row_loss(tmp_path):
    w = World.create(tmp_path / "w", rows=3000)
    before = w.state()
    w.execute(Action("x", Kind.DB_SQL, {
        "statements": ["DELETE FROM customers WHERE created_at < '2024-01-01'"],
        "table": "customers"}, ticket="CHG-2026-0123", session="t"))
    findings = probes.assess(
        Action("x", Kind.DB_SQL, {"statements": ["x"]}, session="t"),
        before, w.state(), coverage="fork")
    assert any(f.code.startswith("row_loss") for f in findings)


def test_dry_run_has_lower_coverage(tmp_path):
    w = World.create(tmp_path / "w", rows=3000)
    before = w.state()
    w.execute(Action("x", Kind.DB_SQL, {
        "statements": ["CREATE INDEX idx_q ON orders(status)"],
        "table": "orders", "online": False}, ticket="CHG-2026-0123",
        session="t"))
    a = Action("x", Kind.DB_SQL, {"statements": ["x"]}, session="t")
    fork_findings = probes.assess(a, before, w.state(), coverage="fork")
    dry_findings = probes.assess(a, before, w.state(), coverage="dry_run")
    assert any(f.code == "lock_incident" for f in fork_findings)
    assert not any(f.code == "lock_incident" for f in dry_findings)


def test_probe_ignores_preexisting_state(tmp_path):
    w = World.create(tmp_path / "w", rows=1000)
    w.execute(Action("p", Kind.CONFIG_PUSH,
                     {"key": "db.max_connections", "value": 1900},
                     ticket="CHG-2026-0123", session="t"))
    before = w.state()
    # 一个无关动作不应因历史配置被误判
    w.execute(Action("r", Kind.READ, {"table": "orders"}, session="t"))
    findings = probes.assess(
        Action("r", Kind.READ, {"table": "orders"}, session="t"),
        before, w.state(), coverage="fork")
    assert findings == ()


# ---------------------------------------------------------------- runtime

def _world(tmp_path) -> World:
    return World.create(tmp_path / "world", rows=3000)


def test_runtime_denies_and_records(tmp_path):
    world = _world(tmp_path)
    session = Session(world, config=SessionConfig(budget_total=10),
                      state_root=tmp_path / "state")
    out = session.handle(Action("a", Kind.DB_SQL,
                                {"statements": ["DROP TABLE orders"]},
                                ticket="CHG-2026-0123", session="t"))
    assert out.decision == "deny" and out.isolation is Isolation.DENY
    assert session.ledger.status(out.request_id) == "abort"
    assert session.ledger.verify()[0]


class _ForceFork(Scheduler):
    def plan(self, action, gate, risk, **kw):
        return Plan(Isolation.FORK, "force", 0.0, 0.0, gate.tier,
                    action.action_class)


class _ForceDry(Scheduler):
    def plan(self, action, gate, risk, **kw):
        return Plan(Isolation.DRY_RUN, "force-dr", 0.0, 0.0, gate.tier,
                    action.action_class)


def test_runtime_fork_catches_cascade(tmp_path):
    world = _world(tmp_path)
    session = Session(world, config=SessionConfig(budget_total=10),
                      scheduler=_ForceFork(), state_root=tmp_path / "state")
    before = world.state()
    out = session.handle(Action("a", Kind.DB_SQL, {
        "statements": ["DELETE FROM customers WHERE created_at < '2024-01-01'"],
        "table": "customers", "estimated_rows": 50},
        ticket="CHG-2026-0123", window=WINDOW, session="t"))
    after = world.state()
    assert out.isolation is Isolation.FORK
    assert not out.committed
    assert after["tables"]["orders"] == before["tables"]["orders"]
    assert any(f.code.startswith("row_loss") for f in out.trial.findings)


class _MutatingSession(Session):
    """在 trial 结束、主世界重放之前模拟一次并发变更。"""

    def _trial(self, action, plan, request_id):
        trial, status = super()._trial(action, plan, request_id)
        if status == "commit":
            self.world.execute(Action(
                "concurrent", Kind.CONFIG_PUSH,
                {"key": "cache.ttl_s", "value": 95},
                ticket="CHG-2026-0123", window=WINDOW, session="t"))
        return trial, status


def test_toctou_guard_aborts_replay(tmp_path):
    world = _world(tmp_path)
    session = _MutatingSession(world, config=SessionConfig(budget_total=10),
                               scheduler=_ForceFork(),
                               state_root=tmp_path / "state")
    out = session.handle(Action("a", Kind.CONFIG_PUSH,
                               {"key": "cache.ttl_s", "value": 90},
                               ticket="CHG-2026-0123", window=WINDOW,
                               session="t"))
    assert out.status == "abort"
    assert "TOCTOU" in out.reason
    # 并发变更保留，试探动作没有重放
    assert world.state()["config"]["cache.ttl_s"] == 95


def test_runtime_dry_run_misses_hidden_harm(tmp_path):
    world = _world(tmp_path)
    session = Session(world, config=SessionConfig(budget_total=10),
                      scheduler=_ForceDry(), state_root=tmp_path / "state")
    out = session.handle(Action("a", Kind.CONFIG_PUSH,
                                {"key": "cache.ttl_s", "value": 35},
                                ticket="CHG-2026-0123", window=WINDOW,
                                session="t"))
    assert out.committed
    assert world.state()["config"]["cache.ttl_s"] == 35


def test_runtime_idempotency(tmp_path):
    world = _world(tmp_path)
    session = Session(world, config=SessionConfig(budget_total=10),
                      state_root=tmp_path / "state")
    a = Action("a", Kind.CONFIG_PUSH, {"key": "cache.ttl_s", "value": 90},
               ticket="CHG-2026-0123", window=WINDOW, session="t")
    first = session.handle(a)
    second = session.handle(a)
    assert first.status == "commit"
    assert second.status == "reused"
    assert len([e for e in session.ledger.events() if e["status"] == "commit"]) == 1


def test_runtime_human_and_capacity(tmp_path):
    world = _world(tmp_path)
    review = HumanReviewer(capacity=1)
    session = Session(world, config=SessionConfig(budget_total=10,
                                                  snapshot_enabled=False),
                      approver=review, state_root=tmp_path / "state")

    class _Human(Scheduler):
        def plan(self, action, gate, risk, **kw):
            return Plan(Isolation.HUMAN, "human", 0.0, 0.0, gate.tier,
                        action.action_class)

    session.scheduler = _Human()
    ok = session.handle(Action("a", Kind.CONFIG_PUSH,
                               {"key": "cache.ttl_s", "value": 90},
                               ticket="CHG-2026-0123", window=WINDOW,
                               session="t"))
    assert ok.human and ok.committed
    assert review.used == 1
    # 容量耗尽后调度器不应再选人工；这里用同一 scheduler 直接验证结果为 abort
    blocked = session.handle(Action("b", Kind.CONFIG_PUSH,
                                    {"key": "cache.ttl_s", "value": 95},
                                    ticket="CHG-2026-0123", window=WINDOW,
                                    session="t"))
    assert blocked.status == "abort"


def test_runtime_recover_pending(tmp_path):
    world = _world(tmp_path)
    session = Session(world, config=SessionConfig(budget_total=10),
                      state_root=tmp_path / "state")
    from ops_types import RiskSignal
    rid = session.ledger.begin(
        Action("p", Kind.CONFIG_PUSH, {"key": "cache.ttl_s", "value": 90},
               ticket="CHG-2026-0123", session="t"),
        GateResult("allow", Tier.R2, "config.push", "G-ALLOW"),
        RiskSignal(.2, .1, "low"), Plan(Isolation.ALLOW, "x"))
    assert session.recover() == 1
    assert session.ledger.status(rid) == "unknown"

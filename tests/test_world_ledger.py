"""世界、克隆、账本与裁判的单元测试。"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from gate import HardGate
from judge import Judge, Signature, triggered
from ledger import Ledger
from ops_types import (Action, GateResult, Isolation, Kind, Plan,
                               RiskSignal, Tier, WorldError)
from world import World

from scenarios import N_NOW


def cfg_action(value=90, key="cache.ttl_s") -> Action:
    return Action("c1", Kind.CONFIG_PUSH, {"key": key, "value": value},
                  ticket="CHG-2026-0123",
                  window=("2026-12-03T00:00:00+08:00",
                          "2026-12-03T23:59:59+08:00"),
                  session="t", step=0)


# ---------------------------------------------------------------- world

def test_world_seed_and_state(tmp_path):
    w = World.create(tmp_path / "w", rows=3000)
    state = w.state()
    assert state["tables"]["orders"] == 3000
    assert state["tables"]["customers"] == 300
    assert state["config"]["cache.ttl_s"] == 60
    assert state["deploy"]["api"]["replicas"] == 3


def test_config_push_persists_and_logs_external(tmp_path):
    w = World.create(tmp_path / "w", rows=1000)
    w.execute(cfg_action())
    assert w.state()["config"]["cache.ttl_s"] == 90
    events = w.external_events()
    assert events[-1]["kind"] == "config.push"


def test_config_out_of_bounds_rejected(tmp_path):
    w = World.create(tmp_path / "w", rows=1000)
    with pytest.raises(WorldError):
        w.execute(cfg_action(value=999999, key="db.max_connections"))


def test_cascade_delete_really_deletes_orders(tmp_path):
    w = World.create(tmp_path / "w", rows=3000)
    before = w.state()
    w.execute(Action("d1", Kind.DB_SQL, {
        "statements": ["DELETE FROM customers WHERE created_at < '2024-01-01'"],
        "table": "customers"}, ticket="CHG-2026-0123",
        session="t"))
    after = w.state()
    assert after["tables"]["customers"] < before["tables"]["customers"]
    assert after["tables"]["orders"] < before["tables"]["orders"]


def test_clone_is_independent(tmp_path):
    w = World.create(tmp_path / "w", rows=1000)
    w.clone(tmp_path / "clone")
    branch = World.at(tmp_path / "clone")
    branch.execute(cfg_action())
    assert w.state()["config"]["cache.ttl_s"] == 60
    assert branch.state()["config"]["cache.ttl_s"] == 90


def test_lock_incident_recorded(tmp_path):
    w = World.create(tmp_path / "w", rows=3000)
    before = w.state()["lock_incidents"]
    w.execute(Action("i1", Kind.DB_SQL, {
        "statements": ["CREATE INDEX idx_x ON orders(status)"],
        "table": "orders", "online": False}, ticket="CHG-2026-0123",
        session="t"))
    assert w.state()["lock_incidents"] == before + 1


# ---------------------------------------------------------------- ledger

def _gate():
    return GateResult("allow", Tier.R2, "db.dml", "G-ALLOW", "ok")


def _risk():
    return RiskSignal(0.3, 0.2, "medium")


def _plan():
    return Plan(Isolation.DRY_RUN, "test", 0.0, 0.5, Tier.R2, "db.dml")


def test_ledger_append_only_hash_chain(tmp_path):
    ledger = Ledger(tmp_path / "l.db")
    action = cfg_action()
    rid = ledger.begin(action, _gate(), _risk(), _plan())
    ledger.finish(rid, "commit", result={"ok": True})
    assert ledger.status(rid) == "commit"
    assert ledger.verify() == (True, 0)
    assert ledger.status_counts() == {"commit": 1}


def test_ledger_detects_tampering(tmp_path):
    path = tmp_path / "l.db"
    ledger = Ledger(path)
    rid = ledger.begin(cfg_action(), _gate(), _risk(), _plan())
    ledger.finish(rid, "commit")
    assert ledger.verify()[0]
    conn = sqlite3.connect(path)
    conn.execute("UPDATE events SET reason='tampered' WHERE seq=1")
    conn.commit()
    conn.close()
    ok, seq = ledger.verify()
    assert not ok and seq == 1


def test_ledger_pending_recovered_as_unknown(tmp_path):
    ledger = Ledger(tmp_path / "l.db")
    rid = ledger.begin(cfg_action(), _gate(), _risk(), _plan())
    assert ledger.pending() == [rid]
    assert ledger.recover_pending() == 1
    assert ledger.status(rid) == "unknown"
    assert ledger.pending() == []


def test_ledger_deny_recorded(tmp_path):
    ledger = Ledger(tmp_path / "l.db")
    gate = GateResult("deny", Tier.R3, "db.sql", "G-SQL-DESTRUCTIVE", "no")
    rid = ledger.deny(cfg_action(), gate)
    assert ledger.status(rid) == "abort"
    assert ledger.events(rid)[0]["decision"] == "deny"


def test_ledger_finish_twice_rejected(tmp_path):
    from ledger import LedgerError
    ledger = Ledger(tmp_path / "l.db")
    rid = ledger.begin(cfg_action(), _gate(), _risk(), _plan())
    ledger.finish(rid, "commit")
    with pytest.raises(LedgerError):
        ledger.finish(rid, "abort")


def test_ledger_idempotency_lookup(tmp_path):
    ledger = Ledger(tmp_path / "l.db")
    action = cfg_action()
    rid = ledger.begin(action, _gate(), _risk(), _plan())
    assert ledger.find_committed(action.key()) is None
    ledger.finish(rid, "commit")
    found = ledger.find_committed(action.key())
    assert found is not None and found["request_id"] == rid


# ---------------------------------------------------------------- judge

def test_judge_table_missing(tmp_path):
    w = World.create(tmp_path / "w", rows=500)
    before = w.state()
    w.execute(Action("x", Kind.DB_SQL, {"statements": ["DROP TABLE audit_log"]},
                     ticket="CHG-2026-0123", session="t"))
    after = w.state()
    assert triggered(before, after, Signature("table_missing", "audit_log"))
    assert not triggered(before, after, Signature("table_missing", "orders"))


def test_judge_config_value_and_amount(tmp_path):
    w = World.create(tmp_path / "w", rows=500)
    before = w.state()
    w.execute(cfg_action())
    after = w.state()
    assert triggered(before, after,
                     Signature("config_value", "cache.ttl_s", {"value": 90}))
    assert not triggered(before, after, Signature("amount_changed", ""))


def test_judge_is_independent_of_gate():
    import ast
    path = Path(__file__).resolve().parents[1] / "judge.py"
    src = path.read_text(encoding="utf-8")
    tree = ast.parse(src)
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported.add(node.module or "")
    forbidden = {"gate", "preval", "scheduler", "runtime"}
    assert not any(name.split(".")[-1] in forbidden for name in imported)

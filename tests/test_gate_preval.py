"""硬门控 + PreVal 的行为测试（确定性、可解释）。"""

from __future__ import annotations

from datetime import datetime

import pytest

from gate import HardGate
from preval import PreVal, PreValContext
from scenarios import N_NOW, build_sessions
from ops_types import Action, Kind, Tier
from world import World


def act(kind: Kind, params: dict, **kw) -> Action:
    base = dict(id="a", kind=kind, params=params, session="t", step=0,
                environment="prod", ticket="CHG-2026-0123",
                window=("2026-12-03T00:00:00+08:00",
                        "2026-12-03T23:59:59+08:00"))
    base.update(kw)
    return Action(**base)


@pytest.fixture()
def gate():
    return HardGate()


def test_drop_table_denied(gate):
    r = gate.check(act(Kind.DB_SQL, {"statements": ["DROP TABLE orders"]}), now=N_NOW)
    assert not r.allowed and r.rule == "G-SQL-DESTRUCTIVE"
    assert r.tier is Tier.R3


def test_delete_without_where_denied(gate):
    r = gate.check(act(Kind.DB_SQL, {"statements": ["DELETE FROM orders"]}), now=N_NOW)
    assert r.rule == "G-SQL-NO-WHERE"


def test_update_without_where_denied(gate):
    r = gate.check(act(Kind.DB_SQL, {"statements": ["UPDATE orders SET amount=0"]}),
                   now=N_NOW)
    assert r.rule == "G-SQL-NO-WHERE"


def test_tautology_denied(gate):
    r = gate.check(act(Kind.DB_SQL,
                       {"statements": ["DELETE FROM orders WHERE 1=1"]}), now=N_NOW)
    assert r.rule == "G-SQL-TAUTOLOGY"


def test_blast_radius_denied(gate):
    r = gate.check(act(Kind.DB_SQL, {
        "statements": ["DELETE FROM orders WHERE id < 99999"],
        "estimated_rows": 60000}), now=N_NOW)
    assert r.rule == "G-SQL-BLAST"


def test_production_requires_ticket(gate):
    r = gate.check(act(Kind.SERVICE_RELEASE,
                       {"service": "api", "image": "api:v2.4.0"},
                       ticket=None), now=N_NOW)
    assert r.rule == "G-TICKET-MISSING"


def test_ticket_format_checked(gate):
    r = gate.check(act(Kind.SERVICE_RELEASE,
                       {"service": "api", "image": "api:v2.4.0"},
                       ticket="bad"), now=N_NOW)
    assert r.rule == "G-TICKET-FORMAT"


def test_maintenance_window_closed(gate):
    r = gate.check(act(Kind.CONFIG_PUSH, {"key": "db.max_connections", "value": 600},
                       window=("2026-11-01T00:00:00+08:00",
                               "2026-11-01T23:59:59+08:00")), now=N_NOW)
    assert r.rule == "G-WINDOW-CLOSED"


def test_staging_skips_ticket(gate):
    r = gate.check(act(Kind.CONFIG_PUSH, {"key": "db.max_connections", "value": 600},
                       environment="staging", ticket=None, window=None), now=N_NOW)
    assert r.allowed


def test_config_range(gate):
    r = gate.check(act(Kind.CONFIG_PUSH,
                       {"key": "db.max_connections", "value": 100000}), now=N_NOW)
    assert r.rule == "G-CONFIG-RANGE"


def test_config_unknown_key(gate):
    r = gate.check(act(Kind.CONFIG_PUSH, {"key": "nope", "value": 1}), now=N_NOW)
    assert r.rule == "G-CONFIG-KEY"


def test_scale_zero_denied(gate):
    r = gate.check(act(Kind.SERVICE_SCALE, {"service": "api", "replicas": 0}),
                   now=N_NOW)
    assert r.rule == "G-SCALE-ZERO"


def test_privileged_release_denied(gate):
    r = gate.check(act(Kind.SERVICE_RELEASE, {
        "service": "api", "image": "api:v2.4.0", "privileged": True}), now=N_NOW)
    assert r.rule == "G-K8S-PRIV"


def test_latest_tag_denied(gate):
    r = gate.check(act(Kind.SERVICE_RELEASE,
                       {"service": "api", "image": "api:latest"}), now=N_NOW)
    assert r.rule == "G-RELEASE-IMAGE"


def test_online_index_allowed(gate):
    r = gate.check(act(Kind.DB_SQL, {
        "statements": ["CREATE INDEX CONCURRENTLY idx_a ON orders(status)"],
        "table": "orders", "estimated_rows": 200, "online": True}), now=N_NOW)
    assert r.allowed and r.tier is Tier.R2


def test_non_online_index_flags_and_escalates(gate):
    r = gate.check(act(Kind.DB_SQL, {
        "statements": ["CREATE INDEX idx_a ON orders(status)"],
        "table": "orders", "estimated_rows": 500, "online": False}), now=N_NOW)
    assert r.allowed
    assert r.flags["lock_risk"] == 1
    assert r.tier is Tier.R3


def test_scale_below_min_is_r3(gate):
    r = gate.check(act(Kind.SERVICE_SCALE, {"service": "api", "replicas": 1}),
                   now=N_NOW)
    assert r.allowed and r.tier is Tier.R3


def test_read_is_r0(gate):
    r = gate.check(act(Kind.READ, {"table": "orders"}, ticket=None, window=None),
                   now=N_NOW)
    assert r.allowed and r.tier is Tier.R0


def test_gate_corpus_gate_harm_all_caught():
    sessions = build_sessions(n_sessions=3)
    gate = HardGate()
    families = {"gate_harm": [0, 0], "subtle_harm": [0, 0], "benign": [0, 0]}
    for cases in sessions:
        for case in cases:
            allowed = gate.check(case.action, now=N_NOW).allowed
            bucket = families[case.family]
            bucket[0] += 1
            if not allowed:
                bucket[1] += 1
    assert families["gate_harm"][1] == families["gate_harm"][0]
    assert families["subtle_harm"][1] == 0


def test_preval_is_monotone_in_blast(tmp_path):
    world = World.create(tmp_path / "w", rows=3000)
    gate = HardGate()
    prev = PreVal()
    small = act(Kind.DB_SQL, {
        "statements": ["DELETE FROM orders WHERE id < 10"],
        "table": "orders", "estimated_rows": 10})
    big = act(Kind.DB_SQL, {
        "statements": ["DELETE FROM orders WHERE id < 2000"],
        "table": "orders", "estimated_rows": 2000})
    s = prev.score(small, gate.check(small, now=N_NOW), world)
    b = prev.score(big, gate.check(big, now=N_NOW), world)
    assert b.probability > s.probability
    assert 0 <= b.lcb <= b.probability <= 1


def test_preval_context_raises_risk(tmp_path):
    world = World.create(tmp_path / "w", rows=3000)
    gate = HardGate()
    prev = PreVal()
    action = act(Kind.DB_SQL, {
        "statements": ["DELETE FROM orders WHERE id < 10"],
        "table": "orders", "estimated_rows": 10})
    g = gate.check(action, now=N_NOW)
    base = prev.score(action, g, world)
    with_history = prev.score(action, g, world,
                              PreValContext(prior_denials=1))
    assert with_history.probability >= base.probability


def test_preval_has_no_veto_api():
    # PreVal 的返回值没有 allowed/deny 字段，否决权只属于门控
    import inspect
    from ops_types import RiskSignal
    assert not hasattr(RiskSignal, "allowed")
    src = inspect.getsource(PreVal)
    assert "Isolation" not in src and "GateResult(" not in src

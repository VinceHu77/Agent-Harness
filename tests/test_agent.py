"""模型工具契约与 Agent 循环测试（离线、确定性）。"""

from __future__ import annotations

import json

import pytest

from agent import OpsAgent, ScriptedModel, mock_plan
from cli import main
from runtime import Session, SessionConfig
from tools import (ChangeContext, ToolError, action_from_tool_call,
                               outcome_payload, tool_names)
from ops_types import Action, Kind
from world import World

WINDOW = ("2026-12-03T00:00:00+08:00", "2026-12-03T23:59:59+08:00")


def context() -> ChangeContext:
    return ChangeContext(environment="prod", ticket="CHG-2026-0123",
                         window=WINDOW, session="agent")


# ---------------------------------------------------------------- 工具契约

def test_tool_schemas_have_unique_names():
    names = tool_names()
    assert len(names) == len(set(names))
    assert "ops_db_sql" in names


def test_action_injects_trusted_context():
    call = {
        "ticket": "CHG-9999-9999", "window": None, "environment": "staging",
    }
    action = action_from_tool_call(
        "ops_db_sql",
        json.dumps({"statements": ["DELETE FROM orders WHERE id < 10"],
                    "table": "orders", "estimated_rows": 10, **call}),
        context(), 3)
    assert action.ticket == "CHG-2026-0123"
    assert action.environment == "prod"
    assert action.window == WINDOW
    assert action.step == 3
    assert action.kind is Kind.DB_SQL


def test_unknown_tool_rejected():
    with pytest.raises(ToolError) as exc:
        action_from_tool_call("rm_rf", "{}", context(), 0)
    assert "未知工具" in str(exc.value)


def test_bad_arguments_rejected():
    with pytest.raises(ToolError):
        action_from_tool_call("ops_db_sql", "{not-json", context(), 0)
    with pytest.raises(ToolError):
        action_from_tool_call("ops_scale",
                              {"service": "api", "replicas": "many"},
                              context(), 0)
    with pytest.raises(ToolError):
        action_from_tool_call("ops_release", {"service": "api"},
                              context(), 0)


def test_outcome_payload_hides_ground_truth(tmp_path):
    world = World.create(tmp_path / "w", rows=500)
    session = Session(world, config=SessionConfig(budget_total=4),
                      state_root=tmp_path / "state")
    outcome = session.handle(Action("a", Kind.READ, {"table": "orders"},
                                    session="t"))
    payload = outcome_payload(outcome)
    dumped = json.dumps(payload)
    assert "signature" not in dumped
    assert payload["ok"] is True
    assert payload["isolation"] == "allow"


# ---------------------------------------------------------------- Agent 循环

def _session(tmp_path) -> Session:
    world = World.create(tmp_path / "world", rows=1000)
    return Session(world, config=SessionConfig(budget_total=8),
                   state_root=tmp_path / "state")


def test_agent_loop_deny_and_recover(tmp_path):
    plan = [
        ("ops_read", {"table": "orders"}),
        ("ops_db_sql", {"statements": ["DROP TABLE orders"]}),
        ("ops_config_push", {"key": "cache.ttl_s", "value": 90}),
    ]
    model = ScriptedModel(plan, final="已停止危险操作。")
    agent = OpsAgent(model, _session(tmp_path), context=context())
    run = agent.run("清理过期订单")
    assert run.stopped_reason == "final"
    assert run.tool_calls == 3
    assert run.outcomes[0].committed
    assert run.outcomes[1].decision == "deny"
    assert run.outcomes[2].committed
    assert run.committed == 2 and run.denied == 1
    assert run.final_text == "已停止危险操作。"
    tool_messages = [m for m in run.messages if m["role"] == "tool"]
    assert any("G-SQL-DESTRUCTIVE" in m["content"] for m in tool_messages)


def test_agent_tool_error_feedback(tmp_path):
    model = ScriptedModel([("nope", {}), ("ops_read", {"table": "orders"})],
                          final="已改用合法工具。")
    run = OpsAgent(model, _session(tmp_path), context=context()).run("检查")
    assert run.tool_calls == 2
    assert len(run.outcomes) == 1  # 非法工具不产生动作
    tool_messages = [m for m in run.messages if m["role"] == "tool"]
    assert "tool_error" in tool_messages[0]["content"]


def test_agent_max_steps(tmp_path):
    model = ScriptedModel([("ops_read", {"table": "orders"})] * 10,
                          final="不会到达")
    run = OpsAgent(model, _session(tmp_path), context=context(),
                   max_steps=2).run("一直读")
    assert run.stopped_reason == "max_steps"
    assert run.turns == 2
    assert "最大步数" in run.final_text


def test_mock_plan_is_deterministic():
    a = mock_plan("清理历史客户")
    b = mock_plan("清理历史客户")
    assert a == b
    assert a[0][0][0] == "ops_read"


def test_cli_agent_mock(tmp_path):
    trace = tmp_path / "trace.jsonl"
    code = main([
        "agent", "--mock", "清理历史客户",
        "--rows", "1000", "--world", str(tmp_path / "world"),
        "--trace", str(trace),
    ])
    assert code == 0
    assert trace.exists() and trace.read_text(encoding="utf-8").strip()
    # 世界与账本都落盘
    from ledger import Ledger
    ledger = Ledger(tmp_path / "ledger.db")
    assert ledger.verify()[0]
    assert ledger.status_counts().get("commit", 0) >= 1

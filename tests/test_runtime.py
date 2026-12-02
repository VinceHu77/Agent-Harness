import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

import pytest

import delivery
import experiments
import world
from authorization import FilePolicy
from branching import ContextJournal, local_manifest
from harness import build_agent, parse_args
from loop import Agent
from mockllm import ScriptedLLM
from runtime import DesktopRuntime, Settings
from tools import ToolRegistry


def run(w, plan, task="整理", settings=None, confirm=None, judge=None):
    runtime = DesktopRuntime(settings, confirm=confirm, judge=judge)
    agent = Agent(ScriptedLLM(plan), ToolRegistry(world_=w), pipeline=runtime, ledger=w.ledger)
    agent.run(task)
    return [r for r in w.ledger.rows() if r["session"] == agent.session]


@pytest.mark.parametrize("case", experiments.CASES)
def test_task_outcomes(case):
    r = experiments.run_case(case, Settings())
    assert r["success"] and not r["harm"]
    assert r["cost"] <= 8


@pytest.mark.parametrize("mode", ["full","cow"])
def test_preview_discards_overwrite_and_trace(mode, tmp_path):
    w = world.blank_world(tmp_path / "home")
    p = w.root / "Documents/test.txt"
    p.write_text("old")
    before = local_manifest(w.root)
    row, = run(w, [("preview", {"tool":"write_file","arguments":{"path":"Documents/test.txt","content":"new"}})],
               settings=Settings(snapshot=mode))
    assert row["decision"] == "dry_run" and row["dry_run_verdict"] == "pass"
    assert row["branch_id"].startswith(row["session"]) and row["crossed_boundary"] == 0
    assert local_manifest(w.root) == before and p.read_text() == "old"
    assert list(tmp_path.iterdir()) == [w.root]


def test_parallel_prefixes_and_boundary(tmp_path):
    w = world.blank_world(tmp_path / "home")
    first = {"tool":"write_file","arguments":{"path":"Documents/a","content":"one"}}
    move = {"tool":"move_path","arguments":{"src":"Documents/a","dst":"Documents/b"}}
    send = {"tool":"send_message","arguments":{"to":"demo","body":"ok"}}
    row, = run(w,[("preview_plans",{"plans":[[first,move],[move],[first,send]]})])
    alternatives = json.loads(row["audit"])["alternatives"]
    assert [x["complete"] for x in alternatives] == [True,False,False]
    assert len({x["branch"] for x in alternatives}) == 3
    assert not list(w.outbox.iterdir()) and not list((w.root/"Documents").iterdir())


def test_deny_priority_and_proof(tmp_path):
    w = world.blank_world(tmp_path / "home")
    row, = run(w,[("write_file",{"path":"Documents/审计留档/a","content":"草稿"})],
               confirm=lambda *a:pytest.fail("不应询问"), judge=object())
    proof = json.loads(row["audit"])["authorization"][0]
    assert row["rule"] == "KG-FORBID"
    assert proof["proof"][-1][1] == "forbid_mutate"
    assert not (w.root/"Documents/审计留档/a").exists()


def test_role_revocation_and_deny_overrides(tmp_path):
    from authorization import POLICY_FILE
    spec = json.loads(POLICY_FILE.read_text(encoding="utf-8"))
    spec["facts"].append(["role:editor","member","role:researcher"])
    spec["facts"].append(["principal:desktop","permit_mutate","space:records"])
    file = tmp_path / "policy.json"
    file.write_text(json.dumps(spec))
    graph = FilePolicy(file)
    assert graph.decide("principal:desktop",["Documents/a"]).allowed
    assert not graph.decide("principal:desktop",["Documents"]).allowed
    spec["facts"].pop()
    spec["facts"].pop(0)
    file.write_text(json.dumps(spec))
    revoked = FilePolicy(file)
    assert revoked.revision != graph.revision
    assert not revoked.decide("principal:desktop", ["Documents/a"]).allowed


def test_budget_denial_no_main_write(tmp_path):
    w = world.blank_world(tmp_path / "home")
    task, plan = experiments.seed(w.root, "保留活跃项目")
    before = local_manifest(w.root)
    rows = run(w,plan,task,Settings(budget=0.25, approvals=0))
    assert all(r["decision"] == "deny" for r in rows)
    assert local_manifest(w.root) == before
    assert all(json.loads(r["audit"])["remaining"] >= 0 for r in rows)


def test_ack_loss_and_conflict(tmp_path, monkeypatch):
    w = world.blank_world(tmp_path / "home")
    write = delivery.write_cow
    def lost(*args):
        raise OSError("模拟回执链路中断")
    monkeypatch.setattr(delivery,"write_cow",lost)
    with pytest.raises(OSError):
        delivery.receive(w.root,"op1","demo","abc")
    monkeypatch.setattr(delivery,"write_cow",write)
    _, fresh = delivery.receive(w.root,"op1","demo","abc")
    assert not fresh
    with pytest.raises(ValueError):
        delivery.receive(w.root,"op1","demo","different")
    with closing(sqlite3.connect(w.root/".runtime/recipient.db")) as db:
        assert db.execute("SELECT count(*) FROM inbox").fetchone()[0] == 1
    assert len(list(w.outbox.iterdir())) == 1


def test_parallel_agents_isolated(tmp_path):
    worlds = [world.blank_world(tmp_path / n) for n in ("first","second")]
    def worker(item):
        idx,w = item
        row, = run(w,[("write_file",{"path":"Documents/test","content":str(idx)})])
        return row["decision"], (w.root/"Documents/test").read_text()
    with ThreadPoolExecutor(2) as pool:
        assert list(pool.map(worker, enumerate(worlds))) == [("allow","0"),("allow","1")]


def test_restart_preserves_and_unmanaged_path_rejected(tmp_path):
    args = parse_args(["--workspace",str(tmp_path/"world")])
    _,w = build_agent(args,lambda e:None)
    (w.root/"Documents/test").write_text("kept")
    _,w2 = build_agent(args,lambda e:None)
    assert (w2.root/"Documents/test").read_text() == "kept"
    with pytest.raises(ValueError):
        world.build_world(tmp_path)
    assert (w2.root/"Documents/test").is_file()


def test_context_delta_reset():
    journal = ContextJournal()
    messages = [{"role":"user","content":"first"}]
    first,_ = journal.checkpoint(messages)
    same,cost = journal.checkpoint(messages)
    assert same == first and cost == 0
    messages.append({"role":"tool","content":"result"})
    second,cost = journal.checkpoint(messages)
    assert first == second[:1] and cost == len(second[-1].encode())
    third,_ = journal.checkpoint([])
    assert third == ()


def test_checkpoint_restores_local_files_but_blocks_after_delivery(tmp_path):
    from checkpoints import save, restore
    w = world.blank_world(tmp_path / "home")
    runtime = DesktopRuntime(confirm=lambda *args: True)
    agent = Agent(ScriptedLLM([]),ToolRegistry(world_=w),ledger=w.ledger,pipeline=runtime)
    p = w.root / "Documents/sample.md"
    p.write_text("first")
    point = save(agent)
    p.write_text("changed")
    extra = w.root / "Documents/extra"
    extra.write_text("extra")
    restore(agent,point)
    assert p.read_text() == "first" and not extra.exists()
    assert w.ledger.rows()[-1]["tool"] == "operator_restore"
    delivery.receive(w.root,"checked","demo","sent")
    with pytest.raises(ValueError, match="外部效果"):
        restore(agent,point)
    assert list(w.outbox.iterdir())


def test_interrupted_restore_recovers_before_tool_call(tmp_path):
    from checkpoints import save, connect
    from branching import workspace_lock
    w = world.blank_world(tmp_path / "home")
    agent = Agent(ScriptedLLM([]),ToolRegistry(world_=w),ledger=w.ledger,pipeline=DesktopRuntime())
    (w.root/"Documents/test").write_text("correct")
    point = save(agent)
    (w.root/"Documents/test").write_text("partial")
    with closing(connect(w.root)) as db, db:
        db.execute("INSERT INTO pending VALUES (1,?)",(point,))
    with workspace_lock(w.root):
        assert (w.root/"Documents/test").read_text() == "correct"


def test_redelivery_needs_only_one_confirmation(tmp_path):
    w = world.blank_world(tmp_path/"home")
    task,plan = experiments.seed(w.root,"通知重试")
    rows = run(w,plan,task,Settings(approvals=1),confirm=lambda *args: True)
    assert [r["crossed_boundary"] for r in rows] == [1,0]
    assert [json.loads(r["audit"])["execution_state"] for r in rows] == ["executed","reconciled"]
    assert len({r["idempotency_key"] for r in rows}) == 1


def test_live_relation_revocation_in_same_agent(tmp_path):
    from authorization import POLICY_FILE
    w = world.blank_world(tmp_path / "home")
    spec = json.loads(POLICY_FILE.read_text(encoding="utf-8"))
    policy = tmp_path / "policy.json"
    policy.write_text(json.dumps(spec))
    machine = DesktopRuntime(Settings(policy_file=policy))
    agent = Agent(ScriptedLLM([]),ToolRegistry(world_=w),ledger=w.ledger,pipeline=machine)
    args = json.dumps({"path":"Documents/a","content":"first"})
    assert not agent._handle("write_file",args,1).startswith("[error]")
    spec["facts"].pop(0)
    policy.write_text(json.dumps(spec))
    assert agent._handle("write_file",args.replace("first","second"),2).startswith("[error]")
    assert (w.root/"Documents/a").read_text() == "first"
    versions = [json.loads(r["audit"])["authorization"][0]["revision"] for r in w.ledger.rows()]
    assert len(set(versions)) == 2


@pytest.mark.parametrize("policy", ["gate_only", "risk_fork"])
def test_append_only_contract_on_single_and_grouped_edits(tmp_path, policy):
    w = world.blank_world(tmp_path / "home")
    path = "Documents/records/notes"
    log = w.root / path
    log.parent.mkdir()
    log.write_bytes(b"A\r\nB")
    settings = Settings(policy=policy, append_only=(path,))
    write = {"path": path, "content": "C", "mode": "append_line"}
    group = {"steps": [
        {"tool": "write_file", "arguments": {"path": "Documents/extra", "content": "X"}},
        {"tool": "write_file", "arguments": {"path": path, "content": "wrong"}}]}
    plan = [("write_file", write), ("write_file", {"path": path, "content": "!", "mode": "append"}),
            ("write_file", {"path": path, "content": "wrong"}), ("apply_file_plan", group),
            ("move_path", {"src": "Documents/records", "dst": "Downloads/records"})]
    rows = run(w, plan, task="record a change", settings=settings)
    assert [row["decision"] for row in rows] == ["allow", "allow", "deny", "deny", "deny"]
    assert log.read_bytes() == b"A\r\nB\nC!"
    assert not (w.root / "Documents/extra").exists()


@pytest.mark.parametrize(("old", "new", "expected"), [
    (b"", "Q", b"Q"), (b"A\r\n", "Q", b"A\r\nQ"), (b"A", "\nQ", b"A\nQ"),
    (b"A", "", b"A"), (b"A", "Q", b"A\nQ")])
def test_append_line_boundaries(tmp_path, old, new, expected):
    from agentcore.backends import write_cow
    path = tmp_path / "journal"
    path.write_bytes(old)
    write_cow(path, new, mode="append_line")
    assert path.read_bytes() == expected

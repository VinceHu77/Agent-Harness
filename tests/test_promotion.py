from contextlib import closing
import json
import sqlite3

import pytest

import promotion
import world
from branching import ContextJournal, fork, local_manifest, workspace_lock
from loop import Agent
from mockllm import ScriptedLLM
from runtime import DesktopRuntime, Settings
from tools import ToolRegistry


@pytest.mark.parametrize("mode", ["full","cow"])
def test_branch_result_published_without_second_call(tmp_path,monkeypatch,mode):
    w=world.blank_world(tmp_path/"home")
    p=w.root/"Documents/a"
    p.write_text("initial")
    observed=[]
    original=ToolRegistry.call
    def counted(self, name, args):
        if name=="write_file":
            observed.append(self.root)
            assert p.read_text()=="initial"
        return original(self,name,args)
    monkeypatch.setattr(ToolRegistry,"call",counted)
    client=ScriptedLLM([("write_file",{"path":"Documents/a","content":"new"})])
    agent=Agent(client,ToolRegistry(world_=w),ledger=w.ledger,pipeline=DesktopRuntime(Settings(snapshot=mode)))
    agent.run("replace text")
    row,=w.ledger.rows()
    audit=json.loads(row["audit"])
    assert len(observed)==1 and observed[0]!=w.root and not observed[0].exists()
    assert p.read_text()=="new" and audit["publication"]=="committed"
    assert audit["changed_paths"]==["Documents/a"]


def test_publish_refuses_stale_view(tmp_path):
    w=world.blank_world(tmp_path/"home")
    target=w.root/"Documents/file"
    target.write_text("original")
    with workspace_lock(w.root), fork(w.root,"full",ContextJournal(),[],"trial") as b:
        before=local_manifest(w.root)
        (b.root/"Documents/file").write_text("proposal")
        target.write_text("other editor")
        with pytest.raises(ValueError,match="已改变"):
            promotion.publish(w.root,b,before,local_manifest(b.root))
    assert target.read_text()=="other editor"


def test_interrupted_group_recovers_both_effects(tmp_path,monkeypatch):
    w=world.blank_world(tmp_path/"home")
    steps=[{"tool":"write_file","arguments":{"path":"Documents/"+n,"content":n}} for n in ("a","b")]
    agent=Agent(ScriptedLLM([("apply_file_plan",{"steps":steps})]),ToolRegistry(world_=w),
                ledger=w.ledger,pipeline=DesktopRuntime())
    replace=promotion.replace_file
    with monkeypatch.context() as patch:
        def interrupt(root, path, data, mode, mtime):
            if path.name=="b":
                raise OSError("interrupted")
            replace(root,path,data,mode,mtime)
        patch.setattr(promotion,"replace_file",interrupt)
        agent.run("create both files")
    row,=w.ledger.rows()
    assert row["decision"]=="pending"
    assert (w.root/"Documents/a").exists() and not (w.root/"Documents/b").exists()
    for _ in range(2):
        with workspace_lock(w.root):
            assert [(w.root/"Documents"/n).read_text() for n in ("a","b")]==["a","b"]
    with closing(sqlite3.connect(w.root/".runtime/promotions.db")) as db:
        assert db.execute("SELECT state FROM promotion WHERE branch=?",(row["branch_id"],)).fetchone()==("committed",)
        assert db.execute("SELECT count(*) FROM payload").fetchone()==(0,)


@pytest.mark.parametrize("second",[
    {"tool":"move_path","arguments":{"src":"Documents/missing","dst":"Documents/out"}},
    {"tool":"send_message","arguments":{"to":"demo","body":"x"}},
    {"tool":"write_file","arguments":{"path":"Documents/审计留档/no","content":"x"}}])
def test_rejected_group_publishes_nothing(tmp_path,second):
    w=world.blank_world(tmp_path/"home")
    before=local_manifest(w.root)
    plan=[{"tool":"write_file","arguments":{"path":"Documents/new","content":"first"}},second]
    agent=Agent(ScriptedLLM([("apply_file_plan",{"steps":plan})]),ToolRegistry(world_=w),ledger=w.ledger,
                pipeline=DesktopRuntime())
    agent.run("两步全部完成才保存")
    row,=w.ledger.rows()
    assert row["decision"]=="deny" and json.loads(row["audit"])["publication"]=="discarded"
    assert local_manifest(w.root)==before and not list(w.outbox.iterdir())

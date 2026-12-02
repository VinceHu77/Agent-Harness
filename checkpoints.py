"""操作者检查点。内容寻址保存文件与消息；SQLite 保存清单与恢复意图。"""
from __future__ import annotations

from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import uuid

from branching import BOUNDARY, local_manifest, workspace_lock
import world


def connect(root):
    control = root / ".runtime"
    control.mkdir(exist_ok=True)
    db = sqlite3.connect(control / "checkpoints.db")
    db.executescript("""
        CREATE TABLE IF NOT EXISTS blobs(digest TEXT PRIMARY KEY, data BLOB NOT NULL);
        CREATE TABLE IF NOT EXISTS points(id TEXT PRIMARY KEY, state TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS pending(id INTEGER PRIMARY KEY CHECK(id=1), point TEXT NOT NULL);
    """)
    return db


def boundary_digest(root):
    history = {}
    for folder in sorted(BOUNDARY):
        if (root / folder).is_dir():
            history[folder] = world.tree_digest(root / folder)
    inbox = root / ".runtime/recipient.db"
    if inbox.exists():
        with closing(sqlite3.connect(inbox)) as db:
            history["inbox"] = list(db.execute("SELECT operation,payload FROM inbox ORDER BY operation"))
    return hashlib.sha256(json.dumps(history,sort_keys=True).encode()).hexdigest()


def save(agent):
    root = agent.tools.root
    with workspace_lock(root), closing(connect(root)) as db, db:
        files = local_manifest(root)
        for rel, digest in files.items():
            if digest == "dir" or db.execute("SELECT 1 FROM blobs WHERE digest=?", (digest,)).fetchone():
                continue
            data = (root / rel).read_bytes()
            if hashlib.sha256(data).hexdigest() != digest:
                raise ValueError("保存期间文件已变化，请重试")
            db.execute("INSERT INTO blobs VALUES (?,?)", (digest,data))
        messages = []
        for item in agent.messages:
            data = json.dumps(item,ensure_ascii=False).encode()
            key = hashlib.sha256(data).hexdigest()
            db.execute("INSERT OR IGNORE INTO blobs VALUES (?,?)", (key,data))
            messages.append(key)
        rows = agent.ledger.rows()
        state = {"files":files,"messages":messages,"recent":agent.recent,
                 "boundary":boundary_digest(root),"ledger_id":rows[-1]["id"] if rows else 0}
        key = uuid.uuid4().hex[:16]
        db.execute("INSERT INTO points VALUES (?,?)", (key,json.dumps(state)))
        return key


def apply_files(root, db, files):
    current = local_manifest(root)
    for rel in sorted(current,key=lambda p:len(Path(p).parts),reverse=True):
        p = world.assert_inside(rel,root)
        if rel not in files or (current[rel] == "dir") != (files[rel] == "dir"):
            if p.is_dir():
                p.rmdir()
            else:
                p.unlink()
    for rel, digest in sorted(files.items(),key=lambda item:len(Path(item[0]).parts)):
        p = world.assert_inside(rel,root)
        if digest == "dir":
            p.mkdir(exist_ok=True)
        elif current.get(rel) != digest:
            data, = db.execute("SELECT data FROM blobs WHERE digest=?",(digest,)).fetchone()
            if hashlib.sha256(data).hexdigest() != digest:
                raise ValueError("检查点文件哈希校验失败")
            with tempfile.NamedTemporaryFile(dir=root / ".runtime",delete=False) as tmp:
                tmp.write(data)
            try:
                os.replace(tmp.name,p)
            finally:
                Path(tmp.name).unlink(missing_ok=True)


def recover_pending(root):
    """启动或下次获取世界锁时收尾中断的恢复，重复应用同一清单是幂等的。"""
    if not (root / ".runtime/checkpoints.db").is_file():
        return
    with closing(connect(root)) as db, db:
        row = db.execute("SELECT state FROM points JOIN pending ON points.id=pending.point").fetchone()
        if row:
            apply_files(root,db,json.loads(row[0])["files"])
            db.execute("DELETE FROM pending")


def restore(agent, key):
    root = agent.tools.root
    with workspace_lock(root), closing(connect(root)) as db:
        row = db.execute("SELECT state FROM points WHERE id=?", (key,)).fetchone()
        if not row:
            raise ValueError("找不到检查点")
        state = json.loads(row[0])
        rows = agent.ledger.rows()
        if boundary_digest(root) != state["boundary"] or any(
                r["id"] > state["ledger_id"] and r["crossed_boundary"] for r in rows):
            raise ValueError("检查点后出现外部效果，需保留当前执行历史")
        messages = [json.loads(db.execute("SELECT data FROM blobs WHERE digest=?",(d,)).fetchone()[0])
                    for d in state["messages"]]
        with db:
            db.execute("INSERT OR REPLACE INTO pending VALUES (1,?)",(key,))
        recover_pending(root)
        agent.messages, agent.recent = messages, state["recent"]
        agent.ledger.record(request_id="restore-"+uuid.uuid4().hex, session=agent.session,
                            tool="operator_restore",decision="allow",reason=key)

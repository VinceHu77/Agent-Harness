"""在世界锁内发布已经观察过的文件差异。持久意图支持跨进程中断恢复。"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import stat
import tempfile
from contextlib import closing
from pathlib import Path

from branching import local_manifest
import world


class CommitPending(RuntimeError):
    """审核通过且已有持久意图，主线下次持锁时继续提交。"""


def connect(root):
    db = sqlite3.connect(root / ".runtime" / "promotions.db")
    db.execute("CREATE TABLE IF NOT EXISTS promotion (branch TEXT PRIMARY KEY, delta TEXT, state TEXT)")
    db.execute("CREATE TABLE IF NOT EXISTS payload (branch TEXT, path TEXT, data BLOB, PRIMARY KEY(branch,path))")
    return db


def replace_file(root, path, data, mode, mtime):
    with tempfile.NamedTemporaryFile(dir=root / ".runtime", delete=False) as tmp:
        staged = Path(tmp.name)
        tmp.write(data)
    try:
        os.chmod(staged, mode)
        os.utime(staged, ns=(mtime, mtime))
        os.replace(staged, path)
    finally:
        staged.unlink(missing_ok=True)


def finish(root, db, branch, delta):
    current = local_manifest(root)
    for rel, (before, after, *_) in delta.items():
        changing_type = before is not None and after is not None and ("dir" in (before, after))
        if current.get(rel) not in (before, after) and not (changing_type and rel not in current):
            raise ValueError(f"主目录在分支提交期间发生冲突 {rel}")
    # 只处理日志中的对象，目录通过 rmdir 验证为空。
    for rel in sorted(delta, key=lambda r:len(Path(r).parts), reverse=True):
        before, after, *_ = delta[rel]
        if current.get(rel) is None or current[rel] == after:
            continue
        p = world.assert_inside(rel, root)
        if current[rel] == "dir" and after != "dir":
            p.rmdir()
        elif after in (None, "dir"):
            p.unlink()
    for rel in sorted(delta, key=lambda r:len(Path(r).parts)):
        _, after, mode, mtime = delta[rel]
        if after is None or current.get(rel) == after:
            continue
        p = world.assert_inside(rel, root)
        if after == "dir":
            p.mkdir(exist_ok=True)
        else:
            data, = db.execute("SELECT data FROM payload WHERE branch=? AND path=?", (branch,rel)).fetchone()
            if hashlib.sha256(data).hexdigest() != after:
                raise ValueError("分支内容校验失败")
            replace_file(root,p,data,mode,mtime)
    final = local_manifest(root)
    if any(final.get(rel) != values[1] for rel,values in delta.items()):
        raise ValueError("提交终态与审核结果不一致")
    with db:
        db.execute("UPDATE promotion SET state='committed' WHERE branch=?", (branch,))
        db.execute("DELETE FROM payload WHERE branch=?", (branch,))


def recover(root):
    if not (root / ".runtime/promotions.db").is_file():
        return
    with closing(connect(root)) as db:
        for branch, delta in db.execute("SELECT branch,delta FROM promotion WHERE state='pending'").fetchall():
            finish(root,db,branch,json.loads(delta))


def publish(root, branch, before, after):
    if local_manifest(root) != before:
        raise ValueError("主目录自分支创建后已改变，请重新预演")
    changed = sorted(k for k in before.keys() | after.keys() if before.get(k) != after.get(k))
    delta = {}
    with closing(connect(root)) as db:
        with db:
            for rel in changed:
                digest = after.get(rel)
                mode = mtime = None
                if digest not in (None, "dir"):
                    p = world.assert_inside(rel,branch.root)
                    data = p.read_bytes()
                    if hashlib.sha256(data).hexdigest() != digest:
                        raise ValueError("审核之后分支内容已改变")
                    info = p.stat()
                    mode,mtime = stat.S_IMODE(info.st_mode), info.st_mtime_ns
                    db.execute("INSERT INTO payload VALUES (?,?,?)",(branch.lineage,rel,data))
                delta[rel] = (before.get(rel),digest,mode,mtime)
            db.execute("INSERT INTO promotion VALUES (?,?,'pending')",(branch.lineage,json.dumps(delta)))
        try:
            finish(root,db,branch.lineage,delta)
        except (OSError, ValueError, sqlite3.Error) as exc:
            raise CommitPending(f'分支提交等待恢复 {branch.lineage}') from exc
    return changed

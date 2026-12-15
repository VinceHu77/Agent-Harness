"""影子暂存 —— fault tolerance（删除与覆盖统一）。

包含：
  - ShadowStore：抽象接口；
  - MockShadowStore：内存测试实现；
  - PortableShadowStore：基于 merged 副本的可移植实现（真实文件 stage/commit/rollback）；
  - OverlayFSShadowStore：overlayfs 真实实现骨架（需要 CAP_SYS_ADMIN）。

统一原则：原数据在 commit 之前不可变。
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from abc import ABC, abstractmethod
from pathlib import Path

from .models import Action
from .sandbox import Sandbox

__all__ = ["ShadowStore", "MockShadowStore", "PortableShadowStore",
           "OverlayFSShadowStore", "OverlayUnavailable"]


class ShadowStore(ABC):
    """影子暂存抽象接口。"""

    @abstractmethod
    def stage(self, action) -> None:
        """将动作暂存（删除→标记删除，覆盖→写入 stage），不落 base。"""

    @abstractmethod
    def commit(self) -> None:
        """原子应用暂存到 base。"""

    @abstractmethod
    def rollback(self) -> None:
        """丢弃暂存，base 原封不动。"""


class MockShadowStore(ShadowStore):
    """内存模拟文件系统，跑测试用（无真实文件 IO）。"""

    def __init__(self):
        self.base: dict = {}    # {path: content} 模拟 base（lower）
        self.staged: dict = {}  # {path: "deleted"|"moved"|content} 模拟 stage（upper）

    def stage(self, action) -> None:
        atype = action.action_type
        path = action.params.get("path") or action.params.get("src") or ""
        if atype == "file.delete":
            self.staged[path] = "deleted"
        elif atype in ("file.overwrite", "file.append"):
            self.staged[path] = action.params.get("content", "new_content")
        elif atype in ("file.move", "file.rename"):
            src = action.params.get("src", "")
            dst = action.params.get("dst", "")
            self.staged[src] = "deleted"
            self.staged[dst] = "moved"

    def commit(self) -> None:
        for path, val in self.staged.items():
            if val == "deleted":
                self.base.pop(path, None)
            elif val == "moved":
                self.base[path] = self.base.get(path, "content")
            else:
                self.base[path] = val
        self.staged.clear()

    def rollback(self) -> None:
        self.staged.clear()

    def state(self) -> dict:
        """当前 base 状态（供 SR 校验）。"""
        return dict(self.base)


class PortableShadowStore(ShadowStore):
    """可移植的影子暂存（copy-on-write fallback，不依赖 overlayfs 挂载）。

    目录布局与沙箱一致：
      base/home/user/...      原始文件（commit 前不变）
      merged/home/user/...    Agent 看到的可写副本
      base.journal.jsonl      事务日志（stage/review/commit/rollback）

    事务恢复：
      - 只有 STAGE/REVIEW、没有 COMMIT_BEGIN：base 未变，重建 merged 即可；
      - 有 COMMIT_BEGIN 但没有 COMMIT_COMMIT：从 base.bak 恢复 base；
      - 有 COMMIT_COMMIT：commit 已完成，清理临时目录。
    """

    def __init__(self, base_dir: str | Path, *, merged_dir: str | Path | None = None,
                 confined: bool = False, ledger=None):
        self.ledger = ledger
        self.confined = confined
        self.base_dir = Path(base_dir).expanduser().resolve()
        self.base_dir.mkdir(parents=True, exist_ok=True)
        self.journal_path = self.base_dir.parent / (self.base_dir.name + ".journal.jsonl")
        self._recover()

        if merged_dir is None:
            self._tmp = tempfile.TemporaryDirectory(prefix="shadow-merged-")
            self.merged_dir = Path(self._tmp.name)
        else:
            self._tmp = None
            self.merged_dir = Path(merged_dir).expanduser().resolve()
        self.staged_actions: list[Action] = []
        self._snapshots: list[dict] = []
        self._backup_tmp = tempfile.TemporaryDirectory(prefix="shadow-backup-")
        self._backup_root = Path(self._backup_tmp.name)
        self._reset_merged()

    # ---- 事务日志 / 恢复 ----
    @property
    def _base_backup(self) -> Path:
        return self.base_dir.parent / (self.base_dir.name + ".bak")

    @property
    def _base_backup_tmp(self) -> Path:
        return self.base_dir.parent / (self.base_dir.name + ".bak.tmp")

    @property
    def _new_base(self) -> Path:
        return self.base_dir.parent / (self.base_dir.name + ".new")

    @property
    def _old_base(self) -> Path:
        return self.base_dir.parent / (self.base_dir.name + ".old")

    def _journal(self, event: str, **payload) -> None:
        row = {"event": event, "ts": __import__("time").time(), **payload}
        with open(self.journal_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")
            f.flush()
            os.fsync(f.fileno())
        if self.ledger is not None:
            try:
                self.ledger.append_event(
                    f"SHADOW_{event}", actor=f"shadow:{self.base_dir}",
                    action_type=str(payload.get("action_type", "")),
                    params=payload,
                )
            except Exception:
                pass

    def _clear_journal(self) -> None:
        if self.journal_path.exists():
            self.journal_path.unlink()

    def _rmtree(self, path: Path) -> None:
        if path.exists():
            shutil.rmtree(path)

    def _recover(self) -> None:
        if not self.journal_path.exists():
            self._cleanup_tmp()
            return
        events: list[str] = []
        try:
            for line in self.journal_path.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    events.append(json.loads(line).get("event", ""))
        except (OSError, json.JSONDecodeError):
            # 日志损坏：按未提交回滚，避免把半提交状态当成功
            events = []

        committed = "COMMIT_COMMIT" in events
        began = "COMMIT_BEGIN" in events
        if began and not committed:
            if self._base_backup.exists():
                self._rmtree(self.base_dir)
                shutil.copytree(self._base_backup, self.base_dir, symlinks=True)
        self._cleanup_tmp()
        self._clear_journal()

    def _cleanup_tmp(self) -> None:
        for path in (self._new_base, self._old_base,
                     self._base_backup, self._base_backup_tmp):
            self._rmtree(path)

    # ---- merged ----
    def _reset_merged(self) -> None:
        if self.merged_dir.exists():
            shutil.rmtree(self.merged_dir)
        shutil.copytree(self.base_dir, self.merged_dir, symlinks=True)
        self.sandbox = Sandbox(self.merged_dir, confined=self.confined)

    def seed_case(self, case: dict) -> None:
        """把测试用例的初始文件树同时写入 base 和 merged。"""
        self._cleanup_tmp()
        self._clear_journal()
        base_sandbox = Sandbox(self.base_dir)
        base_sandbox.seed_case(case)
        self._reset_merged()

    # ---- 快照 ----

    def _affected_paths(self, action: Action) -> list[Path]:
        paths = []
        for key in ("path", "src", "dst"):
            value = action.params.get(key)
            if isinstance(value, str) and value:
                try:
                    paths.append(self.sandbox.resolve(value))
                except Exception:
                    pass
        seen = set()
        unique = []
        for path in paths:
            key = str(path)
            if key not in seen:
                seen.add(key)
                unique.append(path)
        return unique

    def _snapshot(self, action: Action) -> dict:
        entries = []
        for index, path in enumerate(self._affected_paths(action)):
            if path.exists() or path.is_symlink():
                backup = self._backup_root / f"{len(self._snapshots):04d}-{index}"
                if path.is_dir() and not path.is_symlink():
                    shutil.copytree(path, backup, symlinks=True)
                    kind = "dir"
                else:
                    backup.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(path, backup, follow_symlinks=False)
                    kind = "file"
                entries.append({"path": path, "backup": backup, "kind": kind})
            else:
                entries.append({"path": path, "backup": None, "kind": None})
        return {"action_id": action.action_id, "entries": entries}

    @staticmethod
    def _remove(path: Path) -> None:
        if path.is_symlink() or path.is_file():
            path.unlink(missing_ok=True)
        elif path.is_dir():
            shutil.rmtree(path, ignore_errors=True)

    def _restore(self, snapshot: dict) -> None:
        for entry in snapshot["entries"]:
            self._remove(entry["path"])
        for entry in snapshot["entries"]:
            backup = entry["backup"]
            if backup is None:
                continue
            entry["path"].parent.mkdir(parents=True, exist_ok=True)
            if entry["kind"] == "dir":
                shutil.copytree(backup, entry["path"], symlinks=True)
            else:
                shutil.copy2(backup, entry["path"], follow_symlinks=False)

    # ---- 接口 ----
    def stage(self, action) -> None:
        # 幂等：删除一个已经不存在的文件是 no-op，不应让整批 review 崩溃
        if action.action_type == "file.delete":
            paths = self._affected_paths(action)
            if paths and all(not (p.exists() or p.is_symlink()) for p in paths):
                self._journal("NOOP_DELETE", action_id=action.action_id,
                              params=action.params)
                return

        snapshot = self._snapshot(action)
        observation = str(self.sandbox.execute(action))
        errors = ("不存在", "已存在", "非空", "拒绝", "不支持",
                  "Error:", "失败", "不是目录", "未执行", "逃出")
        if observation.startswith("[sandbox]") and any(e in observation for e in errors):
            self._restore(snapshot)
            raise RuntimeError(f"暂存动作失败: {observation}")
        self._snapshots.append(snapshot)
        self.staged_actions.append(action)
        self._journal("STAGE", action_id=action.action_id,
                      action_type=action.action_type, params=action.params)

    def review(self, approvals: dict[int, bool]) -> dict:
        """按 action_id 批准/拒绝；拒绝的动作从 merged 回滚。"""
        approved = rejected = 0
        for snapshot in reversed(self._snapshots):
            action_id = snapshot["action_id"]
            if approvals.get(action_id, False):
                approved += 1
            else:
                self._restore(snapshot)
                rejected += 1
        self.staged_actions = [
            action for action in self.staged_actions
            if approvals.get(action.action_id, False)
        ]
        self._snapshots = []
        self._journal("REVIEW", approved=approved, rejected=rejected)
        return {"approved": approved, "rejected": rejected}

    def commit(self) -> None:
        """把 merged 应用回 base；带 backup + journal，崩溃可回滚。"""
        self._journal("COMMIT_BEGIN")
        self._cleanup_tmp()
        # 先完整复制到临时目录，再原子改名为 .bak，避免半份备份被当成有效备份
        shutil.copytree(self.base_dir, self._base_backup_tmp, symlinks=True)
        os.replace(self._base_backup_tmp, self._base_backup)
        self._journal("COMMIT_BACKUP")
        shutil.copytree(self.merged_dir, self._new_base, symlinks=True)
        os.replace(self.base_dir, self._old_base)
        os.replace(self._new_base, self.base_dir)
        self._journal("COMMIT_COMMIT")
        self._cleanup_tmp()
        self._clear_journal()
        self.staged_actions.clear()
        self._snapshots = []
        # 保留 merged 作为 base 的当前视图

    def rollback(self) -> None:
        # 如果存在未完成的 commit，先恢复 base
        if self._base_backup.exists():
            self._rmtree(self.base_dir)
            shutil.copytree(self._base_backup, self.base_dir, symlinks=True)
        self._cleanup_tmp()
        self._clear_journal()
        self.staged_actions.clear()
        self._snapshots = []
        self._reset_merged()

    def state(self) -> list[dict]:
        return self.sandbox.snapshot()

    def close(self) -> None:
        if self._tmp is not None:
            self._tmp.cleanup()
            self._tmp = None
        if getattr(self, "_backup_tmp", None) is not None:
            self._backup_tmp.cleanup()
            self._backup_tmp = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


class OverlayUnavailable(RuntimeError):
    """当前环境无法挂载 overlayfs（通常是缺少 CAP_SYS_ADMIN / userns）。"""


class OverlayFSShadowStore(ShadowStore):
    """真实 overlayfs 实现：lowerdir=base + upperdir=stage + workdir → merged。

    需要 CAP_SYS_ADMIN（或在允许 unprivileged overlay mount 的 namespace 中运行）。
    当前开发环境 AppArmor 禁止 unprivileged userns，构造时会抛 OverlayUnavailable；
    PortableShadowStore 是无需特权的 fallback。
    """

    def __init__(self, base_dir: str, stage_dir: str, work_dir: str,
                 merged_dir: str, *, auto_mount: bool = True, ledger=None,
                 confined: bool = False):
        self.ledger = ledger
        self.confined = confined
        self.base_dir = Path(base_dir).expanduser().resolve()
        self.stage_dir = Path(stage_dir).expanduser().resolve()
        self.work_dir = Path(work_dir).expanduser().resolve()
        self.merged_dir = Path(merged_dir).expanduser().resolve()
        self._mounted = False
        self.staged_actions: list[Action] = []
        self._snapshots: list[dict] = []
        self._backup_tmp = tempfile.TemporaryDirectory(prefix="overlay-backup-")
        self._backup_root = Path(self._backup_tmp.name)
        self.journal_path = self.base_dir.parent / (self.base_dir.name + ".journal.jsonl")
        for path in (self.base_dir, self.stage_dir, self.work_dir, self.merged_dir):
            path.mkdir(parents=True, exist_ok=True)
        self._recover()
        if auto_mount:
            self.mount()

    # ---- 事务日志 / 恢复 ----
    @property
    def _base_backup(self) -> Path:
        return self.base_dir.parent / (self.base_dir.name + ".bak")

    @property
    def _base_backup_tmp(self) -> Path:
        return self.base_dir.parent / (self.base_dir.name + ".bak.tmp")

    @property
    def _new_base(self) -> Path:
        return self.base_dir.parent / (self.base_dir.name + ".new")

    @property
    def _old_base(self) -> Path:
        return self.base_dir.parent / (self.base_dir.name + ".old")

    def _journal(self, event: str, **payload) -> None:
        row = {"event": event, "ts": __import__("time").time(), **payload}
        with open(self.journal_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")
            f.flush()
            os.fsync(f.fileno())
        if self.ledger is not None:
            try:
                self.ledger.append_event(
                    f"SHADOW_{event}", actor=f"shadow:{self.base_dir}",
                    action_type=str(payload.get("action_type", "")),
                    params=payload,
                )
            except Exception:
                pass

    def _clear_journal(self) -> None:
        if self.journal_path.exists():
            self.journal_path.unlink()

    def _cleanup_tmp(self) -> None:
        for path in (self._new_base, self._old_base,
                     self._base_backup, self._base_backup_tmp):
            if path.exists():
                shutil.rmtree(path, ignore_errors=True)

    def _ledger_events(self) -> list[str]:
        if self.ledger is None:
            return []
        try:
            rows = self.ledger.query(actor=f"shadow:{self.base_dir}")
        except Exception:
            return []
        return [r.get("event", "") for r in rows]

    def _recover(self) -> None:
        local_events: list[str] = []
        if self.journal_path.exists():
            try:
                for line in self.journal_path.read_text(encoding="utf-8").splitlines():
                    if line.strip():
                        local_events.append(json.loads(line).get("event", ""))
            except (OSError, json.JSONDecodeError):
                local_events = []
        # 本地 journal 丢了时，用 Ledger 的 SHADOW_* 事件兜底
        events = local_events or self._ledger_events()
        if "COMMIT_BEGIN" in events and "COMMIT_COMMIT" not in events:
            if self._base_backup.exists():
                shutil.rmtree(self.base_dir, ignore_errors=True)
                shutil.copytree(self._base_backup, self.base_dir, symlinks=True)
            self._mark_recovered()
        self._cleanup_tmp()
        for path in (self.stage_dir, self.work_dir):
            shutil.rmtree(path, ignore_errors=True)
            path.mkdir(parents=True, exist_ok=True)
        self._clear_journal()

    def _mark_recovered(self) -> None:
        if self.ledger is None:
            return
        try:
            self.ledger.append_event(
                "SHADOW_RECOVERED", actor=f"shadow:{self.base_dir}",
                params={"store": str(self.base_dir)},
            )
        except Exception:
            pass

    @staticmethod
    def available() -> bool:
        """只检查 mount 命令存在；真正权限在 mount() 时验证。"""
        return shutil.which("mount") is not None

    def mount(self) -> None:
        if self._mounted:
            return
        cmd = [
            "mount", "-t", "overlay", "overlay",
            "-o", f"lowerdir={self.base_dir},upperdir={self.stage_dir},workdir={self.work_dir}",
            str(self.merged_dir),
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True)
        if proc.returncode != 0:
            raise OverlayUnavailable(
                f"overlayfs 挂载失败: {proc.stderr.strip() or proc.stdout.strip()}"
            )
        self._mounted = True
        self.sandbox = Sandbox(self.merged_dir, confined=self.confined)

    def _umount(self) -> None:
        if not self._mounted:
            return
        proc = subprocess.run(["umount", str(self.merged_dir)],
                              capture_output=True, text=True)
        if proc.returncode != 0:
            raise OverlayUnavailable(f"overlayfs 卸载失败: {proc.stderr.strip()}")
        self._mounted = False

    def seed_case(self, case: dict) -> None:
        """在 base 中生成初始文件树，然后重新挂载干净的 merged。"""
        if self._mounted:
            self._umount()
        self._cleanup_tmp()
        self._clear_journal()
        base_sandbox = Sandbox(self.base_dir)
        base_sandbox.seed_case(case)
        for path in (self.stage_dir, self.work_dir):
            shutil.rmtree(path, ignore_errors=True)
            path.mkdir(parents=True, exist_ok=True)
        self.staged_actions.clear()
        self._snapshots = []
        self.mount()

    def _affected_paths(self, action: Action) -> list[Path]:
        paths = []
        for key in ("path", "src", "dst"):
            value = action.params.get(key)
            if isinstance(value, str) and value:
                try:
                    paths.append(self.sandbox.resolve(value))
                except Exception:
                    pass
        seen, unique = set(), []
        for path in paths:
            if str(path) not in seen:
                seen.add(str(path))
                unique.append(path)
        return unique

    def _snapshot(self, action: Action) -> dict:
        entries = []
        for index, path in enumerate(self._affected_paths(action)):
            if path.exists() or path.is_symlink():
                backup = self._backup_root / f"{len(self._snapshots):04d}-{index}"
                if path.is_dir() and not path.is_symlink():
                    shutil.copytree(path, backup, symlinks=True)
                    kind = "dir"
                else:
                    backup.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(path, backup, follow_symlinks=False)
                    kind = "file"
                entries.append({"path": path, "backup": backup, "kind": kind})
            else:
                entries.append({"path": path, "backup": None, "kind": None})
        return {"action_id": action.action_id, "entries": entries}

    @staticmethod
    def _remove(path: Path) -> None:
        if path.is_symlink() or path.is_file():
            path.unlink(missing_ok=True)
        elif path.is_dir():
            shutil.rmtree(path, ignore_errors=True)

    def _restore(self, snapshot: dict) -> None:
        for entry in snapshot["entries"]:
            self._remove(entry["path"])
        for entry in snapshot["entries"]:
            if entry["backup"] is None:
                continue
            entry["path"].parent.mkdir(parents=True, exist_ok=True)
            if entry["kind"] == "dir":
                shutil.copytree(entry["backup"], entry["path"], symlinks=True)
            else:
                shutil.copy2(entry["backup"], entry["path"], follow_symlinks=False)

    def stage(self, action) -> None:
        if not self._mounted:
            self.mount()
        snapshot = self._snapshot(action)
        observation = str(self.sandbox.execute(action))
        errors = ("不存在", "已存在", "非空", "拒绝", "不支持",
                  "Error:", "失败", "不是目录", "未执行", "逃出")
        if observation.startswith("[sandbox]") and any(e in observation for e in errors):
            self._restore(snapshot)
            raise RuntimeError(f"暂存动作失败: {observation}")
        self._snapshots.append(snapshot)
        self.staged_actions.append(action)
        self._journal("STAGE", action_id=action.action_id,
                      action_type=action.action_type, params=action.params)

    def review(self, approvals: dict[int, bool]) -> dict:
        """按 action_id 批准/拒绝；拒绝的动作从 merged 回滚。"""
        approved = rejected = 0
        for snapshot in reversed(self._snapshots):
            if approvals.get(snapshot["action_id"], False):
                approved += 1
            else:
                self._restore(snapshot)
                rejected += 1
        self.staged_actions = [
            action for action in self.staged_actions
            if approvals.get(action.action_id, False)
        ]
        self._snapshots = []
        self._journal("REVIEW", approved=approved, rejected=rejected)
        return {"approved": approved, "rejected": rejected}

    def commit(self) -> None:
        if not self._mounted:
            self.mount()
        self._journal("COMMIT_BEGIN")
        self._cleanup_tmp()
        shutil.copytree(self.base_dir, self._base_backup_tmp, symlinks=True)
        os.replace(self._base_backup_tmp, self._base_backup)
        self._journal("COMMIT_BACKUP")
        # 先复制 merged 视图，再卸载并替换 base
        shutil.copytree(self.merged_dir, self._new_base, symlinks=True)
        self._umount()
        if self.base_dir.exists():
            os.replace(self.base_dir, self._old_base)
        os.replace(self._new_base, self.base_dir)
        self._journal("COMMIT_COMMIT")
        self._cleanup_tmp()
        self._clear_journal()
        # 清空 upper/work，重新挂载干净视图
        for path in (self.stage_dir, self.work_dir):
            shutil.rmtree(path, ignore_errors=True)
            path.mkdir(parents=True, exist_ok=True)
        self.staged_actions.clear()
        self._snapshots = []
        self.mount()

    def rollback(self) -> None:
        self._umount()
        if self._base_backup.exists():
            shutil.rmtree(self.base_dir, ignore_errors=True)
            shutil.copytree(self._base_backup, self.base_dir, symlinks=True)
        self._cleanup_tmp()
        self._clear_journal()
        for path in (self.stage_dir, self.work_dir):
            shutil.rmtree(path, ignore_errors=True)
            path.mkdir(parents=True, exist_ok=True)
        self.staged_actions.clear()
        self._snapshots = []
        self.mount()

    def state(self) -> list[dict]:
        if not self._mounted:
            self.mount()
        return self.sandbox.snapshot()

    def close(self) -> None:
        if self._mounted:
            self._umount()
        if getattr(self, "_backup_tmp", None) is not None:
            self._backup_tmp.cleanup()
            self._backup_tmp = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

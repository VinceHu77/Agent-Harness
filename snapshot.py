"""快照层：设计文档 §4 的四分类 + 分支准备成本测量。

四类状态的落点：

* ``INCREMENTAL``   会话状态 / 推理上下文 / dry-run 结果 → JSONL 增量追加；
* ``COW``           数据库镜像 / 依赖环境 / 测试基线 → 世界目录克隆；
* ``LEDGER_ONLY``   已提交 DDL / 配置推送 / 发布 → 只记账，不承诺回滚；
* ``BRANCH_LOCAL``  影子表中间数据 / 灰度临时产物 → 分支目录内，随分支丢弃。

``prepare_fork`` 的克隆成本由 ``fsutil`` 真实测量；reflink 不可用时
``fallback`` 为 True，实验据此报告"COW 下限未达成"，而不是编造数据。
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path

import fsutil
from ops_types import Action, SnapshotClass
from world import World

__all__ = ["SnapshotCost", "SnapshotManager", "classify_phase"]


@dataclass(frozen=True)
class SnapshotCost:
    snapshot_class: SnapshotClass
    detail: str
    bytes_written: int = 0
    files: int = 0
    elapsed_ms: float = 0.0
    mode: str = ""
    reflinked: int = 0
    fallback: bool = False

    def as_dict(self) -> dict:
        return {
            "class": self.snapshot_class.value,
            "detail": self.detail,
            "bytes": self.bytes_written,
            "files": self.files,
            "elapsed_ms": round(self.elapsed_ms, 3),
            "mode": self.mode,
            "reflinked": self.reflinked,
            "fallback": self.fallback,
        }


_PHASES = {
    "session": SnapshotClass.INCREMENTAL,
    "reasoning": SnapshotClass.INCREMENTAL,
    "dry_run_result": SnapshotClass.INCREMENTAL,
    "db_image": SnapshotClass.COW,
    "deps": SnapshotClass.COW,
    "baseline": SnapshotClass.COW,
    "committed": SnapshotClass.LEDGER_ONLY,
    "ddl": SnapshotClass.LEDGER_ONLY,
    "config": SnapshotClass.LEDGER_ONLY,
    "release": SnapshotClass.LEDGER_ONLY,
    "branch_artifact": SnapshotClass.BRANCH_LOCAL,
    "shadow_table": SnapshotClass.BRANCH_LOCAL,
    "canary": SnapshotClass.BRANCH_LOCAL,
}


def classify_phase(phase: str) -> SnapshotClass:
    return _PHASES.get(phase, SnapshotClass.BRANCH_LOCAL)


class SnapshotManager:
    def __init__(self, root: str | Path, *, mode: str = "cow") -> None:
        self.root = Path(root)
        self.mode = mode if mode in ("full", "reflink", "cow") else "full"
        self.branches = self.root / "branches"
        self.incremental = self.root / "incremental"
        self.branches.mkdir(parents=True, exist_ok=True)
        self.incremental.mkdir(parents=True, exist_ok=True)
        self._costs: list[SnapshotCost] = []
        self._cow_checked: bool | None = None
        self._reflink_checked: bool | None = None

    # ------------------------------------------------------------ 探测

    @property
    def cow_supported(self) -> bool:
        """硬链接 COW：写前断链，读时零拷贝。ext4 也可用。"""

        if self._cow_checked is None:
            self._cow_checked = fsutil.hardlink_supported(self.root / ".probe")
        return bool(self._cow_checked)

    @property
    def reflink_available(self) -> bool:
        if self._reflink_checked is None:
            self._reflink_checked = fsutil.reflink_supported(self.root / ".probe")
        return bool(self._reflink_checked)

    # ------------------------------------------------------------ 四分类

    def classes_for(self, action: Action, *, trial: bool) -> tuple[SnapshotClass, ...]:
        """一个动作会触及哪些快照类别（用于成本分解与文档对照）。"""

        classes = [SnapshotClass.INCREMENTAL]  # 会话状态始终追加
        if trial:
            classes.append(SnapshotClass.COW)
            classes.append(SnapshotClass.BRANCH_LOCAL)
        classes.append(SnapshotClass.LEDGER_ONLY)
        return tuple(dict.fromkeys(classes))

    def prepare_fork(self, world: World, branch_id: str, *,
                     mode: str | None = None) -> tuple[World, SnapshotCost]:
        branch_root = self.branches / branch_id
        dest = branch_root / "world"
        started = time.perf_counter()
        stats = world.clone(dest, mode=mode or self.mode)
        cost = SnapshotCost(
            snapshot_class=SnapshotClass.COW,
            detail=f"world clone ({stats.mode})",
            bytes_written=stats.bytes_written,
            files=stats.files,
            elapsed_ms=stats.elapsed_ms,
            mode=stats.mode,
            reflinked=stats.reflinked,
            fallback=stats.fallback,
        )
        self._costs.append(cost)
        return World.at(dest), cost

    def capture_session(self, session_id: str, state: dict,
                        *, kind: str = "session") -> SnapshotCost:
        path = self.incremental / f"{session_id}.jsonl"
        line = json.dumps({"ts": time.time(), "kind": kind, "state": state},
                          ensure_ascii=False, sort_keys=True) + "\n"
        started = time.perf_counter()
        with path.open("a", encoding="utf-8") as fh:
            fh.write(line)
        cost = SnapshotCost(
            snapshot_class=SnapshotClass.INCREMENTAL,
            detail=f"{kind} append",
            bytes_written=len(line.encode()),
            files=1,
            elapsed_ms=(time.perf_counter() - started) * 1000,
            mode="append",
        )
        self._costs.append(cost)
        return cost

    def capture_dry_run(self, session_id: str, action_id: str,
                        result: dict) -> SnapshotCost:
        return self.capture_session(session_id, {"action_id": action_id,
                                                 "result": result},
                                    kind="dry_run_result")

    def note_branch_artifact(self, branch_id: str, name: str,
                             payload: dict) -> SnapshotCost:
        base = self.branches / branch_id / "artifacts"
        base.mkdir(parents=True, exist_ok=True)
        data = json.dumps(payload, ensure_ascii=False, sort_keys=True)
        started = time.perf_counter()
        (base / f"{name}.json").write_text(data, encoding="utf-8")
        cost = SnapshotCost(
            snapshot_class=SnapshotClass.BRANCH_LOCAL,
            detail=f"artifact {name}",
            bytes_written=len(data.encode()),
            files=1,
            elapsed_ms=(time.perf_counter() - started) * 1000,
            mode="local",
        )
        self._costs.append(cost)
        return cost

    def note_ledger_only(self, count: int = 1) -> SnapshotCost:
        cost = SnapshotCost(SnapshotClass.LEDGER_ONLY,
                            f"ledger-only ×{count}", mode="ledger")
        self._costs.append(cost)
        return cost

    # ------------------------------------------------------------ 生命周期

    def commit_branch(self, branch_id: str) -> None:
        """分支的最终状态由运行时重放到主世界；这里只清理试探产物。"""

        self.cleanup(branch_id)

    def cleanup(self, branch_id: str) -> None:
        fsutil.remove_tree(self.branches / branch_id)

    def cleanup_all(self) -> None:
        for path in self.branches.iterdir():
            if path.is_dir():
                fsutil.remove_tree(path)

    # ------------------------------------------------------------ 成本

    def costs(self) -> tuple[SnapshotCost, ...]:
        return tuple(self._costs)

    def cost_summary(self) -> dict[str, dict]:
        summary: dict[str, dict] = {}
        for cost in self._costs:
            key = cost.snapshot_class.value
            entry = summary.setdefault(key, {"count": 0, "bytes": 0,
                                             "elapsed_ms": 0.0})
            entry["count"] += 1
            entry["bytes"] += cost.bytes_written
            entry["elapsed_ms"] += cost.elapsed_ms
        return summary

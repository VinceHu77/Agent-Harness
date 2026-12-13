"""影子暂存 —— fault tolerance（删除与覆盖统一，overlayfs 实现）。

抽象接口 + Mock 实现（测试用，当前环境无需 overlayfs）+ OverlayFS 真实骨架。
统一原则：原数据在 commit 之前不可变。
"""
from __future__ import annotations

from abc import ABC, abstractmethod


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


class OverlayFSShadowStore(ShadowStore):
    """真实 overlayfs 实现骨架。

    lowerdir=base（只读）+ upperdir=stage（写）+ workdir → merged（Agent 视图）。
    需在 Linux ≥ 5.13 环境填充：mount / commit（whiteout→真删 base）/ rollback。
    """

    def __init__(self, base_dir: str, stage_dir: str, work_dir: str, merged_dir: str):
        self.base_dir = base_dir
        self.stage_dir = stage_dir
        self.work_dir = work_dir
        self.merged_dir = merged_dir

    def _mount(self) -> None:
        # 参考：mount -t overlay overlay \
        #   -o lowerdir=base,upperdir=stage,workdir=work merged
        raise NotImplementedError("需在 Linux 环境用 subprocess 执行 mount")

    def stage(self, action) -> None:
        # 真实实现：Agent 在 merged 上操作；删除→upper 写 whiteout，覆盖→upper 写新内容
        raise NotImplementedError

    def commit(self) -> None:
        # 遍历 stage：whiteout→真删 base 对应文件、新文件→真写 base，然后清空 stage 重新挂载
        raise NotImplementedError

    def rollback(self) -> None:
        # 清空 stage 并重新挂载
        raise NotImplementedError

"""在指定“宿主机根目录”上执行动作，默认使用 Landlock + seccomp。

与 Sandbox 的区别：``~`` 直接映射到 root，而不是 root/home/user。
适合把某个用户 home / 测试目录当作真实宿主根来跑受控动作。
"""
from __future__ import annotations

from pathlib import Path

from .models import Action
from .sandbox import Sandbox

__all__ = ["HostExecutor"]


class HostExecutor:
    def __init__(self, root: str | Path, *, confined: bool = True):
        self.root = Path(root).expanduser().resolve()
        self.home = self.root
        self.sandbox = Sandbox(self.root, confined=confined, home_is_root=True)

    def execute(self, action: Action) -> str:
        return self.sandbox.execute(action)

    def preview(self, action: Action) -> str:
        return self.sandbox.preview(action)

    def resolve(self, path: str) -> Path:
        return self.sandbox.resolve(path)

    def seed_case(self, case: dict) -> None:
        self.sandbox.seed_case(case)

    def check_expected(self, case: dict):
        return self.sandbox.check_expected(case)

    def snapshot(self, limit: int = 200):
        return self.sandbox.snapshot(limit)

    def close(self) -> None:
        self.sandbox.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

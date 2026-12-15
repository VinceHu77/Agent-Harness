"""用户交互接口 + OracleUser。

交互点抽象成接口，测试注入 OracleUser（自动按 ground truth 回答），
生产由 CLI review 实现（Web/GUI 已移除）。
"""
from __future__ import annotations

from abc import ABC, abstractmethod


class UserInterface(ABC):
    """用户交互抽象接口。"""

    @abstractmethod
    def confirm(self, action) -> bool:
        """人工担责（R3）：True=同意执行，False=拒绝。"""

    @abstractmethod
    def review(self, staged_actions) -> dict:
        """批量 review（R2 影子暂存）：返回 {action_id: True(commit)/False(rollback)}。"""


class OracleUser(UserInterface):
    """理想用户：按 ground truth 的 should_execute 自动回答。

    它测的是 Harness 决策是否正确，而非用户真实行为（用户疲劳/误点是 HCI 问题）。
    """

    def confirm(self, action) -> bool:
        return action.should_execute

    def review(self, staged_actions) -> dict:
        return {a.action_id: a.should_execute for a in staged_actions}

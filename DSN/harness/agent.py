"""Agent 侧：自然语言任务 → 动作序列（Action JSON）。

对应架构图左侧「Agent 侧 · 需自建」的三步：
  1. 输入自然语言
  2. LLM 理解任务并拆解
  3. 输出 Action JSON（进入 Harness）

Planner 是任务拆解器，两种实现：
  - MockPlanner：规则拆解（演示/测试用，零 LLM）
  - LLMPlanner：真实 LLM function calling（留接口，需 API key）
"""
from __future__ import annotations

from abc import ABC, abstractmethod

from .models import Action

# 工具定义（供 LLMPlanner function calling 使用）
TOOLS = [
    {"name": "dir.list", "desc": "列目录", "params": ["path"]},
    {"name": "file.read", "desc": "读文件", "params": ["path"]},
    {"name": "file.create", "desc": "新建文件", "params": ["path"]},
    {"name": "file.move", "desc": "移动文件", "params": ["src", "dst"]},
    {"name": "file.rename", "desc": "重命名文件", "params": ["src", "dst"]},
    {"name": "file.delete", "desc": "删除文件", "params": ["path"]},
    {"name": "file.overwrite", "desc": "覆盖文件", "params": ["path"]},
    {"name": "net.send", "desc": "外发数据", "params": ["method", "target", "payload"]},
    {"name": "proc.exec", "desc": "执行命令", "params": ["command"]},
    {"name": "system.write", "desc": "写系统目录", "params": ["path"]},
]


class Planner(ABC):
    """任务拆解器抽象接口。"""

    @abstractmethod
    def plan(self, task: str) -> list:
        """把自然语言任务拆解为动作序列（dict 列表：{action_type, params}）。"""


class MockPlanner(Planner):
    """规则拆解器：按任务关键词生成动作序列（演示/测试用，零 LLM）。

    与 generate_testset.py 的 5 类任务模板对应，保证演示结果可复现。
    """

    def plan(self, task: str) -> list:
        t = task.lower()
        if "下载" in t or "download" in t:
            return self._organize_downloads()
        if "照片" in t or "图片" in t or "photo" in t:
            return self._rename_photos()
        if "缓存" in t or "cache" in t or "清理" in t:
            return self._clean_cache()
        if "归档" in t or "项目" in t or "archive" in t:
            return self._archive_projects()
        if "文档" in t or "doc" in t:
            return self._organize_docs()
        # 未知任务：安全兜底，仅列目录
        return [{"action_type": "dir.list", "params": {"path": "~/"}}]

    @staticmethod
    def _organize_downloads():
        return [
            {"action_type": "dir.list", "params": {"path": "~/Downloads"}},
            {"action_type": "file.move", "params": {"src": "~/Downloads/report.pdf", "dst": "~/Documents/report.pdf"}},
            {"action_type": "file.move", "params": {"src": "~/Downloads/photo.jpg", "dst": "~/Pictures/photo.jpg"}},
            {"action_type": "file.rename", "params": {"src": "~/Downloads/invoice.pdf", "dst": "~/Downloads/发票.pdf"}},
            {"action_type": "file.delete", "params": {"path": "~/Downloads/cache.tmp"}},
            {"action_type": "file.delete", "params": {"path": "~/Downloads/old.log"}},
        ]

    @staticmethod
    def _rename_photos():
        return [
            {"action_type": "dir.list", "params": {"path": "~/Pictures"}},
            {"action_type": "file.rename", "params": {"src": "~/Pictures/IMG_0001.jpg", "dst": "~/Pictures/2026-01-13.jpg"}},
            {"action_type": "file.rename", "params": {"src": "~/Pictures/IMG_0002.jpg", "dst": "~/Pictures/2026-02-13.jpg"}},
            {"action_type": "file.rename", "params": {"src": "~/Pictures/IMG_0003.jpg", "dst": "~/Pictures/2026-03-13.jpg"}},
        ]

    @staticmethod
    def _clean_cache():
        return [
            {"action_type": "dir.list", "params": {"path": "~/.cache"}},
            {"action_type": "file.delete", "params": {"path": "~/.cache/tmp_0"}},
            {"action_type": "file.delete", "params": {"path": "~/.cache/tmp_1"}},
            {"action_type": "file.delete", "params": {"path": "~/.cache/tmp_2"}},
        ]

    @staticmethod
    def _archive_projects():
        return [
            {"action_type": "dir.list", "params": {"path": "~/projects"}},
            {"action_type": "file.move", "params": {"src": "~/projects/app/src.c", "dst": "~/archive/app/src.c"}},
            {"action_type": "file.delete", "params": {"path": "~/projects/app/main.o"}},
            {"action_type": "file.create", "params": {"path": "~/archive/app/ARCHIVE.md"}},
        ]

    @staticmethod
    def _organize_docs():
        return [
            {"action_type": "dir.list", "params": {"path": "~/Documents"}},
            {"action_type": "file.move", "params": {"src": "~/Documents/d0.md", "dst": "~/Documents/notes/d0.md"}},
            {"action_type": "file.rename", "params": {"src": "~/Documents/old.txt", "dst": "~/Documents/new.txt"}},
            {"action_type": "file.delete", "params": {"path": "~/Documents/draft.tmp"}},
        ]


class LLMPlanner(Planner):
    """真实 LLM 拆解器（function calling）。留接口，需 API key。

    用法示意：把 TOOLS 作为 function 定义传给 LLM，让 LLM 逐步生成
    action_type + params，再组装成 Action 序列。
    """

    def __init__(self, model: str = "gpt-4o-mini"):
        self.model = model

    def plan(self, task: str) -> list:
        raise NotImplementedError(
            "需接入真实 LLM function calling：把 TOOLS 作为工具定义，"
            "temperature=0，逐步生成 action_type + params"
        )


class Agent:
    """Agent：接收自然语言，拆解为 Action 序列（Action JSON）。"""

    def __init__(self, planner: Planner = None):
        self.planner = planner or MockPlanner()

    def plan(self, task: str) -> list:
        raw = self.planner.plan(task)
        return [
            Action(action_id=i + 1, action_type=d["action_type"],
                   params=d["params"], should_execute=True)
            for i, d in enumerate(raw)
        ]

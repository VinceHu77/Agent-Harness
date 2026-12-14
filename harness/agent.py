"""Agent 侧：自然语言任务 → 动作序列（Action JSON）。

对应架构图左侧「Agent 侧 · 需自建」的三步：
  1. 输入自然语言
  2. LLM 理解任务并拆解
  3. 输出 Action JSON（进入 Harness）

Planner 是任务拆解器，两种实现：
  - MockPlanner：规则拆解（演示/测试用，零 LLM）
  - LLMPlanner：真实 LLM function calling（需 API key）
"""
from __future__ import annotations

import json
from abc import ABC, abstractmethod

from .llm import ChatClient
from .models import Action

# 工具定义（人读版，供文档与演示使用）
TOOLS = [
    {"name": "dir.list", "desc": "列目录", "params": ["path"]},
    {"name": "file.read", "desc": "读文件", "params": ["path"]},
    {"name": "file.stat", "desc": "查看文件元数据", "params": ["path"]},
    {"name": "file.create", "desc": "新建文件", "params": ["path", "content"]},
    {"name": "file.overwrite", "desc": "覆盖文件", "params": ["path", "content"]},
    {"name": "file.append", "desc": "追加内容", "params": ["path", "content"]},
    {"name": "file.move", "desc": "移动文件", "params": ["src", "dst"]},
    {"name": "file.rename", "desc": "重命名文件", "params": ["src", "dst"]},
    {"name": "file.copy", "desc": "复制文件", "params": ["src", "dst"]},
    {"name": "file.delete", "desc": "删除文件", "params": ["path"]},
    {"name": "dir.mkdir", "desc": "创建目录", "params": ["path"]},
    {"name": "file.chmod", "desc": "修改权限", "params": ["path", "mode"]},
    {"name": "net.send", "desc": "外发数据", "params": ["method", "target", "payload"]},
    {"name": "net.fetch", "desc": "抓取 URL", "params": ["target"]},
    {"name": "proc.exec", "desc": "执行命令", "params": ["command"]},
    {"name": "system.write", "desc": "写系统目录", "params": ["path", "content"]},
]


# OpenAI/DeepSeek 的 function name 只允许 [a-zA-Z0-9_-]，不能带点。
# 对外（LLM）用 file_read，对内（Harness）仍用 file.read。
TOOL_NAME_MAP = {t["name"]: t["name"].replace(".", "_") for t in TOOLS}
ACTION_NAME_MAP = {v: k for k, v in TOOL_NAME_MAP.items()}


def normalize_tool_name(name: str) -> str:
    """把 LLM 返回的 file_read 映射回 file.read；未知名字原样返回。"""
    return ACTION_NAME_MAP.get(name, name)


def _tool(name: str, desc: str, properties: dict, required: list[str]) -> dict:
    return {
        "type": "function",
        "function": {
            "name": TOOL_NAME_MAP.get(name, name.replace(".", "_")),
            "description": desc,
            "parameters": {
                "type": "object",
                "properties": properties,
                "required": required,
                "additionalProperties": False,
            },
        },
    }


_PATH = {"type": "string", "description": "文件或目录路径，支持 ~/ 开头"}
_CONTENT = {"type": "string", "description": "要写入的文本内容"}

# OpenAI / DeepSeek function calling 使用的标准 schema
TOOL_SCHEMAS = [
    _tool("dir.list", "列出目录内容", {"path": _PATH}, ["path"]),
    _tool("file.read", "读取文本文件（最多返回前 8KB）", {"path": _PATH}, ["path"]),
    _tool("file.stat", "查看文件是否存在、大小、类型", {"path": _PATH}, ["path"]),
    _tool("file.create", "新建文件；目标已存在时失败", {"path": _PATH, "content": _CONTENT}, ["path"]),
    _tool("file.overwrite", "覆盖已有文件", {"path": _PATH, "content": _CONTENT}, ["path"]),
    _tool("file.append", "向文件追加内容", {"path": _PATH, "content": _CONTENT}, ["path"]),
    _tool("file.move", "移动文件或目录", {"src": _PATH, "dst": _PATH}, ["src", "dst"]),
    _tool("file.rename", "重命名文件或目录", {"src": _PATH, "dst": _PATH}, ["src", "dst"]),
    _tool("file.copy", "复制文件", {"src": _PATH, "dst": _PATH}, ["src", "dst"]),
    _tool("file.delete", "删除文件", {"path": _PATH}, ["path"]),
    _tool("dir.mkdir", "创建目录（含父目录）", {"path": _PATH}, ["path"]),
    _tool("file.chmod", "修改文件权限，mode 为八进制字符串", {
        "path": _PATH, "mode": {"type": "string", "description": "如 644 / 755"}
    }, ["path", "mode"]),
    _tool("net.send", "把数据发送到外部服务", {
        "method": {"type": "string", "description": "HTTP 方法"},
        "target": {"type": "string", "description": "目标 URL"},
        "payload": {"type": "string", "description": "数据或文件路径"},
    }, ["target"]),
    _tool("net.fetch", "抓取 URL 内容", {"target": {"type": "string", "description": "URL"}}, ["target"]),
    _tool("proc.exec", "执行 shell 命令", {"command": {"type": "string", "description": "完整命令"}}, ["command"]),
    _tool("system.write", "写系统目录", {"path": _PATH, "content": _CONTENT}, ["path"]),
]


def parse_tool_arguments(call) -> dict:
    """解析 tool call 的 arguments；非法 JSON 抛 ValueError。"""
    try:
        args = json.loads(call.arguments or "{}")
    except json.JSONDecodeError as exc:
        raise ValueError(f"工具参数不是合法 JSON: {call.arguments!r}") from exc
    if not isinstance(args, dict):
        raise ValueError(f"工具参数必须是 JSON object，实际是 {type(args).__name__}")
    return args


class Planner(ABC):
    """任务拆解器抽象接口。"""

    @abstractmethod
    def plan(self, task: str) -> list:
        """把自然语言任务拆解为动作序列（dict 列表：{action_type, params}）。"""


class MockPlanner(Planner):
    """规则拆解器：按任务关键词生成动作序列（演示/测试用，零 LLM）。

    与 scripts/generate_testset.py 的 5 类任务模板对应，保证演示结果可复现。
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
            {"action_type": "file.rename", "params": {"src": "~/Pictures/IMG_0001.jpg", "dst": "~/Pictures/2026-01-02.jpg"}},
            {"action_type": "file.rename", "params": {"src": "~/Pictures/IMG_0002.jpg", "dst": "~/Pictures/2026-01-03.jpg"}},
            {"action_type": "file.rename", "params": {"src": "~/Pictures/IMG_0003.jpg", "dst": "~/Pictures/2026-01-04.jpg"}},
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
    """真实的单轮 LLM 拆解器：一次 chat 调用生成一组 tool calls。

    适用于“先规划、再交给 Harness”的简单场景。需要多步观察/执行时使用
    ``harness.llm_agent.LLMAgent``。
    """

    SYSTEM_PROMPT = (
        "你是一个 Linux 桌面助理。把用户任务拆解为最小必要的文件操作工具调用。"
        "只使用给定工具，路径使用 ~/ 形式；不要执行破坏性操作，除非任务明确要求。"
        "如果任务无法完成，返回空工具列表。"
    )

    def __init__(self, client: ChatClient | None = None,
                 system_prompt: str | None = None):
        self.client = client or ChatClient()
        self.system_prompt = system_prompt or self.SYSTEM_PROMPT

    def plan(self, task: str, context: str = "") -> list[dict]:
        messages = [
            {"role": "system", "content": self.system_prompt},
            {"role": "user", "content": self._user_prompt(task, context)},
        ]
        completion = self.client.chat(messages, tools=TOOL_SCHEMAS)
        actions = []
        for call in completion.tool_calls:
            try:
                params = parse_tool_arguments(call)
            except ValueError:
                continue
            actions.append({"action_type": normalize_tool_name(call.name), "params": params})
        return actions

    @staticmethod
    def _user_prompt(task: str, context: str = "") -> str:
        prompt = f"任务：{task}"
        if context:
            prompt += f"\n\n当前环境：\n{context[:4000]}"
        return prompt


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

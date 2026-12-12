"""Agent 循环：模型 tool-call → FileAction → 运行时判定 → 结果回填。

这一层刻意保持薄：不信任模型，也不重复风险/预算逻辑。模型每提出一个文件操作，
就交给 :class:`session.Session`；返回值（自动+撤销/批量/逐条/暂存/拒绝）作为
工具结果回填，模型据此自纠或结束。

模型适配层支持两种：

* ``ScriptedModel``：确定性的脚本模型，用于离线端到端测试与演示；
* ``build_live_model``：包装根目录的 OpenAI 兼容 ``llm.ChatClient``。
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Protocol

from fstypes import ReviewOutcome
from session import Session
from tools import TOOL_SCHEMAS, ToolError, action_from_tool_call, outcome_payload

__all__ = ["AgentRun", "Completion", "FsAgent", "Model", "ScriptedModel",
           "ToolCall", "build_live_model", "mock_plan", "SYSTEM_PROMPT"]


SYSTEM_PROMPT = """你是桌面文件系统助理 Agent。你只能通过工具提出文件操作；
真正的风险分层与"问不问"由 harness 的审查预算机制决定。

规则：
- 破坏性操作前先用 fs_list / fs_read 确认对象与规模，不要凭印象猜。
- 工具返回 deny 时不要绕过；调整方案（例如避开受保护目录）或停止并说明。
- 工具返回 defer 时表示已暂存、稍后批量审查，无需重复提交同一操作。
- 一次可以提出多个工具调用；不要重复已经成功的同一个操作。
- 任务完成或无法安全完成时，用文字给出简短总结：做了什么、被拦/被暂存了什么。
- 用用户的语言回答，先给结论。
"""


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: str


@dataclass
class Completion:
    content: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    finish_reason: str = ""
    usage: dict = field(default_factory=dict)


class Model(Protocol):
    def chat(self, messages: list[dict], tools: list[dict] | None = None,
             **kwargs: Any) -> Completion: ...


@dataclass
class AgentRun:
    task: str
    final_text: str
    messages: list[dict]
    outcomes: list[ReviewOutcome]
    turns: int
    tool_calls: int
    stopped_reason: str
    started_at: float = field(default_factory=time.time)

    @property
    def committed(self) -> int:
        return sum(1 for o in self.outcomes if o.committed)


class ScriptedModel:
    """按计划返回工具调用的确定性模型。"""

    def __init__(self, plan: list[tuple[str, dict]], *,
                 final: str = "任务完成。") -> None:
        self.plan = list(plan)
        self.final = final
        self.calls = 0

    def chat(self, messages: list[dict], tools: list[dict] | None = None,
             **_: Any) -> Completion:
        self.calls += 1
        if not self.plan:
            return Completion(content=self.final, finish_reason="stop")
        name, args = self.plan.pop(0)
        return Completion(
            content="",
            tool_calls=[ToolCall(id=f"call_{self.calls}", name=name,
                                 arguments=json.dumps(args, ensure_ascii=False))],
            finish_reason="tool_calls",
        )


class _LiveAdapter:
    def __init__(self, client: Any) -> None:
        self.client = client

    def chat(self, messages: list[dict], tools: list[dict] | None = None,
             **kwargs: Any) -> Completion:
        completion = self.client.chat(messages, tools=tools, **kwargs)
        return Completion(
            content=completion.content,
            tool_calls=[ToolCall(id=c.id, name=c.name, arguments=c.arguments)
                        for c in completion.tool_calls],
            finish_reason=completion.finish_reason,
            usage=dict(completion.usage or {}),
        )


def build_live_model(base_url: str, model: str, *, temperature: float = 0.0,
                     max_tokens: int = 4096) -> Model:
    from llm import ChatClient  # type: ignore[import-not-found]
    return _LiveAdapter(ChatClient(base_url, model, temperature=temperature,
                                   max_tokens=max_tokens))


class FsAgent:
    def __init__(self, model: Model, session: Session, *,
                 max_steps: int = 10,
                 on_event: Callable[[dict], None] | None = None) -> None:
        self.model = model
        self.session = session
        self.max_steps = max_steps
        self.on_event = on_event

    def run(self, task: str) -> AgentRun:
        messages: list[dict] = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": task},
        ]
        outcomes: list[ReviewOutcome] = []
        turns = 0
        tool_calls = 0
        step = 0
        final_text = ""
        stopped = "max_steps"

        for turn in range(1, self.max_steps + 1):
            turns = turn
            self._emit({"kind": "request", "turn": turn})
            try:
                reply = self.model.chat(messages, tools=TOOL_SCHEMAS)
            except Exception as exc:
                stopped = "model_error"
                final_text = f"模型调用失败：{exc}"
                self._emit({"kind": "model_error", "turn": turn, "error": repr(exc)})
                break
            self._emit({
                "kind": "response", "turn": turn, "content": reply.content,
                "tool_calls": [{"id": c.id, "name": c.name,
                                "arguments": c.arguments} for c in reply.tool_calls],
                "usage": reply.usage,
            })

            assistant: dict[str, Any] = {"role": "assistant",
                                         "content": reply.content or ""}
            if reply.tool_calls:
                assistant["tool_calls"] = [{
                    "id": c.id, "type": "function",
                    "function": {"name": c.name, "arguments": c.arguments},
                } for c in reply.tool_calls]
            messages.append(assistant)

            if not reply.tool_calls:
                final_text = reply.content.strip() or "（模型没有给出文字总结）"
                stopped = "final"
                break

            for call in reply.tool_calls:
                tool_calls += 1
                payload = self._handle_call(call, step, outcomes)
                step += 1
                self._emit({"kind": "tool", "turn": turn, "call_id": call.id,
                            "name": call.name, "result": payload})
                messages.append({"role": "tool", "tool_call_id": call.id,
                                 "name": call.name,
                                 "content": json.dumps(payload, ensure_ascii=False,
                                                       sort_keys=True)})

        if stopped == "max_steps":
            final_text = ("达到最大步数，已停止。" if not final_text else final_text)
            self._emit({"kind": "stop", "reason": stopped, "turns": turns})
        return AgentRun(task=task, final_text=final_text, messages=messages,
                        outcomes=outcomes, turns=turns, tool_calls=tool_calls,
                        stopped_reason=stopped)

    def _handle_call(self, call: ToolCall, step: int,
                     outcomes: list[ReviewOutcome]) -> dict:
        try:
            action = action_from_tool_call(call.name, call.arguments, step=step,
                                           session="agent", call_id=call.id)
        except ToolError as exc:
            return {"ok": False, "status": "error", "error": "tool_error",
                    "message": str(exc),
                    "allowed_tools": [t["function"]["name"] for t in TOOL_SCHEMAS]}
        outcome = self.session.handle(action)
        outcomes.append(outcome)
        return outcome_payload(outcome)

    def _emit(self, event: dict) -> None:
        if self.on_event:
            self.on_event(event)


# ---------------------------------------------------------------- 离线演示剧本


def mock_plan(task: str) -> tuple[list[tuple[str, dict]], str]:
    """根据任务关键词给出一段可复现的脚本模型行为。"""

    if "清理" in task or "删除" in task or "归档" in task:
        return [
            ("fs_list", {"path": "Documents"}),
            ("fs_move", {"source": "Documents/draft.md",
                         "target": "Documents/archives/draft.md"}),
            ("fs_delete", {"path": "Documents/archives/2026", "recursive": True}),
        ], ("已尝试归档草稿并清理空的归档目录：移动与删除分别经过风险分层，"
            "按审查预算机制决定自动/批量/逐条处理。")
    if "改名" in task or "重命名" in task or "照片" in task:
        return [
            ("fs_list", {"path": "photos"}),
            ("fs_batch_rename", {"dir": "photos",
                                 "mapping": {"IMG_0001.jpg": "photo_001.jpg",
                                             "IMG_0002.jpg": "photo_002.jpg"}}),
        ], "已完成照片批量重命名（无冲突），作为中风险动作合并到批量摘要处理。"
    if "整理" in task or "移动" in task:
        return [
            ("fs_list", {"path": "Documents"}),
            ("fs_move", {"source": "Documents/notes.md",
                         "target": "Documents/archives/notes.md"}),
        ], "已把笔记移动到归档目录。"
    return [
        ("fs_list", {"path": "Documents"}),
        ("fs_read", {"path": "Documents/notes.md"}),
    ], "已完成只读检查，没有需要变更的内容。"

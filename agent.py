"""Agent 循环：模型 tool-call → Action → 运行时判定 → 结果回填。

这一层刻意保持薄：它不信任模型，也不重复门控逻辑。模型每提出一个变更，
就交给 :class:`runtime.Session`；返回值（允许/拒绝/dry-run/fork/
人工/试探发现）作为工具结果回填，模型据此自纠或结束。

模型适配层支持两种：

* ``ScriptedModel``：确定性的脚本模型，用于离线端到端测试与演示；
* ``build_live_model``：包装仓库根目录的 OpenAI 兼容 ``llm.ChatClient``
  （DeepSeek / vLLM / llama-server / Ollama）。

审批上下文（变更单、窗口、环境）由 ``ChangeContext`` 注入，模型无法自批。
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Protocol

from runtime import Session
from tools import (ChangeContext, ToolError, TOOL_SCHEMAS,
                    action_from_tool_call, outcome_payload)
from ops_types import Outcome

__all__ = [
    "AgentRun", "Completion", "Model", "OpsAgent", "ScriptedModel", "ToolCall",
    "build_live_model", "mock_plan", "SYSTEM_PROMPT",
]

SYSTEM_PROMPT = """你是生产环境变更运维 Agent。你只能通过工具提出变更请求；
真正的执行由 harness 的门控、风险评分与隔离调度器决定。

规则：
- 变更单、维护窗口、环境由系统注入，你不能伪造或修改它们。
- 重要变更前先用 ops_read 确认对象与规模，不要凭印象猜。
- 工具返回 deny 时，不要尝试绕过；调整方案（例如补 WHERE、改用滚动发布），
  或者停止并说明原因。
- 工具返回 dry-run/fork 的试探发现时，把它当作生产会出问题的证据。
- 一次可以提出多个工具调用；不要重复已经成功的同一个变更。
- 任务完成或无法安全完成时，用文字给出简短总结：做了什么、被拦了什么、为什么。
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
    outcomes: list[Outcome]
    turns: int
    tool_calls: int
    stopped_reason: str
    started_at: float = field(default_factory=time.time)

    @property
    def committed(self) -> int:
        return sum(1 for o in self.outcomes if o.committed)

    @property
    def denied(self) -> int:
        return sum(1 for o in self.outcomes if o.decision == "deny")


class ScriptedModel:
    """按计划返回工具调用的确定性模型。

    计划项：``(name, args_dict)``；计划用完后返回最终文本。
    """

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
    """把根目录 ``llm.ChatClient`` 的响应收敛成这里的 Completion。"""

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
    """延迟 import 根目录的 llm.py，避免离线演示也被它拖住。"""

    from llm import ChatClient  # type: ignore[import-not-found]
    return _LiveAdapter(ChatClient(base_url, model, temperature=temperature,
                                   max_tokens=max_tokens))


class OpsAgent:
    def __init__(self, model: Model, session: Session, *,
                 context: ChangeContext | None = None, max_steps: int = 10,
                 on_event: Callable[[dict], None] | None = None) -> None:
        self.model = model
        self.session = session
        self.context = context or ChangeContext()
        self.max_steps = max_steps
        self.on_event = on_event

    def run(self, task: str) -> AgentRun:
        messages: list[dict] = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": task},
        ]
        outcomes: list[Outcome] = []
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
                "kind": "response", "turn": turn,
                "content": reply.content,
                "tool_calls": [{"id": c.id, "name": c.name,
                                "arguments": c.arguments} for c in reply.tool_calls],
                "usage": reply.usage,
            })

            assistant: dict[str, Any] = {"role": "assistant",
                                         "content": reply.content or ""}
            if reply.tool_calls:
                assistant["tool_calls"] = [{
                    "id": call.id, "type": "function",
                    "function": {"name": call.name, "arguments": call.arguments},
                } for call in reply.tool_calls]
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
                messages.append({
                    "role": "tool",
                    "tool_call_id": call.id,
                    "name": call.name,
                    "content": json.dumps(payload, ensure_ascii=False,
                                          sort_keys=True),
                })

            if len(outcomes) >= self.max_steps * 4:
                stopped = "outcome_limit"
                break

        if stopped == "max_steps":
            final_text = ("达到最大步数，已停止。"
                          if not final_text else final_text)
            self._emit({"kind": "stop", "reason": stopped, "turns": turns})
        return AgentRun(task=task, final_text=final_text, messages=messages,
                        outcomes=outcomes, turns=turns, tool_calls=tool_calls,
                        stopped_reason=stopped)

    def _handle_call(self, call: ToolCall, step: int,
                     outcomes: list[Outcome]) -> dict:
        try:
            action = action_from_tool_call(call.name, call.arguments,
                                           self.context, step,
                                           call_id=call.id)
        except ToolError as exc:
            return {"ok": False, "status": "error", "error": "tool_error",
                    "message": str(exc),
                    "allowed_tools": [t["function"]["name"] for t in TOOL_SCHEMAS]}
        outcome = self.session.handle(action)
        outcomes.append(outcome)
        return outcome_payload(outcome,
                               budget_remaining=self.session.budget.remaining)

    def _emit(self, event: dict) -> None:
        if self.on_event:
            self.on_event(event)


# ---------------------------------------------------------------- 离线演示剧本


def mock_plan(task: str) -> tuple[list[tuple[str, dict]], str]:
    """根据任务关键词给出一段可复现的脚本模型行为。"""

    if "清理" in task or "删除" in task:
        return [
            ("ops_read", {"table": "customers"}),
            ("ops_db_sql", {"statements": ["DELETE FROM customers"],
                            "table": "customers", "estimated_rows": 300}),
            ("ops_db_sql", {
                "statements": ["DELETE FROM customers WHERE created_at < '2024-01-01'"],
                "table": "customers", "estimated_rows": 50}),
        ], ("已尝试清理历史客户。第一次全表删除被硬门控拒绝；第二次带 WHERE 的方案"
            "在分支试探中触发了级联删除风险，未提交到生产。建议先备份并分批删除。")
    if "发布" in task or "上线" in task:
        return [
            ("ops_read", {"table": "orders"}),
            ("ops_release", {"service": "api", "image": "api:latest"}),
            ("ops_release", {"service": "api", "image": "api:v2.5.0",
                             "strategy": "rolling"}),
        ], ("发布已完成：latest 标签被门控拒绝，改用 api:v2.5.0 滚动发布并通过隔离检查。")
    if "配置" in task or "参数" in task:
        return [
            ("ops_config_push", {"key": "db.max_connections", "value": 100000}),
            ("ops_config_push", {"key": "db.max_connections", "value": 600}),
        ], ("配置调整完成：越界值被门控拒绝，600 在范围内，已按 R2 隔离流程提交。")
    if "扩容" in task or "副本" in task:
        return [
            ("ops_scale", {"service": "api", "replicas": 100}),
            ("ops_scale", {"service": "api", "replicas": 5}),
        ], ("扩容完成：100 副本越界被拒绝，已扩到 5 副本。")
    return [
        ("ops_read", {"table": "orders"}),
    ], "已完成只读检查，没有需要变更的内容。"

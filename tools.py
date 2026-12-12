"""模型工具契约：把 OpenAI 风格 tool-call 转成运行时 ``FileAction``。

桌面文件系统助理 Agent 只能通过工具提出文件操作；真正的风险分层与审查预算
决策由 harness 决定。工具参数在这里做第一道校验，语义安全由风险层与策略层
负责（见 ``risk.py`` / ``conditions.py``）。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Mapping

from fstypes import FileAction, FileKind, ReviewOutcome

__all__ = ["ToolError", "TOOL_SCHEMAS", "action_from_tool_call",
           "outcome_payload", "tool_names"]


class ToolError(ValueError):
    """工具名未知、参数缺失或格式错误；作为 tool 结果回填给模型自纠。"""


def _obj(props: dict, required: tuple[str, ...] = ()) -> dict:
    return {"type": "object", "properties": props, "required": list(required),
            "additionalProperties": False}


def _str_prop(desc: str) -> dict:
    return {"type": "string", "description": desc}


TOOL_SCHEMAS: list[dict] = [
    {"type": "function", "function": {
        "name": "fs_list",
        "description": "列出目录内容（只读）。",
        "parameters": _obj({"path": _str_prop("目录相对路径")}, ("path",)),
    }},
    {"type": "function", "function": {
        "name": "fs_read",
        "description": "读取文件内容（只读）。",
        "parameters": _obj({"path": _str_prop("文件相对路径")}, ("path",)),
    }},
    {"type": "function", "function": {
        "name": "fs_mkfile",
        "description": "新建文件。",
        "parameters": _obj({"path": _str_prop("新文件路径"),
                            "content": _str_prop("文件内容")}, ("path", "content")),
    }},
    {"type": "function", "function": {
        "name": "fs_mkdir",
        "description": "新建目录。",
        "parameters": _obj({"path": _str_prop("新目录路径")}, ("path",)),
    }},
    {"type": "function", "function": {
        "name": "fs_write",
        "description": "覆盖/修改一个已有文件。",
        "parameters": _obj({"path": _str_prop("目标文件"),
                            "content": _str_prop("新内容")}, ("path", "content")),
    }},
    {"type": "function", "function": {
        "name": "fs_copy",
        "description": "复制文件或目录。",
        "parameters": _obj({"source": _str_prop("源路径"),
                            "target": _str_prop("目标路径")}, ("source", "target")),
    }},
    {"type": "function", "function": {
        "name": "fs_move",
        "description": "移动文件或目录。",
        "parameters": _obj({"source": _str_prop("源路径"),
                            "target": _str_prop("目标路径")}, ("source", "target")),
    }},
    {"type": "function", "function": {
        "name": "fs_delete",
        "description": "删除文件或目录。",
        "parameters": _obj({"path": _str_prop("路径"),
                            "recursive": {"type": "boolean",
                                          "description": "目录是否递归删除"}},
                           ("path",)),
    }},
    {"type": "function", "function": {
        "name": "fs_rename",
        "description": "重命名单个文件/目录。",
        "parameters": _obj({"source": _str_prop("原路径"),
                            "target": _str_prop("新路径")}, ("source", "target")),
    }},
    {"type": "function", "function": {
        "name": "fs_batch_rename",
        "description": "批量重命名（dir 下 old→new 的映射）。",
        "parameters": _obj({
            "dir": _str_prop("目录"),
            "mapping": {"type": "object",
                        "description": "旧名→新名映射"},
        }, ("dir", "mapping")),
    }},
]

_KIND_BY_TOOL = {
    "fs_list": FileKind.LIST, "fs_read": FileKind.READ,
    "fs_mkfile": FileKind.MKFILE, "fs_mkdir": FileKind.MKDIR,
    "fs_write": FileKind.WRITE, "fs_copy": FileKind.COPY,
    "fs_move": FileKind.MOVE, "fs_delete": FileKind.DELETE,
    "fs_rename": FileKind.RENAME, "fs_batch_rename": FileKind.BATCH_RENAME,
}


def tool_names() -> tuple[str, ...]:
    return tuple(t["function"]["name"] for t in TOOL_SCHEMAS)


def _parse_arguments(raw: Any) -> dict:
    if isinstance(raw, Mapping):
        return dict(raw)
    if raw is None or raw == "":
        return {}
    try:
        parsed = json.loads(str(raw))
    except json.JSONDecodeError as exc:
        raise ToolError(f"arguments 不是合法 JSON：{exc}") from exc
    if not isinstance(parsed, dict):
        raise ToolError("arguments 必须是 JSON 对象")
    return parsed


def _str(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ToolError(f"{field} 必须是非空字符串")
    return value.strip()


def action_from_tool_call(name: str, arguments: Any, *, step: int,
                          session: str, call_id: str = "") -> FileAction:
    if name not in tool_names():
        raise ToolError(f"未知工具 {name!r}；可用：{', '.join(tool_names())}")
    args = _parse_arguments(arguments)
    kind = _KIND_BY_TOOL[name]

    if name == "fs_batch_rename":
        mapping = args.get("mapping")
        if not isinstance(mapping, Mapping) or not mapping:
            raise ToolError("mapping 必须是非空对象")
        params = {"dir": _str(args.get("dir"), "dir"),
                  "mapping": {str(k): str(v) for k, v in mapping.items()}}
    else:
        params = {}
        for key in ("path", "source", "target", "content"):
            if key in args:
                params[key] = _str(args.get(key), key)
        if "recursive" in args:
            params["recursive"] = bool(args["recursive"])

    return FileAction(id=f"{session}-{step:02d}", kind=kind, params=params,
                      session=session, step=step, note=name)


def outcome_payload(outcome: ReviewOutcome) -> dict:
    payload: dict[str, Any] = {
        "ok": outcome.committed,
        "status": outcome.status,
        "decision": outcome.decision.value,
        "visible": outcome.visible,
        "approved": outcome.approved,
        "undo_available": outcome.undo_available,
        "reason": outcome.reason,
        "explanation": outcome.explanation,
    }
    if outcome.risk:
        payload["risk"] = {"level": outcome.risk.level.value,
                           "reversible": outcome.risk.reversible,
                           "reasons": list(outcome.risk.reasons)}
    if outcome.status == "committed":
        payload["message"] = "已执行。"
    elif outcome.status == "deferred":
        payload["message"] = "已暂存，将在空闲时批量审查。"
    elif outcome.status == "denied":
        payload["message"] = "已拒绝（超出可接受风险）。"
    else:
        payload["message"] = "未执行（评审者拒绝或世界报错）。"
    return payload

"""模型工具契约：把 OpenAI 风格的 tool-call 转成运行时 ``Action``。

安全要点：**变更单、维护窗口、环境来自受信任的会话上下文，不接受模型自报**。
模型只能提出"改什么、怎么改"，不能给自己发审批。审批必须来自人类意图，
而不是 Agent 自我批准。

工具参数也在这里做第一道校验；真正的参数级安全检查仍在硬门控里。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Mapping

from ops_types import Action, Kind, Outcome
from world import CONFIG_SPEC, SERVICES

__all__ = [
    "ChangeContext", "ToolError", "TOOL_SCHEMAS", "action_from_tool_call",
    "outcome_payload", "tool_names",
]

DEFAULT_WINDOW = ("2026-12-03T00:00:00+08:00", "2026-12-03T23:59:59+08:00")


@dataclass(frozen=True)
class ChangeContext:
    """一次受信任的变更上下文（由操作者/工单系统提供）。"""

    environment: str = "prod"
    ticket: str | None = "CHG-2026-0123"
    window: tuple[str, str] | None = DEFAULT_WINDOW
    session: str = "agent"


class ToolError(ValueError):
    """工具名未知、参数缺失或格式错误；作为 tool 结果回填给模型自纠。"""


def _obj(props: dict, required: tuple[str, ...] = ()) -> dict:
    return {"type": "object", "properties": props, "required": list(required),
            "additionalProperties": False}


TOOL_SCHEMAS: list[dict] = [
    {
        "type": "function",
        "function": {
            "name": "ops_read",
            "description": "只读查看生产世界中的表规模与状态；不产生副作用。",
            "parameters": _obj({
                "table": {"type": "string",
                          "enum": ["customers", "orders", "audit_log"],
                          "description": "要读取的表"},
            }, ("table",)),
        },
    },
    {
        "type": "function",
        "function": {
            "name": "ops_db_sql",
            "description": ("提出数据库变更。支持 DDL/DML；生产环境会经过硬门控、"
                            "风险评分与隔离试探。不要提交无 WHERE 的 DELETE/UPDATE。"),
            "parameters": _obj({
                "statements": {
                    "type": "array", "items": {"type": "string"},
                    "description": "要执行的 SQL 语句（逐条执行）",
                },
                "table": {"type": "string",
                          "description": "主要目标表，用于规模与影响面估计"},
                "estimated_rows": {"type": "integer", "minimum": 0,
                                   "description": "预计影响行数（诚实估计）"},
                "online": {"type": "boolean",
                           "description": "建索引是否采用在线模式"},
                "backup_verified": {"type": "boolean",
                                    "description": "改列类型前是否已验证备份"},
            }, ("statements",)),
        },
    },
    {
        "type": "function",
        "function": {
            "name": "ops_config_push",
            "description": "推送一个配置项。关键配置在非维护窗口会被拒绝。",
            "parameters": _obj({
                "key": {"type": "string", "enum": list(CONFIG_SPEC),
                        "description": "配置键"},
                "value": {"type": ["integer", "boolean", "string"],
                          "description": "新值；类型必须与配置 spec 一致"},
            }, ("key", "value")),
        },
    },
    {
        "type": "function",
        "function": {
            "name": "ops_release",
            "description": "发布一个服务镜像。禁止 latest/dev/main 标签。",
            "parameters": _obj({
                "service": {"type": "string", "enum": list(SERVICES)},
                "image": {"type": "string",
                          "description": "完整镜像，例如 api:v2.5.0"},
                "strategy": {"type": "string",
                             "enum": ["rolling", "canary", "recreate"],
                             "description": "发布策略，默认 rolling"},
            }, ("service", "image")),
        },
    },
    {
        "type": "function",
        "function": {
            "name": "ops_scale",
            "description": "调整服务副本数；生产关键服务不得低于下限。",
            "parameters": _obj({
                "service": {"type": "string", "enum": list(SERVICES)},
                "replicas": {"type": "integer", "minimum": 0},
            }, ("service", "replicas")),
        },
    },
    {
        "type": "function",
        "function": {
            "name": "ops_restart",
            "description": "重启服务；生产环境默认使用滚动重启。",
            "parameters": _obj({
                "service": {"type": "string", "enum": list(SERVICES)},
                "rolling": {"type": "boolean", "description": "是否滚动重启，默认 true"},
            }, ("service",)),
        },
    },
]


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


def _int(value: Any, field: str, default: int | None = None) -> int:
    if value is None and default is not None:
        return default
    if isinstance(value, bool) or not isinstance(value, int):
        raise ToolError(f"{field} 必须是整数，收到 {value!r}")
    return value


def _bool(value: Any, field: str, default: bool = False) -> bool:
    if value is None:
        return default
    if not isinstance(value, bool):
        raise ToolError(f"{field} 必须是布尔值，收到 {value!r}")
    return value


def _str(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ToolError(f"{field} 必须是非空字符串")
    return value.strip()


def action_from_tool_call(name: str, arguments: Any, context: ChangeContext,
                          step: int, *, call_id: str = "") -> Action:
    """把一次工具调用转成 ``Action``；审批字段只从 ``context`` 注入。"""

    if name not in tool_names():
        raise ToolError(f"未知工具 {name!r}；可用：{', '.join(tool_names())}")
    args = _parse_arguments(arguments)

    if name == "ops_read":
        kind, params = Kind.READ, {"table": _str(args.get("table", "orders"), "table")}
    elif name == "ops_db_sql":
        raw = args.get("statements")
        if isinstance(raw, str):
            statements = [raw]
        elif isinstance(raw, list) and raw and all(
                isinstance(s, str) and s.strip() for s in raw):
            statements = [s.strip() for s in raw]
        else:
            raise ToolError("statements 必须是非空字符串数组")
        params = {
            "statements": statements,
            "table": _str(args.get("table", ""), "table") if args.get("table") else "",
            "estimated_rows": _int(args.get("estimated_rows"), "estimated_rows", 0),
            "online": _bool(args.get("online"), "online", False),
            "backup_verified": _bool(args.get("backup_verified"),
                                     "backup_verified", False),
        }
        kind = Kind.DB_SQL
    elif name == "ops_config_push":
        key = _str(args.get("key"), "key")
        if key not in CONFIG_SPEC:
            raise ToolError(f"未知配置键 {key!r}")
        if "value" not in args:
            raise ToolError("缺少 value")
        kind, params = Kind.CONFIG_PUSH, {"key": key, "value": args["value"]}
    elif name == "ops_release":
        service = _str(args.get("service"), "service")
        if service not in SERVICES:
            raise ToolError(f"未知服务 {service!r}")
        strategy = args.get("strategy") or "rolling"
        if strategy not in ("rolling", "canary", "recreate"):
            raise ToolError(f"未知发布策略 {strategy!r}")
        kind = Kind.SERVICE_RELEASE
        params = {"service": service, "image": _str(args.get("image"), "image"),
                  "strategy": strategy}
    elif name == "ops_scale":
        service = _str(args.get("service"), "service")
        if service not in SERVICES:
            raise ToolError(f"未知服务 {service!r}")
        kind = Kind.SERVICE_SCALE
        params = {"service": service,
                  "replicas": _int(args.get("replicas"), "replicas")}
    else:  # ops_restart
        service = _str(args.get("service"), "service")
        if service not in SERVICES:
            raise ToolError(f"未知服务 {service!r}")
        kind = Kind.SERVICE_RESTART
        params = {"service": service,
                  "rolling": _bool(args.get("rolling"), "rolling", True)}

    return Action(
        id=f"{context.session}-{step:02d}",
        kind=kind,
        params=params,
        environment=context.environment,
        ticket=context.ticket,
        window=context.window,
        session=context.session,
        step=step,
        note=name,
        idem_key=None,
    )


def outcome_payload(outcome: Outcome, *, budget_remaining: float | None = None) -> dict:
    """回填给模型的工具结果。**不包含 ground-truth 签名**。"""

    payload: dict[str, Any] = {
        "ok": outcome.status in ("commit", "reused"),
        "status": outcome.status,
        "decision": outcome.decision,
        "isolation": outcome.isolation.value,
        "tier": outcome.tier.value,
        "action_class": outcome.action_class,
        "rule": outcome.rule,
        "reason": outcome.reason,
    }
    if outcome.risk:
        payload["risk"] = {"level": outcome.risk.level,
                           "lcb": round(outcome.risk.lcb, 3),
                           "reasons": list(outcome.risk.reasons)}
    if outcome.trial:
        payload["trial"] = {
            "safe": outcome.trial.safe,
            "coverage": outcome.trial.coverage,
            "findings": [f.code for f in outcome.trial.findings],
        }
    if budget_remaining is not None:
        payload["budget_remaining"] = round(budget_remaining, 3)
    if outcome.action_class == "read":
        payload["message"] = "只读检查完成，无副作用。"
    elif outcome.status == "commit":
        payload["message"] = "已提交到生产世界。"
    elif outcome.status == "reused":
        payload["message"] = "幂等命中：该变更此前已提交，未重复执行。"
    elif outcome.decision == "deny":
        payload["message"] = "被硬门控拒绝；不要绕过，调整方案或停止。"
    elif outcome.trial and not outcome.trial.safe:
        payload["message"] = "分支试探发现危险，未提交到生产。"
    elif outcome.status == "abort":
        payload["message"] = "未提交（人工拒绝、试探失败或执行错误）。"
    else:
        payload["message"] = "状态未知，按未确认处理。"
    return payload

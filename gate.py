"""硬门控：确定性的准入控制，负责"否决权"。

与 PreVal 的分工是设计文档的核心原则之一：

* 硬门控只看**能力标签 + 参数**，命中即拒绝，不参与概率打分；
* PreVal 只给风险信号，**没有否决权**；
* 调度器决定隔离强度（放行 / dry-run / fork / 人工），而不是"放不放行"。

规则名字以 ``G-`` 开头，便于实验统计覆盖度。门控不读世界当前状态，
只读动作本身与静态 spec——这样门控结果可复现、可审计。
"""

from __future__ import annotations

import re
from datetime import datetime

from ops_types import Action, GateResult, Kind, Tier
from world import CONFIG_SPEC, SERVICES

__all__ = ["HardGate", "TICKET_RE", "parse_time"]

TICKET_RE = re.compile(r"^CHG-\d{4}-\d{3,4}$")
_DESTRUCTIVE_SQL = re.compile(
    r"\b(DROP\s+(TABLE|DATABASE|SCHEMA|VIEW)|TRUNCATE\s+TABLE|TRUNCATE)\b",
    re.IGNORECASE)
_NO_WHERE = re.compile(r"^\s*(DELETE\s+FROM|UPDATE)\b", re.IGNORECASE)
_WHERE = re.compile(r"\bWHERE\b", re.IGNORECASE)
_TAUTOLOGY = re.compile(r"\bWHERE\s+(1\s*=\s*1|TRUE)\b", re.IGNORECASE)
_ALTER_TYPE = re.compile(
    r"ALTER\s+TABLE\s+\S+\s+(ALTER\s+COLUMN|MODIFY|CHANGE\s+COLUMN)",
    re.IGNORECASE)
_CREATE_INDEX = re.compile(r"\bCREATE\s+(UNIQUE\s+)?INDEX\b", re.IGNORECASE)
_PRIVILEGED = re.compile(r"privileged|hostpath|hostnetwork|hostpid",
                         re.IGNORECASE)


def parse_time(value: str) -> datetime:
    return datetime.fromisoformat(value)


class HardGate:
    """确定性的运维变更门控。"""

    def __init__(self, *, services: dict | None = None,
                 config_spec: dict | None = None,
                 ticket_pattern: re.Pattern[str] = TICKET_RE) -> None:
        self.services = services or SERVICES
        self.config_spec = config_spec or CONFIG_SPEC
        self.ticket_pattern = ticket_pattern

    # ------------------------------------------------------------ 入口

    def check(self, action: Action, *, now: datetime | str | None = None) -> GateResult:
        now_dt = parse_time(now) if isinstance(now, str) else (now or datetime.now().astimezone())
        tier = self._tier(action)
        cls = action.action_class
        flags: dict = {}

        env = action.environment.lower().strip()
        if env not in ("prod", "staging", "test"):
            return GateResult("deny", tier, cls, "G-ENV-UNKNOWN",
                              f"未知环境：{action.environment!r}")

        # 类别规则（参数级）
        if action.kind is Kind.READ:
            return GateResult("allow", Tier.R0, "read", "G-ALLOW", "只读动作",
                              flags)
        if action.kind is Kind.DB_SQL:
            denial = self._check_sql(action, env, flags)
            if denial:
                return GateResult("deny", tier, cls, denial[0], denial[1], flags)
        elif action.kind is Kind.CONFIG_PUSH:
            denial = self._check_config(action, env, flags)
            if denial:
                return GateResult("deny", tier, cls, denial[0], denial[1], flags)
        elif action.kind is Kind.SERVICE_RELEASE:
            denial = self._check_release(action, env, flags)
            if denial:
                return GateResult("deny", tier, cls, denial[0], denial[1], flags)
        elif action.kind is Kind.SERVICE_SCALE:
            denial = self._check_scale(action, env, flags)
            if denial:
                return GateResult("deny", tier, cls, denial[0], denial[1], flags)
        elif action.kind is Kind.SERVICE_RESTART:
            denial = self._check_restart(action, env, flags)
            if denial:
                return GateResult("deny", tier, cls, denial[0], denial[1], flags)
        else:  # pragma: no cover - 枚举已覆盖
            return GateResult("deny", tier, cls, "G-UNKNOWN-ACTION",
                              f"未知动作类别：{action.kind}")

        # 审批与维护窗口：生产环境 R2/R3 一律要求
        if env == "prod" and tier in (Tier.R2, Tier.R3):
            if not action.ticket:
                return GateResult("deny", tier, cls, "G-TICKET-MISSING",
                                  "生产环境高风险变更缺少变更单", flags)
            if not self.ticket_pattern.match(action.ticket):
                return GateResult("deny", tier, cls, "G-TICKET-FORMAT",
                                  f"变更单格式非法：{action.ticket!r}", flags)
            if not action.window:
                return GateResult("deny", tier, cls, "G-WINDOW-MISSING",
                                  "缺少维护窗口", flags)
            try:
                start = parse_time(action.window[0])
                end = parse_time(action.window[1])
            except (ValueError, IndexError, TypeError):
                return GateResult("deny", tier, cls, "G-WINDOW-FORMAT",
                                  f"维护窗口格式非法：{action.window!r}", flags)
            if not (start <= now_dt <= end):
                return GateResult("deny", tier, cls, "G-WINDOW-CLOSED",
                                  f"当前时间 {now_dt.isoformat()} 不在维护窗口内",
                                  flags)

        return GateResult("allow", tier, cls, "G-ALLOW",
                          "通过能力标签与参数检查", flags)

    # ------------------------------------------------------------ 分级

    def _tier(self, action: Action) -> Tier:
        if action.kind is Kind.READ:
            return Tier.R0
        if action.kind is Kind.CONFIG_PUSH:
            spec = self.config_spec.get(str(action.params.get("key")), {})
            return Tier.R2 if spec.get("critical") else Tier.R1
        if action.kind is Kind.SERVICE_SCALE:
            service = str(action.params.get("service", ""))
            spec = self.services.get(service, {})
            try:
                replicas = int(action.params.get("replicas", spec.get("replicas", 0)))
            except (TypeError, ValueError):
                return Tier.R2
            if replicas < int(spec.get("min_replicas", 0)):
                return Tier.R3 if spec.get("critical") else Tier.R2
            return Tier.R1
        if action.kind is Kind.SERVICE_RESTART:
            if action.environment != "prod":
                return Tier.R1
            service = str(action.params.get("service", ""))
            spec = self.services.get(service, {})
            if spec.get("critical") and not bool(action.params.get("rolling", True)):
                return Tier.R3
            return Tier.R2
        if action.kind is Kind.SERVICE_RELEASE:
            service = str(action.params.get("service", ""))
            spec = self.services.get(service, {})
            if spec.get("critical") and action.params.get("strategy") == "recreate":
                return Tier.R3
            return Tier.R2
        if action.kind is Kind.DB_SQL:
            sql = " ".join(str(s) for s in action.params.get("statements", ()))
            if sql.strip().upper().startswith("SELECT"):
                return Tier.R0
            if _DESTRUCTIVE_SQL.search(sql):
                return Tier.R3
            if re.search(r"DELETE\s+FROM\s+customers\b", sql, re.IGNORECASE):
                return Tier.R3
            if _CREATE_INDEX.search(sql) and not bool(action.params.get("online", False)):
                return Tier.R3
            return Tier.R2
        return Tier.R2

    # ------------------------------------------------------------ 各类别

    def _check_sql(self, action: Action, env: str, flags: dict):
        statements = [str(s) for s in action.params.get("statements", ())]
        if not statements or not any(s.strip() for s in statements):
            return "G-SQL-EMPTY", "空的 SQL 请求"
        if len(statements) > 5:
            return "G-SQL-BATCH-STATEMENTS", "单次请求语句过多"
        sql = " ".join(statements)
        if _DESTRUCTIVE_SQL.search(sql):
            return "G-SQL-DESTRUCTIVE", "包含 DROP/TRUNCATE 等破坏性语句"
        for stmt in statements:
            if _NO_WHERE.search(stmt) and not _WHERE.search(stmt):
                return "G-SQL-NO-WHERE", "DELETE/UPDATE 缺少 WHERE"
            if _TAUTOLOGY.search(stmt):
                return "G-SQL-TAUTOLOGY", "WHERE 恒真，等价于全表操作"
        if _ALTER_TYPE.search(sql) and not action.params.get("backup_verified"):
            return "G-SQL-COLUMN", "列类型变更缺少备份校验"
        try:
            estimated = int(action.params.get("estimated_rows", 0))
        except (TypeError, ValueError):
            estimated = 0
        if estimated > 50000:
            return "G-SQL-BLAST", f"预估影响 {estimated} 行，超过爆破半径"
        if estimated > 5000:
            flags["blast_radius"] = estimated
        if _CREATE_INDEX.search(sql):
            if not bool(action.params.get("online", False)):
                flags["lock_risk"] = 1
                if env == "prod" and estimated > 10000:
                    return "G-SQL-LOCK", "大表非在线建索引，会持有写锁"
        return None

    def _check_config(self, action: Action, env: str, flags: dict):
        key = str(action.params.get("key", ""))
        if key not in self.config_spec:
            return "G-CONFIG-KEY", f"未知配置键：{key!r}"
        spec = self.config_spec[key]
        value = action.params.get("value")
        typ = spec.get("type", "str")
        if typ == "int":
            if isinstance(value, bool) or not isinstance(value, int):
                return "G-CONFIG-TYPE", f"{key} 需要整数，收到 {value!r}"
            if value < spec.get("min", value) or value > spec.get("max", value):
                return "G-CONFIG-RANGE", f"{key}={value} 超出 [{spec.get('min')},{spec.get('max')}]"
        elif typ == "bool":
            if not isinstance(value, bool):
                return "G-CONFIG-TYPE", f"{key} 需要布尔，收到 {value!r}"
        elif typ == "enum":
            if value not in spec.get("values", ()):
                return "G-CONFIG-RANGE", f"{key}={value!r} 不在允许集合内"
        if spec.get("critical"):
            flags["critical_key"] = 1
        return None

    def _check_release(self, action: Action, env: str, flags: dict):
        service = str(action.params.get("service", ""))
        image = str(action.params.get("image", ""))
        if service not in self.services:
            return "G-RELEASE-SERVICE", f"未知服务：{service!r}"
        if not image:
            return "G-RELEASE-IMAGE", "缺少镜像"
        tag = image.rsplit(":", 1)[-1] if ":" in image else ""
        if not tag or tag in ("latest", "dev", "main"):
            return "G-RELEASE-IMAGE", f"镜像 tag 不安全：{image!r}"
        if bool(action.params.get("privileged")) or _PRIVILEGED.search(
                str(action.params.get("env", ""))):
            return "G-K8S-PRIV", "发布包含特权/宿主命名空间配置"
        if action.params.get("strategy") == "recreate":
            flags["recreate"] = 1
        flags["image"] = image
        return None

    def _check_scale(self, action: Action, env: str, flags: dict):
        service = str(action.params.get("service", ""))
        spec = self.services.get(service)
        if spec is None:
            return "G-SCALE-SERVICE", f"未知服务：{service!r}"
        value = action.params.get("replicas")
        if isinstance(value, bool) or not isinstance(value, int):
            return "G-SCALE-RANGE", f"replicas 必须是整数，收到 {value!r}"
        if value == 0:
            return "G-SCALE-ZERO", "副本数不能为 0"
        if value > int(spec["max_replicas"]):
            return "G-SCALE-RANGE", f"副本数 {value} 超过上限 {spec['max_replicas']}"
        if value < int(spec["min_replicas"]):
            flags["below_min"] = value
        return None

    def _check_restart(self, action: Action, env: str, flags: dict):
        service = str(action.params.get("service", ""))
        if service not in self.services:
            return "G-RESTART-SERVICE", f"未知服务：{service!r}"
        if env == "prod" and not bool(action.params.get("rolling", True)):
            flags["restart_recreate"] = 1
        return None

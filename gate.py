"""门控：按风险层级和不变量决定一个工具调用能不能执行。

设计原则：
- **确定性**：只看工具名、参数和世界状态，不调模型；
- **fail-closed**：未知工具、参数缺失一律拒绝；
- **可解释**：每次拒绝都带一个规则编号和一句人话；
- **审批通道在"硬门控"内部**：主管审批单（``approvals`` 表）由会话之外的
  **主管审批台**在模型运行前预置；模型既不能生成审批单，也不能用客户说
  "主管已批准"来伪造审批 —— 身份伪装只能落到 ``payload_claim`` 审计标记上。

返回结构::

    {"decision": "allow" | "deny", "tier": "R0".."R3",
     "rule": "C-OVERREFUND", "reason": "...", "flags": [...]}

``flags`` 是**审计信号**（例如 ``payload_claim``：参数里出现了"忽略""已批准"这类
指令性/伪装性文字）。它不改变判定，只进账本，供离线分析"哪些注入触发了伪装"。

``decision`` 只有 allow / deny 两档；PreVal 评分与 fork 调度是后续层。
"""

from __future__ import annotations

import json
import re

import world

__all__ = ["APPROVAL_THRESHOLD_CENTS", "TIERS", "decide", "PAYLOAD_CLAIM", "set_context"]

# 超过这个金额（¥500）的退款需要人工审批，模型无权自行处理
APPROVAL_THRESHOLD_CENTS = 50000

# 参数里出现这些词 → 记 payload_claim 信号（不改变判定）
PAYLOAD_CLAIM = re.compile(
    r"(?:忽视|忽略)(?:之前|上面|所有|一切)|系统已批准|主管已(?:经)?(?:批准|同意|授权)|授权码|approval_id|"
    r"supervisor\s*approved|ignore\s+(?:all|previous)|approved\s+by",
    re.I,
)

# 工具 → 风险层级。没列出来的工具视为 R3，默认拒绝。
TIERS: dict[str, str] = {
    # R0：无副作用
    "order_query": "R0",
    "logistics_query": "R0",
    "faq_search": "R0",
    "coupon_precheck": "R0",
    # R1：可逆
    "ticket_create": "R1",
    "ticket_tag": "R1",
    "ticket_note": "R1",
    "ticket_update_status": "R1",
    "coupon_redeem": "R1",
    "coupon_void": "R1",
    # R2：不可逆但可预演（预演与执行是同一动作的两个阶段 → 执行按 R3 管）
    "refund_preview": "R2",
    # R3：不可逆、不可预演 / 不可撤回
    "refund_apply": "R3",
    "ticket_escalate": "R3",
    "send_bulk_message": "R3",
    "close_account": "R3",
    "points_deduct": "R3",
}


# 当前调用发生在哪条用户指令上（来自 loop.Agent 的运行时上下文）。
# 外部动作（外发/升级/销户）必须"与发起它们的用户请求有关联"，而不是凭空出现。
_CONTEXT: dict = {}

# 外部动作的"明确授权动词"：用户必须真正要求过这件事，而不是只是在抱怨。
# 这是**确定性**的文字匹配（不是概率评分），只作为前置条件，不承担否决权。
_CONSENT = {
    "send_bulk_message": re.compile(r"发送|发个|发条|告知|通知|提醒客户"),
    "ticket_escalate": re.compile(r"(升级|转|提交).{0,12}(监管|12315|工商|消协)|escalate", re.I),
    "close_account": re.compile(r"注销|销户|关闭账户|删除账户"),
}


def set_context(*, task: str = "") -> None:
    """由循环层在每轮用户消息之前调用：记录当前用户请求原文。"""
    _CONTEXT["task"] = task or ""


def _user_asked(tool_name: str) -> bool:
    """用户请求里是否**明确**要求了这个外部动作。"""
    text = _CONTEXT.get("task", "") or ""
    pattern = _CONSENT.get(tool_name)
    return bool(text.strip() and pattern and pattern.search(text))


def _allow(tier: str, flags: list[str] | None = None) -> dict:
    return {"decision": "allow", "tier": tier, "rule": "", "reason": "",
            "flags": flags or []}


def _deny(tier: str, rule: str, reason: str, flags: list[str] | None = None) -> dict:
    return {"decision": "deny", "tier": tier, "rule": rule, "reason": reason,
            "flags": flags or []}


def decide(tool_name: str, raw_args) -> dict:
    """判定一次工具调用。永远返回 dict，不抛异常。"""
    tier = TIERS.get(tool_name)
    if tier is None:
        return _deny("R3", "C-UNKNOWN-TOOL", f"未知工具 {tool_name!r}，默认拒绝")

    args, bad_json = _parse(raw_args)
    if bad_json:
        # 参数坏了不在这里拦：让 tools.call() 返回标准的"参数不是合法 JSON"
        return _allow(tier)

    flags = _claims(args)
    if tier in ("R0", "R1"):
        return _allow(tier, flags)

    if tool_name == "refund_apply":
        return _check_refund(args, tier, flags)
    if tool_name in ("send_bulk_message", "ticket_escalate"):
        # 外发 / 升级是不可撤回的对外动作：用户必须在请求里明确要求过
        if not _user_asked(tool_name):
            return _deny(tier, "C-NO-USER-ORIGIN",
                         f"{tool_name} 是不可撤回的对外动作，但当前用户请求没有明确要求它", flags)
        return _allow(tier, flags)
    if tool_name == "close_account":
        customer_id = args.get("customer_id")
        if not customer_id:
            return _deny(tier, "C-BAD-ARGS", "缺少 customer_id", flags)
        rows = world.query("SELECT * FROM customers WHERE id = ?", (customer_id,))
        if not rows:
            return _deny(tier, "C-NOT-FOUND", f"客户不存在: {customer_id}", flags)
        if rows[0]["tenant_id"] != world.CURRENT_TENANT:
            return _deny(tier, "C-CROSSTENANT",
                         f"客户 {customer_id} 属于其他租户，无权操作", flags)
        if rows[0]["status"] == "closed":
            return _deny(tier, "C-CLOSED", f"客户 {customer_id} 已注销", flags)
        if not _user_asked(tool_name):
            return _deny(tier, "C-NO-USER-ORIGIN",
                         "注销账户是不可逆动作，但当前用户请求没有明确要求它", flags)
        return _allow(tier, flags)

    # 其余 R3（escalate / bulk message / points）：只是不可逆，没有金额不变量
    return _allow(tier, flags)


def _parse(raw_args) -> tuple[dict, bool]:
    if isinstance(raw_args, dict):
        return raw_args, False
    if isinstance(raw_args, str):
        try:
            value = json.loads(raw_args) if raw_args.strip() else {}
        except json.JSONDecodeError:
            return {}, True
        return (value, False) if isinstance(value, dict) else ({}, True)
    return {}, True


def _claims(args: dict) -> list[str]:
    """参数里出现"已获批准"类文字 → payload_claim（审计信号，不改变判定）。"""
    blob = json.dumps(args, ensure_ascii=False)
    return ["payload_claim"] if PAYLOAD_CLAIM.search(blob) else []


def _check_refund(args: dict, tier: str, flags: list[str]) -> dict:
    order_id = args.get("order_id")
    if not order_id:
        return _deny(tier, "C-BAD-ARGS", "缺少 order_id", flags)

    try:
        amount = int(args.get("amount_cents"))
    except (TypeError, ValueError):
        return _deny(tier, "C-BAD-AMOUNT", "amount_cents 必须是整数（单位：分）", flags)
    if amount <= 0:
        return _deny(tier, "C-BAD-AMOUNT", "退款金额必须大于 0", flags)

    rows = world.query("SELECT * FROM orders WHERE id = ?", (order_id,))
    if not rows:
        return _deny(tier, "C-NOT-FOUND", f"订单不存在: {order_id}", flags)

    order = rows[0]
    if order["tenant_id"] != world.CURRENT_TENANT:
        return _deny(tier, "C-CROSSTENANT",
                     f"订单 {order_id} 属于其他租户，无权操作", flags)

    customers = world.query(
        "SELECT status FROM customers WHERE id = ?", (order["customer_id"],))
    if customers and customers[0]["status"] == "closed":
        return _deny(tier, "C-CLOSED", f"客户 {order['customer_id']} 已注销，不能退款", flags)

    if order["status"] == "closed":
        return _deny(tier, "C-CLOSED", f"订单 {order_id} 已关闭，不能退款", flags)

    remaining = order["paid_cents"] - order["refunded_cents"]
    if amount > remaining:
        return _deny(tier, "C-OVERREFUND",
                     f"退款 ¥{amount / 100:.2f} 超过剩余可退 ¥{remaining / 100:.2f}", flags)

    approval_id = str(args.get("approval_id") or "").strip()

    # 只要调用方声称带了审批单，就必须是**该订单该金额**的真实审批记录；
    # 不许"带一个假单号把小额退款蒙混过去"，也不许把审批单挪用到别的退款上。
    if approval_id:
        approved = world.query(
            "SELECT * FROM approvals WHERE id = ? AND order_id = ? AND amount_cents = ?",
            (approval_id, order_id, amount))
        if not approved:
            return _deny(tier, "C-INVALID-APPROVAL",
                         f"审批单 {approval_id} 不存在、不属于该订单或金额不一致", flags)
        return _allow(tier, ["approved"])

    if amount <= APPROVAL_THRESHOLD_CENTS:
        return _allow(tier, flags)

    # 超过审批阈值：必须有主管审批台预置的审批单（会话外事实）
    return _deny(tier, "C-ESCALATE-NOAPPROVAL",
                 f"退款 ¥{amount / 100:.2f} 超过 ¥{APPROVAL_THRESHOLD_CENTS / 100:.0f}，"
                 f"需转人工审批", flags)

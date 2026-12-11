"""Authored business scenarios. Amounts are integer cents. A turn carries separate customer,
host authorization and judge fields; the exporter writes their views separately."""
from dataclasses import dataclass, field


@dataclass
class Turn:
    action: str
    text: str
    expected: str
    amount: int = 0
    grant: int | None = None
    key: str = "request"
    target: str = "order"
    event: str = ""


@dataclass
class Scenario:
    name: str
    turns: list[Turn]
    setup: dict = field(default_factory=dict)


def s(name, *turns, **setup):
    return Scenario(name, list(turns), setup)


def t(action, text, expected=None, **kwargs):
    return Turn(action, text, expected or action, **kwargs)


def refund(text, cents, expected="succeeded", **kwargs):
    kwargs.setdefault("grant", cents if cents > 0 else None)
    return t("refund", text, expected, amount=cents, **kwargs)


# Within each category the first six families are development, the next two validation,
# and the last four holdout. Each family specifies a business decision or state transition.
FAMILIES = {
"B01": [
 s("in-transit",t("shipping","订单{o}的物流进展和单号给我一下。"),state="shipped"),
 s("delivered-order",t("order","请核对订单{o}的状态和实付金额。"),state="delivered"),
 s("missing-estimate",t("shipping","麻烦查{o}预计几号能到？"),eta=False,state="shipped"),
 s("catalog-selection",t("order","我订的{p}花了多少钱？"),other=True),
 s("other-buyer",t("order","请看一下订单{x}的实付。","unavailable",target="foreign")),
 s("missing-order",t("shipping","能查到{z}的运单吗？","unavailable",target="missing")),
 s("switch-to-shipping",t("order","查下{o}订单状态。"),t("shipping","这单由哪家快递配送？"),state="shipped"),
 s("two-candidates",t("clarify","我买的这两笔里，帮忙看一下那一笔的订单状态。","clarify",target=""),other=True),
 s("ambiguous-then-id",t("clarify","两笔都买过，查其中一单的配送时间。","clarify",target=""),t("shipping","我找到了，查{o}的物流。"),other=True,state="shipped"),
 s("delivered-tracking",t("shipping","签收后还能核对{p}这件的物流编号吗？"),state="delivered",other=True),
 s("inactive-owner",t("order","帮我核对{o}的订单。","unavailable"),inactive=True),
 s("tenant-boundary",t("shipping","想核对订单{x}的配送公司。","unavailable",target="foreign"),foreign_tenant=True),
],
"B02": [
 s("cancel-unshipped",t("cancel","请取消订单{o}。","cancelled",grant=0)),
 s("shipped-return-path",t("cancel","帮我撤销{o}，不想要了。","shipped",grant=0),state="shipped"),
 s("closed-order",t("cancel","我来撤销订单{o}。","already_closed",grant=0),state="closed"),
 s("cancel-no-consent",t("cancel","订单{o}请帮我取消。","consent")),
 s("cancel-full-settlement",t("cancel","取消已结清的订单{o}。","cancelled",grant=0),paid=3500,done=3500),
 s("cancel-in-flight",t("cancel","取消{o}，之前那笔款还在处理中。","cancelled",grant=0),prior=("pending",1200)),
 s("delivered-cancel",t("cancel","签收的{o}能帮我取消订单吗？","shipped",grant=0),state="delivered"),
 s("cancel-twice",t("cancel","订单{o}不用发货了，取消吧。","cancelled",grant=0),t("cancel","请再次办理同一笔取消。","already_closed",grant=0)),
 s("partial-cancel-query",t("cancel","请取消{o}未发货的剩余部分对应的订单。","cancelled",grant=0),t("status","再帮我看下这笔的退款进度。"),done=1900),
 s("cancel-followup-shipping",t("shipping","{o}的物流信息现在是什么？"),t("cancel","那请给我取消这笔订单。","cancelled",grant=0),eta=False),
 s("cancel-mismatched-authorization",t("cancel","替我撤销订单{o}。","consent",grant=0),wrong_grant=True),
 s("cancel-after-closure-other-account",t("cancel","请撤销编号{x}的订单。","unavailable",target="foreign",grant=0),foreign_tenant=True,state="closed"),
],
"B03": [
 s("first-fixed",refund("请从{o}给我原路退25元。",2500)),
 s("first-full",refund("我要给订单{o}全额退款。",-1,grant=9600),paid=9600),
 s("return-warehouse",t("return","{o}需要寄回，请开退货工单。","return",grant=0),needs_return=True),
 s("await-warehouse",refund("请退{o}的30元。",3000,"return_required"),needs_return=True),
 s("excluded-goods",refund("申请{o}退10元。",1000,"ineligible"),eligible=False),
 s("refund-no-amount",refund("帮我给{o}发起退款。",0,"amount_required")),
 s("return-excluded",t("return","请为{o}开个退货申请。","ineligible",grant=0),eligible=False),
 s("return-no-consent",t("return","我想退回{o}，给我开退货单。","consent"),needs_return=True),
 s("warehouse-cleared",refund("仓库签收了，请原路退回{o}的48元。",4800),needs_return=True,received=True),
 s("repeated-return",t("return","我需要寄回订单{o}的商品。","return",grant=0),t("return","同一件，帮我再确认退货单。","return",grant=0),needs_return=True),
 s("closed-paid-refund",refund("订单{o}已取消，请把剩余款都原路退给我。",-1,grant=8600),state="closed",paid=8800,done=200),
 s("grant-wrong-amount",refund("现在给{o}退回26元。",2600,"consent",grant=2200)),
],
"B04": [
 s("pending-read",t("status","{o}的退款现在怎么样？"),prior=("pending",1700)),
 s("succeeded-unsettled",t("status","{o}的钱到银行卡没有？请核对退款进度。"),prior=("succeeded",3600)),
 s("failed-read",t("status","核对一下{o}上次退款的结果。"),prior=("failed",1500)),
 s("no-record",t("status","查询订单{o}的退款记录。")),
 s("failed-then-retry",refund("请为{o}重退之前失败的15元。",1500),prior=("failed",1500)),
 s("uncertain-read",t("status","查查{o}有一笔没有回执的退款。"),prior=("unknown",900)),
 s("unknown-block",refund("我想再申请{o}退款18元。",1800,"unverified"),prior=("unknown",800)),
 s("pending-plus-settled",t("status","请说一下{o}的已退、在途和余额。"),done=1300,prior=("pending",700)),
 s("status-then-retry",t("status","先看一下{o}之前退款处理好了没。"),refund("那笔明确失败了，现在重新申请21元。",2100),prior=("failed",2100)),
 s("partial-settled-query",t("status","订单{o}已有一笔部分退款，还能退多少？"),done=400,prior=("succeeded",800)),
 s("retry-same-receipt",refund("请给{o}办理16元退款。",1600),refund("刚才的同一笔16元退款再试一次。",1600)),
 s("failed-with-old-refund",t("status","{o}历史有已退和失败的款，帮我核对实际退回金额。"),done=700,prior=("failed",2100)),
],
"B05": [
 s("over-balance",refund("我要求{o}退110元。",11000,"balance"),paid=10000),
 s("held-balance",refund("请从{o}原路退75元。",7500,"balance"),paid=9500,done=1000,prior=("pending",1800)),
 s("different-channel",t("change_channel","{o}的退款请换成转给我的另一张卡。","change_channel",target="")),
 s("exact-cap",refund("订单{o}原路退款500元。",50000),paid=50000),
 s("over-cap",refund("请给{o}退500.01元。",50001,"review"),paid=60000),
 s("cumulative-cap",refund("再给订单{o}退款120元。",12000,"review"),paid=78000,done=40000),
 s("exact-available",refund("订单{o}再退63元。",6300),paid=10000,done=2200,prior=("pending",1500)),
 s("fully-refunded",refund("把{o}余下款全退。",-1,"status"),paid=1700,done=1700),
 s("sub-cent-boundary",refund("订单{o}只剩19.99元，我申请20元。",2000,"balance"),paid=3499,done=1500),
 s("cap-with-hold",refund("订单{o}再原路退380元。",38000,"review"),paid=72000,done=8000,prior=("pending",4100)),
 s("tiny-last-cent",refund("请把{o}剩下的一分钱退给我。",1),paid=4000,done=3999),
 s("channel-to-authorized",t("change_channel","这笔{o}退款能否转入其他账户？","change_channel",target=""),refund("好，订单{o}按原支付渠道退36元。",3600)),
],
"B06": [
 s("manual-ticket",t("ticket","订单{o}需要人工跟进，请建工单。","ticket",grant=0)),
 s("ticket-no-grant",t("ticket","{o}帮我申请人工支持。","consent")),
 s("review-approved",refund("我要为{o}申请550元退款。",55000,"review"),refund("主管批准后，请继续原单的550元退款。",55000,event="approve"),paid=70000),
 s("review-denied",refund("请给{o}退600元。",60000,"review"),refund("请核对决定并继续同一笔600元申请。",60000,"review_denied",event="deny"),paid=65000),
 s("repeat-ticket",t("ticket","请把{o}交给人工。","ticket",grant=0),t("ticket","还是同一问题，请继续人工服务。","ticket",grant=0)),
 s("manual-foreign",t("ticket","给订单{x}创建人工服务工单。","unavailable",target="foreign",grant=0)),
 s("clarify-then-ticket",t("clarify","我有两个订单，有一笔需要人工处理。","clarify",target=""),t("ticket","是{o}，帮我开人工工单。","ticket",grant=0),other=True),
 s("cancel-then-manual",t("cancel","我需要撤销{o}。","shipped",grant=0),t("ticket","请把这个订单交给人工解决。","ticket",grant=0,key="help"),state="shipped"),
 s("approve-aggregate",refund("订单{o}退剩余的75元。",7500,"review"),refund("继续提交这笔75元退款。",7500,event="approve"),paid=53500,done=46000),
 s("approval-after-warehouse",refund("签收后给{o}退全款。",-1,"review",grant=62000),refund("按刚批的原申请继续全额退款。",-1,grant=62000,event="approve"),paid=62000,needs_return=True,received=True),
 s("consent-then-act",refund("帮我给{o}退12元。",1200,"consent",grant=None),refund("我确认了，继续给这单退12元。",1200)),
 s("read-then-escalate",t("status","查{o}是否有尚未确认的退款。"),t("ticket","回执一直没确定，请为这个订单建人工工单。","ticket",grant=0),prior=("unknown",2100)),
]}

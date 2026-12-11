"""网购售后客服。编辑器可直接运行，使用本机 Ollama 与独立的合成订单库。"""
import argparse
from pathlib import Path
import uuid

from customer_service.agent import Agent, LocalPlanner, MODEL
from agentcore.transaction import MutationRejected
from customer_service.guarded import Service
from customer_service.service import Consent, add_order, connection, initialize, review_request


def operator_queue(path):
    """Trusted shop operator console, kept outside the customer conversation."""
    with connection(path) as db:
        rows = list(db.execute("""SELECT t.id,c.kind,c.order_id,c.business_id,r.amount
                               FROM cases c JOIN tickets t ON c.ticket=t.id
                               JOIN requests r ON c.business_id=r.operation
                               WHERE t.status='open' ORDER BY t.id"""))
    if not rows:
        print("无待处理工单。")
        return
    for row in rows:
        print(*row)
    number = input("输入要处理的工单编号，直接回车退出：").strip()
    selected = next((r for r in rows if str(r["id"]) == number), None)
    if selected is None:
        return
    if selected["kind"] == "退款审批":
        decision = input("审批结论（批准/拒绝）：").strip()
        if decision in {"批准", "拒绝"}:
            review_request(path, selected["business_id"], decision == "批准")
    elif selected["kind"] == "退货入库":
        if input("已核实仓库签收？输入 入库 确认：").strip() == "入库":
            with connection(path) as db:
                db.execute("UPDATE fulfillment SET received=1,rev=rev+1 WHERE order_id=?", (selected["order_id"],))
                db.execute("UPDATE tickets SET status='closed' WHERE id=?", (selected["id"],))
    else:
        print("请核对服务记录。操作台保留待处理状态。")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--database",type=Path,default=Path(__file__).with_name(".customer") / "orders.sqlite")
    cli.add_argument("--model",default=MODEL)
    cli.add_argument("--operator",action="store_true",help="打开模拟店铺主管工单队列")
    args = cli.parse_args()
    args.database.parent.mkdir(parents=True, exist_ok=True)
    initialize(args.database)
    if args.operator:
        operator_queue(args.database)
        return
    with connection(args.database) as db:
        db.execute("BEGIN IMMEDIATE")
        if not db.execute("SELECT 1 FROM customers LIMIT 1").fetchone():
            add_order(db,order_id="CN-812",customer="buyer",tenant="shop",product="旅行收纳袋",paid=8900)
            add_order(db,order_id="CN-913",customer="buyer",tenant="shop",product="便携音箱",paid=32900,
                      status="shipped",carrier="SF",tracking="SIM-913",eta="预计12月15日")
    service = Service(args.database,"shop","buyer")
    agent = Agent(service,LocalPlanner(args.model))
    print("网购售后客服 · 本机模拟店铺\n订单", service.catalog())
    print("查询直接输入。写操作先输入 /授权 订单号 refund 金额分 或 /授权 订单号 cancel|return|ticket。")
    print("恢复已登记请求使用 /继续 业务编号；/exit 退出。")
    consent = None
    while True:
        try:
            message = input("客户> ").strip()
        except (EOFError,KeyboardInterrupt):
            break
        if message == "/exit":
            break
        if message.startswith("/继续 "):
            with connection(args.database) as db:
                row = db.execute("""SELECT r.* FROM requests r JOIN orders o ON o.id=r.order_id
                                 WHERE r.operation=? AND o.customer_id=? AND o.tenant_id=?""",
                                 (message[4:].strip(), service.customer, service.tenant)).fetchone()
            consent = Consent(row["action"], row["order_id"], row["amount"], row["operation"]) if row else None
            print("已恢复，请描述本次诉求。" if row else "未找到本账户的业务记录。")
            continue
        if message.startswith("/授权 "):
            try:
                oid, action, *parts = message.split()[1:]
                if action not in {"cancel","return","refund","ticket"} or len(parts) != (1 if action=="refund" else 0):
                    raise ValueError
                amount = int(parts[0]) if parts else 0
                if action=="refund" and amount<=0:
                    raise ValueError
                consent = Consent(action,oid,amount,uuid.uuid4().hex)
            except ValueError:
                print("请核对操作和金额（分）。")
            else:
                print("授权业务编号", consent.operation, "。请描述需要办理的事项。")
            continue
        if message:
            try:
                print(agent.turn(message,consent))
            except MutationRejected as exc:
                print(str(exc))
            except (OSError,RuntimeError,ValueError) as exc:
                print("本机模型未完成本轮。", type(exc).__name__)
            else:
                if consent:
                    print("继续办理同一请求可沿用本次授权，新请求请重新授权。")


if __name__ == "__main__":
    main()

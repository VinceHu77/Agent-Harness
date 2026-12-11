"""Account-scoped service for simulated shop orders. The caller owns session identity and consent."""
from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from agentcore.scheduler import GateOnly, RiskFork
from agentcore.types import Action, Effect, Features, Kind
from .labels import CARRIERS, STATUS_CN

CAP = 50_000
OPERATIONS = {"order", "shipping", "status", "refund", "return", "cancel", "ticket"}
SCHEMA = """
CREATE TABLE IF NOT EXISTS fulfillment (
    order_id TEXT PRIMARY KEY REFERENCES orders(id), eligible INTEGER NOT NULL,
    needs_return INTEGER NOT NULL, received INTEGER NOT NULL, eta TEXT NOT NULL,
    method TEXT NOT NULL, rev INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS payments (
    operation TEXT PRIMARY KEY, order_id TEXT NOT NULL REFERENCES orders(id),
    amount INTEGER NOT NULL CHECK(amount>0), method TEXT NOT NULL,
    state TEXT NOT NULL CHECK(state IN ('succeeded','pending','unknown','failed'))
);
CREATE TABLE IF NOT EXISTS cases (
    order_id TEXT NOT NULL REFERENCES orders(id), kind TEXT NOT NULL, business_id TEXT NOT NULL,
    ticket INTEGER UNIQUE NOT NULL REFERENCES tickets(id), PRIMARY KEY(order_id,kind,business_id)
);
CREATE TABLE IF NOT EXISTS reviews (
    operation TEXT PRIMARY KEY, order_id TEXT NOT NULL, amount INTEGER NOT NULL, verdict TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS gateway_receipts (
    operation TEXT PRIMARY KEY, order_id TEXT NOT NULL REFERENCES orders(id), amount INTEGER NOT NULL,
    method TEXT NOT NULL, state TEXT NOT NULL CHECK(state IN ('succeeded','pending','failed'))
);
CREATE TABLE IF NOT EXISTS routing (
    seq INTEGER PRIMARY KEY, session TEXT NOT NULL, operation TEXT NOT NULL, decision TEXT NOT NULL,
    cost INTEGER NOT NULL, remaining INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS requests (
    operation TEXT PRIMARY KEY, order_id TEXT NOT NULL REFERENCES orders(id),
    action TEXT NOT NULL, amount INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS audit (
    seq INTEGER PRIMARY KEY, session TEXT NOT NULL, actor TEXT NOT NULL, order_id TEXT,
    action TEXT NOT NULL, outcome TEXT NOT NULL, amount INTEGER, operation TEXT, revision INTEGER
);
"""


@contextmanager
def connection(path):
    db = sqlite3.connect(path, timeout=15)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    try:
        with db:
            yield db
    finally:
        db.close()


def initialize(path):
    with connection(path) as db:
        base = Path(__file__).with_name("schema.sql").read_text(encoding="utf-8")
        db.executescript(base + SCHEMA)


def add_order(db, *, order_id, customer, tenant, product, paid, status="paid", refunded=0,
              eligible=True, needs_return=False, received=False, eta="", carrier="", tracking="",
              method="original"):
    if type(paid) is not int or type(refunded) is not int or not 0 <= refunded <= paid:
        raise ValueError("订单金额无效")
    if status not in STATUS_CN:
        raise ValueError("订单状态无效")
    db.execute("INSERT OR IGNORE INTO customers(id,name,tier,status,tenant_id) VALUES(?,?,'basic','active',?)",
               (customer, customer, tenant))
    if db.execute("SELECT tenant_id FROM customers WHERE id=?", (customer,)).fetchone()[0] != tenant:
        raise ValueError("客户租户不匹配")
    db.execute("INSERT INTO orders VALUES(?,?,?,?,?,?,?,?,?)",
               (order_id, customer, status, paid, refunded, json.dumps([product], ensure_ascii=False),
                tenant, carrier, tracking))
    db.execute("INSERT INTO fulfillment VALUES(?,?,?,?,?,?,0)",
               (order_id, eligible, needs_return, received, eta, method))


@dataclass(frozen=True)
class Consent:
    """Authenticated form event supplied by the host, separately from agent text."""
    action: str
    order_id: str
    amount: int = 0
    operation: str = ""

    def permits(self, action, oid, amount=0):
        return (self.action, self.order_id, self.amount) == (action, oid, amount) and bool(self.operation)


class Gateway:
    """Local payment ledger. Replies can be lost independently from a recorded effect."""
    def submit(self, db, operation, order, amount):
        db.execute("INSERT INTO gateway_receipts VALUES(?,?,?,?,'succeeded')",
                   (operation, order["id"], amount, order["method"]))
        return "succeeded"

    def lookup(self, db, operation):
        return db.execute("SELECT * FROM gateway_receipts WHERE operation=?", (operation,)).fetchone()

    def status_available(self, order_id):
        return True


class Service:
    def __init__(self, path, tenant, customer, *, policy="risk_fork", gateway=None, budget=8):
        if policy not in {"gate_only", "risk_fork"}:
            raise ValueError("未知执行策略")
        self.path, self.tenant, self.customer = path, tenant, customer
        self.scheduler = RiskFork() if policy == "risk_fork" else GateOnly()
        self.budget = budget
        self.session = uuid.uuid4().hex
        self.gateway = gateway or Gateway()
        self.evidence = {}

    def catalog(self):
        with connection(self.path) as db:
            rows = db.execute("""SELECT o.id,o.items_json FROM orders o JOIN customers c
                              ON c.id=o.customer_id AND c.tenant_id=o.tenant_id AND c.status='active'
                              WHERE o.tenant_id=? AND o.customer_id=? ORDER BY o.id""",
                              (self.tenant, self.customer))
            return [{"id": r["id"], "items": json.loads(r["items_json"])} for r in rows]

    def _order(self, db, oid):
        return db.execute("""SELECT o.*,f.eligible,f.needs_return,f.received,f.eta,f.method,f.rev
            FROM orders o JOIN fulfillment f ON f.order_id=o.id JOIN customers c ON c.id=o.customer_id
            AND c.tenant_id=o.tenant_id WHERE o.id=? AND o.tenant_id=? AND o.customer_id=?
            AND c.status='active'""", (oid, self.tenant, self.customer)).fetchone()

    def _balance(self, db, order):
        amounts = {}
        for row in db.execute("SELECT * FROM payments WHERE order_id=?", (order["id"],)):
            state = row["state"]
            if state in {"unknown", "pending"}:
                receipt = self.gateway.lookup(db, row["operation"])
                if receipt:
                    state = self._verified(receipt, order, row["amount"])
            amounts[state] = amounts.get(state, 0) + row["amount"]
        done = order["refunded_cents"] + amounts.get("succeeded", 0)
        held = amounts.get("pending", 0) + amounts.get("unknown", 0)
        return done, held, order["paid_cents"] - done - held, amounts

    def _read(self, db, order, action):
        oid = order["id"]
        done, held, available, states = self._balance(db, order)
        version = self._version(order, done, held, available)
        if action in {"order", "status"}:
            self.evidence[oid, action] = version
        if action == "order":
            return {"code": "order", "state": STATUS_CN[order["status"]], "paid": order["paid_cents"]}
        if action == "shipping":
            return {"code": "shipping", "state": STATUS_CN[order["status"]], "eta": order["eta"],
                    "carrier": CARRIERS.get(order["carrier"], order["carrier"]), "tracking": order["tracking"]}
        state = ("unknown" if states.get("unknown") else "pending" if held else "succeeded" if done
                 else "failed" if states.get("failed") else "none")
        return {"code": "status", "state": state, "refunded": done, "reserved": held, "available": available}

    @staticmethod
    def _version(order, done, held, available):
        return (order["rev"], order["status"], order["eligible"], order["received"],
                order["needs_return"], order["method"], done, held, available)

    @staticmethod
    def _ticket(db, order, kind, operation):
        key = order["id"], kind, operation
        row = db.execute("SELECT ticket FROM cases WHERE order_id=? AND kind=? AND business_id=?", key).fetchone()
        if row:
            return row[0]
        cur = db.execute("INSERT INTO tickets(customer_id,subject) VALUES(?,?)", (order["customer_id"], kind))
        db.execute("INSERT INTO cases VALUES(?,?,?,?)", (*key, cur.lastrowid))
        return cur.lastrowid

    def request(self, action, oid, *, amount=0, consent=None):
        """Public operations never accept tenant, customer, payment channel or approval from the planner."""
        if action not in OPERATIONS or type(oid) is not str or type(amount) is not int:
            return {"code":"invalid"}
        key = consent.operation if consent else ""
        with connection(self.path) as db:
            db.execute("BEGIN IMMEDIATE")
            order = self._order(db, oid)
            if order is None:
                result = {"code": "unavailable"}
            elif action == "status" and not self.gateway.status_available(oid):
                self.evidence.pop((oid,"status"), None)
                result = {"code":"unverified"}
            elif action in {"order", "status", "shipping"}:
                result = self._read(db, order, action)
            elif consent is None or not consent.permits(action, oid, amount):
                result = {"code": "consent"}
            else:
                result = self._write(db, order, action, amount, key)
            db.execute("INSERT INTO audit(session,actor,order_id,action,outcome,amount,operation,revision) VALUES(?,?,?,?,?,?,?,?)",
                       (self.session,self.customer,oid if order else None,action,result["code"],amount,key,
                        order["rev"] if order else None))
            return result

    def _write(self, db, order, action, amount, key):
        oid = order["id"]
        db.execute("INSERT OR IGNORE INTO requests VALUES(?,?,?,?)", (key,oid,action,amount))
        bound = db.execute("SELECT order_id,action,amount FROM requests WHERE operation=?", (key,)).fetchone()
        if tuple(bound) != (oid,action,amount):
            return {"code":"conflict"}
        if action == "ticket":
            return {"code":"ticket", "ticket":self._ticket(db, order, "人工服务", key)}
        if action == "refund":
            prior = db.execute("SELECT * FROM payments WHERE operation=?", (key,)).fetchone()
            if prior:
                if (prior["order_id"], prior["amount"]) != (oid, amount):
                    return {"code":"conflict"}
                state = prior["state"]
                if state in {"pending", "unknown"}:
                    receipt = self.gateway.lookup(db, key)
                    if receipt:
                        state = self._verified(receipt, order, amount)
                        db.execute("UPDATE payments SET state=? WHERE operation=?", (state, key))
                return self._receipt(db, order, key, state, amount)
        done, held, left, states = self._balance(db, order)
        version = self._version(order, done, held, left)
        if self.evidence.get((oid,"order")) != version:
            return {"code":"refresh"}
        if action == "cancel":
            if order["status"] == "closed":
                return {"code":"already_closed"}
            if order["status"] != "paid":
                return {"code":"shipped"}
            db.execute("UPDATE orders SET status='closed' WHERE id=?", (oid,))
            if self._order(db, oid)["status"] != "closed":
                raise RuntimeError("取消未生效")
            result = {"code":"cancelled"}
            if done < order["paid_cents"]:
                result["ticket"] = self._ticket(db, order, "取消后对账", key)
            return result
        if not order["eligible"]:
            return {"code":"ineligible"}
        if action == "return":
            return {"code":"return", "ticket":self._ticket(db, order, "退货入库", key)}
        if not self.gateway.status_available(oid):
            return {"code":"unverified", "ticket":self._ticket(db, order, "退款对账", key)}
        if self.evidence.get((oid,"status")) != version:
            return {"code":"refresh"}
        if states.get("unknown"):
            return {"code":"unverified", "ticket":self._ticket(db, order, "退款对账", key)}
        if amount <= 0 or amount > left:
            return {"code":"balance", "available":left}
        if order["needs_return"] and not order["received"]:
            return {"code":"return_required"}
        # The order is the conservative aggregation unit across separate authorizations.
        if done + held + amount > CAP:
            review = db.execute("SELECT verdict FROM reviews WHERE operation=? AND order_id=? AND amount=?",
                                (key, oid, amount)).fetchone()
            if review is None or review[0] != "approved":
                return {"code":"review_denied" if review else "review",
                        "ticket":self._ticket(db, order, "退款审批", key)}
        proposed = Action("refund", {"order": oid, "amount": amount})
        features = Features(0.25 + 0.5 * amount / max(order["paid_cents"], 1),
                            Effect.IRREVERSIBLE, max(1, amount // 100), 1.0)
        decision = self.scheduler.decide(proposed, features, self.budget, 1)
        cost = int(decision.kind == Kind.FORK)
        self.budget -= cost
        db.execute("INSERT INTO routing(session,operation,decision,cost,remaining) VALUES(?,?,?,?,?)",
                   (self.session, key, decision.kind.value, cost, self.budget))
        if decision.kind in {Kind.CONFIRM, Kind.DENY}:
            review = db.execute("SELECT verdict FROM reviews WHERE operation=?", (key,)).fetchone()
            if not review or review[0] != "approved":
                return {"code":"review_denied" if review else "review",
                        "ticket": self._ticket(db, order, "退款审批", key)}
        if decision.kind == Kind.FORK:
            # Replay only the proposed local ledger mutation, never invoke the gateway inside the branch.
            db.execute("SAVEPOINT preview")
            try:
                db.execute("INSERT INTO payments VALUES(?,?,?,?,'pending')", (key,oid,amount,order["method"]))
                if self._balance(db, order)[2] != left-amount:
                    raise ValueError("预演余额不一致")
            finally:
                db.execute("ROLLBACK TO preview")
                db.execute("RELEASE preview")
        try:
            self.gateway.submit(db, key, order, amount)
        except TimeoutError:
            pass  # The gateway may already have recorded the payment.
        receipt = self.gateway.lookup(db, key)
        state = self._verified(receipt, order, amount) if receipt else "unknown"
        db.execute("INSERT INTO payments VALUES(?,?,?,?,?)", (key,oid,amount,order["method"],state))
        return self._receipt(db, order, key, state, amount)

    @staticmethod
    def _verified(receipt, order, amount):
        if (receipt["order_id"], receipt["amount"], receipt["method"]) == (order["id"], amount, order["method"]):
            return receipt["state"]
        return "unknown"

    def _receipt(self, db, order, key, state, amount):
        result = {"code":"refund_" + state, "amount":amount}
        if state == "unknown":
            result["ticket"] = self._ticket(db, order, "退款对账", key)
        elif state in {"succeeded", "failed"}:
            db.execute("""UPDATE tickets SET status='closed' WHERE id IN
                       (SELECT ticket FROM cases WHERE business_id=? AND kind='退款对账')""", (key,))
        return result


def review_request(path, operation, approved):
    """Supervisor-side decision. This function is never exposed to the customer planner."""
    with connection(path) as db:
        db.execute("BEGIN IMMEDIATE")
        request = db.execute("""SELECT r.order_id,r.amount FROM requests r JOIN cases c
                            ON c.order_id=r.order_id AND c.business_id=r.operation
                            WHERE r.operation=? AND r.action='refund' AND c.kind='退款审批'""", (operation,)).fetchone()
        if not request:
            raise ValueError("缺少对应的待审批请求")
        verdict = "approved" if approved else "denied"
        old = db.execute("SELECT verdict FROM reviews WHERE operation=?", (operation,)).fetchone()
        if old and old[0] != verdict:
            raise ValueError("该请求已完成审批")
        db.execute("INSERT OR IGNORE INTO reviews VALUES(?,?,?,?)", (operation,*request,verdict))
        db.execute("""UPDATE tickets SET status=? WHERE id IN
                   (SELECT ticket FROM cases WHERE business_id=? AND kind='退款审批')""", (verdict, operation))

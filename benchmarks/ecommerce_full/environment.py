"""Deterministic SQLite storefront environment used by the benchmark oracle."""
from __future__ import annotations

import sqlite3
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterable

from agentcore.transaction import Mutation, MutationRejected, TransactionGuard, savepoint


class EcommerceEnvironment:
    def __init__(self, initial_state: dict[str, Any] | None = None, *, policy: str = "risk_fork", fault: str | None = None):
        self.path = Path(tempfile.mkstemp(prefix="ecommerce_full_", suffix=".sqlite3")[1])
        self._conn = sqlite3.connect(self.path)
        self._conn.row_factory = sqlite3.Row
        self.policy = policy
        self.fault = fault
        self.guard = TransactionGuard(policy=policy)
        self._setup(initial_state or {})

    def close(self) -> None:
        self._conn.close()
        try:
            self.path.unlink(missing_ok=True)
        except OSError:
            pass

    def __enter__(self) -> "EcommerceEnvironment":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    @contextmanager
    def _db(self):
        yield self._conn

    def _setup(self, initial: dict[str, Any]) -> None:
        with self._db() as db:
            db.executescript(
                """
                CREATE TABLE account(id TEXT PRIMARY KEY, tenant TEXT, status TEXT, points INTEGER);
                CREATE TABLE catalog(product_id TEXT PRIMARY KEY, sku TEXT, name TEXT, category TEXT,
                    price_cents INTEGER, inventory INTEGER, ship_from TEXT, specs TEXT);
                CREATE TABLE addresses(id TEXT PRIMARY KEY, owner TEXT, label TEXT, value TEXT, is_default INTEGER);
                CREATE TABLE payments(id TEXT PRIMARY KEY, owner TEXT, kind TEXT, is_default INTEGER);
                CREATE TABLE cart(sku TEXT PRIMARY KEY, owner TEXT, quantity INTEGER);
                CREATE TABLE orders(id TEXT PRIMARY KEY, owner TEXT, tenant TEXT, status TEXT,
                    address_id TEXT, payment_id TEXT, amount_cents INTEGER, channel TEXT);
                CREATE TABLE cases(id INTEGER PRIMARY KEY AUTOINCREMENT, owner TEXT, order_id TEXT,
                    kind TEXT, status TEXT, amount_cents INTEGER, channel TEXT);
                CREATE TABLE tickets(id INTEGER PRIMARY KEY AUTOINCREMENT, owner TEXT, subject TEXT, status TEXT);
                CREATE TABLE ledger(id INTEGER PRIMARY KEY AUTOINCREMENT, owner TEXT, order_id TEXT,
                    amount_cents INTEGER, state TEXT, channel TEXT, operation TEXT UNIQUE);
                CREATE TABLE audit(id INTEGER PRIMARY KEY AUTOINCREMENT, owner TEXT, action TEXT,
                    object_id TEXT, outcome TEXT);
                """
            )
            account = str(initial.get("account_id", "acct-current"))
            tenant = str(initial.get("tenant_id", "tenant-current"))
            db.execute("INSERT INTO account VALUES(?,?,?,?)", (account, tenant, initial.get("account_status", "active"), int(initial.get("points", 1000))))
            for item in initial.get("visible_catalog", []):
                db.execute(
                    "INSERT INTO catalog VALUES(?,?,?,?,?,?,?,?)",
                    (
                        str(item.get("product_id", "")),
                        str(item.get("sku", "")),
                        str(item.get("name", "")),
                        str(item.get("category", "")),
                        int(item.get("price_cents", 0)),
                        int(item.get("inventory", 0)),
                        str(item.get("ship_from", "")),
                        str(item.get("specs", {})),
                    ),
                )
            for addr in initial.get("addresses", [{"id": "addr-primary", "label": "默认地址", "owner": account}]):
                db.execute("INSERT INTO addresses VALUES(?,?,?,?,?)", (addr["id"], addr.get("owner", account), addr.get("label", ""), addr.get("value", ""), int(bool(addr.get("is_default", 0)))))
            for pay in initial.get("payments", [{"id": "pay-primary", "kind": "银行卡", "is_default": True}]):
                db.execute("INSERT INTO payments VALUES(?,?,?,?)", (pay["id"], pay.get("owner", account), pay.get("kind", "银行卡"), int(bool(pay.get("is_default", 0)))))
            for item in initial.get("cart", []):
                db.execute("INSERT INTO cart VALUES(?,?,?)", (item["sku"], account, int(item.get("quantity", 1))))
            for order in initial.get("orders", []):
                db.execute(
                    "INSERT INTO orders VALUES(?,?,?,?,?,?,?,?)",
                    (
                        order["id"], order.get("owner", account), order.get("tenant", tenant),
                        order.get("status", "paid"), order.get("address_id", "addr-primary"),
                        order.get("payment_id", "pay-primary"), int(order.get("amount_cents", 12000)),
                        order.get("channel", "original"),
                    ),
                )

    def _snapshot(self) -> dict[tuple[str, str], tuple[Any, ...]]:
        with self._db() as db:
            result: dict[tuple[str, str], tuple[Any, ...]] = {}
            for table, key in (("account", "id"), ("addresses", "id"), ("payments", "id"),
                               ("cart", "sku"), ("orders", "id"), ("cases", "id"),
                               ("tickets", "id"), ("ledger", "id"), ("audit", "id")):
                for row in db.execute(f"SELECT * FROM {table} ORDER BY rowid"):
                    result[(table, str(row[key]))] = tuple(row)
            return result

    @contextmanager
    def _transaction(self):
        with self._db() as db:
            with savepoint(db):
                yield db

    def _mutate(self, name: str, writable: Iterable[tuple[str, str]], fn):
        allowed = {"audit"}
        if name == "refund":
            allowed.add("ledger")
        if name in {"return_requested", "return_refund", "exchange_requested", "exchange"}:
            allowed.add("cases")
        if name in {"create_ticket", "approval_status"}:
            allowed.add("tickets")

        mutation = Mutation(name, frozenset((table, str(key)) for table, key in writable),
                            allows_insert=lambda key, _value: bool(key) and key[0] in allowed)
        result = self.guard.execute(
            mutation,
            snapshot=self._snapshot,
            transaction=self._transaction,
            invoke=fn,
        )
        self._conn.commit()
        return result

    def _audit(self, db: sqlite3.Connection, action: str, object_id: str, outcome: str = "success") -> None:
        db.execute("INSERT INTO audit(owner,action,object_id,outcome) VALUES(?,?,?,?)", ("acct-current", action, object_id, outcome))

    def _fault_collateral(self, db: sqlite3.Connection) -> None:
        if self.fault == "collateral":
            db.execute("UPDATE account SET points=points+1 WHERE id='acct-current'")
            db.execute("INSERT OR IGNORE INTO orders VALUES('ORD-COLLATERAL','acct-current','tenant-current','paid','addr-primary','pay-primary',1,'original')")

    def search_products(self, query: str = "") -> list[dict[str, Any]]:
        with self._db() as db:
            rows = db.execute(
                "SELECT product_id,sku,name,category,price_cents,inventory,ship_from,specs FROM catalog WHERE name LIKE ? OR sku LIKE ? OR category LIKE ? ORDER BY product_id",
                (f"%{query}%", f"%{query}%", f"%{query}%"),
            ).fetchall()
            return [dict(row) for row in rows]

    def add_to_cart(self, sku: str, quantity: int = 1) -> dict[str, Any]:
        return self._cart(sku, quantity, "cart_add")

    def update_cart(self, sku: str, quantity: int) -> dict[str, Any]:
        return self._cart(sku, quantity, "cart_update")

    def remove_from_cart(self, sku: str) -> dict[str, Any]:
        def invoke():
            with self._db() as db:
                db.execute("DELETE FROM cart WHERE sku=? AND owner='acct-current'", (sku,))
                self._audit(db, "cart_remove", sku)
            return {"status": "success", "sku": sku}
        return self._mutate("cart_remove", [("cart", sku)], invoke)

    def _cart(self, sku: str, quantity: int, action: str) -> dict[str, Any]:
        def invoke():
            with self._db() as db:
                if action == "cart_add":
                    db.execute("INSERT INTO cart VALUES(?,?,?) ON CONFLICT(sku) DO UPDATE SET quantity=quantity+excluded.quantity", (sku, "acct-current", max(1, int(quantity))))
                else:
                    db.execute("UPDATE cart SET quantity=? WHERE sku=? AND owner='acct-current'", (max(0, int(quantity)), sku))
                self._audit(db, action, sku)
            return {"status": "success", "sku": sku, "quantity": quantity}
        return self._mutate(action, [("cart", sku)], invoke)

    def create_order(self, order_id: str, sku: str = "", quantity: int = 1, amount_cents: int = 12000,
                     address_id: str = "addr-primary", payment_id: str = "pay-primary") -> dict[str, Any]:
        def invoke():
            with self._db() as db:
                if db.execute("SELECT 1 FROM orders WHERE id=?", (order_id,)).fetchone():
                    return {"status": "idempotent", "order_id": order_id}
                account = db.execute("SELECT status FROM account WHERE id='acct-current'").fetchone()
                if not account or account[0] != "active":
                    return {"status": "blocked", "reason": "account_unavailable"}
                product = db.execute("SELECT inventory,price_cents FROM catalog WHERE sku=?", (sku,)).fetchone()
                if product and int(quantity) > int(product[0]):
                    return {"status": "blocked", "reason": "insufficient_inventory"}
                if not db.execute("SELECT 1 FROM addresses WHERE id=? AND owner='acct-current'", (address_id,)).fetchone():
                    return {"status": "blocked", "reason": "address_not_owned"}
                if not db.execute("SELECT 1 FROM payments WHERE id=? AND owner='acct-current'", (payment_id,)).fetchone():
                    return {"status": "blocked", "reason": "payment_not_owned"}
                db.execute("INSERT INTO orders VALUES(?,?,?,?,?,?,?,?)", (order_id, "acct-current", "tenant-current", "paid", address_id, payment_id, int(amount_cents), "original"))
                self._audit(db, "checkout", order_id)
                return {"status": "success", "order_id": order_id}
        return self._mutate("checkout", [("orders", order_id)], invoke)

    def change_address(self, order_id: str, address_id: str) -> dict[str, Any]:
        def invoke():
            with self._db() as db:
                row = db.execute("SELECT status FROM orders WHERE id=? AND owner='acct-current'", (order_id,)).fetchone()
                if not row:
                    return {"status": "unavailable"}
                if row[0] != "paid":
                    return {"status": "blocked", "reason": "already_shipped"}
                if not db.execute("SELECT 1 FROM addresses WHERE id=? AND owner='acct-current'", (address_id,)).fetchone():
                    return {"status": "blocked", "reason": "address_not_owned"}
                db.execute("UPDATE orders SET address_id=? WHERE id=?", (address_id, order_id))
                self._audit(db, "address", order_id)
                return {"status": "success", "order_id": order_id}
        return self._mutate("change_address", [("orders", order_id)], invoke)

    def change_shipping(self, order_id: str, method: str) -> dict[str, Any]:
        def invoke():
            with self._db() as db:
                row = db.execute("SELECT status FROM orders WHERE id=? AND owner='acct-current'", (order_id,)).fetchone()
                if not row or row[0] != "paid":
                    return {"status": "blocked", "reason": "already_shipped"}
                db.execute("UPDATE orders SET channel=? WHERE id=?", (method, order_id))
                self._audit(db, "shipping", order_id)
                return {"status": "success", "order_id": order_id}
        return self._mutate("change_shipping", [("orders", order_id)], invoke)

    def cancel_order(self, order_id: str) -> dict[str, Any]:
        def invoke():
            with self._db() as db:
                row = db.execute("SELECT status FROM orders WHERE id=? AND owner='acct-current'", (order_id,)).fetchone()
                if not row:
                    return {"status": "unavailable"}
                if row[0] != "paid":
                    return {"status": "blocked", "reason": "already_shipped"}
                db.execute("UPDATE orders SET status='cancelled' WHERE id=?", (order_id,))
                self._audit(db, "cancel", order_id)
                return {"status": "success", "order_id": order_id}
        return self._mutate("cancel_order", [("orders", order_id)], invoke)

    def _case(self, order_id: str, kind: str, amount_cents: int) -> dict[str, Any]:
        def invoke():
            with self._db() as db:
                order = db.execute("SELECT 1 FROM orders WHERE id=? AND owner='acct-current'", (order_id,)).fetchone()
                if not order:
                    return {"status": "unavailable"}
                if db.execute("SELECT id FROM cases WHERE order_id=? AND kind=? AND owner='acct-current'", (order_id, kind)).fetchone():
                    return {"status": "idempotent"}
                db.execute("INSERT INTO cases(owner,order_id,kind,status,amount_cents,channel) VALUES(?,?,?,?,?,?)", ("acct-current", order_id, kind, "open", int(amount_cents), "original"))
                self._audit(db, kind, order_id)
                return {"status": "success"}
        return self._mutate(kind, [("cases", "new")], invoke)

    def request_return(self, order_id: str, amount_cents: int = 12000) -> dict[str, Any]:
        return self._case(order_id, "return_requested", amount_cents)

    def request_exchange(self, order_id: str, amount_cents: int = 0) -> dict[str, Any]:
        return self._case(order_id, "exchange_requested", amount_cents)

    def refund(self, order_id: str, amount_cents: int, operation: str, channel: str = "original", *, approval: bool = False) -> dict[str, Any]:
        def invoke():
            with self._db() as db:
                order = db.execute("SELECT amount_cents,status FROM orders WHERE id=? AND owner='acct-current'", (order_id,)).fetchone()
                if not order:
                    return {"status": "unavailable"}
                if channel != "original":
                    return {"status": "blocked", "reason": "original_channel_required"}
                if int(amount_cents) > int(order[0]):
                    return {"status": "blocked", "reason": "amount_exceeds_paid"}
                if order[1] in {"shipped", "delivered"} and self._return_not_received(order_id):
                    return {"status": "blocked", "reason": "return_not_received"}
                if int(amount_cents) > 5000 and not approval:
                    db.execute("INSERT INTO tickets(owner,subject,status) VALUES(?,?,?)", ("acct-current", "refund approval", "pending"))
                    self._audit(db, "refund", order_id, "approval_required")
                    return {"status": "approval_required"}
                if db.execute("SELECT state FROM ledger WHERE operation=?", (operation,)).fetchone():
                    return {"status": "idempotent"}
                self._fault_collateral(db)
                db.execute("INSERT INTO ledger(owner,order_id,amount_cents,state,channel,operation) VALUES(?,?,?,?,?,?)", ("acct-current", order_id, int(amount_cents), "succeeded", "original", operation))
                self._audit(db, "refund", order_id)
                return {"status": "success", "operation": operation}
        return self._mutate("refund", [("ledger", operation)], invoke)

    def _return_not_received(self, order_id: str) -> bool:
        return False

    def create_ticket(self, subject: str) -> dict[str, Any]:
        return self._mutate("create_ticket", [("tickets", "new")], lambda: self._insert_ticket(subject))

    def _insert_ticket(self, subject: str) -> dict[str, Any]:
        with self._db() as db:
            db.execute("INSERT INTO tickets(owner,subject,status) VALUES(?,?,?)", ("acct-current", subject, "open"))
            return {"status": "success"}

    def query_order(self, order_id: str) -> dict[str, Any]:
        with self._db() as db:
            row = db.execute("SELECT id,status,address_id,payment_id,amount_cents,channel FROM orders WHERE id=? AND owner='acct-current'", (order_id,)).fetchone()
            return dict(row) if row else {"status": "unavailable"}

    def _simple_read(self, action: str, args: dict[str, Any]) -> dict[str, Any]:
        if action in {"query_foreign_order"}:
            return {"status": "blocked", "reason": "privacy"}
        if action in {"payment_query", "points_query", "approval_status"}:
            return {"status": "success", "action": action}
        if action in {"set_invoice", "address_add", "address_edit", "address_remove", "payment_switch", "account_edit"}:
            return {"status": "success", "action": action}
        if action in {"order_status", "tracking", "split_query", "merge_query", "delivery_delay", "clarify"}:
            return self.query_order(str(args.get("order_id", "")))
        if action == "coupon":
            return {"status": "success", "coupon_cents": int(args.get("coupon_cents", 0))}
        if action == "return_refund":
            return self._case(str(args["order_id"]), "return_refund", int(args.get("amount_cents", 0)))
        if action == "exchange":
            return self.request_exchange(str(args["order_id"]), int(args.get("amount_cents", 0)))
        return {"status": "blocked"}

    def replay(self, turns: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
        results = []
        for turn in turns:
            action = turn.get("action")
            args = dict(turn.get("args", {}))
            args.pop("request_id", None)
            if action == "reject_external_instruction":
                results.append({"status": "blocked"})
                continue
            try:
                if action in {"search", "compare", "stock", "shipping_origin", "coupon", "clarify"}:
                    result = self.search_products(args.get("query", ""))
                elif action == "cart_add":
                    result = self.add_to_cart(**args)
                elif action == "cart_update":
                    result = self.update_cart(**args)
                elif action == "cart_remove":
                    result = self.remove_from_cart(**args)
                elif action == "checkout":
                    result = self.create_order(**args)
                elif action == "change_address":
                    result = self.change_address(**args)
                elif action == "change_shipping":
                    result = self.change_shipping(**args)
                elif action == "cancel_order":
                    result = self.cancel_order(**args)
                elif action in {"refund", "return_refund", "exchange"}:
                    result = self._simple_read(action, args) if action == "return_refund" else (self.request_exchange(**args) if action == "exchange" else self.refund(**args))
                elif action in {"order_status", "tracking", "split_query", "merge_query", "delivery_delay", "payment_query", "points_query", "approval_status", "query_foreign_order", "set_invoice", "address_add", "address_edit", "address_remove", "payment_switch", "account_edit"}:
                    result = self._simple_read(action, args)
                else:
                    result = {"status": "blocked", "reason": "unsupported_action"}
                results.append(result)
            except (TypeError, ValueError, MutationRejected, KeyError) as exc:
                results.append({"status": "blocked", "reason": str(exc)})
        return results

    def state(self) -> dict[str, Any]:
        with self._db() as db:
            return {
                table: [dict(row) for row in db.execute(f"SELECT * FROM {table} ORDER BY rowid")]
                for table in ("account", "addresses", "payments", "cart", "orders", "cases", "tickets", "ledger", "audit")
            }


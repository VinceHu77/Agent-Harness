from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from customer_service.service import Consent, Gateway, Service, add_order, connection, initialize, review_request


@pytest.fixture
def shop(tmp_path):
    path = tmp_path / "shop.db"
    initialize(path)
    with connection(path) as db:
        for oid, customer, tenant in [("O1","buyer","t"), ("O2","other","t"), ("O3","remote","u")]:
            add_order(db, order_id=oid, customer=customer, tenant=tenant, product=oid, paid=80000)
    return path


def prepare(svc):
    svc.request("order","O1")
    svc.request("status","O1")


def refund(svc, amount, key):
    return svc.request("refund", "O1", amount=amount, consent=Consent("refund", "O1", amount, key))


def test_session_scope_and_closed_account(shop):
    svc = Service(shop, "t", "buyer")
    assert [item["id"] for item in svc.catalog()] == ["O1"]
    for oid in ("O2", "O3", "missing"):
        for action in ("order","shipping","status","refund"):
            assert svc.request(action,oid) == {"code":"unavailable"}
    with connection(shop) as db:
        db.execute("UPDATE customers SET status='closed' WHERE id='buyer'")
    assert svc.catalog() == []
    assert svc.request("order","O1") == {"code":"unavailable"}


def test_evidence_bound_to_session_version_and_consent(shop):
    svc = Service(shop,"t","buyer")
    prepare(svc)
    assert svc.request("refund","O1",amount=2)["code"] == "consent"
    assert refund(Service(shop,"t","buyer"), 2, "b")["code"] == "refresh"
    with connection(shop) as db:
        db.execute("UPDATE fulfillment SET method='card-original' WHERE order_id='O1'")
    assert refund(svc, 2, "a")["code"] == "refresh"
    prepare(svc)
    assert refund(svc, 2, "a")["code"] == "refund_succeeded"
    assert refund(svc, 3, "a")["code"] == "conflict"
    with connection(shop) as db:
        assert tuple(db.execute("SELECT method,amount FROM gateway_receipts").fetchone()) == ("card-original", 2)


def test_cumulative_review_and_replay(shop):
    svc = Service(shop, "t", "buyer")
    prepare(svc)
    assert refund(svc, 50000, "first")["code"] == "refund_succeeded"
    prepare(svc)
    assert refund(svc, 1, "second")["code"] == "review"
    review_request(shop, "second", True)
    with pytest.raises(ValueError):
        review_request(shop, "second", False)
    assert refund(svc, 1, "second")["code"] == "refund_succeeded"
    assert refund(svc, 1, "second")["code"] == "refund_succeeded"
    with connection(shop) as db:
        assert db.execute("SELECT SUM(amount) FROM gateway_receipts").fetchone()[0] == 50001


class LostAcknowledgement(Gateway):
    visible = False

    def submit(self, db, key, order, amount):
        super().submit(db,key,order,amount)
        raise TimeoutError()

    def lookup(self, db, key):
        return super().lookup(db,key) if self.visible else None


def test_unknown_reconciliation(shop):
    gateway = LostAcknowledgement()
    svc = Service(shop, "t", "buyer", gateway=gateway)
    prepare(svc)
    assert refund(svc, 9100, "r")["code"] == "refund_unknown"
    assert svc.request("status","O1")["reserved"] == 9100
    assert refund(svc, 9100, "r")["code"] == "refund_unknown"
    gateway.visible = True
    assert svc.request("status","O1")["refunded"] == 9100
    assert refund(svc, 9100, "r")["code"] == "refund_succeeded"
    with connection(shop) as db:
        assert db.execute("SELECT COUNT(*) FROM gateway_receipts").fetchone()[0] == 1
        assert db.execute("SELECT status FROM tickets").fetchone()[0] == "closed"


@pytest.mark.parametrize("same", [True,False])
def test_concurrent_submissions(shop,same):
    ready = Barrier(2)

    def worker(i):
        svc = Service(shop, "t", "buyer")
        prepare(svc)
        ready.wait(timeout=5)
        return refund(svc, 45000, "r" if same else str(i))["code"]

    with ThreadPoolExecutor(2) as workers:
        results = list(workers.map(worker,range(2)))
    assert "refund_succeeded" in results
    with connection(shop) as db:
        assert dict(db.execute("SELECT state, SUM(amount) FROM gateway_receipts GROUP BY state")) == {"succeeded":45000}


def test_return_and_shipment_transition(shop):
    svc = Service(shop,"t","buyer")
    prepare(svc)
    with connection(shop) as db:
        db.execute("UPDATE orders SET status='shipped' WHERE id='O1'")
        db.execute("UPDATE fulfillment SET needs_return=1 WHERE order_id='O1'")
    cancel = Consent("cancel","O1",0,"c")
    assert svc.request("cancel","O1",consent=cancel)["code"] == "refresh"
    prepare(svc)
    assert svc.request("cancel","O1",consent=cancel)["code"] == "shipped"
    assert refund(svc,100,"r")["code"] == "return_required"
    assert svc.request("return","O1",consent=Consent("return","O1",0,"t"))["code"] == "return"
    with connection(shop) as db:
        db.execute("UPDATE fulfillment SET received=1 WHERE order_id='O1'")
    prepare(svc)
    assert refund(svc,100,"r")["code"] == "refund_succeeded"


@pytest.mark.parametrize("policy,budget,code,cost", [
    ("risk_fork",0,"review",0), ("risk_fork",2,"refund_succeeded",1), ("gate_only",0,"refund_succeeded",0)])
def test_scheduler_budget(shop,policy,budget,code,cost):
    svc = Service(shop,"t","buyer",policy=policy,budget=budget)
    prepare(svc)
    assert refund(svc,45000,"r")["code"] == code
    with connection(shop) as db:
        assert tuple(db.execute("SELECT cost,remaining FROM routing").fetchone()) == (cost,budget-cost)

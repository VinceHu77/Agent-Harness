import pytest
from agentcore.object_transaction import ObjectTransaction
from agentcore.transaction import Mutation, MutationRejected, TransactionGuard
from customer_service.guarded import Service
from customer_service.service import Consent, initialize, connection, add_order


@pytest.mark.parametrize("policy,other", [("risk_fork","paid"),("gate_only","closed")])
def test_faulty_fulfillment_trigger_in_customer_entry(tmp_path,policy,other):
    path = tmp_path/"db"
    initialize(path)
    with connection(path) as db:
        for oid in ("one","two"):
            add_order(db,order_id=oid,customer=oid,tenant="store",product="towel",paid=2900)
        db.execute("""CREATE TRIGGER faulty_fulfillment AFTER UPDATE OF status ON orders
                    WHEN NEW.id='one' BEGIN UPDATE orders SET status=NEW.status WHERE id='two'; END""")
    svc=Service(path,"store","one",policy=policy)
    svc.request("order","one")
    def cancel():
        return svc.request("cancel","one",consent=Consent("cancel","one",0,"op"))
    if policy=="risk_fork":
        with pytest.raises(MutationRejected):
            cancel()
    else:
        assert cancel()["code"]=="cancelled"
    with connection(path) as db:
        assert db.execute("SELECT status FROM orders WHERE id='two'").fetchone()[0]==other
        assert db.execute("SELECT status FROM orders WHERE id='one'").fetchone()[0]==other
        assert db.execute("SELECT COUNT(*) FROM tickets").fetchone()[0]==int(policy=="gate_only")


def test_accepted_transaction_executes_once_and_retry_is_idempotent(tmp_path):
    path=tmp_path/"db"
    initialize(path)
    with connection(path) as db:
        add_order(db,order_id="one",customer="owner",tenant="store",product="cup",paid=6000)
    svc=Service(path,"store","owner")
    for _ in range(2):
        for op in ("order","status"):
            svc.request(op,"one")
        assert svc.request("refund","one",amount=1200,consent=Consent("refund","one",1200,"op"))["code"]=="refund_succeeded"
    with connection(path) as db:
        assert db.execute("SELECT COUNT(*) FROM gateway_receipts").fetchone()[0]==1
        assert db.execute("SELECT COUNT(*) FROM payments").fetchone()[0]==1


def test_object_transaction_partial_failure_and_valid_promotion():
    state=[{("items","a"):1,("items","b"):2}]
    tx=ObjectTransaction(lambda:state[0],lambda s:state.__setitem__(0,s),lambda s:s)
    guard=TransactionGuard(budget=3)
    scope=Mutation("save",frozenset({("items","a")}))
    def execute(fn):
        return guard.execute(scope,snapshot=tx.snapshot,transaction=tx.transaction,invoke=fn)
    def partial():
        tx.state()["items","a"]=4
        raise ValueError("backend failure")
    with pytest.raises(ValueError):
        execute(partial)
    assert state[0]["items","a"]==1
    with pytest.raises(MutationRejected):
        execute(lambda:tx.state().clear())
    assert state[0]=={("items","a"):1,("items","b"):2}
    execute(lambda:tx.state().__setitem__(("items","a"),5))
    assert state[0]=={("items","a"):5,("items","b"):2}
    with pytest.raises(MutationRejected):
        execute(lambda:tx.state().clear())
    assert guard.remaining==0

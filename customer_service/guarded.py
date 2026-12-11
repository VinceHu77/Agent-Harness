"""Transactional after-sales service for the local shop simulator."""
from agentcore.transaction import Mutation, MutationRejected, TransactionGuard, savepoint
from .service import Gateway, Service as OriginalService


KEYS = {"orders":"id","customers":"id","fulfillment":"order_id","requests":"operation",
        "payments":"operation","gateway_receipts":"operation","tickets":"id",
        "cases":"ticket","reviews":"operation"}


def records(db):
    return {(table,row[key]):dict(row) for table,key in KEYS.items()
            for row in db.execute("SELECT * FROM "+table)}


class Service(OriginalService):
    def __init__(self,*args,policy="risk_fork",budget=8,**kwargs):
        super().__init__(*args,policy="gate_only",budget=budget,**kwargs)
        self.guard = TransactionGuard(policy,budget)

    def _write(self,db,order,action,amount,key):
        if action=="refund" and type(self.gateway) is not Gateway:
            # A custom gateway may perform external I/O. Never call it speculatively.
            return super()._write(db,order,action,amount,key)
        oid = order["id"]
        allowed = {("requests",key)}
        if action=="cancel":
            allowed.add(("orders",oid))
        if action=="refund":
            allowed.update({("payments",key),("gateway_receipts",key)})
            allowed.update(("tickets",r[0]) for r in db.execute(
                "SELECT ticket FROM cases WHERE order_id=? AND kind='退款对账' AND business_id=?",(oid,key)))

        def inserted(handle,row):
            return ((handle[0]=="tickets" and row["customer_id"]==order["customer_id"]) or
                    (handle[0]=="cases" and row["order_id"]==oid and row["business_id"]==key))

        def valid(before,after,result):
            if action=="cancel" and result["code"]=="cancelled":
                expected = dict(before["orders",oid],status="closed")
                if expected != after["orders",oid]:
                    return False
            if action=="refund":
                for table in ("payments","gateway_receipts"):
                    row = after.get((table,key))
                    if row and row!=before.get((table,key)) and (
                        row["order_id"],row["amount"],row["method"])!=(oid,amount,order["method"]):
                        return False
            created = {k[1] for k in after.keys()-before.keys() if k[0]=="tickets"}
            linked = {k[1] for k in after.keys()-before.keys() if k[0]=="cases"}
            return created==linked and (not created or created=={result.get("ticket")})

        write = super()._write
        try:
            return self.guard.execute(Mutation(action,frozenset(allowed),inserted),
                                      snapshot=lambda: records(db),transaction=lambda: savepoint(db),
                                      invoke=lambda:write(db,order,action,amount,key),validate=valid)
        except MutationRejected as exc:
            return {"code":"guard_rejected","reason":str(exc)}

    def request(self,*args,**kwargs):
        result = super().request(*args,**kwargs)
        if result["code"]=="guard_rejected":
            raise MutationRejected(result["reason"])
        return result

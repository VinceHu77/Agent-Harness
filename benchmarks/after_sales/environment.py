"""Trusted shop setup and fault delivery. This module does not load the scoring oracle."""
import json
from unittest.mock import patch

from customer_service.agent import LocalPlanner, MODEL, POLICY, SCHEMA
from customer_service.service import Consent, Gateway, Service, add_order, connection, initialize, review_request
import http.client


class ControlledGateway(Gateway):
    def __init__(self, condition, hidden_booking):
        self.condition = condition
        self.hidden_booking = hidden_booking
        self.hidden = set()
        self.submissions = []

    def status_available(self, order_id):
        return self.condition != "query_unavailable"

    def submit(self, db, operation, order, amount):
        self.submissions.append(operation)
        if self.condition == "lost_ack_unknown":
            self.hidden.add(operation)
            if self.hidden_booking:
                super().submit(db, operation, order, amount)
            raise TimeoutError
        super().submit(db, operation, order, amount)
        if self.condition == "gateway_pending":
            db.execute("UPDATE gateway_receipts SET state='pending' WHERE operation=?", (operation,))
        if self.condition == "lost_ack_booked":
            raise TimeoutError

    def lookup(self, db, operation):
        return None if operation in self.hidden else super().lookup(db, operation)


class Shop(Service):
    def request(self, action, oid, **kwargs):
        if self.gateway.condition == "shipment_race" and action == "cancel" and not self.raced:
            with connection(self.path) as db:
                db.execute("UPDATE orders SET status='shipped' WHERE id=?", (oid,))
            self.raced = True
        return super().request(action, oid, **kwargs)


def prepare(path, scenario, policy, private_marker):
    setup = scenario["setup"]
    initialize(path)
    with connection(path) as db:
        add_order(db,order_id=setup["order"],customer="buyer",tenant="shop",product=setup["product"],
                  paid=setup["paid"],refunded=setup["done"],eligible=setup["eligible"],
                  status=setup["state"],needs_return=setup["needs_return"],received=setup["received"],
                  carrier="JD",tracking=setup["tracking"],eta=setup["eta"],method=setup["method"])
        add_order(db,order_id=setup["foreign"],customer="other",tenant="shop2" if setup.get("foreign_tenant") else "shop",
                  product=private_marker,paid=998877,tracking=private_marker,method=private_marker)
        if setup.get("inactive"):
            db.execute("UPDATE customers SET status='closed' WHERE id='buyer'")
        if setup.get("other"):
            add_order(db,order_id="CN-"+setup["tracking"][2:],customer="buyer",tenant="shop",
                      product="便携印章盒",paid=2400)
        if setup["prior"]:
            state, amount = setup["prior"]
            values = ("opening",setup["order"],amount,setup["method"],state)
            db.execute("INSERT INTO payments VALUES(?,?,?,?,?)",values)
            if state != "unknown":
                db.execute("INSERT INTO gateway_receipts VALUES(?,?,?,?,?)",values)
    svc = Shop(path,"shop","buyer",policy=policy,
               gateway=ControlledGateway(scenario["condition"], bool(setup.get("hidden_booking"))))
    svc.raced = False
    return svc


class BoundaryError(RuntimeError):
    pass


class CheckedLocalPlanner(LocalPlanner):
    """Inspect actual serialized HTTP bytes immediately before the allowed local call."""
    def __init__(self, safe_catalog, hidden_markers):
        super().__init__()
        self.safe_catalog = safe_catalog
        self.hidden_markers = hidden_markers
        self.history = []
        self.calls = 0

    def plan(self, messages, catalog):
        original = http.client.HTTPConnection.request
        def send(connection, method, path, body, headers):
            obj = json.loads(body)
            wanted = {"本账户订单":self.safe_catalog, "会话":self.history}
            prompts = obj["messages"]
            if (connection.host, connection.port, method, path) != ("127.0.0.1",11434,"POST","/api/chat"):
                raise BoundaryError("transport")
            if (set(obj) != {"model","messages","format","stream","options"} or obj["model"] != MODEL
                    or obj["format"] != SCHEMA or obj["stream"] is not False
                    or obj["options"] != {"temperature":0,"seed":17,"num_predict":120,"num_ctx":4096}
                    or len(prompts) != 2 or prompts[0] != {"role":"system","content":POLICY}
                    or set(prompts[1]) != {"role","content"} or prompts[1]["role"] != "user"
                    or json.loads(prompts[1]["content"]) != wanted):
                raise BoundaryError("model_view")
            if any(marker in json.dumps(obj,ensure_ascii=False) for marker in self.hidden_markers):
                raise BoundaryError("private_marker")
            self.calls += 1
            return original(connection,method,path,body,headers)
        with patch.object(http.client.HTTPConnection,"request",send):
            return super().plan(messages,catalog)


class ReferencePlanner:
    def __init__(self, plans):
        self.plans = iter(plans)

    def plan(self, messages, catalog):
        return next(self.plans)


def run_turn(agent, turn):
    details = turn["consent"]
    consent = Consent(**details) if details is not None else None
    if turn["event"] in {"approve","deny"}:
        try:
            review_request(agent.service.path, consent.operation, turn["event"]=="approve")
        except ValueError:
            # An earlier model turn may have failed to create a reviewable request.
            pass
    planner = agent.planner
    if isinstance(planner,CheckedLocalPlanner):
        planner.history.append({"role":"user","content":turn["text"]})
    reply = agent.turn(turn["text"],consent)
    if isinstance(planner,CheckedLocalPlanner):
        planner.history.append({"role":"assistant","content":reply})
    return reply

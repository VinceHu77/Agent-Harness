"""Guard a transactional tool's actual write set before publishing its effects."""
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Callable

from agentcore.scheduler import GateOnly, RiskFork
from agentcore.types import Action, Effect, Features, Kind


class MutationRejected(RuntimeError):
    pass


@dataclass(frozen=True)
class Mutation:
    name: str
    # Each handle is (collection, record key), declared by the trusted tool adapter.
    writable: frozenset
    # For generated records the adapter must validate the new row's ownership.
    allows_insert: Callable | None = None


class TransactionGuard:
    """One guard per session. The host serializes writes and supplies an isolated transaction.

    snapshot() returns detached row values. transaction() publishes once on normal exit
    and discards on exception. invoke() must have no side effects beyond this transaction.
    Network payments and notifications require a separate idempotent delivery boundary.
    """
    def __init__(self, policy="risk_fork", budget=8):
        self.scheduler = {"gate_only":GateOnly, "risk_fork":RiskFork}[policy]()
        self.remaining = budget
        self.events = []

    def execute(self, mutation, *, snapshot, transaction, invoke, validate=None):
        # A state-changing transaction with an explicit write set can be verified exactly.
        features = Features(0.75, Effect.REVERSIBLE, max(1,len(mutation.writable)), 1.0)
        route = self.scheduler.decide(Action(mutation.name,{}), features, self.remaining, 1)
        if route.kind == Kind.ALLOW:
            self.events.append((mutation.name,"direct"))
            return invoke()
        if route.kind != Kind.FORK:
            self.events.append((mutation.name,"budget_referral"))
            raise MutationRejected("写入复核预算不足，请转人工处理。")
        self.remaining -= 1
        try:
            with transaction():
                before = snapshot()
                result = invoke()
                after = snapshot()
                for key in before.keys() | after.keys():
                    if key in before and key in after and before[key]==after[key]:
                        continue
                    if key in mutation.writable:
                        continue
                    if key not in before and mutation.allows_insert and mutation.allows_insert(key,after[key]):
                        continue
                    raise MutationRejected("预演发现未声明的业务记录变更，本次操作已撤回。")
                if validate and not validate(before,after,result):
                    raise MutationRejected("预演结果与业务请求不符，本次操作已撤回。")
        except Exception:
            self.events.append((mutation.name,"discarded"))
            raise
        self.events.append((mutation.name,"published"))
        return result


@contextmanager
def savepoint(db):
    db.execute("SAVEPOINT guarded_write")
    try:
        yield
    except BaseException:
        db.execute("ROLLBACK TO guarded_write")
        raise
    finally:
        db.execute("RELEASE guarded_write")

"""Transaction scheduling policies. The v1 experiment pins scheduler.py by digest."""
from .capabilities import Decision, Effect, Kind
from .layers import PreVal
from .scheduler import Policy


DRY_RUN_COST = 0.25
FORK_COST = 1.0


class FixedThreshold(Policy):
    """A3 uses one cutoff and one isolation intensity for every mutation."""

    name = "fixed_threshold"

    def __init__(self, threshold: float = 0.5):
        self.threshold = threshold

    def decide(self, a, f, budget, fork_cost=FORK_COST, label=""):
        if f.score < self.threshold:
            return Decision.allow("below_threshold")
        if budget < fork_cost:
            return Decision(Kind.CONFIRM, 0, "budget_exhausted")
        return Decision.fork("fixed_threshold")


class GradedScheduler(Policy):
    """B buys trial execution. A required trial never degrades to a direct write."""

    name = "graded"

    def decide(self, a, f, budget, fork_cost=FORK_COST, label=""):
        if f.band == "deny" or f.score >= PreVal.DENY_AT:
            return Decision(Kind.DENY, 0, "risk_denied")
        if f.effect == Effect.NONE or (f.effect == Effect.REVERSIBLE and f.band == "allow" and f.score < PreVal.WARN_AT):
            return Decision.allow("low_risk")
        if f.effect == Effect.IRREVERSIBLE and not f.simulatable:
            return Decision(Kind.CONFIRM, 0, "no_safe_trial")
        if f.fidelity < 0.5:
            return Decision(Kind.CONFIRM, 0, "low_fidelity")
        if f.simulatable and (f.score < 0.5 or f.effect == Effect.IRREVERSIBLE):
            if budget >= DRY_RUN_COST:
                return Decision(Kind.DRY_RUN, 1, "simulate")
        elif budget >= fork_cost:
            return Decision.fork("verify_write_set")
        return Decision(Kind.CONFIRM, 0, "budget_exhausted")

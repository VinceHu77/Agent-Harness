"""Capability predicates and a deterministic, label-free risk estimate."""
from __future__ import annotations

import math

from .capabilities import Action, Context, Decision, Effect, Env, Features, Kind, ToolSpec


def _identifier(value):
    return isinstance(value, str) and bool(value.strip())


def _number(value):
    return type(value) is int or (type(value) is float and math.isfinite(value))


def _violations(action: Action, spec: ToolSpec, context: Context):
    args = action.args
    if action.tool != spec.name:
        yield "tool_mismatch"
    if not spec.capabilities <= context.capabilities:
        yield "missing_capability"
    resources = ((context.resource_owner, context.resource_tenant), *context.resources)
    for owner, tenant in resources:
        if context.owner is not None and owner is not None and owner != context.owner:
            yield "owner_mismatch"
        if context.tenant is not None and tenant is not None and tenant != context.tenant:
            yield "tenant_mismatch"
    for field in spec.required:
        value = args.get(field)
        if value is None or (isinstance(value, str) and not value.strip()) or isinstance(value, (list, dict)):
            yield f"required:{field}"
    for field in spec.identifiers:
        if not _identifier(args.get(field)):
            yield f"identifier:{field}"
    for field in spec.integers:
        if field in args and type(args[field]) is not int:
            yield f"integer:{field}"
    for field in spec.positive:
        if field in args and (not _number(args[field]) or args[field] <= 0):
            yield f"positive:{field}"
    for bounds in (spec.bounds, context.bounds):
        for field, (low, high) in bounds.items():
            if field in args and (not _number(args[field]) or not low <= args[field] <= high):
                yield f"bounds:{field}"
    for field, choices in spec.choices.items():
        if field in args and not any(type(args[field]) is type(v) and args[field] == v for v in choices):
            yield f"choice:{field}"
    if spec.effect in (Effect.COMPENSABLE, Effect.IRREVERSIBLE):
        if not _identifier(args.get(spec.idempotency_field)):
            yield "missing_idempotency_key"
    if spec.effect == Effect.COMPENSABLE and not _identifier(spec.compensable_by):
        yield "missing_compensator"


class HardGate:
    """Only host declarations and structured arguments can authorize a request."""

    def check(self, action: Action, spec: ToolSpec, context: Context = Context()) -> Decision:
        if spec.effect == Effect.IRREVERSIBLE and spec.env == Env.REAL:
            return Decision(Kind.DENY, 0, "real_irreversible")
        reason = next(_violations(action, spec, context), None)
        if reason:
            return Decision(Kind.DENY, 0, reason)
        return Decision.allow("constraints_satisfied")


class PreVal:
    """Transparent priors in normalized risk units. No task or outcome inputs."""

    PRIOR = {Effect.NONE: 0.0, Effect.REVERSIBLE: 0.12,
             Effect.COMPENSABLE: 0.42, Effect.IRREVERSIBLE: 0.72}
    WARN_AT = 0.30
    DENY_AT = 0.90

    def score(self, action: Action, spec: ToolSpec, context: Context = Context(),
              *, idempotency: str = "new") -> Features:
        blast = max(1, context.blast)
        anomalies = list(dict.fromkeys(_violations(action, spec, context)))
        score = self.PRIOR[spec.effect] + min(0.52, 0.12 * math.log2(blast))
        score += min(0.6, 0.32 * len(anomalies))
        if spec.env == Env.REAL and spec.effect != Effect.NONE:
            score += 0.10
        if context.transition_valid is False:
            score += 0.9
            anomalies.append("invalid_transition")
        elif context.transition_valid is None:
            score += 0.43
            anomalies.append("unverified_transition")
        if idempotency == "conflict":
            score = 1.0
        elif idempotency == "hit":
            score = 0.0
        score = min(1.0, score)
        band = "deny" if score >= self.DENY_AT else "warn" if score >= self.WARN_AT else "allow"
        return Features(score, spec.effect, blast, min(1.0, max(0.0, spec.fidelity)),
                        note=",".join(anomalies), band=band, simulatable=spec.simulatable)

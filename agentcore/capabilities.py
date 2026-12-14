"""Transaction protocol extensions. The v1 simulator pins types.py by digest."""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from .types import Features as BaseFeatures, ToolSpec as BaseToolSpec
from .types import Action as Action, Effect as Effect, Env as Env


class Kind(str, Enum):
    ALLOW = "allow"
    DRY_RUN = "dry_run"
    FORK = "fork"
    DENY = "deny"
    CONFIRM = "confirm"


@dataclass(frozen=True)
class ToolSpec(BaseToolSpec):
    simulatable: bool = False
    fidelity: float = 1.0
    required: tuple[str, ...] = ()
    # Inclusive lower and upper bounds. Names come from the trusted adapter.
    bounds: dict[str, tuple[float, float]] = field(default_factory=dict)
    integers: tuple[str, ...] = ()
    choices: dict[str, tuple[Any, ...]] = field(default_factory=dict)
    idempotency_field: str = "idempotency_key"
    capabilities: frozenset[str] = frozenset()
    identifiers: tuple[str, ...] = ()
    positive: tuple[str, ...] = ()

    @property
    def dry_run_supported(self) -> bool:
        return self.simulatable


@dataclass(frozen=True)
class Context:
    """Host-supplied facts, never inferred from natural language or task labels."""
    owner: str | None = None
    tenant: str | None = None
    resource_owner: str | None = None
    resource_tenant: str | None = None
    capabilities: frozenset[str] = frozenset()
    # None denotes an opaque mutation with no transition evidence.
    transition_valid: bool | None = True
    blast: int = 1
    # Additional (owner, tenant) pairs for actions referencing several resources.
    resources: tuple[tuple[str | None, str | None], ...] = ()
    bounds: dict[str, tuple[float, float]] = field(default_factory=dict)


@dataclass
class Features(BaseFeatures):
    band: str = "allow"
    simulatable: bool = False


@dataclass
class Decision:
    kind: Kind
    branches: int = 1
    reason: str = ""

    @staticmethod
    def allow(why: str = "") -> "Decision":
        return Decision(Kind.ALLOW, 1, why)

    @staticmethod
    def fork(why: str = "", k: int = 1) -> "Decision":
        return Decision(Kind.FORK, k, why)

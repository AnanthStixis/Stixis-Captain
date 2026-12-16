"""A company's own policy settings (ADR-017).

The signed bundle (ADR-003) holds Captain's standard rules. An org admin may change a fixed
list of settings per risk level; only those, only to the listed values. They travel to OPA in
the input and the bundle's rules apply them, so Captain still decides nothing in Python.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol

log = logging.getLogger(__name__)

TIERS = ("TIER_1", "TIER_2", "TIER_3", "TIER_4")

# Each setting's values, STRICTEST FIRST. Any other value the standard has counts as loosest.
CHOICES: dict[str, tuple[str, ...]] = {
    "secrets": ("block", "log"),
    "pii": ("mask", "log"),
    "injection": ("block", "off"),
    "personal_use": ("block", "log"),
    "work_only": ("block", "off"),
    "approval_scope": ("all", "high_impact", "none"),
    "streaming": ("buffer", "chunk", "passthrough_async_check", "passthrough"),
}
TOKENS = "max_output_tokens"  # smaller is stricter
TOKEN_RANGE = (256, 32768)
SETTINGS = (*CHOICES, TOKENS)


def clean(changes: Mapping[str, Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
    """Only known levels, settings and values; anything else is refused, never ignored."""
    out: dict[str, dict[str, Any]] = {}
    for tier, values in changes.items():
        if tier not in TIERS:
            raise ValueError(f"unknown risk level {tier}")
        for key, v in values.items():
            if key == TOKENS:
                if type(v) is not int or not TOKEN_RANGE[0] <= v <= TOKEN_RANGE[1]:
                    low, high = TOKEN_RANGE
                    raise ValueError(f"the longest answer must be {low} to {high} tokens")
            elif key not in CHOICES or v not in CHOICES[key]:
                raise ValueError(f"'{v}' is not a choice for {key}")
            out.setdefault(tier, {})[key] = v
    return out


def _looseness(key: str, value: Any) -> int:
    if key == TOKENS:
        return int(value or 0)
    order = CHOICES[key]
    return order.index(value) if value in order else len(order)


def weaker(
    old: Mapping[str, Mapping[str, Any]], new: Mapping[str, Mapping[str, Any]]
) -> list[tuple[str, str]]:
    """(level, setting) pairs that become looser going from `old` to `new`."""
    return [
        (tier, key)
        for tier in TIERS
        for key in SETTINGS
        if key in new.get(tier, {})
        and _looseness(key, new[tier][key]) > _looseness(key, old.get(tier, {}).get(key))
    ]


def merged(
    standard: Mapping[str, Mapping[str, Any]], own: Mapping[str, Mapping[str, Any]]
) -> dict[str, dict[str, Any]]:
    return {t: {**v, **own.get(t, {})} for t, v in standard.items()}


def overrides_for(
    standard: Mapping[str, Mapping[str, Any]], wanted: Mapping[str, Mapping[str, Any]]
) -> dict[str, dict[str, Any]]:
    """What to store: only what differs from the standard, plus what a rule needs to work."""
    out: dict[str, dict[str, Any]] = {}
    for tier, values in wanted.items():
        base = standard.get(tier, {})
        own = {k: v for k, v in values.items() if base.get(k) != v}
        # A level whose standard ignores injection has no usable threshold of its own.
        if own.get("injection") == "block" and float(base.get("injection_threshold", 1)) >= 1:
            own["injection_threshold"] = 0.7
        # A level whose standard needs no approval names no agents that need it.
        if own.get("approval_scope", "none") != "none" and not base.get("approval_autonomy"):
            own["approval_autonomy"] = ["A3", "A4"]
        if own:
            out[tier] = own
    return out


@dataclass(frozen=True)
class PolicySettings:
    version: int
    tiers: dict[str, dict[str, Any]]  # overrides only
    changed_by: str
    at: datetime
    reason: str = ""
    approval_ref: str | None = None


@dataclass(frozen=True)
class PolicyProposal:
    """A change somebody drafted and somebody else must approve before it takes effect.

    status: pending -> published | rejected | withdrawn. `base_version` is the version in
    force when it was drafted; approving it after another change is refused (draft again)."""

    id: str
    tiers: dict[str, dict[str, Any]]  # the whole wanted settings, per level
    reason: str
    approval_ref: str | None
    proposed_by: str
    at: datetime
    base_version: int
    status: str = "pending"
    decided_by: str | None = None
    decided_at: datetime | None = None
    decision_note: str = ""
    published_version: int | None = None


@dataclass(frozen=True)
class PolicyDocument:
    """The company's own written policy, kept for people to read. Captain does not read it."""

    id: str
    version: int
    filename: str
    content_type: str
    size: int
    uploaded_by: str
    at: datetime


class PolicySettingsStore(Protocol):
    def latest(self) -> PolicySettings | None: ...
    def add(self, s: PolicySettings) -> None: ...
    def history(self) -> list[PolicySettings]: ...  # newest first


class PolicyProposalStore(Protocol):
    def add(self, p: PolicyProposal) -> None: ...
    def get(self, proposal_id: str) -> PolicyProposal | None: ...
    def list(self) -> list[PolicyProposal]: ...  # newest first
    def decide(self, p: PolicyProposal) -> bool:
        """Store the decision only if the stored one is still pending."""
        ...


class PolicyDocumentStore(Protocol):
    def list(self) -> list[PolicyDocument]: ...
    def get(self, document_id: str) -> tuple[PolicyDocument, bytes] | None: ...
    def add(self, d: PolicyDocument, data: bytes) -> None: ...
    def delete(self, document_id: str) -> bool: ...


class InMemoryPolicySettings:
    def __init__(self) -> None:
        self.rows: list[PolicySettings] = []

    def latest(self) -> PolicySettings | None:
        return self.rows[-1] if self.rows else None

    def add(self, s: PolicySettings) -> None:
        if any(r.version == s.version for r in self.rows):
            raise ValueError("the policy was changed by someone else; reload and try again")
        self.rows.append(s)

    def history(self) -> list[PolicySettings]:
        return sorted(self.rows, key=lambda r: -r.version)


class InMemoryPolicyProposals:
    def __init__(self) -> None:
        self.rows: dict[str, PolicyProposal] = {}

    def add(self, p: PolicyProposal) -> None:
        self.rows[p.id] = p

    def get(self, proposal_id: str) -> PolicyProposal | None:
        return self.rows.get(proposal_id)

    def list(self) -> list[PolicyProposal]:
        return sorted(self.rows.values(), key=lambda p: p.at, reverse=True)

    def decide(self, p: PolicyProposal) -> bool:
        old = self.rows.get(p.id)
        if old is None or old.status != "pending":
            return False
        self.rows[p.id] = p
        return True


class InMemoryPolicyDocuments:
    def __init__(self) -> None:
        self.rows: dict[str, tuple[PolicyDocument, bytes]] = {}

    def list(self) -> list[PolicyDocument]:
        return sorted((d for d, _ in self.rows.values()), key=lambda d: -d.version)

    def get(self, document_id: str) -> tuple[PolicyDocument, bytes] | None:
        return self.rows.get(document_id)

    def add(self, d: PolicyDocument, data: bytes) -> None:
        self.rows[d.id] = (d, data)

    def delete(self, document_id: str) -> bool:
        return self.rows.pop(document_id, None) is not None


class CompanyPolicy:
    """The settings in force, read at most every `ttl_s` seconds (the gateway and the Admin
    API are separate processes, so a change takes up to that long to reach decisions)."""

    def __init__(self, store: PolicySettingsStore, ttl_s: float = 15) -> None:
        self.store = store
        self._ttl = ttl_s
        self._lock = threading.Lock()
        self._read: float | None = None
        self._value: PolicySettings | None = None

    def current(self) -> PolicySettings | None:
        with self._lock:
            now = time.monotonic()
            if self._read is None or now - self._read >= self._ttl:
                try:
                    self._value = self.store.latest()
                except Exception:
                    if self._read is None:
                        raise  # never read: the tier's fail mode applies, not the standard
                    log.warning("company policy could not be re-read; keeping the last one")
                self._read = now
            return self._value

    def invalidate(self) -> None:
        with self._lock:
            if self._read is not None:
                self._read = float("-inf")

"""Administrative operations on Captain Core.

Every operation:
1. checks the actor's permission (RBAC), and
2. leaves an evidence-ledger event naming the actor and the parameters (never secrets).

Ordering rule:
- Safety-INCREASING actions (revoke key, kill switch) take effect first and are then
  recorded; if recording fails, the error is raised but the action stays in force.
- Everything else (issuing keys, register changes, budget changes and overrides,
  un-kill, approvals) is recorded first and refused if evidence cannot be written,
  so no control can be weakened without a trace.

This is the Core-side surface the Phase 2 admin API / dashboard calls.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, Protocol
from uuid import UUID

from captain.core.alerts import Alert, Severity
from captain.core.budget.model import BudgetDefinition, RateLimitDefinition
from captain.core.context.service import (
    ControlDowngradeError,
    LocalRegisterProvider,
    is_control_downgrade,
)
from captain.core.engine import CaptainCore, admin_event, exemption_allowed
from captain.core.identity.killswitch import KillScope
from captain.core.identity.rbac import Permission, require
from captain.core.identity.service import IssuedKey
from captain.core.models import ApprovalTicket, Channel, Environment, EventType, RegisterEntry
from captain.core.registry.service import McpServer, ModelEntry, Provider, Route, ToolEntry

RegistryItem = Provider | ModelEntry | Route | McpServer | ToolEntry


@dataclass(frozen=True, slots=True)
class AdminActor:
    id: str
    roles: frozenset[str]


class WritableBudgetCatalog(Protocol):
    def add(self, d: BudgetDefinition) -> None: ...


class AdminService:
    def __init__(
        self,
        core: CaptainCore,
        register: LocalRegisterProvider,
        budgets: WritableBudgetCatalog,
        raise_alert: Callable[[Alert], object] | None = None,
    ) -> None:
        self._core = core
        self._register = register
        self._budgets = budgets
        self._raise_alert = raise_alert

    @property
    def _ledger(self):  # type: ignore[no-untyped-def]
        return self._core.m.ledger

    # ------------------------------------------------------------------ keys
    def issue_key(
        self,
        actor: AdminActor,
        principal_id: str,
        register_id: str,
        project_id: str,
        application_id: str,
        environment: Environment,
        ttl: timedelta | None,
        label: str = "",
        channel: Channel | None = None,
        approval_ref: str = "",
    ) -> IssuedKey:
        require(actor.roles, Permission.KEYS_WRITE)
        if channel is not None:
            self._check_bound_key(register_id, channel, approval_ref)
        issued = self._core.m.identity.issue_key(
            principal_id, register_id, project_id, application_id, environment, ttl, label,
            channel=channel,
        )  # fmt: skip
        try:
            self._ledger.enqueue(
                admin_event(
                    EventType.KEY_ISSUED,
                    actor.id,
                    {
                        "key_id": issued.record.key_id,
                        "principal_id": principal_id,
                        "project_id": project_id,
                        "application_id": application_id,
                        "environment": environment.value,
                        "label": label,
                        "expires_at": issued.record.expires_at.isoformat()
                        if issued.record.expires_at
                        else None,
                        **(
                            {"channel": channel.value, "approval_ref": approval_ref.strip()}
                            if channel
                            else {}
                        ),
                    },
                    register_id,
                )
            )
        except Exception:
            # No key may exist without evidence of who issued it.
            self._core.m.identity.revoke_key(issued.record.key_id, "issue not recorded")
            raise
        if channel is not None and self._raise_alert is not None:
            self._raise_alert(Alert(
                "key.inspection_exempt", Severity.CRITICAL,
                f"Key {issued.record.key_id} issued without content inspection",
                {"key_id": issued.record.key_id, "channel": channel.value,
                 "actor": actor.id, "approval_ref": approval_ref.strip()},
                register_id=register_id,
            ))  # fmt: skip
        return issued

    def _check_bound_key(self, register_id: str, channel: Channel, approval_ref: str) -> None:
        """A key registered for the API or SDK may skip content inspection, which weakens
        a control: so it needs the release gate, an approval reference (recorded, not
        verified: the same weakness as register downgrades) and an allowed register entry."""
        if channel not in (Channel.API, Channel.SDK):
            raise ValueError("a key can be registered for the API or SDK only")
        if not self._core.m.inspection_exempt_keys:
            raise ValueError("keys without content inspection are not enabled")
        if not approval_ref.strip():
            raise ControlDowngradeError(
                "a key without content inspection needs an approval reference"
            )
        entry = self._register.get(register_id)
        if entry is None or not exemption_allowed(True, entry):
            raise ValueError(
                "this register entry (Tier 1-2 or EU AI Act high-risk) cannot have keys "
                "without content inspection"
            )

    def issue_own_key(
        self,
        person_id: str,
        register_id: str,
        project_id: str,
        application_id: str,
        environment: Environment,
        ttl: timedelta | None,
        label: str,
    ) -> IssuedKey:
        """A person's OWN key for a tool, issued after they signed in (desktop enrollment). No
        admin permission is needed because the power is narrow: the key belongs to the person
        who is signed in, uses the register entry, project and application the administrator
        configured (never the caller's choice), is an ordinary inspected key (never a bound or
        inspection-exempt one), and is recorded like any issued key, marked self-service."""
        issued = self._core.m.identity.issue_key(
            person_id, register_id, project_id, application_id, environment, ttl, label,
        )  # fmt: skip
        try:
            self._ledger.enqueue(
                admin_event(
                    EventType.KEY_ISSUED,
                    person_id,
                    {
                        "key_id": issued.record.key_id,
                        "principal_id": person_id,
                        "project_id": project_id,
                        "application_id": application_id,
                        "environment": environment.value,
                        "label": label,
                        "self_service": True,
                        "expires_at": issued.record.expires_at.isoformat()
                        if issued.record.expires_at
                        else None,
                    },
                    register_id,
                )
            )
        except Exception:
            self._core.m.identity.revoke_key(issued.record.key_id, "issue not recorded")
            raise
        return issued

    def revoke_key(self, actor: AdminActor, key_id: str, reason: str) -> None:
        require(actor.roles, Permission.KEYS_WRITE)
        rec = self._core.m.identity.revoke_key(key_id, reason)  # safety-increasing: first
        self._ledger.enqueue(
            admin_event(
                EventType.KEY_REVOKED,
                actor.id,
                {"key_id": key_id, "reason": reason},
                rec.register_id,
            )
        )

    def rotate_key(self, actor: AdminActor, key_id: str) -> IssuedKey:
        require(actor.roles, Permission.KEYS_WRITE)
        new = self._core.m.identity.rotate_key(key_id)
        self._ledger.enqueue(
            admin_event(
                EventType.KEY_ROTATED,
                actor.id,
                {"old_key_id": key_id, "new_key_id": new.record.key_id},
                new.record.register_id,
            )
        )
        return new

    # ----------------------------------------------------------- kill switch
    def kill(self, actor: AdminActor, scope: KillScope, target: str, reason: str) -> None:
        require(actor.roles, Permission.KILL_SWITCH)
        self._core.kill(scope, target, reason, actor.id)

    def unkill(self, actor: AdminActor, scope: KillScope, target: str, reason: str) -> None:
        require(actor.roles, Permission.KILL_SWITCH)
        self._core.unkill(scope, target, reason, actor.id)

    # -------------------------------------------------------------- register
    def upsert_register(
        self, actor: AdminActor, entry: RegisterEntry, approval_ref: str | None = None
    ) -> RegisterEntry:
        require(actor.roles, Permission.REGISTER_WRITE)
        old = self._register.get(entry.id)
        downgrade = old is not None and is_control_downgrade(old, entry)
        details: dict[str, Any] = {
            "tier": entry.risk_tier.value,
            "autonomy": entry.autonomy.value,
            "previous_tier": old.risk_tier.value if old else None,
            "previous_autonomy": old.autonomy.value if old else None,
            "high_risk": entry.eu_ai_act_high_risk,
            "downgrade": downgrade,
            "approval_ref": approval_ref,
            "active": entry.active,
        }
        if (old.attributes if old else {}) != entry.attributes:
            # Attributes decide which attribute rules apply (ADR-011): keep every change.
            details["attributes"] = (
                "; ".join(f"{k}={v}" for k, v in entry.attributes.items()) or "(none)"
            )
        self._ledger.enqueue(admin_event(EventType.REGISTER_CHANGED, actor.id, details, entry.id))
        return self._register.upsert(entry, approval_ref)

    # ---------------------------------------------------------------- budget
    def define_budget(self, actor: AdminActor, d: BudgetDefinition) -> None:
        require(actor.roles, Permission.BUDGET_WRITE)
        self._ledger.enqueue(
            admin_event(
                EventType.BUDGET_DEFINED,
                actor.id,
                {"scope": d.scope, "period": d.period.value, "limit": d.limit, "hard": d.hard},
            )
        )
        self._budgets.add(d)

    def define_rate_limit(self, actor: AdminActor, r: RateLimitDefinition) -> None:
        """Requests-per-minute / tokens-per-minute limit on a scope. Per-tool limits use the
        scopes `tool:<name>` (everyone) and `ptool:<principal>:<name>` (one caller)."""
        require(actor.roles, Permission.BUDGET_WRITE)
        if r.requests_per_minute is None and r.tokens_per_minute is None:
            raise ValueError("a rate limit needs requests_per_minute or tokens_per_minute")
        self._ledger.enqueue(
            admin_event(
                EventType.BUDGET_DEFINED,
                actor.id,
                {
                    "kind": "rate_limit",
                    "scope": r.scope,
                    "requests_per_minute": r.requests_per_minute,
                    "tokens_per_minute": r.tokens_per_minute,
                },
            )
        )
        self._budgets.add_rate(r)  # type: ignore[attr-defined]

    def remove_rate_limit(self, actor: AdminActor, scope: str) -> bool:
        """Lifting a limit is a weakening change: recorded BEFORE it takes effect."""
        require(actor.roles, Permission.BUDGET_WRITE)
        self._ledger.enqueue(
            admin_event(
                EventType.BUDGET_DEFINED,
                actor.id,
                {"kind": "rate_limit_removed", "scope": scope},
            )
        )
        return bool(self._budgets.remove_rate(scope))  # type: ignore[attr-defined]

    def remove_budget(self, actor: AdminActor, scope: str) -> bool:
        """Removing a spending limit is a weakening change: recorded BEFORE it takes effect."""
        require(actor.roles, Permission.BUDGET_WRITE)
        self._ledger.enqueue(
            admin_event(
                EventType.BUDGET_DEFINED, actor.id, {"kind": "budget_removed", "scope": scope}
            )
        )
        return bool(self._budgets.remove(scope))  # type: ignore[attr-defined]

    def override_budget(self, actor: AdminActor, scope: str, extra: int, reason: str) -> None:
        require(actor.roles, Permission.BUDGET_OVERRIDE)
        if extra <= 0 or not reason.strip():
            raise ValueError("override needs a positive amount and a reason")
        self._ledger.enqueue(
            admin_event(
                EventType.BUDGET_OVERRIDE,
                actor.id,
                {"scope": scope, "extra": extra, "reason": reason},
            )
        )
        self._core.m.budget.override(scope, extra, actor.id, reason)

    # -------------------------------------------------------------- approvals
    def decide_approval(
        self, actor: AdminActor, ticket_id: UUID, approve: bool, reason: str
    ) -> ApprovalTicket:
        require(actor.roles, Permission.APPROVAL_DECIDE)
        # The approval engine records approval.decided through its change listener.
        return self._core.decide_approval(ticket_id, approve, actor.id, reason)

    # -------------------------------------------------------------- registry
    def upsert_registry(self, actor: AdminActor, item: RegistryItem) -> None:
        """Provider, model, route, MCP server or tool. Recorded first, then applied
        (adding a model or tool widens what can be called)."""
        require(actor.roles, Permission.REGISTER_WRITE)
        reg = self._core.m.registry
        if reg is None:
            raise ValueError("no registry configured")
        details: dict[str, str | int | float | bool | None]
        if isinstance(item, Provider):
            details = {"kind": "provider", "key": item.id, "provider": item.kind.value,
                       "region": item.region, "active": item.active}  # fmt: skip
        elif isinstance(item, ModelEntry):
            details = {"kind": "model", "key": item.alias, "provider_id": item.provider_id,
                       "provider_model": item.provider_model, "active": item.active}  # fmt: skip
        elif isinstance(item, Route):
            details = {"kind": "route", "key": item.alias, "targets": ",".join(item.targets)}
        elif isinstance(item, McpServer):
            details = {"kind": "server", "key": item.id, "url": item.url, "active": item.active}
        else:
            details = {"kind": "tool", "key": item.name, "server_id": item.server_id,
                       "impact": item.impact.value, "risk": item.risk.value,
                       "read_only": item.read_only, "active": item.active}  # fmt: skip
        self._ledger.enqueue(admin_event(EventType.REGISTRY_CHANGED, actor.id, details))
        if isinstance(item, Provider):
            reg.upsert_provider(item)
        elif isinstance(item, ModelEntry):
            reg.upsert_model(item)
        elif isinstance(item, Route):
            reg.upsert_route(item)
        elif isinstance(item, McpServer):
            reg.upsert_server(item)
        else:
            reg.upsert_tool(item)

    # ---------------------------------------------------------------- policy
    def record_policy_published(
        self, actor: AdminActor, bundle: str, version: str, bundle_sha256: str, signer_key_id: str
    ) -> None:
        require(actor.roles, Permission.POLICY_PUBLISH)
        self._ledger.enqueue(
            admin_event(
                EventType.POLICY_CHANGED,
                actor.id,
                {
                    "bundle": bundle,
                    "version": version,
                    "sha256": bundle_sha256,
                    "signer_key_id": signer_key_id,
                },
            )
        )

"""Keys registered for the API or SDK: content inspection is skipped only while the release
gate is on and the register entry allows it. Everything else behaves as before."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest

from captain.core.admin import AdminActor, AdminService
from captain.core.context.service import ControlDowngradeError
from captain.core.guardrails.guard import GuardScore
from captain.core.guardrails.service import GuardrailService
from captain.core.identity.killswitch import KillScope
from captain.core.ledger.service import InMemoryLedgerStore
from captain.core.models import (
    ActionType,
    AutonomyLevel,
    Channel,
    ContentRef,
    ContextHints,
    Credential,
    DecisionType,
    Environment,
    GovernanceRequest,
    PrincipalType,
    ReasonCode,
    RiskTier,
)
from tests.conftest import make_context
from tests.harness.adapters import CaptainCoreHarness


class QuietGuard:
    def classify(self, text: str) -> GuardScore:
        return GuardScore(0.0, 0.0, "g")


ADMIN = AdminActor("admin-1", frozenset({"admin"}))
SECRET_TEXT = "my aws key is AKIAIOSFODNN7EXAMPLE and mail me at jane.doe@example.com"


def setup(
    tier: RiskTier = RiskTier.TIER_3,
    channel: Channel | None = Channel.API,
    gate: bool = True,
    high_risk: bool = False,
) -> tuple[CaptainCoreHarness, Any, Any]:
    """Returns the harness, a context for a key with `channel`, and one for a normal key
    on the same register entry."""
    h = CaptainCoreHarness()
    h.core.m.inspection_exempt_keys = gate
    h.core.m.guardrails = GuardrailService(QuietGuard())  # Tier 1-2 need a guard to run
    ctx0 = make_context("svc", tier, AutonomyLevel.A2, PrincipalType.APPLICATION)
    if high_risk:
        ctx0 = ctx0.model_copy(
            update={
                "register_entry": ctx0.register_entry.model_copy(
                    update={"eu_ai_act_high_risk": True, "risk_tier": RiskTier.TIER_1}
                )
            }
        )
    h.register_key("plain", ctx0)
    e = ctx0.register_entry
    issued = h.core.m.identity.issue_key(
        "svc", e.id, ctx0.project_id, ctx0.application_id, Environment.DEVELOPMENT, None,
        channel=channel,
    )  # fmt: skip
    h._keys["bound"] = issued.raw_key  # noqa: SLF001
    resolve = lambda s: h.resolve(Credential(kind="virtual_key", secret=s), ContextHints())  # noqa: E731
    return h, resolve("bound"), resolve("plain")


def call(ctx: Any, text: str = SECRET_TEXT, channel: Channel = Channel.API) -> GovernanceRequest:
    return GovernanceRequest(
        trace_id="t", context=ctx, channel=channel, action=ActionType.MODEL_CALL,
        model="claude-sonnet", contents=(ContentRef(text=text),),
    )  # fmt: skip


def test_normal_key_is_inspected_exactly_as_before() -> None:
    h, _, plain = setup()
    d = h.core.decide(call(plain))
    assert d.content_inspected and d.findings and d.risk_level is not None


@pytest.mark.parametrize("channel", [Channel.API, Channel.SDK])
def test_bound_key_skips_inspection_and_has_no_risk(channel: Channel) -> None:
    h, bound, _ = setup(channel=channel)
    d = h.core.decide(call(bound))
    assert d.permits_execution and d.decision is DecisionType.ALLOW
    assert not d.content_inspected
    assert d.findings == () and d.redacted_contents is None
    assert d.risk_level is None and d.risk_score is None and d.risk_factors == ()
    assert d.channel is channel


def test_shared_register_entry_bound_and_normal_key_differ() -> None:
    h, bound, plain = setup()
    assert not h.core.decide(call(bound)).content_inspected
    assert h.core.decide(call(plain)).content_inspected


def test_bound_key_ledger_marks_skipped_and_has_no_risk() -> None:
    h, bound, _ = setup()
    d = h.core.decide(call(bound))
    ev = h.core._decision_event(call(bound), d)  # noqa: SLF001
    assert ev.details["content_inspection"] == "skipped"
    assert ev.details["risk_level"] is None and ev.details["detected"] is None
    assert ev.channel is Channel.API
    _, plain = setup()[0], setup()[2]
    pd = h.core.decide(call(plain))
    assert "content_inspection" not in h.core._decision_event(call(plain), pd).details  # noqa: SLF001


def test_gate_off_restores_inspection_for_a_bound_key() -> None:
    h, bound, _ = setup(gate=False)
    d = h.core.decide(call(bound))
    assert d.content_inspected and d.findings and d.risk_level is not None
    h.core.m.inspection_exempt_keys = True
    assert not h.core.decide(call(bound)).content_inspected
    h.core.m.inspection_exempt_keys = False  # switched off again: inspected again
    assert h.core.decide(call(bound)).content_inspected


@pytest.mark.parametrize("tier", [RiskTier.TIER_1, RiskTier.TIER_2])
def test_tier_1_2_bound_key_is_inspected_at_runtime(tier: RiskTier) -> None:
    # The key is created straight in the store: issuance would refuse it.
    h, bound, _ = setup(tier=tier)
    d = h.core.decide(call(bound))
    assert d.content_inspected and d.findings and d.risk_level is not None


def test_high_risk_bound_key_is_inspected_at_runtime() -> None:
    h, bound, _ = setup(high_risk=True)
    assert h.core.decide(call(bound)).content_inspected


def test_register_change_to_tier_2_after_issuance_restores_inspection() -> None:
    h, bound, _ = setup(tier=RiskTier.TIER_3)
    assert not h.core.decide(call(bound)).content_inspected
    entry = h.built.register.get(bound.register_entry.id)
    h.built.register.upsert(entry.model_copy(update={"risk_tier": RiskTier.TIER_2}))
    fresh = h.resolve(Credential(kind="virtual_key", secret="bound"), ContextHints())
    assert h.core.decide(call(fresh)).content_inspected


def test_only_model_calls_skip() -> None:
    h, bound, _ = setup()
    req = GovernanceRequest(
        trace_id="t", context=bound, channel=Channel.API, action=ActionType.TOOL_CALL,
        tool="jira.create_issue", contents=(ContentRef(text=SECRET_TEXT),),
    )  # fmt: skip
    assert h.core.decide(req).content_inspected


def test_size_limit_still_applies_to_a_bound_key() -> None:
    h, bound, _ = setup()
    d = h.core.decide(call(bound, "x" * 400_001))
    assert d.decision is DecisionType.BLOCK and d.reason_code is ReasonCode.CONTENT_TOO_LARGE
    assert not d.content_inspected and d.risk_level is None
    ok = h.core.decide(call(bound, "x" * 400_000))
    assert ok.permits_execution


def test_kill_switch_and_model_allow_list_still_apply_to_a_bound_key() -> None:
    h, bound, _ = setup()
    wrong = GovernanceRequest(
        trace_id="t", context=bound, channel=Channel.API, action=ActionType.MODEL_CALL,
        model="other-model", contents=(ContentRef(text="hi"),),
    )  # fmt: skip
    assert h.core.decide(wrong).reason_code is ReasonCode.MODEL_NOT_ALLOWED
    h.kill_principal("svc")
    d = h.core.decide(call(bound, "hi"))
    assert d.decision is DecisionType.BLOCK and d.risk_level is None


def test_stream_guard_does_not_scan_a_skipped_call() -> None:
    h, bound, plain = setup()
    d = h.core.decide(call(bound))
    out = "".join(h.core.stream_guard(d).feed(SECRET_TEXT))
    assert out == SECRET_TEXT


def test_skipped_call_is_not_offered_to_live_evaluation() -> None:
    h, bound, _ = setup()
    seen: list[object] = []

    class Spy:
        def consider(self, *a: object) -> None:
            seen.append(a)

    h.core.m.evaluation = Spy()  # type: ignore[assignment]
    d = h.core.decide(call(bound))
    h.core.evaluate(d, [{"role": "user", "content": "x"}], "answer")
    assert seen == []


def test_rotation_keeps_the_binding_and_existing_keys_stay_unbound() -> None:
    h, bound, plain = setup(channel=Channel.SDK)
    assert plain.key_channel is None and bound.key_channel is Channel.SDK
    new = h.core.m.identity.rotate_key(bound.key_id)
    assert new.record.channel is Channel.SDK


# ------------------------------------------------------------------ issuance
def admin_setup(gate: bool = True, tier: RiskTier = RiskTier.TIER_3):  # type: ignore[no-untyped-def]
    h = CaptainCoreHarness()
    h.core.m.inspection_exempt_keys = gate
    h.register_key("k", make_context("svc", tier, AutonomyLevel.A2, PrincipalType.APPLICATION))
    alerts: list[Any] = []
    admin = AdminService(
        h.core, h.built.register, h.built.infra.budget_catalog,  # type: ignore[arg-type]
        alerts.append,
    )  # fmt: skip
    store = h.built.infra.ledger_store
    assert isinstance(store, InMemoryLedgerStore)
    return h, admin, alerts, store


def issue(admin: AdminService, **kw: Any) -> Any:
    return admin.issue_key(
        ADMIN, "svc", "AI-svc", "proj-1", "app-svc", Environment.DEVELOPMENT,
        timedelta(days=1), "x", **kw,
    )  # fmt: skip


def test_issue_bound_key_needs_gate_approval_and_allowed_tier() -> None:
    _, admin, _, _ = admin_setup(gate=False)
    with pytest.raises(ValueError, match="not enabled"):
        issue(admin, channel=Channel.API, approval_ref="CHG-1")
    _, admin, _, _ = admin_setup()
    with pytest.raises(ControlDowngradeError):
        issue(admin, channel=Channel.API, approval_ref="  ")
    with pytest.raises(ValueError, match="API or SDK"):
        issue(admin, channel=Channel.IDE, approval_ref="CHG-1")
    for tier in (RiskTier.TIER_1, RiskTier.TIER_2):
        _, admin, _, _ = admin_setup(tier=tier)
        with pytest.raises(ValueError, match="Tier 1-2"):
            issue(admin, channel=Channel.API, approval_ref="CHG-1")


def test_issue_bound_key_is_recorded_and_alerted() -> None:
    h, admin, alerts, store = admin_setup()
    issued = issue(admin, channel=Channel.SDK, approval_ref=" CHG-77 ")
    assert issued.record.channel is Channel.SDK
    body = [b for (_p, t, b) in store.outbox.values() if t == "key.issued"][-1]
    assert body["details"]["channel"] == "SDK" and body["details"]["approval_ref"] == "CHG-77"
    assert [a.kind for a in alerts] == ["key.inspection_exempt"]
    assert issued.raw_key not in str(alerts[0].details)


def test_issue_normal_key_unchanged() -> None:
    _, admin, alerts, store = admin_setup(gate=False)
    issued = issue(admin)
    assert issued.record.channel is None and alerts == []
    body = [b for (_p, t, b) in store.outbox.values() if t == "key.issued"][-1]
    assert "channel" not in body["details"]


# ------------------------------------------------------------------ reporting
def test_reports_count_skipped_calls_separately_never_as_a_risk_level() -> None:
    from datetime import UTC, datetime

    from captain.api.admin_queries import NOT_INSPECTED, overview_from_entries
    from captain.api.describe import describe
    from captain.core.reporting.monthly import monthly_report

    h, bound, plain = setup(tier=RiskTier.TIER_3)
    h.core.decide(call(bound))
    h.core.decide(call(plain))
    h.core.m.ledger.write_pending()
    store = h.built.infra.ledger_store
    assert isinstance(store, InMemoryLedgerStore)
    now = datetime.now(UTC)
    from datetime import timedelta

    from captain.core.reporting.evidence import export_evidence

    pkg = export_evidence(store.rows, "EU_AI_ACT", now - timedelta(days=1), now + timedelta(days=1))
    assert pkg.manifest["content_inspection_skipped"] == 1
    # The compliance evidence names the gap: which controls, how many calls, in words.
    gaps = {
        g["control_id"]: g["calls_without_content_inspection"]
        for g in pkg.manifest["coverage_gaps"]
    }
    assert gaps["ART12"] == 1 and "not inspected" in pkg.manifest["coverage_gap_statement"]
    assert b"calls_without_content_inspection" in pkg.files["controls.csv"]
    clean = export_evidence([], "EU_AI_ACT", now - timedelta(days=1), now + timedelta(days=1))
    assert clean.manifest["coverage_gaps"] == []
    assert clean.manifest["coverage_gap_statement"] is None
    r = monthly_report(store.rows, now.year, now.month)
    assert r["content_inspection_skipped"] == 1 and r["governed_calls"] == 2
    assert "not inspected" in r["content_inspection_note"]
    assert sum(r["risk_levels"].values()) == 1  # only the inspected call has a level
    assert NOT_INSPECTED not in r["risk_levels"]
    rows = overview_from_entries(store.rows)
    labels = sorted(str(x[5]) for x in rows if x[1].startswith("call."))
    assert labels.count(NOT_INSPECTED) == 1
    allowed = [
        describe({"event_type": "call.allowed", "principal_id": "svc",
                  "details": {"content_inspection": "skipped"}, "model": "m"})
    ]  # fmt: skip
    assert "not checked" in allowed[0]["headline"]


def test_registered_channel_is_recorded_even_when_inspection_is_restored() -> None:
    for kw in ({"gate": False}, {"tier": RiskTier.TIER_2}, {"high_risk": True}):
        h, bound, _ = setup(channel=Channel.SDK, **kw)
        d = h.core.decide(call(bound))
        assert d.content_inspected and d.channel is Channel.SDK, kw
        assert h.core._decision_event(call(bound), d).channel is Channel.SDK  # noqa: SLF001
    h, bound, plain = setup(channel=Channel.SDK)
    ide = h.core.decide(call(bound, channel=Channel.IDE))
    assert ide.channel is Channel.SDK  # the registration, not the endpoint, names the channel
    assert h.core.decide(call(plain, channel=Channel.IDE)).channel is Channel.IDE


def test_kill_switch_on_the_registered_channel_reaches_the_bound_key() -> None:
    h, bound, plain = setup(channel=Channel.SDK)
    h.core.m.killswitch.activate(KillScope.CHANNEL, "SDK", "test", "admin")
    assert h.core.decide(call(bound)).reason_code is ReasonCode.KILL_SWITCH_ACTIVE
    assert h.core.decide(call(plain)).decision is DecisionType.ALLOW

"""ADR-017: a company's own policy settings and its written policy document."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient

from captain.api.admin_auth import DevTokenAuthenticator
from captain.api.admin_http import create_admin_app
from captain.api.admin_queries import InMemoryAdminQueries
from captain.core.models import ReasonCode, RiskTier
from captain.core.policy import company as cp
from tests.conftest import model_call
from tests.harness.adapters import CaptainCoreHarness, PolicyDouble
from tests.unit.test_engine import setup

STANDARD = {
    "TIER_3": {"secrets": "log", "injection": "block", "injection_threshold": 0.7,
               "approval_scope": "high_impact", "approval_autonomy": ["A3"],
               "max_output_tokens": 8192},
    "TIER_4": {"secrets": "log", "injection": "off", "injection_threshold": 1.0,
               "approval_scope": "none", "approval_autonomy": [], "max_output_tokens": 16384},
}  # fmt: skip
TOKEN = "d" * 40
H = {"Authorization": f"Bearer {TOKEN}"}


class Readable(PolicyDouble):
    """The double, plus what the Admin API reads; `applies` mimics the 0.7.0 bundle."""

    applies = True

    def data(self, path: str) -> Any:
        docs: dict[str, Any] = {"tiers": STANDARD, "configurable": True}
        return docs.get(path)

    def evaluate(self, payload: dict[str, Any]) -> Any:
        r = super().evaluate(payload)
        version = payload.get("company_version") if self.applies else None
        return r.model_copy(update={"company_version": version})


def settings(tiers: dict[str, dict[str, Any]], version: int = 1) -> cp.PolicySettings:
    return cp.PolicySettings(version, tiers, "admin", datetime.now(UTC))


def test_only_listed_settings_and_values_are_accepted() -> None:
    assert cp.clean({"TIER_3": {"secrets": "block"}}) == {"TIER_3": {"secrets": "block"}}
    bad: list[dict[str, Any]] = [
        {"TIER_9": {"secrets": "block"}},
        {"TIER_3": {"allowed_models": "x"}},
        {"TIER_3": {"secrets": "allow"}},
        {"TIER_3": {"max_output_tokens": 10}},
    ]
    for b in bad:
        with pytest.raises(ValueError):
            cp.clean(b)


def test_looser_values_are_found_and_overrides_carry_what_the_rule_needs() -> None:
    assert cp.weaker(STANDARD, {"TIER_3": {"injection": "off", "max_output_tokens": 9000}}) == [
        ("TIER_3", "injection"),
        ("TIER_3", "max_output_tokens"),
    ]
    assert cp.weaker(STANDARD, {"TIER_4": {"secrets": "block"}}) == []
    own = cp.overrides_for(
        STANDARD, {"TIER_4": {"injection": "block", "approval_scope": "all", "secrets": "log"}}
    )
    want = {"injection": "block", "injection_threshold": 0.7,
            "approval_scope": "all", "approval_autonomy": ["A3", "A4"]}  # fmt: skip
    assert own == {"TIER_4": want}


def test_decisions_carry_the_company_version_and_an_old_bundle_is_not_trusted() -> None:
    policy = Readable()
    h, ctx = setup(RiskTier.TIER_1, policy=policy)
    store = h.built.infra.policy_settings
    store.add(settings({"TIER_1": {"secrets": "log"}}))
    assert h.built.core.m.company_policy is not None
    h.built.core.m.company_policy.invalidate()
    assert h.core.decide(model_call(ctx)).policy_version.endswith("+company.1")
    policy.applies = False  # a bundle that would silently ignore the settings
    assert h.core.decide(model_call(ctx)).reason_code is ReasonCode.CONTROL_UNAVAILABLE


def api(roles: str = "org-admin") -> tuple[CaptainCoreHarness, TestClient]:
    h = CaptainCoreHarness()
    h.built.core.m.policy = Readable()
    queries = InMemoryAdminQueries(h.built.infra)
    app = create_admin_app(h.built, DevTokenAuthenticator(TOKEN), queries)
    return h, TestClient(app)


def test_weakening_needs_an_approval_reference_and_every_change_is_recorded() -> None:
    h, c = api()

    def put(**body: Any) -> Any:
        return c.put("/admin/v1/policy/settings", headers=H, json=body)

    assert put(tiers={"TIER_3": {"secrets": "block"}}).json() == {"status": "saved", "version": 1}
    refused = put(tiers={"TIER_3": {"secrets": "log"}})
    assert refused.status_code == 409 and "APPROVAL_REQUIRED" in refused.text
    saved = put(tiers={"TIER_3": {"secrets": "log"}}, approval_ref="SEC-12", reason="too strict")
    assert saved.json()["version"] == 2
    body = c.get("/admin/v1/policy", headers=H).json()
    assert body["tiers"]["TIER_3"]["secrets"] == "log" and body["company"]["version"] == 2
    assert h.built.infra.policy_settings.latest().tiers == {}  # back to the standard
    h.core.m.ledger.write_pending()
    events = c.get("/admin/v1/events?days=1&kind=admin", headers=H).json()["items"]
    assert sum(e["event_type"] == "policy.changed" for e in events) == 2


def test_the_policy_document_is_versioned_downloaded_and_checked() -> None:
    _, c = api()
    url = "/admin/v1/policy/documents"
    big = b"%PDF-" + b"x" * 2_000_000  # over the ordinary body limit
    first = c.post(f"{url}?filename=AI policy.pdf", headers=H, content=big)
    assert first.status_code == 200 and first.json()["version"] == 1
    second = c.post(f"{url}?filename=..%2Fv2.txt", headers=H, content=b"rules").json()
    assert second == c.get(url, headers=H).json()[0]
    assert [d["filename"] for d in c.get(url, headers=H).json()] == ["v2.txt", "AI policy.pdf"]
    got = c.get(f"{url}/{first.json()['id']}", headers=H)
    assert got.content == big and got.headers["content-disposition"].startswith("attachment")
    for name, data in (("x.exe", b"MZ"), ("x.pdf", b"not a pdf"), ("x.txt", b"a\0b")):
        assert c.post(f"{url}?filename={name}", headers=H, content=data).status_code == 400
    assert c.delete(f"{url}/{first.json()['id']}", headers=H).status_code == 200
    assert len(c.get(url, headers=H).json()) == 1


# ---------------------------------------------------------------- lifecycle
def two_admins(review: bool = True) -> tuple[CaptainCoreHarness, TestClient, dict[str, str]]:
    """The Admin API with review on, and headers for a second admin (another dev token)."""
    from captain.api import admin_policy

    h = CaptainCoreHarness()
    h.built.core.m.policy = Readable()
    queries = InMemoryAdminQueries(h.built.infra)
    orig = admin_policy.install_policy_routes

    def forced(*a: Any, **k: Any) -> None:
        orig(*a, review_required=review, **k)

    import captain.api.admin_http as ah

    ah.install_policy_routes = forced  # type: ignore[assignment]
    try:
        app = create_admin_app(h.built, DevTokenAuthenticator(TOKEN), queries)
    finally:
        ah.install_policy_routes = orig  # type: ignore[assignment]
    return h, TestClient(app), H


def test_with_review_on_a_change_is_drafted_then_approved_by_someone_else() -> None:
    h, c, hdr = two_admins()
    direct = c.put("/admin/v1/policy/settings", headers=hdr, json={"tiers": {}})
    assert direct.status_code == 409 and "REVIEW_REQUIRED" in direct.text
    p = c.post("/admin/v1/policy/proposals", headers=hdr,
               json={"tiers": {"TIER_3": {"secrets": "block"}}, "reason": "tighten"})  # fmt: skip
    assert p.status_code == 200 and p.json()["status"] == "pending"
    pid = p.json()["id"]
    assert h.built.infra.policy_settings.latest() is None  # a draft changes nothing
    # The same person cannot approve their own draft (one dev token = one person).
    own = c.post(f"/admin/v1/policy/proposals/{pid}/approve", headers=hdr, json={})
    assert own.status_code == 403 and "SAME_PERSON" in own.text
    # Another person approves: it is published as version 1.
    store = h.built.infra.policy_proposals
    from dataclasses import replace

    store.rows[pid] = replace(store.rows[pid], proposed_by="someone-else")
    ok = c.post(f"/admin/v1/policy/proposals/{pid}/approve", headers=hdr, json={"note": "ok"})
    assert ok.status_code == 200 and ok.json()["status"] == "published"
    assert ok.json()["published_version"] == 1
    assert h.built.infra.policy_settings.latest().tiers["TIER_3"]["secrets"] == "block"
    again = c.post(f"/admin/v1/policy/proposals/{pid}/approve", headers=hdr, json={})
    assert again.status_code == 409 and "DECIDED" in again.text


def test_a_draft_goes_stale_and_a_rejection_is_final() -> None:
    from dataclasses import replace

    h, c, hdr = two_admins()
    mk = lambda secrets: c.post(  # noqa: E731
        "/admin/v1/policy/proposals", headers=hdr, json={"tiers": {"TIER_3": {"secrets": secrets}}}
    ).json()["id"]
    first, second = mk("block"), mk("block")
    store = h.built.infra.policy_proposals
    for pid in (first, second):
        store.rows[pid] = replace(store.rows[pid], proposed_by="someone-else")
    assert (
        c.post(f"/admin/v1/policy/proposals/{first}/approve", headers=hdr, json={}).status_code
        == 200
    )
    stale = c.post(f"/admin/v1/policy/proposals/{second}/approve", headers=hdr, json={})
    assert stale.status_code == 409 and "STALE" in stale.text
    r = c.post(f"/admin/v1/policy/proposals/{second}/reject", headers=hdr, json={"note": "no"})
    assert r.json()["status"] == "rejected"
    assert (
        c.post(f"/admin/v1/policy/proposals/{second}/approve", headers=hdr, json={}).status_code
        == 409
    )
    # Weakening needs its approval reference already at draft time.
    weak = c.post("/admin/v1/policy/proposals", headers=hdr,
                  json={"tiers": {"TIER_3": {"secrets": "log"}}})  # fmt: skip
    assert weak.status_code == 409 and "APPROVAL_REQUIRED" in weak.text


def test_rollback_publishes_old_settings_as_a_new_version_and_keeps_history() -> None:
    h, c, hdr = two_admins(review=False)
    put = lambda t, **k: c.put("/admin/v1/policy/settings", headers=hdr, json={"tiers": t, **k})  # noqa: E731
    put({"TIER_3": {"secrets": "block"}})
    put({"TIER_3": {"secrets": "log"}}, approval_ref="SEC-1")  # back to standard
    put({"TIER_3": {"secrets": "block"}, "TIER_4": {"secrets": "block"}})
    hist = c.get("/admin/v1/policy/history", headers=hdr).json()
    assert hist["current"] == 3 and [v["version"] for v in hist["versions"]] == [3, 2, 1]
    # Rolling back to version 1 (only TIER_3 blocked) loosens TIER_4: needs an approval ref.
    no = c.post("/admin/v1/policy/rollback", headers=hdr, json={"version": 1})
    assert no.status_code == 409 and "APPROVAL_REQUIRED" in no.text
    ok = c.post(
        "/admin/v1/policy/rollback", headers=hdr, json={"version": 1, "approval_ref": "SEC-2"}
    )
    assert ok.json() == {"status": "saved", "version": 4}
    now = h.built.infra.policy_settings.latest()
    assert (
        now.version == 4 and "TIER_4" not in now.tiers and now.tiers["TIER_3"]["secrets"] == "block"
    )
    assert len(c.get("/admin/v1/policy/history", headers=hdr).json()["versions"]) == 4
    assert c.post("/admin/v1/policy/rollback", headers=hdr, json={"version": 99}).status_code == 404
    assert (
        c.post("/admin/v1/policy/rollback", headers=hdr, json={"version": 4}).json()["status"]
        == "unchanged"
    )


def test_with_review_on_a_rollback_is_drafted_not_applied() -> None:
    h, c, hdr = two_admins()
    h.built.infra.policy_settings.add(
        cp.PolicySettings(1, {"TIER_3": {"secrets": "block"}}, "a", datetime.now(UTC))
    )
    r = c.post(
        "/admin/v1/policy/rollback", headers=hdr, json={"version": 0, "approval_ref": "SEC-3"}
    )
    assert r.json()["drafted"] is True and r.json()["status"] == "pending"
    assert h.built.infra.policy_settings.latest().version == 1  # type: ignore[union-attr]


def test_the_admin_api_says_how_long_request_text_is_kept() -> None:
    from captain.core.rejected import InMemoryRejectedStore, RejectedLog
    from captain.core.secrets_store import LocalKeyWrapper

    h, c, hdr = two_admins(review=False)
    assert c.get("/admin/v1/content-logging", headers=hdr).json()["enabled"] is False
    m = h.built.core.m
    m.rejected = RejectedLog(InMemoryRejectedStore(), LocalKeyWrapper(bytes(range(32))),
                             m.guardrails, 30, tier_days={"TIER_1": 90, "TIER_4": 0})  # fmt: skip
    body = c.get("/admin/v1/content-logging", headers=hdr).json()
    assert body["by_tier"] == {"TIER_1": 90, "TIER_2": 30, "TIER_3": 30, "TIER_4": 0}
    assert body["answers_kept"] is False

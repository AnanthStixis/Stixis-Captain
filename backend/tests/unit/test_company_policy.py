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

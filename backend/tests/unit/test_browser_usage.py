"""Browser extension usage: decision -> receipt -> usage report -> employee report.

Nothing but the gateway, Core and the in-memory ledger is involved. Checks that a prompt is
counted once, that a receipt cannot be forged, replayed or used by someone else, and that
the new records do not appear in governed spend."""

from __future__ import annotations

import csv
import io
from typing import Any

import pytest
from fastapi.testclient import TestClient

from captain.api.admin_auth import ChainAuthenticator, DevTokenAuthenticator
from captain.api.admin_http import create_admin_app
from captain.api.admin_queries import (
    InMemoryAdminQueries,
    browser_usage_from_entries,
    usage_from_entries,
)
from captain.core.admin import AdminActor
from captain.core.identity.killswitch import KillScope
from captain.core.models import AutonomyLevel, PrincipalType, RiskTier
from captain.devprovider import mock_transport
from captain.integrations.api_gateway import app as gw
from captain.integrations.api_gateway.app import create_gateway_app
from captain.integrations.api_gateway.provider import OpenAICompatibleClient
from tests.conftest import make_context
from tests.harness.adapters import CaptainCoreHarness
from tests.unit.test_admin_http import StaticAuth
from tests.unit.test_gateway import FixedSecrets, gateway

# Figures the extension used to estimate. Captain no longer records any of them.
ESTIMATE_FIELDS = frozenset({
    "input_chars", "input_tokens_est", "output_tokens_est", "total_tokens_est",
    "cost_est_micros", "cost_status", "model", "models", "model_unknown",
})  # fmt: skip


def two_employees() -> tuple[Any, Any, dict[str, str], dict[str, str]]:
    h, tc, hdr_a = gateway()
    ctx = make_context("emp-b", RiskTier.TIER_3, AutonomyLevel.A2, PrincipalType.APPLICATION)
    h.register_key("kb", ctx)
    return h, tc, hdr_a, {"Authorization": f"Bearer {h._keys['kb']}"}  # noqa: SLF001


def check(tc: Any, hdr: dict[str, str], site: str = "chatgpt.com", text: str = "hello") -> Any:
    return tc.post("/v1/browser/check", headers=hdr, json={"site": site, "text": text}).json()


def usage(tc: Any, hdr: dict[str, str], receipt: str | None) -> Any:
    return tc.post("/v1/browser/usage", headers=hdr, json={"receipt": receipt})


def sealed(h: Any) -> list[Any]:
    h.core.m.ledger.write_pending()
    return list(h.built.infra.ledger_store.rows)


def usage_events(h: Any) -> list[dict[str, Any]]:
    return [b for (_p, t, b) in h.built.infra.ledger_store.outbox.values() if t == "usage.settled"]


def test_a_blocked_prompt_gets_no_receipt_and_an_allowed_one_does() -> None:
    h, tc, hdr, _ = two_employees()
    assert check(tc, hdr)["receipt"]
    h.core.kill(KillScope.CHANNEL, "BROWSER", "stop", "admin")
    blocked = check(tc, hdr)
    assert blocked["allowed"] is False and blocked["receipt"] is None


def test_usage_report_records_one_event_with_full_attribution() -> None:
    h, tc, hdr, _ = two_employees()
    ans = check(tc, hdr, "claude.ai", "x" * 300)
    r = usage(tc, hdr, ans["receipt"])
    assert r.status_code == 200 and r.json() == {"recorded": True, "duplicate": False}
    (ev,) = usage_events(h)
    d = ev["details"]
    assert ev["channel"] == "BROWSER" and ev["principal_id"] == "app"
    assert ev["request_id"] == ans["request_id"] and ev["usage"] is None
    assert d["platform"] == "claude" and d["basis"] == "submitted"
    assert not (ESTIMATE_FIELDS | {"cost_micros"}) & set(d)  # only the vendor's report has them
    assert "scopes" not in d  # governed spend, chargeback and budgets read "scopes"
    assert {"org:org-1", "cost_centre:CC-100", "team:team-1", "project:proj-1"} <= set(
        d["attribution"].split(",")
    )
    assert "app:app-app" in d["attribution"] and "principal:app" in d["attribution"]
    assert "x" * 50 not in str(ev)  # the prompt text is never stored


def test_a_repeated_report_does_not_create_a_second_event() -> None:
    h, tc, hdr, _ = two_employees()
    receipt = check(tc, hdr)["receipt"]
    assert usage(tc, hdr, receipt).json()["recorded"] is True
    again = usage(tc, hdr, receipt)
    assert again.status_code == 200 and again.json() == {"recorded": False, "duplicate": True}
    assert len(usage_events(h)) == 1


def test_the_answer_report_endpoint_is_gone() -> None:
    _h, tc, hdr, _ = two_employees()
    receipt = check(tc, hdr)["receipt"]
    r = tc.post("/v1/browser/response", headers=hdr, json={"receipt": receipt, "output_chars": 9})
    assert r.status_code in (404, 405)


def test_receipts_cannot_be_forged_borrowed_or_used_late(monkeypatch: pytest.MonkeyPatch) -> None:
    h, tc, hdr_a, hdr_b = two_employees()
    receipt = check(tc, hdr_a)["receipt"]
    assert usage(tc, hdr_b, receipt).status_code == 403  # another employee's receipt
    body, sig = receipt.rsplit(".", 1)
    assert usage(tc, hdr_a, body + "." + "0" * len(sig)).status_code == 403  # forged signature
    assert usage(tc, hdr_a, "A" + body[1:] + "." + sig).status_code == 403  # edited contents
    assert usage(tc, hdr_a, "not-a-receipt-at-all-xxxx").status_code == 403
    assert tc.post("/v1/browser/usage", json={"receipt": receipt}).status_code == 401
    monkeypatch.setattr(gw, "RECEIPT_TTL_S", -5)
    stale = check(tc, hdr_a)["receipt"]
    assert usage(tc, hdr_a, stale).status_code == 403  # expired
    assert usage_events(h) == []


def test_employee_report_counts_each_prompt_once_per_person_and_platform() -> None:
    h, tc, hdr_a, hdr_b = two_employees()
    for site in ("chatgpt.com", "chatgpt.com", "claude.ai"):
        usage(tc, hdr_a, check(tc, hdr_a, site)["receipt"])
    h.core.kill(KillScope.CHANNEL, "BROWSER", "stop", "admin")
    check(tc, hdr_a, "chatgpt.com")  # blocked: no receipt, no usage
    check(tc, hdr_b, "gemini.google.com")
    h.core.unkill(KillScope.CHANNEL, "BROWSER", "go", "admin")
    usage(tc, hdr_b, check(tc, hdr_b, "chatgpt.com")["receipt"])
    allowed_not_released = check(tc, hdr_b, "chatgpt.com")  # allowed but never released
    assert allowed_not_released["allowed"] is True

    rows = {p["principal_id"]: p for p in browser_usage_from_entries(sealed(h))}
    a, b = rows["app"], rows["emp-b"]
    assert (a["prompts"], a["allowed"], a["blocked"], a["submitted"]) == (4, 3, 1, 3)
    assert (b["prompts"], b["allowed"], b["blocked"], b["submitted"]) == (3, 2, 1, 1)
    by = {x["platform"]: x for x in a["platforms"]}
    assert (by["chatgpt"]["prompts"], by["chatgpt"]["blocked"]) == (3, 1)
    assert by["claude"]["allowed"] == 1
    assert {x["platform"] for x in b["platforms"]} == {"chatgpt", "gemini"}
    gem = {x["platform"]: x for x in b["platforms"]}["gemini"]  # only a blocked prompt there
    assert gem["submitted"] == 0
    for p in (a, b):  # counts only: no token, model or cost figure exists to show
        assert not ESTIMATE_FIELDS & set(p) and p["first_used"] <= p["last_used"]
        assert p["module"] == "browser"


def test_browser_prompts_do_not_leak_into_governed_usage() -> None:
    h, tc, hdr, _ = two_employees()
    usage(tc, hdr, check(tc, hdr)["receipt"])
    entries = sealed(h)
    assert any(e.event_type == "usage.settled" for e in entries)
    for by in ("principal", "project", "app", "cost_centre", "team", "model"):
        assert usage_from_entries(entries, by) == []


@pytest.mark.parametrize("erasure", [False, True], ids=["plain", "erasure"])
def test_report_through_the_admin_api_and_existing_views_are_unchanged(erasure: bool) -> None:
    h = CaptainCoreHarness(erasure=erasure)
    keys = {}
    for who in ("emp-a", "emp-b"):
        h.register_key(
            who, make_context(who, RiskTier.TIER_3, AutonomyLevel.A2, PrincipalType.APPLICATION)
        )
        keys[who] = {"Authorization": f"Bearer {h._keys[who]}"}  # noqa: SLF001
    gate = TestClient(
        create_gateway_app(
            h.core, OpenAICompatibleClient(FixedSecrets(), transport=mock_transport())
        )
    )
    tok, viewer = "d" * 40, "v" * 40
    auth = ChainAuthenticator(
        DevTokenAuthenticator(tok),
        StaticAuth({viewer: AdminActor("viewer-1", frozenset({"viewer"}))}),
    )
    admin = TestClient(create_admin_app(h.built, auth, InMemoryAdminQueries(h.built.infra)))
    head = {"Authorization": f"Bearer {tok}"}
    before = admin.get("/admin/v1/overview?days=7", headers=head).json()
    breakdown_before = admin.get(
        "/admin/v1/usage/breakdown?by=principal&days=7", headers=head
    ).json()

    for who, site in (
        ("emp-a", "chatgpt.com"),
        ("emp-a", "gemini.google.com"),
        ("emp-b", "chatgpt.com"),
    ):
        usage(gate, keys[who], check(gate, keys[who], site, "x" * 30)["receipt"])
    h.core.m.ledger.write_pending()

    r = admin.get("/admin/v1/usage/breakdown?module=browser&days=7", headers=head)
    assert r.status_code == 200
    rep = r.json()
    assert rep["module"] == "browser" and "estimated" not in rep["basis"]
    people = {e["principal_id"]: e for e in rep["employees"]}
    assert set(people) == {"emp-a", "emp-b"}
    assert people["emp-a"]["prompts"] == 2
    assert {p["platform"] for p in people["emp-a"]["platforms"]} == {"chatgpt", "gemini"}
    assert not ESTIMATE_FIELDS & set(people["emp-b"])
    assert (
        admin.get(
            "/admin/v1/usage/breakdown?module=browser",
            headers={"Authorization": f"Bearer {viewer}"},
        ).status_code
        == 200
    )
    assert admin.get("/admin/v1/usage/breakdown?module=ide", headers=head).status_code == 422
    assert admin.get("/admin/v1/usage/breakdown?module=browser").status_code == 401

    # Governed views: spend, tokens, models and per-person usage are exactly as before.
    after = admin.get("/admin/v1/overview?days=7", headers=head).json()
    for k in ("spend_micros", "estimated_spend_micros", "tokens", "spend_by_model"):
        assert after[k] == before[k], k
    now = admin.get("/admin/v1/usage/breakdown?by=principal&days=7", headers=head).json()
    assert now["items"] == breakdown_before["items"]  # governed rows and total: unchanged
    assert now["total_cost_micros"] == breakdown_before["total_cost_micros"]
    assert {r["key"] for r in now["browser_items"]} == {"emp-a", "emp-b"}  # browser counts, apart


def _admin(h: Any) -> tuple[TestClient, dict[str, str]]:
    tok = "d" * 40
    app = create_admin_app(h.built, DevTokenAuthenticator(tok), InMemoryAdminQueries(h.built.infra))
    return TestClient(app), {"Authorization": f"Bearer {tok}"}


def test_reference_prices_are_no_longer_accepted() -> None:
    h, _tc, _a, _b = two_employees()
    admin, head = _admin(h)
    body = {"input_usd_per_m": 1.25, "output_usd_per_m": 10}
    r = admin.put("/admin/v1/prices/ref:chatgpt:gpt-5", headers=head, json=body)
    assert r.status_code == 404


def test_activity_does_not_say_charged_for_a_browser_prompt() -> None:
    h, tc, hdr, _ = two_employees()
    usage(tc, hdr, check(tc, hdr)["receipt"])
    sealed(h)
    admin, head = _admin(h)
    items = admin.get("/admin/v1/events?days=7&kind=calls", headers=head).json()["items"]
    browser = [i for i in items if i.get("channel") == "BROWSER"]
    assert browser
    assert all(i.get("charge") is None for i in browser)


def test_detail_report_csv_and_existing_responses_stay_compatible() -> None:
    h, tc, hdr_a, hdr_b = two_employees()
    admin, head = _admin(h)
    plain = "/admin/v1/usage/breakdown.csv?by=principal&days=7"
    page = "/admin/v1/usage/breakdown?by=principal&days=7"
    csv_before = admin.get(plain, headers=head).text
    before = admin.get(page, headers=head).json()
    for hdr, site in ((hdr_a, "chatgpt.com"), (hdr_a, "gemini.google.com"), (hdr_b, "chatgpt.com")):
        usage(tc, hdr, check(tc, hdr, site, "x" * 30)["receipt"])
    sealed(h)

    # existing response: same shape, same governed rows
    after = admin.get(page, headers=head).json()
    assert set(after) == set(before)
    assert after["items"] == before["items"]
    assert after["total_cost_micros"] == before["total_cost_micros"]
    default_csv = admin.get(plain, headers=head).text  # existing CSV: byte-identical by default
    assert default_csv == csv_before
    assert default_csv.splitlines()[0] == (
        "key,calls,refused,tokens_in,tokens_out,cost_micros,estimated_cost_micros,share_pct,"
        "estimated_tokens"
    )

    d = admin.get(page + "&module=browser_detail", headers=head).json()
    assert d["module"] == "browser_detail" and d["truncated"] is False
    rows = {(r["key"], r["platform"]): r for r in d["items"]}
    assert set(rows) == {("app", "chatgpt"), ("app", "gemini"), ("emp-b", "chatgpt")}
    for r in rows.values():  # counts only: no token, model or cost column exists
        assert (r["prompts"], r["submitted"]) == (1, 1)
        assert not ESTIMATE_FIELDS & set(r)

    text = admin.get(plain + "&include=browser", headers=head).text  # opt-in: page and export agree
    got = list(csv.DictReader(io.StringIO(text)))
    assert list(got[0])[:9] == default_csv.splitlines()[0].split(",")
    exported = {(r["key"], r["platform"]): r for r in got if r["section"] == "browser"}
    assert set(exported) == set(rows)
    for r in exported.values():
        assert (r["prompts"], r["submitted"]) == ("1", "1")
        assert r["calls"] == ""  # blank means not available
        assert not ESTIMATE_FIELDS & set(r)


def test_browser_decisions_show_in_overview_counts_but_not_in_spend() -> None:
    """Characterization: run it and report. If the first assertion fails, browser decisions
    are not counted as governed calls today, and that is a decision, not a silent change."""
    h, tc, hdr, _ = two_employees()
    admin, head = _admin(h)
    before = admin.get("/admin/v1/overview?days=7", headers=head).json()
    for _ in range(3):
        usage(tc, hdr, check(tc, hdr)["receipt"])
    h.core.kill(KillScope.CHANNEL, "BROWSER", "stop", "admin")
    check(tc, hdr)  # blocked
    sealed(h)
    after = admin.get("/admin/v1/overview?days=7", headers=head).json()
    assert after["governed_calls"] - before["governed_calls"] == 4
    stopped = sum(after["refusals_by_reason"].values()) - sum(before["refusals_by_reason"].values())
    assert stopped == 1
    for k in ("spend_micros", "estimated_spend_micros", "tokens", "spend_by_model"):
        assert after[k] == before[k], k

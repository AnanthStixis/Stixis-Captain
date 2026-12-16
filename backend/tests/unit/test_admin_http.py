from __future__ import annotations

import io
import json
import time
import zipfile
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from jwt.algorithms import RSAAlgorithm
from openpyxl import load_workbook

from captain.api.admin_auth import (
    AdminSsoConfig,
    ChainAuthenticator,
    DevTokenAuthenticator,
    OidcAdminAuthenticator,
)
from captain.api.admin_http import create_admin_app
from captain.api.admin_queries import InMemoryAdminQueries
from captain.core.admin import AdminActor
from captain.core.decision_api import AuthenticationError
from captain.core.identity.oidc import IssuerConfig, StaticJwks
from captain.core.models import (
    AutonomyLevel,
    ContentRef,
    ContextHints,
    CostEstimate,
    Credential,
    PrincipalType,
    RiskTier,
)
from tests.conftest import make_context, model_call, tool_call
from tests.harness.adapters import CaptainCoreHarness

DEV = "d" * 40
VIEWER = "v" * 40
REVIEWER = "r" * 40


class StaticAuth:
    def __init__(self, tokens: dict[str, AdminActor]) -> None:
        self.tokens = tokens

    def authenticate(self, token: str, client_host: str | None) -> AdminActor:
        if token not in self.tokens:
            raise AuthenticationError("invalid admin token")
        return self.tokens[token]


@pytest.fixture(params=[False, True], ids=["plain", "erasure"])
def env(request: pytest.FixtureRequest) -> tuple[CaptainCoreHarness, TestClient]:
    # Every view test runs twice: with person ids in the clear, and with the ledger holding
    # pseudonyms (ADR-005). The views must answer the same either way.
    h = CaptainCoreHarness(erasure=request.param)
    h.register_key(
        "svc", make_context("svc", RiskTier.TIER_3, AutonomyLevel.A2, PrincipalType.APPLICATION)
    )
    h.register_key(
        "agent", make_context("agent", RiskTier.TIER_2, AutonomyLevel.A3, PrincipalType.AGENT)
    )
    h.set_budget("org:org-1", 1_000_000)
    auth = ChainAuthenticator(
        DevTokenAuthenticator(DEV),
        StaticAuth(
            {
                VIEWER: AdminActor("viewer-1", frozenset({"viewer"})),
                REVIEWER: AdminActor("rev-1", frozenset({"content_reviewer"})),
                "a" * 40: AdminActor("fin-1", frozenset({"approver"})),
            }
        ),
    )
    return h, TestClient(create_admin_app(h.built, auth, InMemoryAdminQueries(h.built.infra)))


def H(tok: str = DEV) -> dict[str, str]:  # noqa: N802
    return {"Authorization": f"Bearer {tok}"}


def activity(h: CaptainCoreHarness, provider: str | None = None) -> None:
    ctx = h.resolve(Credential(kind="virtual_key", secret="svc"), ContextHints())
    d = h.core.decide(model_call(ctx))
    from captain.core.models import ActualUsage, TokenUsage, UsageSource

    r = h.core.reserve(
        d, CostEstimate(input_tokens=1, max_output_tokens=1, amount=500, price_version="p")
    )
    h.core.settle(
        r,
        ActualUsage(
            usage=TokenUsage(input_tokens=5, output_tokens=5),
            source=UsageSource.PROVIDER_REPORTED,
            cost=120,
            price_version="p",
            latency_ms=40,
            provider=provider,
        ),
    )
    h.core.decide(model_call(ctx, model="forbidden"))
    h.core.m.ledger.write_pending()
    # Views cover "since <= recorded < now". On a coarse clock (Windows) the next request
    # can get the same "now" as the last entry and miss it, so let the clock move on.
    written = datetime.now(UTC)
    while datetime.now(UTC) <= written:
        time.sleep(0.001)


def test_authentication_required(env: Any) -> None:
    _, c = env
    assert c.get("/admin/v1/me").status_code == 401
    assert c.get("/admin/v1/me", headers=H("wrong" * 10)).status_code == 401
    me = c.get("/admin/v1/me", headers=H()).json()
    assert me["id"] == "dev-admin" and "keys:write" in me["permissions"]


def test_dev_token_refused_from_remote_hosts() -> None:
    a = DevTokenAuthenticator(DEV)
    assert a.authenticate(DEV, "127.0.0.1").id == "dev-admin"
    with pytest.raises(AuthenticationError):
        a.authenticate(DEV, "10.1.2.3")
    with pytest.raises(ValueError):
        DevTokenAuthenticator("short")


def test_rbac_enforced_on_server(env: Any) -> None:
    _, c = env
    assert c.get("/admin/v1/overview", headers=H(VIEWER)).status_code == 200
    body = {
        "principal_id": "svc",
        "register_id": "AI-svc",
        "project_id": "proj-1",
        "application_id": "app-svc",
        "environment": "DEVELOPMENT",
    }
    assert c.post("/admin/v1/keys", headers=H(VIEWER), json=body).status_code == 403
    kill = {"scope": "model", "target": "x", "reason": "nope"}
    assert c.post("/admin/v1/killswitch", headers=H(VIEWER), json=kill).status_code == 403
    assert (
        c.get("/admin/v1/events?kind=admin", headers=H(VIEWER)).status_code == 403
    )  # audit needs auditor


def test_key_issue_shown_once_and_never_listed(env: Any) -> None:
    h, c = env
    body = {
        "principal_id": "svc",
        "register_id": "AI-svc",
        "project_id": "proj-1",
        "application_id": "app-svc",
        "environment": "DEVELOPMENT",
        "label": "ci",
        "ttl_days": 30,
    }
    r = c.post("/admin/v1/keys", headers=H(), json=body).json()
    raw = r["raw_key"]
    assert raw.startswith("cpt_") and "only once" in r["notice"]
    listing = c.get("/admin/v1/keys", headers=H()).text
    assert raw not in listing and "secret_hash" not in listing
    kid = r["key"]["key_id"]
    assert (
        c.post(f"/admin/v1/keys/{kid}/revoke", headers=H(), json={"reason": "test"}).json()[
            "status"
        ]
        == "revoked"
    )
    keys = {k["key_id"]: k for k in c.get("/admin/v1/keys?principal_id=svc", headers=H()).json()}
    assert keys[kid]["status"] == "REVOKED"
    assert (
        c.post("/admin/v1/keys/nope/revoke", headers=H(), json={"reason": "test"}).status_code
        == 404
    )


def test_kill_switch_round_trip_affects_decisions(env: Any) -> None:
    h, c = env
    ctx = h.resolve(Credential(kind="virtual_key", secret="svc"), ContextHints())
    k = {"scope": "model", "target": "claude-sonnet", "reason": "incident 42"}
    c.post("/admin/v1/killswitch", headers=H(), json=k)
    assert c.get("/admin/v1/killswitch", headers=H()).json()[0]["target"] == "claude-sonnet"
    assert h.core.decide(model_call(ctx)).reason_code.value == "KILL_SWITCH_ACTIVE"
    c.post("/admin/v1/killswitch/release", headers=H(), json=k)
    assert h.core.decide(model_call(ctx)).decision.value == "ALLOW"


def test_budgets_define_override_and_state(env: Any) -> None:
    _, c = env
    c.put(
        "/admin/v1/budgets",
        headers=H(),
        json={"scope": "team:team-1", "period": "MONTHLY", "limit_micros": 5000},
    )
    b = {x["scope"]: x for x in c.get("/admin/v1/budgets", headers=H()).json()}
    assert b["team:team-1"]["limit_micros"] == 5000 and b["team:team-1"]["spent_micros"] == 0
    r = c.post(
        "/admin/v1/budgets/override",
        headers=H(),
        json={"scope": "team:team-1", "extra_micros": 1000, "reason": "launch"},
    )
    assert r.status_code == 200
    assert (
        c.post(
            "/admin/v1/budgets/override",
            headers=H(),
            json={"scope": "team:none", "extra_micros": 1, "reason": "xyz"},
        ).status_code
        == 404
    )
    assert (
        c.put(
            "/admin/v1/budgets",
            headers=H(),
            json={"scope": "bad scope", "period": "MONTHLY", "limit_micros": 1},
        ).status_code
        == 422
    )


def test_approvals_queue_and_decision(env: Any) -> None:
    h, c = env
    ctx = h.resolve(Credential(kind="virtual_key", secret="agent"), ContextHints())
    req = tool_call(ctx, {"po": 1})
    t = h.core.request_approval(req, h.core.decide(req))
    pending = c.get("/admin/v1/approvals", headers=H("a" * 40)).json()
    assert [p["ticket_id"] for p in pending] == [str(t.ticket_id)]
    r = c.post(
        f"/admin/v1/approvals/{t.ticket_id}/decide",
        headers=H("a" * 40),
        json={"approve": True, "reason": "ok to proceed"},
    )
    assert r.json()["state"] == "APPROVED"
    assert (
        c.post(
            f"/admin/v1/approvals/{t.ticket_id}/decide",
            headers=H(VIEWER),
            json={"approve": True, "reason": "x y z"},
        ).status_code
        == 403
    )


def test_overview_events_and_request_detail(env: Any) -> None:
    h, c = env
    activity(h)
    o = c.get("/admin/v1/overview?days=7", headers=H()).json()
    assert o["governed_calls"] == 2 and o["spend_micros"] == 120
    assert o["refusals_by_reason"] == {"MODEL_NOT_ALLOWED": 1} and o["latency_ms"]["p50"] == 40
    ev = c.get("/admin/v1/events?days=7", headers=H()).json()
    # One row per message: the cost record is joined onto its request's row, not listed.
    assert ev["total"] == 2 and all("content" not in json.dumps(i).lower() for i in ev["items"])
    assert all(i["event_type"] != "usage.settled" for i in ev["items"])
    paid = next(i for i in ev["items"] if i.get("charge") == "charged")
    assert paid["event_type"] == "call.allowed" and paid["cost_micros"] == 120
    assert paid["summary"] == "Went through." and "svc" not in paid["summary"]
    refused = next(i for i in ev["items"] if i["event_type"] == "call.refused")
    assert refused.get("charge") is None and refused["summary"].endswith(
        "Stopped: this model is not approved."
    )
    rid = paid["request_id"]
    detail = c.get(f"/admin/v1/requests/{rid}", headers=H()).json()
    assert {e["event_type"] for e in detail["events"]} == {"call.allowed", "usage.settled"}


def test_provider_is_shown_in_activity_request_detail_usage_breakdown_and_csv(env: Any) -> None:
    h, c = env
    activity(h, provider="openai-main")  # one settled call served by this provider, one refusal
    ev = c.get("/admin/v1/events?days=7", headers=H()).json()
    paid = next(i for i in ev["items"] if i.get("charge") == "charged")
    assert paid["provider"] == "openai-main"  # on the Activity row of the charged request
    refused = next(i for i in ev["items"] if i["event_type"] == "call.refused")
    assert not refused.get("provider")  # a refusal never reached a provider
    detail = c.get(f"/admin/v1/requests/{paid['request_id']}", headers=H()).json()
    settled = next(e for e in detail["events"] if e["event_type"] == "usage.settled")
    assert settled["provider"] == "openai-main"
    by = c.get("/admin/v1/usage/breakdown?by=provider&days=7", headers=H()).json()
    (row,) = by["items"]  # the refusal is counted per person only, so there is one row
    assert (row["key"], row["calls"], row["tokens_in"], row["tokens_out"], row["cost_micros"]) == (
        "openai-main", 1, 5, 5, 120,
    )  # fmt: skip
    assert by["total_cost_micros"] == 120
    csv = c.get("/admin/v1/events.csv?days=7", headers=H()).text.splitlines()
    assert "provider" in csv[0].split(",") and any("openai-main" in line for line in csv[1:])
    assert c.get("/admin/v1/usage/breakdown.csv?by=provider&days=7", headers=H()).status_code == 200


def test_usage_without_a_recorded_provider_is_not_listed_under_a_provider(env: Any) -> None:
    h, c = env
    activity(h)  # settled without a provider name (older records look like this)
    assert c.get("/admin/v1/usage/breakdown?by=provider&days=7", headers=H()).json()["items"] == []


def test_activity_row_says_worth_a_check_when_the_answer_was_flagged(env: Any) -> None:
    from captain.core.models import Channel, CoverageClass, EventType, UsageEvent

    h, c = env
    activity(h)
    paid = next(
        i
        for i in c.get("/admin/v1/events?days=7", headers=H()).json()["items"]
        if i.get("charge") == "charged"
    )
    h.core.m.ledger.enqueue(
        UsageEvent(
            request_id=paid["request_id"],
            trace_id="t",
            event_type=EventType.ANSWER_FLAGGED,
            channel=Channel.API,
            coverage=CoverageClass.GOVERNED,
            principal_id=paid["principal_id"],
            register_id=paid["register_id"],
            details={"flags": "LINK"},
        )
    )
    h.core.m.ledger.write_pending()
    ev = c.get("/admin/v1/events?days=7", headers=H()).json()
    assert ev["total"] == 2  # still one row per message
    row = next(i for i in ev["items"] if i["request_id"] == paid["request_id"])
    assert row["summary"] == "Went through. Worth a check." and "web link" in row["why"]


def test_register_downgrade_needs_approval_ref(env: Any) -> None:
    h, c = env
    e = next(x for x in c.get("/admin/v1/register", headers=H()).json() if x["id"] == "AI-svc")
    weaker = {**e, "risk_tier": "TIER_4"}
    assert (
        c.put("/admin/v1/register/AI-svc", headers=H(), json={"entry": weaker}).status_code == 409
    )
    r = c.put(
        "/admin/v1/register/AI-svc", headers=H(), json={"entry": weaker, "approval_ref": "APR-9"}
    )
    assert r.status_code == 200 and r.json()["risk_tier"] == "TIER_4"


def test_registry_admin(env: Any) -> None:
    h, c = env
    from captain.core.registry.service import InMemoryRegistryStore, RegistryService

    h.core.m.registry = h.built.infra.registry = RegistryService(InMemoryRegistryStore())
    assert (
        c.put(
            "/admin/v1/registry/provider",
            headers=H(),
            json={"id": "p1", "kind": "openai", "region": "eu", "credential_ref": "env:K"},
        ).status_code
        == 200
    )
    assert (
        c.put(
            "/admin/v1/registry/model",
            headers=H(),
            json={"alias": "m1", "provider_id": "p1", "provider_model": "x", "region": "eu"},
        ).status_code
        == 200
    )
    assert (
        c.put(
            "/admin/v1/registry/model",
            headers=H(),
            json={"alias": "m2", "provider_id": "nope", "provider_model": "x", "region": "eu"},
        ).status_code
        == 400
    )
    assert [m["alias"] for m in c.get("/admin/v1/registry/model", headers=H()).json()] == ["m1"]


def test_audit_verify_evidence_and_reports(env: Any) -> None:
    from datetime import UTC, datetime

    h, c = env
    activity(h)
    h.core.m.ledger.anchor()
    v = c.post("/admin/v1/ledger/verify", headers=H()).json()
    assert v["ok"] and v["entries_checked"] >= 3
    z = zipfile.ZipFile(
        io.BytesIO(c.get("/admin/v1/evidence?framework=EU_AI_ACT&days=7", headers=H()).content)
    )
    assert set(z.namelist()) == {"controls.csv", "events.jsonl", "manifest.json"}
    assert json.loads(z.read("manifest.json"))["framework"] == "EU_AI_ACT"
    n = datetime.now(UTC)
    rep = c.get(f"/admin/v1/reports/monthly?year={n.year}&month={n.month}", headers=H()).json()
    assert rep["spend"]["total_micros"] == 120
    x = c.get(f"/admin/v1/reports/monthly?year={n.year}&month={n.month}&format=xlsx", headers=H())
    assert "Summary" in load_workbook(io.BytesIO(x.content)).sheetnames
    csv = c.get("/admin/v1/reports/chargeback?format=csv", headers=H()).text
    assert csv.splitlines()[0].startswith("cost_centre,team,project,model")


# ---------------------------------------------------------------- SSO mapping
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
ISS = "https://login.example/tenant/v2.0"


def sso() -> OidcAdminAuthenticator:
    jwk = {**json.loads(RSAAlgorithm.to_jwk(KEY.public_key())), "kid": "k1"}
    cfg = AdminSsoConfig(
        IssuerConfig(ISS, "captain-console", "https://x/jwks"),
        group_roles={"grp-captain-admins": ("admin",), "grp-finops": ("finops",)},
    )
    return OidcAdminAuthenticator(cfg, StaticJwks({ISS: {"keys": [jwk]}}))


def token(groups: list[str]) -> str:
    now = int(time.time())
    return jwt.encode(
        {
            "iss": ISS,
            "aud": "captain-console",
            "sub": "u-123",
            "iat": now,
            "exp": now + 600,
            "preferred_username": "priya@corp.example",
            "groups": groups,
        },
        KEY,
        algorithm="RS256",
        headers={"kid": "k1"},
    )


def test_sso_maps_groups_to_roles() -> None:
    a = sso().authenticate(token(["grp-finops", "unrelated"]), "10.0.0.5")
    assert a.id == "priya@corp.example" and a.roles == frozenset({"finops"})
    with pytest.raises(AuthenticationError, match="no Captain role"):
        sso().authenticate(token(["unrelated"]), "10.0.0.5")


def test_console_served_with_spa_fallback_and_no_traversal(env: Any, tmp_path: Any) -> None:
    h, _ = env
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<html>console</html>")
    (dist / "assets" / "app.js").write_text("console.log(1)")
    (tmp_path / "secret.txt").write_text("do not serve")
    c = TestClient(
        create_admin_app(
            h.built,
            DevTokenAuthenticator(DEV),
            InMemoryAdminQueries(h.built.infra),
            static_dir=dist,
        )
    )
    assert "console" in c.get("/activity").text  # deep link -> index.html
    assert c.get("/assets/app.js").text == "console.log(1)"
    assert "do not serve" not in c.get("/..%2Fsecret.txt").text
    assert c.get("/admin/v1/unknown").status_code == 404  # API paths never fall back
    assert c.get("/admin/v1/me", headers=H()).status_code == 200


def test_observed_usage_is_separate_from_governed_spend(env: Any) -> None:
    from datetime import date

    from captain.core.models import TokenUsage
    from captain.integrations.telemetry.base import ActorMap, ObservedRecord, import_records

    h, c = env
    activity(h)
    today = date.today()
    import_records(
        h.core,
        [
            ObservedRecord(
                "cursor",
                "r1",
                today,
                "a@example.com",
                model="m",
                tokens=TokenUsage(input_tokens=100, output_tokens=40),
                cost_micro=2_000_000,
            ),
            ObservedRecord("cursor", "r2", today, "b@example.com", cost_micro=1_000_000),
            ObservedRecord(
                "cursor", "old", date(2020, 1, 1), "c@example.com", cost_micro=9_000_000
            ),
        ],
        ActorMap({"a@example.com": "alice"}),
    )
    h.core.m.ledger.write_pending()
    o = c.get("/admin/v1/observed?days=30", headers=H()).json()
    assert (
        o["totals"]["events"] == 2 and o["totals"]["cost_micros"] == 3_000_000
    )  # the 2020 row is out
    assert o["governed_spend_micros"] == 120  # untouched by imports
    (src,) = o["by_source"]
    assert src["source"] == "cursor" and src["kind"] == "vendor import"
    assert src["unmapped_events"] == 1 and src["principals"] == 2
    assert src["tokens_in"] == 100 and src["tokens_out"] == 40
    who = {x["principal"]: x for x in o["actors"]}
    assert who["alice"]["mapped"] is True
    pseudo = next(x for x in o["actors"] if x["principal"].startswith("vendor-unmapped:"))
    assert pseudo["mapped"] is False
    assert "example.com" not in json.dumps(o)
    assert o["daily"] == [
        {"day": today.isoformat(), "events": 2, "cost_micros": 3_000_000, "cost_partial": False}
    ]
    assert "not part of governed spend" in o["note"]
    # the same read permission as the overview; anonymous is refused
    assert c.get("/admin/v1/observed").status_code == 401
    assert c.get("/admin/v1/observed", headers=H(VIEWER)).status_code == 200


def test_observed_counts_only_the_newest_revision_of_a_vendor_day(env: Any) -> None:
    from datetime import date

    from captain.core.models import TokenUsage
    from captain.integrations.telemetry.base import ActorMap, ObservedRecord, import_records

    h, c = env
    activity(h)
    today = date.today()

    def rev(sid: str, refreshed: str, tokens: int, cost: int) -> ObservedRecord:
        return ObservedRecord(
            "acme_vendor",
            sid,
            today,
            "a@example.com",
            model="m",
            tokens=TokenUsage(input_tokens=tokens, output_tokens=0),
            cost_micro=cost,
            facts={"logical_key": "k1", "data_refreshed_at": refreshed},
        )

    import_records(
        h.core,
        [
            rev("k1#1", "2026-12-01T00:00:00Z", 100, 1_000),
            rev("k1#2", "2026-12-02T00:00:00Z", 120, 1_200),
        ],
        ActorMap({"a@example.com": "alice"}),
    )
    h.core.m.ledger.write_pending()
    o = c.get("/admin/v1/observed?days=30", headers=H()).json()
    assert o["totals"]["events"] == 1  # the revision replaced the first report
    assert o["totals"]["tokens_in"] == 120 and o["totals"]["cost_micros"] == 1_200


def test_usage_breakdown_groups_by_person_project_application_and_model(env: Any) -> None:
    h, c = env
    activity(h)  # one settled call (120) by principal svc, and one refused call
    by = lambda dim: c.get(f"/admin/v1/usage/breakdown?by={dim}&days=7", headers=H()).json()  # noqa: E731
    person = by("principal")
    assert person["by"] == "principal" and person["total_cost_micros"] == 120
    (row,) = person["items"]
    assert row["key"] == "svc" and row["calls"] == 1 and row["cost_micros"] == 120
    assert row["tokens_in"] == 5 and row["tokens_out"] == 5 and row["refused"] == 1
    assert row["share_pct"] == 100.0 and row["estimated_cost_micros"] == 0
    for dim, key in [
        ("project", "proj-1"),
        ("app", "app-svc"),
        ("cost_centre", "CC-100"),
        ("team", "team-1"),
    ]:
        got = by(dim)["items"]
        assert [(i["key"], i["calls"], i["cost_micros"]) for i in got] == [(key, 1, 120)], dim
        assert got[0]["refused"] == 0  # refusals are only attributed to people
    assert by("model")["items"][0]["calls"] == 1
    assert c.get("/admin/v1/usage/breakdown?by=nonsense", headers=H()).status_code == 422
    assert c.get("/admin/v1/usage/breakdown").status_code == 401
    assert c.get("/admin/v1/usage/breakdown", headers=H(VIEWER)).status_code == 200


def test_consumption_shows_budget_used_by_person_team_tool_and_model(env: Any) -> None:
    h, c = env
    h.set_budget("principal:svc", 600)  # the person's own limit
    h.set_budget("project:proj-1", 10_000)  # the team chosen on the key
    h.set_budget("model:gpt-x", 5_000)  # nothing spent on it yet: still listed
    activity(h)  # one settled call (120) by svc, and one refused call
    r = c.get("/admin/v1/usage/consumption", headers=H())
    assert r.status_code == 200
    d = r.json()
    assert d["period"] == "MONTHLY" and d["spent_micros"] == 120
    co = d["company"]
    assert co["scope"] == "org:org-1" and co["limit_micros"] == 1_000_000
    assert co["spent_micros"] == 120 and co["used_pct"] == 0.01
    g = d["groups"]
    # `svc` is registered as an APPLICATION principal: it owns a key like a person does, but
    # it is not a person, so it is counted under Apps whatever its id looks like.
    assert g["people"]["items"] == []
    (person,) = g["apps"]["items"]
    assert person["key"] == "svc" and person["calls"] == 1 and person["spent_micros"] == 120
    assert person["pct_of_company"] == 0.01 and person["pct_of_spend"] == 100.0
    assert person["own"]["scope"] == "principal:svc" and person["own"]["used_pct"] == 20.0
    (team,) = g["teams"]["items"]
    assert team["key"] == "proj-1" and team["own"]["used_pct"] == 1.2
    assert [(i["key"], i["own"]) for i in g["tools"]["items"]] == [("app-svc", None)]
    assert [i["key"] for i in g["cost_centres"]["items"]] == ["CC-100"]
    models = {i["key"]: i for i in g["models"]["items"]}
    assert models["claude-sonnet"]["spent_micros"] == 120
    assert models["gpt-x"]["spent_micros"] == 0 and models["gpt-x"]["own"]["used_pct"] == 0.0
    # The same figures as Budgets shows for each limit.
    budgets = {b["scope"]: b for b in c.get("/admin/v1/budgets", headers=H()).json()}
    assert budgets["principal:svc"]["spent_micros"] == person["own"]["spent_micros"] == 120
    # Spend needs usage:read, limits need budget:read: an approver (usage only) is refused.
    assert c.get("/admin/v1/usage/consumption").status_code == 401
    assert c.get("/admin/v1/usage/consumption", headers=H(VIEWER)).status_code == 200
    assert c.get("/admin/v1/usage/consumption", headers=H("a" * 40)).status_code == 403


def test_csv_exports_neutralise_formulas_and_match_the_json(env: Any) -> None:
    h, c = env
    activity(h)
    r = c.get("/admin/v1/usage/breakdown.csv?by=principal&days=7", headers=H())
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    assert "attachment" in r.headers["content-disposition"]
    lines = r.text.strip().split("\n")
    assert lines[0].startswith("key,calls,refused") and lines[1].startswith("svc,1,1,")
    ev = c.get("/admin/v1/events.csv?days=7", headers=H())
    header = ev.text.splitlines()[0]
    assert ev.status_code == 200 and header.startswith("recorded_at,who,headline,outcome,why")
    assert c.get("/admin/v1/events.csv").status_code == 401
    from captain.api.admin_http import _csv_cell

    assert _csv_cell("=HYPERLINK(1)") == "'=HYPERLINK(1)" and _csv_cell("@x") == "'@x"
    assert _csv_cell(None) == "" and _csv_cell(5) == 5 and _csv_cell("ok") == "ok"


def test_coverage_and_agents_views(env: Any) -> None:
    h, c = env
    activity(h)
    cov = c.get("/admin/v1/coverage?days=7", headers=H()).json()
    gov = next(x for x in cov["classes"] if x["coverage"] == "GOVERNED")
    assert gov["events"] >= 1 and cov["total_events"] >= gov["events"]
    assert {x["coverage"] for x in cov["classes"]} == {
        "GOVERNED",
        "OBSERVED",
        "BYPASS_DETECTED",
        "UNOBSERVED",
    }
    assert cov["by_channel"] and cov["by_person"][0]["principal_id"] == "svc"
    ag = c.get("/admin/v1/agents?days=7", headers=H()).json()
    assert ag and {"id", "tier", "autonomy", "allowed_tools", "calls", "tools_held"} <= set(ag[0])
    assert ag[0]["eval_scored"] == 0 and ag[0]["eval_mean"] is None
    # Live evaluation results are summarised per system (ADR-005).
    from captain.core.models import Channel, CoverageClass, EventType, UsageEvent

    rid = ag[0]["id"]
    for etype, details in [
        (EventType.EVALUATION_SCORED, {"overall": 0.9, "low": False}),
        (EventType.EVALUATION_SCORED, {"overall": 0.4, "low": True}),
        (EventType.EVALUATION_FAILED, {"error": "judge failed"}),
    ]:
        h.core.m.ledger.enqueue(
            UsageEvent(trace_id="t", event_type=etype, channel=Channel.API,
                       coverage=CoverageClass.GOVERNED, principal_id="svc",
                       register_id=rid, details=details)
        )  # fmt: skip
    h.core.m.ledger.write_pending()
    row = next(x for x in c.get("/admin/v1/agents?days=7", headers=H()).json() if x["id"] == rid)
    assert (row["eval_scored"], row["eval_mean"], row["eval_low"], row["eval_failed"]) == (
        2, 0.65, 1, 1,
    )  # fmt: skip
    assert c.get("/admin/v1/coverage").status_code == 401


def test_policy_view_and_simulator_are_read_only_questions(env: Any) -> None:
    h, c = env
    # The test double has no readable policy data: the view says so instead of guessing.
    assert c.get("/admin/v1/policy", headers=H()).status_code == 501
    docs = {"bundle": {"version": "9"}, "tiers": {"T": {"a": 1}}}
    h.core.m.policy.data = lambda path: docs.get(path)  # type: ignore[attr-defined]
    got = c.get("/admin/v1/policy", headers=H()).json()
    assert got["bundle"] == {"version": "9"} and got["tiers"] == {"T": {"a": 1}}
    body = {"tier": "TIER_2", "autonomy": "A3", "tool": "x.write", "tool_impact": "high",
            "findings": [{"type": "SECRET", "score": 0.9}]}  # fmt: skip
    r = c.post("/admin/v1/policy/simulate", headers=H(), json=body)
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["simulated"] is True and d["decision"] and d["reason_code"] and d["policy_version"]
    before = len(h.built.infra.ledger_store.outbox)  # type: ignore[attr-defined]
    c.post("/admin/v1/policy/simulate", headers=H(), json=body)
    assert len(h.built.infra.ledger_store.outbox) == before  # type: ignore[attr-defined]
    assert (
        c.post("/admin/v1/policy/simulate", headers=H(), json={"tier": "TIER_9"}).status_code == 422
    )
    assert c.post("/admin/v1/policy/simulate", json=body).status_code == 401


def test_attribute_rules_show_on_the_policy_page_and_can_be_simulated(env: Any) -> None:
    h, c = env
    rule = {
        "id": "hr-no-restricted",
        "effect": "block",
        "message": "Not for HR.",
        "when": [
            {"attr": "principal.department", "any_of": ["HR"]},
            {"attr": "register.data_classification", "none_of": ["public", "internal"]},
        ],
    }
    data = {"bundle": {}, "tiers": {}, "attribute_rules": [rule]}
    h.core.m.policy.data = data.get  # type: ignore[attr-defined]
    got = c.get("/admin/v1/policy", headers=H()).json()
    assert got["attribute_rules"] == [
        {
            **rule,
            "summary": "principal.department is HR and "
            "register.data_classification is not public or internal",
        }
    ]
    seen: list[dict[str, Any]] = []
    real = h.core.m.policy.evaluate
    h.core.m.policy.evaluate = lambda p: seen.append(p) or real(p)  # type: ignore[method-assign]
    body = {
        "roles": ["developer"],
        "person_attributes": {"Department": " HR "},
        "system_attributes": {"data_classification": "restricted"},
    }
    assert c.post("/admin/v1/policy/simulate", headers=H(), json=body).status_code == 200
    assert seen[-1]["principal"]["attributes"] == {"department": "HR"}
    assert seen[-1]["principal"]["roles"] == ["developer"]
    assert seen[-1]["register"]["attributes"] == {"data_classification": "restricted"}
    bad = {"system_attributes": {"tier": "x"}}
    assert c.post("/admin/v1/policy/simulate", headers=H(), json=bad).status_code == 422


def test_rate_limits_can_be_defined_and_listed_and_are_recorded(env: Any) -> None:
    h, c = env
    body = {"scope": "tool:demo.create_issue", "requests_per_minute": 5}
    assert c.put("/admin/v1/rate-limits", headers=H(VIEWER), json=body).status_code == 403
    assert c.put("/admin/v1/rate-limits", headers=H(), json=body).status_code == 200
    got = c.get("/admin/v1/rate-limits", headers=H()).json()
    assert got == [
        {"scope": "tool:demo.create_issue", "requests_per_minute": 5, "tokens_per_minute": None}
    ]
    bad = {"scope": "tool:x"}  # neither limit given
    assert c.put("/admin/v1/rate-limits", headers=H(), json=bad).status_code in (400, 422)
    assert (
        c.put(
            "/admin/v1/rate-limits",
            headers=H(),
            json={"scope": "no colon", "requests_per_minute": 1},
        ).status_code
        == 422
    )
    assert c.get("/admin/v1/rate-limits").status_code == 401
    kinds = [
        b.get("details", {}).get("kind")
        for (_p, _t, b) in h.built.infra.ledger_store.outbox.values()
    ]  # type: ignore[attr-defined]
    assert "rate_limit" in kinds


def test_a_rate_limit_can_be_lifted_and_that_is_recorded_first(env: Any) -> None:
    h, c = env
    put = {"scope": "tool:demo.x", "requests_per_minute": 3}
    c.put("/admin/v1/rate-limits", headers=H(), json=put)
    assert c.delete("/admin/v1/rate-limits?scope=tool:demo.x", headers=H(VIEWER)).status_code == 403
    assert c.delete("/admin/v1/rate-limits?scope=tool:demo.x", headers=H()).status_code == 200
    assert c.get("/admin/v1/rate-limits", headers=H()).json() == []
    assert c.delete("/admin/v1/rate-limits?scope=tool:demo.x", headers=H()).status_code == 404
    assert c.delete("/admin/v1/rate-limits?scope=bad", headers=H()).status_code == 422
    assert c.delete("/admin/v1/rate-limits?scope=tool:demo.x").status_code == 401
    kinds = [
        b.get("details", {}).get("kind")
        for (_p, _t, b) in h.built.infra.ledger_store.outbox.values()  # type: ignore[attr-defined]
    ]
    assert "rate_limit_removed" in kinds


def test_pilot_report_has_metrics_and_an_honest_acceptance_checklist(env: Any) -> None:
    h, c = env
    activity(h)
    rep = c.get("/admin/v1/reports/pilot?days=7", headers=H()).json()
    assert rep["volume"]["governed_decisions"] >= 1 and rep["cost"]["spend_micros"] == 120
    assert rep["cost"]["top_people"][0]["key"] == "svc"
    status = {r["criterion"]: r["status"] for r in rep["acceptance"]}
    assert status["Pilot metrics reported"] == "MET"
    assert status["Chargeback produced automatically"] == "MET"
    # Things the ledger cannot prove stay CHECK ELSEWHERE; absent examples are NOT SEEN.
    assert status["SSO and roles restrict access"] == "CHECK ELSEWHERE"
    assert status["Latency within target at pilot load"] == "CHECK ELSEWHERE"
    assert status["80% budget alert"] == "NOT SEEN"
    md = c.get("/admin/v1/reports/pilot?days=7&format=md", headers=H())
    assert md.status_code == 200 and md.headers["content-type"].startswith("text/markdown")
    assert "## MVP acceptance (M1a)" in md.text and "CHECK ELSEWHERE" in md.text
    assert c.get("/admin/v1/reports/pilot").status_code == 401


def test_a_key_for_an_app_creates_the_app_by_name(env: Any) -> None:
    h, c = env
    body = {"app_name": "Support Chatbot!", "register_id": "AI-svc", "project_id": "general",
            "application_id": "api", "environment": "PRODUCTION"}  # fmt: skip
    r = c.post("/admin/v1/keys", headers=H(), json=body)
    assert r.status_code == 200, r.text
    assert r.json()["key"]["principal_id"] == "app:support-chatbot"
    app = h.built.infra.identity_store.get_principal("app:support-chatbot")
    assert app is not None and app.type == "APPLICATION" and app.display_name == "Support Chatbot!"
    again = c.post("/admin/v1/keys", headers=H(), json=body)  # the same app, a second key
    assert again.json()["key"]["principal_id"] == "app:support-chatbot"
    none = {k: v for k, v in body.items() if k != "app_name"}
    assert c.post("/admin/v1/keys", headers=H(), json=none).status_code == 400


def test_a_new_key_gets_its_project_and_tool_so_the_gateway_accepts_it(env: Any) -> None:
    """Regression (live, 2026-11-26): keys from the console form named a team and a tool
    that did not exist, and the gateway rejected them."""
    h, c = env
    body = {"app_name": "IDE", "register_id": "AI-svc", "project_id": "payments",
            "application_id": "vscode", "environment": "DEVELOPMENT"}  # fmt: skip
    k = c.post("/admin/v1/keys", headers=H(), json=body).json()["key"]
    ctx = h.built.infra.context_store
    app = ctx.application(k["application_id"])
    assert ctx.project("payments") is not None and app is not None
    assert app.project_id == "payments" and app.register_id == "AI-svc"
    # The same tool for another team gets its own application, never a mismatched one.
    other = c.post("/admin/v1/keys", headers=H(), json={**body, "project_id": "web"}).json()
    app2 = ctx.application(other["key"]["application_id"])
    assert app2 is not None and app2.project_id == "web"
    key = h.built.infra.identity_store.get_key(k["key_id"])
    principal = h.built.infra.identity_store.get_principal(k["principal_id"])
    assert key is not None and principal is not None
    from captain.core.context.service import ContextHints

    resolved = h.built.core.m.context.resolve(key, principal, ContextHints())
    assert resolved.application_id == k["application_id"]


def test_a_price_set_on_the_console_is_used_at_once(env: Any) -> None:
    """Regression (live, 2026-11-26): a model added on the console had no price, and every
    call was refused with "no price ... budget cannot be reserved"."""
    from captain.core.registry.service import (
        InMemoryRegistryStore,
        ModelEntry,
        Provider,
        ProviderKind,
        RegistryService,
    )
    from captain.core.usage.pricing import PriceCatalog

    h, c = env
    h.built.core.m.registry = reg = RegistryService(InMemoryRegistryStore())
    h.built.infra.registry = reg  # the list the admin screens read
    h.built.core.m.prices = PriceCatalog()
    reg.upsert_provider(Provider("p1", ProviderKind.OPENAI, "external", "env:X"))
    reg.upsert_model(ModelEntry("new-model", "p1", "new-model", "external"))
    cat = h.built.core.m.prices
    assert cat is not None
    import pytest as _pytest

    from captain.core.usage.pricing import PriceNotFoundError

    with _pytest.raises(PriceNotFoundError):
        cat.price_at("new-model")
    r = c.put("/admin/v1/prices/new-model", headers=H(),
              json={"input_usd_per_m": 0.15, "output_usd_per_m": 0.6})  # fmt: skip
    assert r.status_code == 200, r.text
    p = cat.price_at("new-model")
    assert p.input_per_m == 150_000 and p.output_per_m == 600_000
    listed = {x["model"]: x for x in c.get("/admin/v1/prices", headers=H()).json()}
    assert listed["new-model"]["output_usd_per_m"] == 0.6
    assert c.put("/admin/v1/prices/nope", headers=H(),
                 json={"input_usd_per_m": 1, "output_usd_per_m": 1}).status_code == 404  # fmt: skip
    # Media prices (ADR-012): per image and per 1M characters, shown and recorded.
    r = c.put("/admin/v1/prices/new-model", headers=H(), json={
        "input_usd_per_m": 0, "output_usd_per_m": 0, "usd_per_image": 0.04,
        "usd_per_m_chars": 15})  # fmt: skip
    assert r.status_code == 200, r.text
    p = cat.price_at("new-model")
    assert (p.per_image, p.per_m_chars) == (40_000, 15_000_000)
    listed = {x["model"]: x for x in c.get("/admin/v1/prices", headers=H()).json()}
    assert (listed["new-model"]["usd_per_image"], listed["new-model"]["usd_per_m_chars"]) == (
        0.04, 15.0,
    )  # fmt: skip


def test_a_gateway_picks_up_a_price_stored_elsewhere() -> None:
    from datetime import UTC, datetime

    from captain.core.usage.pricing import ModelPrice, PriceCatalog

    stored: list[ModelPrice] = []
    admin = PriceCatalog(persist=stored.append)
    gateway = PriceCatalog(reload=lambda: list(stored), reload_every_s=0)
    admin.publish(ModelPrice("m", "p", "v1", datetime(2026, 1, 1, tzinfo=UTC), 1, 2))
    assert gateway.price_at("m").version == "v1"  # no restart needed


def test_readiness_ticks_each_setup_step_from_the_live_configuration(env: Any) -> None:
    from captain.core.registry.service import (
        InMemoryRegistryStore,
        ModelEntry,
        Provider,
        ProviderKind,
        RegistryService,
        Route,
    )
    from captain.core.usage.pricing import PriceCatalog

    h, c = env
    h.built.core.m.registry = reg = RegistryService(InMemoryRegistryStore())
    h.built.infra.registry = reg  # the list the admin screens read
    h.built.core.m.prices = PriceCatalog()

    def done() -> dict[str, bool]:
        r = c.get("/admin/v1/readiness", headers=H()).json()
        return {s["key"]: s["done"] for s in r["steps"]} | {"ready": r["ready_for_keys"]}

    d = done()
    assert d["budget"] and d["captain_key"]  # from the harness
    assert not d["model"] and not d["ai_use"] and not d["ready"]
    order = [s["key"] for s in c.get("/admin/v1/readiness", headers=H()).json()["steps"]]
    assert order == ["ai_key", "model", "ai_use", "budget", "captain_key"]
    reg.upsert_provider(Provider("p1", ProviderKind.OPENAI, "external", "env:X"))
    reg.upsert_model(ModelEntry("m1", "p1", "m1", "external"))
    reg.upsert_route(Route("m1", ("m1",)))
    assert not done()["model"]  # added, but without a price
    c.put("/admin/v1/prices/m1", headers=H(), json={"input_usd_per_m": 1, "output_usd_per_m": 2})
    d = done()
    assert d["model"] and not d["ai_use"]  # not picked by an AI use yet
    entry = c.get("/admin/v1/register", headers=H()).json()[0]
    wider = {**entry, "allowed_models": [*entry["allowed_models"], "m1"]}
    c.put(f"/admin/v1/register/{entry['id']}", headers=H(), json={"entry": wider})
    d = done()
    assert d["model"] and d["ai_use"]


def test_the_text_of_a_refused_request_is_read_by_org_admins_only_and_recorded(env: Any) -> None:
    from captain.core.rejected import InMemoryRejectedStore, RejectedLog
    from captain.core.secrets_store import LocalKeyWrapper

    h, c = env
    m = h.built.core.m
    m.rejected = RejectedLog(InMemoryRejectedStore(), LocalKeyWrapper(bytes(32)), m.guardrails)
    ctx = h.resolve(Credential(kind="virtual_key", secret="svc"), ContextHints())
    sent = model_call(ctx, model="not-approved")
    said = (ContentRef(text="mail ravi@example.com", role="user"),)
    d = h.core.decide(sent.model_copy(update={"contents": said}))
    url = f"/admin/v1/requests/{d.request_id}/input"
    assert c.get(url, headers=H(VIEWER)).status_code == 403
    assert c.get(url, headers=H(REVIEWER)).status_code == 403
    kept = c.get(url, headers=H()).json()
    assert kept["text"].startswith("mail ") and "ravi@example.com" not in kept["text"]
    h.core.m.ledger.write_pending()
    seen = c.get("/admin/v1/events?days=1&kind=admin", headers=H()).json()["items"]
    assert any(e["event_type"] == "input.viewed" for e in seen)
    other = c.get(f"/admin/v1/requests/{uuid4()}/input", headers=H())
    assert other.status_code == 404 and "No text is kept" in other.text


def test_vendor_risk_feed_groups_by_vendor_and_model(env: Any) -> None:
    h, c = env
    activity(h)
    (row,) = c.get("/admin/v1/vendor-risk?days=7", headers=H()).json()["items"]
    assert row["calls"] == 1 and row["cost_micros"] == 120 and row["average_latency_ms"] == 40
    assert (row["input_tokens"], row["output_tokens"], row["output_blocks"]) == (5, 5, 0)
    csv = c.get("/admin/v1/vendor-risk.csv?days=7", headers=H())
    assert csv.text.startswith("provider,provider_kind,region,model")


def _vendor_day(vendor: str, sid: str, refreshed: str, **kw: Any) -> Any:
    from datetime import date

    from captain.integrations.telemetry.base import ObservedRecord

    facts: dict[str, Any] = {
        "logical_key": sid.split("#")[0],
        "data_refreshed_at": refreshed,
        "tokens_reported": True,
        "cost_reported": kw.pop("cost_reported", True),
        "uncached_input_tokens": kw.pop("uncached", 100),
        "cache_read_tokens": kw.pop("cache_read", 400),
        "output_tokens": kw.pop("output", 50),
    }
    return ObservedRecord(vendor, sid, date.today(), "a@example.com", model="m", facts=facts, **kw)


def test_observed_equal_refresh_times_are_not_double_counted(env: Any) -> None:
    from captain.integrations.telemetry.base import ActorMap, import_records

    h, c = env
    activity(h)
    import_records(
        h.core,
        [
            _vendor_day("v", "k1#1", "T", cost_micro=1_000),
            _vendor_day("v", "k1#2", "T", cost_micro=2_000),
        ],
        ActorMap({"a@example.com": "alice"}),
    )
    h.core.m.ledger.write_pending()
    o = c.get("/admin/v1/observed?days=30", headers=H()).json()
    assert o["totals"]["events"] == 1 and o["totals"]["cost_micros"] == 2_000  # the later write


def test_observed_tokens_are_canonical_and_cost_na_is_not_zero(env: Any) -> None:
    from captain.integrations.telemetry.base import ActorMap, import_records

    h, c = env
    activity(h)
    import_records(
        h.core,
        [
            _vendor_day("claude", "a#1", "T", cost_reported=False),  # tokens only
            _vendor_day("chatgpt", "b#1", "T", cost_micro=0),  # a reported zero
            _vendor_day("mixed", "c#1", "T", cost_micro=700),
            _vendor_day("mixed", "d#1", "T", cost_reported=False),
        ],
        ActorMap({"a@example.com": "alice"}),
    )
    h.core.m.ledger.write_pending()
    o = c.get("/admin/v1/observed?days=30", headers=H()).json()
    src = {s["source"]: s for s in o["by_source"]}
    assert src["claude"]["cost_micros"] is None and src["claude"]["cost_partial"] is False
    assert src["chatgpt"]["cost_micros"] == 0 and src["chatgpt"]["cost_partial"] is False
    assert src["mixed"]["cost_micros"] == 700 and src["mixed"]["cost_partial"] is True
    assert all(
        s["tokens_in"] == 100 + 400 and s["tokens_out"] == 50
        for s in (src["claude"], src["chatgpt"])
    )
    assert o["totals"]["cost_micros"] == 700 and o["totals"]["cost_partial"] is True
    assert o["daily"][0]["cost_micros"] == 700 and o["daily"][0]["cost_partial"] is True


def test_vendor_daily_totals_do_not_count_as_calls_but_other_integrations_do(env: Any) -> None:
    from captain.integrations.telemetry.base import ActorMap, ObservedRecord, import_records

    h, c = env
    activity(h)
    before = c.get("/admin/v1/coverage?days=7", headers=H()).json()
    adopters_before = c.get("/admin/v1/adopters", headers=H()).json()["items"]
    import_records(
        h.core,
        [
            _vendor_day("claude", "a#1", "T", cost_micro=1),  # a vendor's daily aggregate
            ObservedRecord(
                "github_copilot", "c1", __import__("datetime").date.today(), "a@example.com"
            ),
        ],
        ActorMap({"a@example.com": "alice"}),
    )
    h.core.m.ledger.write_pending()
    after = c.get("/admin/v1/coverage?days=7", headers=H()).json()
    assert after["total_events"] == before["total_events"] + 1  # Copilot yes, vendor total no
    # Adopters reads the same counts; the integrations it lists are unaffected
    assert c.get("/admin/v1/adopters", headers=H()).json()["items"] == adopters_before
    ide = next(x for x in after["by_channel"] if x["channel"] == "IDE")
    assert ide["OBSERVED"] == 1  # only the Copilot report, not the vendor's daily total


def _settle_on(h: CaptainCoreHarness, channel: Any, cost: int, key: str = "svc") -> None:
    from captain.core.models import ActualUsage, TokenUsage, UsageSource

    ctx = h.resolve(Credential(kind="virtual_key", secret=key), ContextHints())
    d = h.core.decide(model_call(ctx).model_copy(update={"channel": channel}))
    r = h.core.reserve(
        d, CostEstimate(input_tokens=1, max_output_tokens=1, amount=500, price_version="p")
    )
    h.core.settle(
        r,
        ActualUsage(
            usage=TokenUsage(input_tokens=5, output_tokens=5),
            source=UsageSource.PROVIDER_REPORTED,
            cost=cost,
            price_version="p",
            latency_ms=40,
        ),
    )


def test_usage_channels_split_each_person_by_the_channel_they_used(env: Any) -> None:
    from captain.core.models import Channel
    from captain.integrations.telemetry.base import ActorMap, import_records

    h, c = env
    _settle_on(h, Channel.API, 120)
    _settle_on(h, Channel.API, 30)
    _settle_on(h, Channel.IDE, 50)
    # A vendor's daily total is not one call on any channel: it must not show up as one.
    import_records(h.core, [_vendor_day("claude", "k1#1", "2026-12-01T00:00:00Z")], ActorMap({}))
    h.core.m.ledger.write_pending()

    got = c.get("/admin/v1/usage/breakdown?by=principal&days=7&module=channels", headers=H()).json()
    assert got["module"] == "channels"
    rows = {(i["key"], i["channel"]): i for i in got["items"]}
    assert set(rows) == {("svc", "API"), ("svc", "IDE")}
    assert (rows[("svc", "API")]["calls"], rows[("svc", "API")]["cost_micros"]) == (2, 150)
    assert (rows[("svc", "IDE")]["calls"], rows[("svc", "IDE")]["cost_micros"]) == (1, 50)

    # The channel rows add up to the governed row: same calls, same figures, nothing new.
    gov = c.get("/admin/v1/usage/breakdown?by=principal&days=7", headers=H()).json()["items"]
    (g,) = [i for i in gov if i["key"] == "svc"]
    assert sum(r["calls"] for r in rows.values()) == g["calls"]
    assert sum(r["cost_micros"] for r in rows.values()) == g["cost_micros"]
    assert sum(r["tokens_in"] for r in rows.values()) == g["tokens_in"]
    assert sum(r["tokens_out"] for r in rows.values()) == g["tokens_out"]
    assert c.get("/admin/v1/usage/breakdown?module=channels", headers={}).status_code == 401


def _register_person(h: CaptainCoreHarness, secret: str, person_id: str, name: str) -> None:
    """A real person: a USER principal whose id is their email and who has a display name."""
    from captain.core.identity.model import PrincipalRecord

    h.register_key(
        secret, make_context(person_id, RiskTier.TIER_3, AutonomyLevel.A2, PrincipalType.USER)
    )
    h.built.infra.identity_store.put_principal(
        PrincipalRecord(
            id=person_id, type="USER", org_id="org-1", display_name=name, team_id="team-1"
        )
    )


def test_consumption_tells_people_from_apps_by_principal_type_and_names_them(env: Any) -> None:
    from captain.core.models import Channel

    h, c = env
    _register_person(h, "ravi", "ravi@corp.example", "Ravi")
    _settle_on(h, Channel.API, 200, "ravi")
    _settle_on(h, Channel.API, 120)  # `svc`, an APPLICATION whose id has no "app:" prefix
    h.core.m.ledger.write_pending()
    g = c.get("/admin/v1/usage/consumption", headers=H()).json()["groups"]
    assert [(i["key"], i["name"]) for i in g["people"]["items"]] == [("ravi@corp.example", "Ravi")]
    assert [i["key"] for i in g["apps"]["items"]] == ["svc"]


def test_consumption_without_principal_types_still_reads_the_app_prefix() -> None:
    from datetime import UTC, datetime

    from captain.api.consumption import consumption

    rows = [("alice", 1, 5, 5, 10, 0, 0), ("app:crm", 2, 5, 5, 20, 0, 0)]
    out = consumption([], lambda by, since: rows if by == "principal" else [], datetime.now(UTC))
    assert [i["key"] for i in out["groups"]["people"]["items"]] == ["alice"]
    assert [i["key"] for i in out["groups"]["apps"]["items"]] == ["app:crm"]


def test_usage_breakdown_says_what_each_principal_is_and_counts_stops_with_no_person(
    env: Any,
) -> None:
    from captain.core.models import (
        Channel,
        CoverageClass,
        DecisionType,
        EventType,
        ReasonCode,
        UsageEvent,
    )

    h, c = env
    _register_person(h, "ravi", "ravi@corp.example", "Ravi")
    activity(h)
    _settle_on(h, Channel.API, 200, "ravi")
    # A call stopped because the key was wrong: nobody can be named for it.
    h.core.m.ledger.enqueue(
        UsageEvent(
            trace_id="t-x",
            event_type=EventType.CALL_REFUSED,
            channel=Channel.API,
            coverage=CoverageClass.GOVERNED,
            principal_id=None,
            register_id=None,
            decision=DecisionType.BLOCK,
            reason_code=ReasonCode.AUTH_INVALID,
        )
    )
    h.core.m.ledger.write_pending()
    d = c.get("/admin/v1/usage/breakdown?by=principal&days=7", headers=H()).json()
    rows = {i["key"]: i for i in d["items"]}
    assert (rows["ravi@corp.example"]["type"], rows["ravi@corp.example"]["name"]) == (
        "USER",
        "Ravi",
    )
    assert rows["svc"]["type"] == "APPLICATION"
    assert d["unattributed_refused"] == 1
    # Another grouping has no person to name, so it reports no unattributed stops.
    p = c.get("/admin/v1/usage/breakdown?by=project&days=7", headers=H()).json()
    assert p["unattributed_refused"] == 0 and all("type" not in i for i in p["items"])


def test_overview_ai_calls_are_settled_calls_not_stopped_ones_or_vendor_days(env: Any) -> None:
    from captain.integrations.telemetry.base import ActorMap, import_records

    h, c = env
    activity(h)  # one settled call and one refused call
    before = c.get("/admin/v1/overview?days=7", headers=H()).json()
    assert before["ai_calls"] == 1  # the settled call only
    assert sum(d["ai_calls"] for d in before["daily"]) == 1  # and so is each day's count
    assert before["governed_calls"] > before["ai_calls"]  # it also counts the stopped call
    import_records(h.core, [_vendor_day("claude", "k1#1", "2026-12-01T00:00:00Z")], ActorMap({}))
    h.core.m.ledger.write_pending()
    after = c.get("/admin/v1/overview?days=7", headers=H()).json()
    assert after["ai_calls"] == 1  # a vendor's daily total is not one call


def test_activity_writes_a_persons_name_not_their_id(env: Any) -> None:
    from captain.core.models import Channel

    h, c = env
    _register_person(h, "ravi", "ravi@corp.example", "Ravi")
    _settle_on(h, Channel.API, 200, "ravi")
    h.core.m.ledger.write_pending()
    items = c.get("/admin/v1/events?days=7&kind=calls", headers=H()).json()["items"]
    mine = [i for i in items if i["principal_id"] == "ravi@corp.example"]
    assert mine, items
    assert all("Ravi" in i["headline"] and "ravi@corp.example" not in i["headline"] for i in mine)
    assert all(i["who"] == "Ravi" for i in mine)

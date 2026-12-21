"""Claude Compliance API importer and account-type setting.

Isolated unit tests only: httpx.MockTransport answers in the documented shape; no network, no
credentials, no database. Live validation against a real Compliance Access Key is a separate
step that needs an Enterprise organisation.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any

import httpx
import pytest

from captain.api.gateway_main import claude_hook_config
from captain.integrations.telemetry.base import (
    ActorMap,
    ImportFailure,
    event_id,
    to_event,
)
from captain.integrations.telemetry.claude_account import (
    SUPPORT,
    account_type,
    require,
    supported,
)
from captain.integrations.telemetry.claude_compliance import (
    VENDOR,
    ClaudeComplianceActivities,
    type_fact,
)
from captain.integrations.telemetry.schedule import InMemoryDone, jobs_from_env
from captain.integrations.telemetry.vendor_rollup import from_event

DAY = date(2026, 12, 14)


def user(email: str = "jane@example.com", uid: str = "user_1") -> dict[str, Any]:
    return {"type": "user_actor", "email_address": email, "user_id": uid, "ip_address": "1.2.3.4"}


def act(aid: str, kind: str = "claude_chat_created", actor: Any = None) -> dict[str, Any]:
    return {
        "id": aid,
        "created_at": "2026-12-14T08:00:00Z",
        "type": kind,
        "actor": actor if actor is not None else user(),
        "organization_id": "org_1",
    }


def source(
    pages: list[dict[str, Any]], seen: list[httpx.Request] | None = None
) -> ClaudeComplianceActivities:
    it = iter(pages)

    def handler(req: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(req)
        page = next(it)
        status = page.pop("_status", 200)
        return httpx.Response(status, json=page)

    return ClaudeComplianceActivities("test-key", transport=httpx.MockTransport(handler))


def page(data: list[dict[str, Any]], more: bool = False, last: str | None = None) -> dict[str, Any]:
    ids = [d["id"] for d in data]
    return {
        "data": data,
        "has_more": more,
        "first_id": ids[0] if ids else None,
        "last_id": last if last is not None else (ids[-1] if ids else None),
    }


def test_counts_per_person_and_type_over_pages() -> None:
    seen: list[httpx.Request] = []
    src = source(
        [
            page([act("a1"), act("a2", "claude_file_uploaded")], more=True),
            page([act("a3"), act("b1", actor=user("bob@example.com", "user_2"))]),
        ],
        seen,
    )
    recs = {r.actor: r for r in src.fetch(DAY)}
    assert set(recs) == {"jane@example.com", "bob@example.com"}
    jane = recs["jane@example.com"].facts
    assert jane == {
        "compliance_events": 3,
        "type_claude_chat_created": 2,
        "type_claude_file_uploaded": 1,
    }
    # The second request continues from the first page's last id; one cursor only.
    assert seen[1].url.params["after_id"] == "a2"
    assert "before_id" not in seen[1].url.params


def test_request_shape_follows_the_documented_api() -> None:
    seen: list[httpx.Request] = []
    list(source([page([act("a1")])], seen).fetch(DAY))
    req = seen[0]
    assert req.url.path == "/v1/compliance/activities"
    assert req.headers["x-api-key"] == "test-key"
    assert "authorization" not in req.headers  # the key is not sent as a Bearer token
    assert req.headers["anthropic-version"]
    assert req.url.params["created_at.gte"] == "2026-12-14T00:00:00Z"
    assert req.url.params["created_at.lt"] == "2026-12-15T00:00:00Z"
    assert int(req.url.params["limit"]) <= 5000


def test_only_people_are_recorded_and_no_prompt_text_or_ip() -> None:
    rows = [
        act("a1", actor={"type": "api_actor", "api_key_id": "k1"}),
        act("a2", actor={"type": "admin_api_key_actor", "api_key_id": "k2"}),
        act("a3", actor=None) | {"actor": None},
        act("a4", actor={"type": "user_actor", "email_address": "", "user_id": ""}),
        act("a5"),
    ]
    recs = list(source([page(rows)]).fetch(DAY))
    assert [r.actor for r in recs] == ["jane@example.com"]
    assert "1.2.3.4" not in str(recs[0].facts)


def test_user_id_is_the_identity_when_there_is_no_email() -> None:
    recs = list(source([page([act("a1", actor=user(email="", uid="user_9"))])]).fetch(DAY))
    assert recs[0].actor == "user_9"


def test_an_id_seen_twice_counts_once() -> None:
    src = source([page([act("a1"), act("a2")], more=True), page([act("a2"), act("a3")])])
    (rec,) = list(src.fetch(DAY))
    assert rec.facts["compliance_events"] == 3


def test_no_activity_means_no_record() -> None:
    assert list(source([page([])]).fetch(DAY)) == []


def test_record_is_activity_evidence_only_never_tokens_or_cost() -> None:
    (rec,) = list(source([page([act("a1")])]).fetch(DAY))
    assert rec.vendor == VENDOR and rec.tokens is None and rec.cost_micro is None
    ev = to_event(rec, ActorMap({"jane@example.com": "p-jane"}))
    assert ev.usage is None  # no usage object, so no token or cost line anywhere
    assert ev.principal_id == "p-jane"
    assert ev.occurred_at == datetime(2026, 12, 14, tzinfo=UTC)
    assert ev.details is not None and ev.details["v_compliance_events"] == 1
    # It carries no logical key, so the vendor-usage rollups cannot count it as token usage.
    assert from_event("p-jane", None, ev.details) is None


def test_same_person_day_has_one_stable_id_and_other_days_differ() -> None:
    (a,) = list(source([page([act("a1")])]).fetch(DAY))
    (b,) = list(source([page([act("a9"), act("a8")])]).fetch(DAY))
    assert event_id(a) == event_id(b)  # the ledger ignores the repeat; nothing is added twice
    (c,) = list(source([page([act("a1")])]).fetch(date(2026, 12, 15)))
    assert event_id(c) != event_id(a)


def test_unmapped_person_is_pseudonymised_not_stored_raw() -> None:
    (rec,) = list(source([page([act("a1")])]).fetch(DAY))
    ev = to_event(rec, ActorMap())
    assert ev.principal_id and ev.principal_id.startswith("vendor-unmapped:")
    assert "jane" not in ev.principal_id and "jane" not in str(ev.details)


@pytest.mark.parametrize("status", [401, 403, 429, 500])
def test_http_errors_fail_the_import(status: int) -> None:
    with pytest.raises(ImportFailure, match=str(status)):
        list(source([{"_status": status, "data": []}]).fetch(DAY))


def test_unexpected_body_and_stuck_cursor_fail_cleanly() -> None:
    with pytest.raises(ImportFailure, match="unexpected"):
        list(source([{"nope": 1}]).fetch(DAY))
    stuck = page([act("a1")], more=True, last="a1")
    with pytest.raises(ImportFailure, match="did not advance"):
        list(source([stuck, stuck, stuck]).fetch(DAY))


def test_unreachable_is_a_failure() -> None:
    def boom(_: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down")

    src = ClaudeComplianceActivities("k", transport=httpx.MockTransport(boom))
    with pytest.raises(ImportFailure, match="unreachable"):
        list(src.fetch(DAY))


def test_plain_http_is_refused() -> None:
    with pytest.raises(ValueError, match="https"):
        ClaudeComplianceActivities("k", base_url="http://api.example.com")


def test_type_names_become_safe_fact_names() -> None:
    assert type_fact("Claude Chat/Created") == "type_claude_chat_created"
    assert type_fact("") == "type_unknown"
    assert len(type_fact("x" * 500)) <= 65


# ------------------------------------------------------------- account type


def test_account_type_parsing() -> None:
    assert account_type({}) is None
    assert account_type({"CAPTAIN_CLAUDE_ACCOUNT_TYPE": " Enterprise "}) == "enterprise"
    with pytest.raises(ValueError, match="personal, team, enterprise"):
        account_type({"CAPTAIN_CLAUDE_ACCOUNT_TYPE": "pro"})


def test_unset_account_type_checks_nothing() -> None:
    for kind in SUPPORT:
        require(kind, {})


@pytest.mark.parametrize(
    ("acct", "kind", "ok"),
    [
        ("personal", "code-hook", True),
        ("personal", "inference-hook", False),
        ("personal", "claude-code", False),
        ("personal", "claude-compliance", False),
        ("team", "code-hook", True),
        ("team", "claude-code", True),
        ("team", "inference-hook", False),
        ("team", "claude-enterprise", False),
        ("enterprise", "inference-hook", True),
        ("enterprise", "claude-compliance", True),
        ("enterprise", "claude-work", True),
        ("enterprise", "claude-enterprise", True),
    ],
)
def test_account_type_capabilities(acct: str, kind: str, ok: bool) -> None:
    env = {"CAPTAIN_CLAUDE_ACCOUNT_TYPE": acct}
    if ok:
        require(kind, env)
        assert kind in supported(acct)
    else:
        with pytest.raises(ValueError, match="needs a Claude"):
            require(kind, env)
        assert kind not in supported(acct)


def test_non_claude_sources_are_never_gated() -> None:
    require("copilot", {"CAPTAIN_CLAUDE_ACCOUNT_TYPE": "personal"})


# ------------------------------------------------------- scheduler / gateway


def jobs(env: dict[str, str]) -> tuple[list[Any], list[str]]:
    env = {"CAPTAIN_IMPORTS": '[{"source": "claude-compliance"}]', **env}
    return jobs_from_env(env, core=None, done=InMemoryDone(), notify=lambda *a: None)  # type: ignore[arg-type]


def test_scheduler_builds_the_compliance_job_from_its_own_key() -> None:
    built, errors = jobs({"ANTHROPIC_COMPLIANCE_KEY": "k"})
    assert errors == [] and [j.name for j in built] == ["claude-compliance"]


def test_scheduler_needs_the_compliance_key_not_another_claude_key() -> None:
    _, errors = jobs({"ANTHROPIC_ANALYTICS_KEY": "k", "ANTHROPIC_ADMIN_KEY": "k"})
    assert len(errors) == 1 and "ANTHROPIC_COMPLIANCE_KEY" in errors[0]


def test_scheduler_refuses_a_source_the_account_type_cannot_supply() -> None:
    _, errors = jobs({"ANTHROPIC_COMPLIANCE_KEY": "k", "CAPTAIN_CLAUDE_ACCOUNT_TYPE": "team"})
    assert len(errors) == 1 and "Enterprise account" in errors[0]


def test_hook_secret_on_a_non_enterprise_account_is_refused_at_start() -> None:
    secret = {"CAPTAIN_CLAUDE_HOOK_SECRET": "whsec_dGVzdA=="}
    assert claude_hook_config(secret) is not None  # unset type: unchanged behaviour
    assert claude_hook_config({**secret, "CAPTAIN_CLAUDE_ACCOUNT_TYPE": "enterprise"}) is not None
    with pytest.raises(ValueError, match="Enterprise"):
        claude_hook_config({**secret, "CAPTAIN_CLAUDE_ACCOUNT_TYPE": "personal"})
    assert claude_hook_config({"CAPTAIN_CLAUDE_ACCOUNT_TYPE": "personal"}) is None

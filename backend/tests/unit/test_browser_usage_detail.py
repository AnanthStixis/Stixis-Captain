"""browser_usage_detail: every browser request lands in exactly one row, on every dimension.

The browser extension records counts only: prompts, allowed, blocked and submitted. It has no
token, model or cost figure, so there is none to add up and none to leave blank."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest

from captain.api.admin_queries import (
    browser_usage_by_dimension,
    browser_usage_detail,
    browser_usage_total,
)

DIMS = ("principal", "project", "app", "cost_centre", "team")
SUMS = ("prompts", "allowed", "blocked", "submitted")
GONE = {"input_tokens_est", "output_tokens_est", "cost_est_micros", "total_tokens_est",
        "model", "models", "model_unknown"}  # fmt: skip
T0 = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
_clock = iter(range(100_000))  # every event is a second later, so request order is fixed


def _ev(etype: str, rid: str, who: str, platform: str, **details: Any) -> Any:
    return SimpleNamespace(
        event_type=etype,
        recorded_at=T0 + timedelta(seconds=next(_clock)),
        body={"channel": "BROWSER", "principal_id": who, "request_id": rid,
              "details": {"platform": platform, **details}},
    )  # fmt: skip


def decide(rid: str, who: str, platform: str, passed: bool = True) -> Any:
    return _ev("call.allowed" if passed else "call.refused", rid, who, platform)


def sent(rid: str, who: str, platform: str, attribution: str | None = None) -> Any:
    d: dict[str, Any] = {"basis": "submitted"}
    if attribution:
        d["attribution"] = attribution
    return _ev("usage.settled", rid, who, platform, **d)


def scenario() -> list[Any]:
    a, b = "emp-a", "emp-b"
    scopes_a = "org:o,team:t1,project:p1,app:app-a,principal:emp-a"
    return [
        decide("r1", a, "chatgpt"), sent("r1", a, "chatgpt", scopes_a),
        decide("r2", a, "chatgpt"), sent("r2", a, "chatgpt", scopes_a),
        decide("r3", a, "gemini"), sent("r3", a, "gemini", scopes_a),
        decide("r3", a, "gemini"), sent("r3", a, "gemini", scopes_a),   # duplicate: counted once
        decide("r4", b, "chatgpt", passed=False),                  # blocked: no usage report
        decide("r5", b, "chatgpt"), sent("r5", b, "chatgpt"),      # report without attribution
        decide("r6", b, "chatgpt"), sent("r6", b, "chatgpt", "org:o,team:t2,principal:emp-b"),
    ]  # fmt: skip


def totals(rows: list[dict[str, Any]]) -> dict[str, int]:
    return {k: sum(r[k] or 0 for r in rows) for k in SUMS}


def rows_of(by: str) -> dict[tuple[Any, str], dict[str, Any]]:
    return {(r["key"], r["platform"]): r for r in browser_usage_detail(scenario(), by)}


def test_the_totals_are_what_the_scenario_says() -> None:
    t = browser_usage_total(scenario())
    assert (t["prompts"], t["allowed"], t["blocked"], t["submitted"]) == (6, 5, 1, 5)
    assert not GONE & set(t)


@pytest.mark.parametrize("by", DIMS)
def test_every_dimension_adds_up_to_the_same_totals(by: str) -> None:
    rows = browser_usage_detail(scenario(), by)
    expect = browser_usage_total(scenario())
    assert totals(rows) == {k: expect[k] for k in SUMS}
    assert all(r["allowed"] + r["blocked"] == r["prompts"] for r in rows)
    assert all(r["module"] == "browser" and not GONE & set(r) for r in rows)


def test_there_are_no_model_rows_because_the_extension_never_learns_the_model() -> None:
    assert browser_usage_detail(scenario(), "model") == []
    assert browser_usage_by_dimension(scenario(), "model") == []


def test_team_rows_keep_missing_attribution_apart() -> None:
    rows = rows_of("team")
    assert set(rows) == {("t1", "chatgpt"), ("t1", "gemini"), (None, "chatgpt"),
                         ("t2", "chatgpt")}  # fmt: skip
    r = rows[("t1", "chatgpt")]
    assert (r["prompts"], r["allowed"], r["blocked"], r["submitted"]) == (2, 2, 0, 2)
    r = rows[("t1", "gemini")]  # sent twice for one request: one prompt
    assert (r["prompts"], r["submitted"]) == (1, 1)
    r = rows[(None, "chatgpt")]  # the blocked prompt and the report with no attribution
    assert (r["prompts"], r["allowed"], r["blocked"], r["submitted"]) == (2, 1, 1, 1)
    r = rows[("t2", "chatgpt")]
    assert (r["prompts"], r["allowed"], r["blocked"], r["submitted"]) == (1, 1, 0, 1)


def test_person_rows_match_the_existing_person_view() -> None:
    rows = rows_of("principal")
    assert set(rows) == {("emp-a", "chatgpt"), ("emp-a", "gemini"), ("emp-b", "chatgpt")}
    detail = browser_usage_detail(scenario(), "principal")
    for old in browser_usage_by_dimension(scenario(), "principal"):
        mine = totals([r for r in detail if r["key"] == old["key"]])
        for k in SUMS:
            assert mine[k] == (old[k] or 0), (old["key"], k)


def test_two_employees_on_one_vendor_account_stay_separate() -> None:
    entries = scenario()  # emp-a and emp-b both use chatgpt, as if on one company login
    rows = browser_usage_detail(entries, "principal")
    a = totals([r for r in rows if r["key"] == "emp-a" and r["platform"] == "chatgpt"])
    b = totals([r for r in rows if r["key"] == "emp-b" and r["platform"] == "chatgpt"])
    assert (a["prompts"], b["prompts"]) == (2, 3)
    shared_login = SimpleNamespace(  # a vendor-side record for that one login
        event_type="call.observed", recorded_at=T0,
        body={"channel": "BROWSER", "principal_id": "vendor-unmapped:abc123",
              "request_id": "obs-1", "details": {"vendor": "openai", "platform": "chatgpt"}},
    )  # fmt: skip
    assert browser_usage_detail(entries + [shared_login], "principal") == rows  # never attributed

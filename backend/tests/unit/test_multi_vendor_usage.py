"""The same employees use more than one vendor's enterprise AI (for example Claude and ChatGPT).

These tests use a SYNTHETIC second vendor. It is NOT the ChatGPT Enterprise API format: no ChatGPT
importer exists yet and its fields are unconfirmed. They only check what the shared layer must
guarantee for ANY vendor: one person stays one person, vendors are never mixed or double
counted, and a figure the vendor did not give is never turned into a zero.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from types import SimpleNamespace
from typing import Any

from captain.api.admin_queries import usage_from_entries
from captain.api.vendor_usage import vendor_usage_from_entries
from captain.core.models import TokenUsage
from captain.integrations.telemetry.base import ActorMap, ObservedRecord, event_id, to_event

DAY = date(2026, 11, 3)
NOW = datetime(2026, 11, 20, 12, tzinfo=UTC)
PEOPLE = ActorMap({"jane@acme.com": "emp-1"})


def claude_record(**kw: Any) -> ObservedRecord:
    """Shaped like what the Claude Enterprise importer produces (the facts the Usage page reads)."""
    facts = {
        "total_tokens": 6000,
        "tokens_reported": True,
        "cost_reported": True,
        "logical_key": f"{DAY}|user_1|claude-opus-5-5|chat",
        "data_refreshed_at": "2026-11-10T00:00:00Z",
    }
    base: dict[str, Any] = {
        "vendor": "anthropic_claude_enterprise",
        "source_id": "claude-1",
        "day": DAY,
        "actor": "Jane@Acme.com",
        "model": "claude-opus-5-5",
        "tokens": TokenUsage(input_tokens=1500, output_tokens=500),
        "cost_micro": 412_800_000,
        "facts": facts,
    }
    return ObservedRecord(**{**base, **kw})


def other_vendor_record(**kw: Any) -> ObservedRecord:
    """A SYNTHETIC second vendor. Not the ChatGPT API format."""
    base: dict[str, Any] = {
        "vendor": "synthetic_second_vendor",
        "source_id": "other-1",
        "day": DAY,
        "actor": "jane@acme.com",
        "model": "other-model",
        "tokens": TokenUsage(input_tokens=900, output_tokens=300),
        "cost_micro": 9_000_000,
    }
    return ObservedRecord(**{**base, **kw})


def as_entry(rec: ObservedRecord, people: ActorMap = PEOPLE) -> SimpleNamespace:
    ev = to_event(rec, people)
    body = ev.model_dump(mode="json")
    return SimpleNamespace(event_type=ev.event_type.value, body=body)


def vendor_view_entry(principal: str, source: str, model: str) -> SimpleNamespace:
    d = {
        "period": str(DAY),
        "v_source": source,
        "v_logical_key": f"{DAY}|{principal}|{model}",
        "v_data_refreshed_at": "2026-11-10T00:00:00Z",
        "v_tokens_reported": True,
        "v_cost_reported": True,
        "v_uncached_input_tokens": 1000,
        "v_cache_creation_5m_tokens": 0,
        "v_cache_creation_1h_tokens": 0,
        "v_cache_read_tokens": 0,
        "v_output_tokens": 500,
        "v_total_tokens": 1500,
        "v_cost_micro": 100_000_000,
    }
    return SimpleNamespace(
        event_type="call.observed",
        body={"coverage": "OBSERVED", "principal_id": principal, "model": model, "details": d},
    )


def test_one_person_using_two_vendors_stays_one_person_with_separate_records() -> None:
    a = to_event(claude_record(), PEOPLE)
    b = to_event(other_vendor_record(), PEOPLE)
    assert a.principal_id == b.principal_id == "emp-1"  # mapped once, case-insensitively
    assert a.details and b.details
    assert a.details["vendor"] != b.details["vendor"]  # the source stays identifiable
    assert event_id(claude_record()) != event_id(other_vendor_record(source_id="claude-1"))


def test_vendor_usage_never_enters_governed_usage_or_spend() -> None:
    governed = SimpleNamespace(
        event_type="usage.settled",
        body={
            "principal_id": "emp-1",
            "details": {"scopes": "principal:emp-1"},
            "usage": {"cost": 2_000, "usage": {"input_tokens": 10, "output_tokens": 5}},
        },
    )
    entries = [governed, as_entry(claude_record()), as_entry(other_vendor_record())]
    assert usage_from_entries(entries, "principal") == [("emp-1", 1, 10, 5, 2_000, 2_000, 0)]


def test_a_vendor_that_reports_no_tokens_or_cost_gets_no_invented_usage() -> None:
    credits_only = other_vendor_record(tokens=None, cost_micro=None, facts={"credits_used": 12})
    ev = to_event(credits_only, PEOPLE)
    assert ev.usage is None  # nothing to total, nothing to price: not a zero
    assert ev.details and ev.details["v_credits_used"] == 12  # but what they did say is kept


def test_a_second_vendor_is_never_added_into_the_claude_figures() -> None:
    claude = vendor_view_entry("emp-1", "claude_enterprise_analytics", "claude-opus-5-5")
    other = vendor_view_entry("emp-1", "synthetic_second_vendor", "other-model")
    alone = vendor_usage_from_entries([claude], now=NOW, days=30, period="all")["items"]
    both = vendor_usage_from_entries([claude, other], now=NOW, days=30, period="all")["items"]
    claude_only = [i for i in both if i["provider"] == "Claude Enterprise"]
    assert claude_only == alone  # the other vendor changes nothing in Claude's numbers


def test_a_second_vendors_usage_is_shown_on_the_usage_page_under_its_own_name() -> None:
    claude = vendor_view_entry("emp-1", "claude_enterprise_analytics", "claude-opus-5-5")
    other = vendor_view_entry("emp-1", "synthetic_second_vendor", "other-model")
    out = vendor_usage_from_entries([claude, other], now=NOW, days=30, period="all")
    got = {(i["key"], i["provider"]): i["total_tokens"] for i in out["items"]}
    assert got == {("emp-1", "Claude Enterprise"): 1500, ("emp-1", "synthetic_second_vendor"): 1500}
    assert out["source"] == "Claude Enterprise Analytics API · synthetic_second_vendor analytics"


def test_the_same_model_name_from_two_vendors_is_never_merged() -> None:
    a = vendor_view_entry("emp-1", "claude_enterprise_analytics", "shared-model")
    b = vendor_view_entry("emp-1", "synthetic_second_vendor", "shared-model")
    items = vendor_usage_from_entries([a, b], now=NOW, days=30, period="all")["items"]
    assert len(items) == 2 and all(i["total_tokens"] == 1500 for i in items)


def test_records_without_the_vendor_usage_facts_are_not_on_the_usage_page() -> None:
    plain = as_entry(other_vendor_record())  # a Copilot-style importer: no logical key
    assert vendor_usage_from_entries([plain], now=NOW, days=30, period="all")["items"] == []

"""Cross-integration regression tests for the shared vendor-usage layer: one revision rule,
one canonical token contract, one cost-unavailable rule, and call counts that are not
inflated by a vendor's daily totals."""

from __future__ import annotations

from datetime import UTC, date, datetime
from types import SimpleNamespace
from typing import Any

from captain.api.admin_queries import coverage_from_entries
from captain.core.usage.reports import cost_unavailable
from captain.integrations.telemetry.base import vendor_tokens
from captain.integrations.telemetry.vendor_rollup import (
    VendorDay,
    canonical_tokens,
    latest_revisions,
    newest_per_key,
    newest_revisions,
)


def entry(seq: int, details: dict[str, Any], **body: Any) -> Any:
    return SimpleNamespace(
        event_type=body.pop("event_type", "call.observed"),
        partition="p",
        seq=seq,
        recorded_at=datetime(2026, 12, 1, 0, 0, seq, tzinfo=UTC),
        body={"coverage": "OBSERVED", "channel": "IDE", "principal_id": "alice", **body,
              "details": details},
    )  # fmt: skip


def day(key: str, refreshed: str, vendor: str = "v") -> VendorDay:
    return VendorDay(
        logical_key=key, day=date(2026, 12, 1), principal="a", model="m", refreshed_at=refreshed,
        tokens_reported=True, cost_reported=True, input_tokens=1, output_tokens=1,
        cache_read_tokens=0, cache_creation_tokens=0, total_tokens=2, cost_micro=1,
        actor_type=None, vendor=vendor,
    )  # fmt: skip


# ---- finding 4: one revision rule -------------------------------------------------------


def test_equal_refresh_time_keeps_exactly_one_revision_the_later_entry():
    a = entry(1, {"vendor": "v", "v_logical_key": "k", "v_data_refreshed_at": "T"})
    b = entry(2, {"vendor": "v", "v_logical_key": "k", "v_data_refreshed_at": "T"})
    assert newest_revisions([a, b]) == [b]
    assert newest_revisions([b, a]) == [b]  # the answer does not depend on read order


def test_a_newer_refresh_wins_and_other_events_pass_through():
    old = entry(2, {"vendor": "v", "v_logical_key": "k", "v_data_refreshed_at": "T1"})
    new = entry(1, {"vendor": "v", "v_logical_key": "k", "v_data_refreshed_at": "T2"})
    plain = entry(3, {"vendor": "cursor"})  # no logical key: never filtered
    assert newest_revisions([old, new, plain]) == [new, plain]


def test_the_same_logical_key_from_two_vendors_is_not_merged():
    a = entry(1, {"vendor": "claude", "v_logical_key": "k", "v_data_refreshed_at": "T"})
    b = entry(2, {"vendor": "chatgpt", "v_logical_key": "k", "v_data_refreshed_at": "T"})
    assert newest_revisions([a, b]) == [a, b]
    assert len(latest_revisions([day("k", "T", "claude"), day("k", "T", "chatgpt")])) == 2


def test_rollup_and_observed_share_the_rule_on_ties():
    rows = [day("k", "T"), day("k", "T")]
    assert len(latest_revisions(rows)) == 1
    assert newest_per_key([1, 2, 3], lambda _x: "k", lambda _x: 0) == [3]


# ---- finding 2: one canonical token contract ---------------------------------------------


def test_canonical_tokens_include_cache_once_and_match_the_vendor_total():
    t = vendor_tokens(
        uncached=1000, cache_read=4000, output=500, cache_write=500, provider_total=6000
    )
    assert t is not None
    assert t.input_tokens == 5500 and t.cached_input_tokens == 4000 and t.cache_write_tokens == 500
    assert t.total_tokens == t.provider_total_tokens == 6000


def test_missing_cache_count_does_not_pretend_input_is_known():
    t = vendor_tokens(uncached=1000, cache_read=None, output=5)
    assert t is not None and t.input_tokens == 0
    assert t.basis["input_tokens"].value == "UNAVAILABLE"
    assert vendor_tokens(uncached=None, cache_read=None, output=None) is None


def test_old_and_new_events_read_the_same_tokens_without_rewriting_the_ledger():
    facts = {
        "v_uncached_input_tokens": 1000, "v_cache_creation_5m_tokens": 200,
        "v_cache_creation_1h_tokens": 300, "v_cache_read_tokens": 4000, "v_output_tokens": 500,
        "v_total_tokens": 6000, "v_tokens_reported": True, "v_cost_reported": True,
    }  # fmt: skip
    from captain.integrations.telemetry.vendor_rollup import from_event

    row = from_event("a", "m", {"v_logical_key": "k", "period": "2026-12-01", **facts})
    assert row is not None and canonical_tokens(row) == (5500, 500)


# ---- finding 3: cost semantics -------------------------------------------------------------


def test_cost_unavailable_distinguishes_reported_zero_from_not_reported():
    reported_zero = {
        "usage": {"cost": 0, "cost_basis": "CALCULATED"},
        "details": {"v_cost_reported": True},
    }
    not_reported = {
        "usage": {"cost": 0, "cost_basis": "UNAVAILABLE"},
        "details": {"v_cost_reported": False},
    }
    historic = {
        "usage": {"cost": 0, "source": "PROVIDER_REPORTED"},
        "details": {"v_cost_reported": False},
    }
    assert not cost_unavailable(reported_zero)
    assert cost_unavailable(not_reported) and cost_unavailable(historic)
    assert cost_unavailable({"details": {}})  # no usage at all (discovery, desktop)
    assert not cost_unavailable(
        {"usage": {"cost": 5, "source": "ESTIMATED"}}
    )  # governed: unchanged


# ---- finding 1: vendor daily totals are not calls -----------------------------------------


def test_coverage_ignores_vendor_aggregates_but_counts_every_other_integration():
    types = {"call.observed", "call.allowed"}
    entries = [
        entry(1, {"vendor": "anthropic_claude_enterprise", "v_logical_key": "k"}),
        entry(2, {"vendor": "github_copilot"}),  # Copilot importer: unchanged
        entry(3, {}, channel="HOOK"),
        entry(4, {}, event_type="call.allowed", coverage="GOVERNED", channel="API"),
    ]
    rows = coverage_from_entries(entries, types, set())
    assert sorted((c, ch, n) for c, ch, _p, n in rows) == [
        ("GOVERNED", "API", 1),
        ("OBSERVED", "HOOK", 1),
        ("OBSERVED", "IDE", 1),
    ]

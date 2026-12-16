"""The Usage page's vendor-reported view: newest revision only, Monday weeks, Not Available."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

from captain.api.vendor_usage import vendor_usage_from_entries

NOW = datetime(2026, 11, 20, 12, tzinfo=UTC)


def entry(
    day,
    who="p1",
    model="claude-opus-5-5",
    *,
    tokens=6000,
    cost=412_800_000,
    refreshed="2026-11-10T00:00:00Z",
    key=None,
    coverage="OBSERVED",
    source="claude_enterprise_analytics",
    actor_type=None,
):
    d = {
        "period": day,
        "v_source": source,
        "v_logical_key": key or f"{day}|{who}|{model}",
        "v_data_refreshed_at": refreshed,
        "v_tokens_reported": tokens is not None,
        "v_cost_reported": cost is not None,
        "v_uncached_input_tokens": 1000 if tokens is not None else None,
        "v_cache_creation_5m_tokens": 200,
        "v_cache_creation_1h_tokens": 300,
        "v_cache_read_tokens": 4000,
        "v_output_tokens": 500,
        "v_total_tokens": tokens,
        "v_cost_micro": cost,
        "v_actor_type": actor_type,
    }
    return SimpleNamespace(
        event_type="call.observed",
        body={"coverage": coverage, "principal_id": who, "model": model, "details": d},
    )


def run(entries, **kw):
    kw.setdefault("days", 30)
    return vendor_usage_from_entries(entries, now=NOW, **kw)


def test_per_employee_daily_figures_with_cache_tokens_in_the_vendor_total():
    out = run([entry("2026-11-03"), entry("2026-11-03", who="p2", tokens=100, cost=5_000_000)])
    assert out["module"] == "vendor" and out["source"].startswith("Claude Enterprise")
    by = {i["key"]: i for i in out["items"]}
    assert by["p1"]["total_tokens"] == 6000 and by["p1"]["cost_micros"] == 412_800_000
    assert by["p2"]["total_tokens"] == 100 and out["week_starts_on"] == "monday"


def test_a_revised_day_counts_once_and_the_newest_revision_wins():
    old = entry("2026-11-03", tokens=6000, cost=400_000_000, refreshed="2026-11-04T00:00:00Z")
    new = entry("2026-11-03", tokens=7000, cost=450_000_000, refreshed="2026-11-09T00:00:00Z")
    for order in ([old, new], [new, old]):
        [row] = run(order)["items"]
        assert (
            row["total_tokens"] == 7000 and row["cost_micros"] == 450_000_000 and row["rows"] == 1
        )


def test_weeks_start_on_monday_and_months_on_the_first():
    es = [entry("2026-11-02"), entry("2026-11-08", model="m2"), entry("2026-11-09", model="m3")]
    weeks = {i["period_start"] for i in run(es, period="week")["items"]}
    assert weeks == {"2026-11-02", "2026-11-09"}  # Mon 2 Nov..Sun 8 Nov, then Mon 9 Nov
    assert {i["period_start"] for i in run(es, period="month")["items"]} == {"2026-11-01"}


def test_groups_by_model():
    es = [
        entry("2026-11-03", who="p1", model="m1"),
        entry("2026-11-03", who="p2", model="m1"),
        entry("2026-11-03", who="p1", model="m2"),
    ]
    items = {i["key"]: i for i in run(es, group="model")["items"]}
    assert items["m1"]["total_tokens"] == 12000 and items["m2"]["total_tokens"] == 6000


def test_missing_figures_are_none_not_zero_and_partial_is_flagged():
    out = run(
        [entry("2026-11-03", who="p1", cost=None), entry("2026-11-03", who="p2", tokens=None)]
    )
    by = {i["key"]: i for i in out["items"]}
    assert by["p1"]["cost_micros"] is None and by["p1"]["total_tokens"] == 6000
    assert by["p2"]["total_tokens"] is None and by["p2"]["cost_micros"] == 412_800_000
    # one employee and model over a month: one day reported no cost, so the total is partial
    month = run(
        [entry("2026-11-03", cost=None), entry("2026-11-04", cost=100_000_000)], period="month"
    )["items"]
    assert len(month) == 1
    assert month[0]["cost_micros"] == 100_000_000 and month[0]["cost_partial"] is True


def test_each_row_has_provider_model_and_the_token_breakdown():
    [row] = run([entry("2026-11-03")])["items"]
    assert row["provider"] == "Claude Enterprise" and row["key"] == "p1"
    assert row["model"] == "claude-opus-5-5"
    # input = uncached 1000 + cache creation 200 + 300; cache creation is shown on its own too
    assert row["input_tokens"] == 1500 and row["cache_creation_tokens"] == 500
    assert row["cache_read_tokens"] == 4000 and row["output_tokens"] == 500
    assert row["total_tokens"] == 6000  # the vendor's own total, nothing added on top


def test_one_employee_with_two_models_gets_one_row_per_model():
    es = [entry("2026-11-03"), entry("2026-11-03", model="claude-sonnet-5-5")]
    rows = run(es)["items"]
    assert sorted(r["model"] for r in rows) == ["claude-opus-5-5", "claude-sonnet-5-5"]


def test_when_tokens_were_not_reported_no_token_column_shows_zero():
    [row] = run([entry("2026-11-03", tokens=None)])["items"]
    for f in ("input_tokens", "output_tokens", "cache_read_tokens", "cache_creation_tokens"):
        assert row[f] is None, f
    assert row["total_tokens"] is None and row["cost_micros"] == 412_800_000


def test_a_week_starts_on_monday_and_groups_the_days_of_that_week():
    es = [entry("2026-11-02"), entry("2026-11-08"), entry("2026-11-09")]  # Mon, Sun, next Mon
    weeks = {r["period_start"]: r["total_tokens"] for r in run(es, period="week")["items"]}
    assert weeks == {"2026-11-02": 12000, "2026-11-09": 6000}


def test_only_vendor_usage_observed_events_in_the_period_are_used():
    copilot_style = entry("2026-11-03", who="p9", source="github_copilot")
    del copilot_style.body["details"]["v_logical_key"]  # that importer records no usage facts
    es = [
        entry("2026-11-03"),
        copilot_style,
        entry("2026-11-03", who="p8", coverage="GOVERNED"),
        entry("2026-09-01", who="p7"),
    ]
    keys = {i["key"] for i in run(es)["items"]}
    assert keys == {"p1"}  # not Copilot, not governed calls, not outside the period


def test_a_malformed_event_never_breaks_the_page():
    bad = entry("not-a-date")
    other = SimpleNamespace(event_type="usage.settled", body=None)
    out = run([bad, other, entry("2026-11-03")])
    assert len(out["items"]) == 1


def test_empty_when_nothing_was_imported():
    out = run([])
    assert out["items"] == [] and out["data_refreshed_at"] is None


def test_the_whole_window_is_one_total_per_employee_and_model_across_days_and_products():
    out = run(
        [
            entry("2026-11-03", key="2026-11-03|p1|claude-opus-5-5|chat"),
            entry(
                "2026-11-03",
                key="2026-11-03|p1|claude-opus-5-5|claude_code",
                tokens=1000,
                cost=1_000_000,
            ),
            entry("2026-11-04", key="2026-11-04|p1|claude-opus-5-5|chat"),
        ],
        period="all",
    )
    [row] = out["items"]
    assert row["period_start"] is None and row["key"] == "p1"
    assert row["total_tokens"] == 6000 + 1000 + 6000  # three different keys all count once
    assert row["cost_micros"] == 412_800_000 * 2 + 1_000_000


def test_an_unreported_figure_stays_none_over_the_whole_window():
    out = run([entry("2026-11-03", tokens=None, cost=None)], period="all")
    [row] = out["items"]
    assert row["total_tokens"] is None and row["cost_micros"] is None


def test_the_vendor_actor_type_is_passed_through_so_a_service_account_is_not_called_a_user():
    items = run(
        [
            entry("2026-11-10", who="vendor-unmapped:aaa", actor_type="service_account_actor"),
            entry("2026-11-10", who="vendor-unmapped:bbb", actor_type="user_actor"),
            entry("2026-11-10", who="vendor-unmapped:ccc"),
        ],
        period="all",
    )["items"]
    kinds = {i["key"]: i["actor_type"] for i in items}
    assert kinds == {
        "vendor-unmapped:aaa": "service_account_actor",
        "vendor-unmapped:bbb": "user_actor",
        "vendor-unmapped:ccc": None,
    }

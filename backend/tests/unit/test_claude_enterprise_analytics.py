"""Claude Enterprise Analytics importer: mock responses shaped like the official examples.

No network and no credentials: httpx.MockTransport answers. Live validation against a real
Analytics key is a separate step.
"""

from __future__ import annotations

from datetime import date
from typing import Any

import httpx
import pytest

from captain.integrations.telemetry.base import ImportFailure, event_id
from captain.integrations.telemetry.claude_analytics import ClaudeEnterpriseAnalytics
from captain.integrations.telemetry.vendor_rollup import (
    from_event,
    latest_revisions,
    period_start,
    rollup,
)

DAY = date(2026, 11, 3)
MARK = "2026-11-04T06:00:00Z"  # watermark after the end of DAY


def actor(uid: str = "user_A", email: str | None = "jane@example.com") -> dict[str, Any]:
    return {
        "deleted": False,
        "email_address": email,
        "name": "Jane",
        "type": "user_actor",
        "user_id": uid,
    }


def urow(
    uid="user_A",
    model="claude-opus-5-5",
    *,
    unc=1000,
    c5=200,
    c1=300,
    cr=4000,
    out=500,
    total=None,
    email="jane@example.com",
    day=DAY,
    product="chat",
):
    return {
        "starting_at": f"{day}T00:00:00Z",
        "ending_at": f"{day.replace(day=day.day + 1)}T00:00:00Z",
        "group": {
            "actor": actor(uid, email),
            "actor_type": "user_actor",
            "model": model,
            "product": product,
        },
        "usage": {
            "uncached_input_tokens": unc,
            "cache_creation": {"ephemeral_5m_input_tokens": c5, "ephemeral_1h_input_tokens": c1},
            "cache_read_input_tokens": cr,
            "output_tokens": out,
            "total_tokens": unc + c5 + c1 + cr + out if total is None else total,
            "requests": 12,
            "server_tool_use": {"web_search_requests": 2},
        },
    }


def crow(
    uid="user_A",
    model="claude-opus-5-5",
    amount="41280.000000",
    list_amount="51600.000000",
    day=DAY,
    email="jane@example.com",
    product="chat",
):
    return {
        "starting_at": f"{day}T00:00:00Z",
        "ending_at": f"{day.replace(day=day.day + 1)}T00:00:00Z",
        "group": {
            "actor": actor(uid, email),
            "actor_type": "user_actor",
            "model": model,
            "product": product,
        },
        "cost": {"amount": amount, "currency": "USD", "list_amount": list_amount, "requests": 12},
    }


class Api:
    """Scripted Analytics API. Records every request."""

    def __init__(self, usage=None, cost=None, mark=MARK, pages=None):
        self.usage, self.cost, self.mark = usage or [], cost or [], mark
        self.pages = pages  # {"usage": [[rows], [rows]], ...} to force pagination
        self.requests: list[httpx.Request] = []
        self.fail: list[int] = []  # statuses to answer first

    def __call__(self, req: httpx.Request) -> httpx.Response:
        self.requests.append(req)
        if self.fail:
            return httpx.Response(self.fail.pop(0), headers={"retry-after": "0"}, json={})
        kind = "usage" if req.url.path.endswith("/usage") else "cost"
        if self.pages and kind in self.pages:
            idx = int(req.url.params.get("page", "0"))
            pages = self.pages[kind]
            more = idx + 1 < len(pages)
            return httpx.Response(
                200,
                json={
                    "data": pages[idx],
                    "data_refreshed_at": self.mark,
                    "has_more": more,
                    "next_page": str(idx + 1) if more else None,
                },
            )
        rows = self.usage if kind == "usage" else self.cost
        return httpx.Response(
            200,
            json={
                "data": rows,
                "data_refreshed_at": self.mark,
                "has_more": False,
                "next_page": None,
            },
        )


def importer(api: Api, **kw: Any) -> ClaudeEnterpriseAnalytics:
    return ClaudeEnterpriseAnalytics(
        "analytics-key-for-tests", transport=httpx.MockTransport(api), sleep=lambda s: None, **kw
    )


def fetch(api: Api, day: date = DAY, **kw: Any):
    return list(importer(api, **kw).fetch(day))


# ------------------------------------------------------------------ mapping


def test_tokens_cost_and_cache_creation_are_mapped_and_not_double_counted():
    [r] = fetch(Api([urow()], [crow()]))
    assert r.vendor == "anthropic_claude_enterprise" and r.actor == "jane@example.com"
    assert r.model == "claude-opus-5-5"
    # canonical TokenUsage: input is ALL prompt tokens (uncached 1000 + cache creation 500 +
    # cache reads 4000); reads and creation are subsets of it, never added on top
    assert r.tokens.input_tokens == 1000 + 200 + 300 + 4000
    assert r.tokens.cached_input_tokens == 4000
    assert r.tokens.cache_write_tokens == 200 + 300
    assert r.tokens.output_tokens == 500
    assert r.tokens.total_tokens == 6000 == r.tokens.provider_total_tokens
    # the vendor's total is kept as the total (nothing is added on top of it)
    assert r.facts["total_tokens"] == 1000 + 200 + 300 + 4000 + 500 == 6000
    assert r.facts["tokens_consistent"] is True
    assert r.facts["cache_creation_5m_tokens"] == 200 and r.facts["cache_creation_1h_tokens"] == 300
    # 41280 cents = $412.80 = 412,800,000 millionths; list price kept separately
    assert r.cost_micro == 412_800_000 and r.facts["list_cost_micro"] == 516_000_000
    assert r.facts["tokens_reported"] is True and r.facts["cost_reported"] is True


def test_an_inconsistent_vendor_total_is_flagged_not_hidden():
    [r] = fetch(Api([urow(total=9999)], [crow()]))
    assert r.facts["total_tokens"] == 9999 and r.facts["tokens_consistent"] is False


def test_missing_cost_is_not_zero_and_missing_tokens_is_not_zero():
    [only_tokens] = fetch(Api([urow()], []))
    assert only_tokens.cost_micro is None and only_tokens.facts["cost_reported"] is False
    assert only_tokens.facts["cost_micro"] is None and only_tokens.tokens is not None
    [only_cost] = fetch(Api([], [crow()]))
    assert only_cost.tokens is None and only_cost.facts["tokens_reported"] is False
    assert "total_tokens" not in only_cost.facts  # no usage row: no token figure at all
    assert only_cost.cost_micro == 412_800_000


def test_a_non_usd_or_garbage_amount_is_not_reported():
    bad = crow()
    bad["cost"]["currency"] = "EUR"
    assert fetch(Api([urow()], [bad]))[0].cost_micro is None
    junk = crow(amount="not-a-number")
    assert fetch(Api([urow()], [junk]))[0].cost_micro is None


def test_one_record_per_user_day_model_and_users_and_models_stay_separate():
    api = Api(
        [
            urow("user_A", "claude-opus-5-5"),
            urow("user_A", "claude-sonnet-5-5"),
            urow("user_B", "claude-opus-5-5", email="bo@example.com"),
        ],
        [
            crow("user_A", "claude-opus-5-5"),
            crow("user_B", "claude-opus-5-5", email="bo@example.com"),
        ],
    )
    recs = fetch(api)
    assert len(recs) == 3
    assert {r.facts["logical_key"] for r in recs} == {
        "2026-11-03|user_A|claude-opus-5-5|chat",
        "2026-11-03|user_A|claude-sonnet-5-5|chat",
        "2026-11-03|user_B|claude-opus-5-5|chat",
    }
    sonnet = next(r for r in recs if r.model == "claude-sonnet-5-5")
    assert sonnet.cost_micro is None  # no cost row for it: Not Available, not 0


def test_a_repeated_key_replaces_it_never_adds():
    [r] = fetch(
        Api([urow(unc=100, c5=0, c1=0, cr=0, out=0), urow(unc=100, c5=0, c1=0, cr=0, out=0)], [])
    )
    assert r.facts["total_tokens"] == 100


def test_a_bucket_from_another_day_is_ignored():
    other = urow(day=date(2026, 11, 2))
    assert fetch(Api([other], [])) == []


def test_a_user_without_an_email_still_gets_an_identity():
    [r] = fetch(Api([urow(email=None)], []))
    assert r.actor == "user_A"


# ---------------------------------------------------------------- request shape


def test_the_documented_auth_header_is_sent_alone_with_the_beta_and_version():
    api = Api([urow()], [crow()])
    fetch(api)
    assert len(api.requests) == 2
    for req in api.requests:
        assert req.headers["x-api-key"] == "analytics-key-for-tests"
        assert "authorization" not in req.headers  # one documented method, not both
        assert req.headers["anthropic-beta"] == "analytics-usage-cost-2026-08-24"
        assert req.headers["anthropic-version"] == "2026-10-21"
        assert req.url.host == "api.anthropic.com"
    assert {r.url.path for r in api.requests} == {
        "/v1/organizations/analytics/usage",
        "/v1/organizations/analytics/cost",
    }


def test_the_other_documented_form_is_available_by_choice():
    api = Api([urow()], [])
    list(
        ClaudeEnterpriseAnalytics(
            "k",
            auth_header="Authorization",
            transport=httpx.MockTransport(api),
            sleep=lambda s: None,
        ).fetch(DAY)
    )
    assert (
        api.requests[0].headers["authorization"] == "k"
        and "x-api-key" not in api.requests[0].headers
    )


def test_the_window_is_one_utc_day_grouped_by_actor_model_and_product_only():
    api = Api([urow()], [crow()])
    fetch(api)
    p = api.requests[0].url.params
    assert p["starting_at"] == "2026-11-03T00:00:00Z" and p["ending_at"] == "2026-11-04T00:00:00Z"
    assert p["time_bucket_width"] == "1d" and p["limit"] == "1000"
    assert p.get_list("group_by[]") == ["actor", "model", "product"]  # no rbac_group_id
    assert "rbac_group_id" not in str(api.requests[0].url)


def test_plain_http_to_a_real_host_is_refused_and_a_key_is_required():
    with pytest.raises(ValueError):
        ClaudeEnterpriseAnalytics("k", base_url="http://api.anthropic.com")
    with pytest.raises(ValueError):
        ClaudeEnterpriseAnalytics("")


def test_a_day_before_the_api_holds_data_is_refused():
    with pytest.raises(ImportFailure):
        fetch(Api(), date(2025, 12, 31))


# ----------------------------------------------------------- completeness, paging


def test_a_day_the_export_does_not_cover_yet_records_nothing():
    assert fetch(Api([urow()], [crow()], mark="2026-11-03T20:00:00Z")) == []  # watermark mid-day
    assert (
        fetch(Api([urow()], [crow()], mark="2026-11-04T00:00:00Z")) != []
    )  # exactly the day's end


def test_no_export_at_all_records_nothing():
    api = Api([], [], mark=None)
    assert fetch(api) == []


def test_pages_are_followed():
    api = Api(
        pages={
            "usage": [[urow("user_A")], [urow("user_B", email="bo@example.com")]],
            "cost": [[crow("user_A")], []],
        }
    )
    recs = fetch(api)
    assert {r.facts["logical_key"].split("|")[1] for r in recs} == {"user_A", "user_B"}
    assert len([r for r in api.requests if r.url.path.endswith("/usage")]) == 2


def test_a_stale_cursor_restarts_the_listing_from_page_one():
    api = Api([urow()], [crow()])
    api.fail = [410]
    assert len(fetch(api)) == 1  # the 410 restarted the listing and the retry worked


def test_rate_limits_are_retried_and_other_errors_fail_without_leaking_the_key():
    api = Api([urow()], [crow()])
    api.fail = [429, 503]
    assert len(fetch(api)) == 1
    api2 = Api()
    api2.fail = [401, 401, 401, 401]
    with pytest.raises(ImportFailure) as e:
        fetch(api2)
    assert "401" in str(e.value) and "analytics-key-for-tests" not in str(e.value)


def test_a_dead_network_is_an_import_failure():
    def boom(req):
        raise httpx.ConnectError("down")

    with pytest.raises(ImportFailure):
        list(
            ClaudeEnterpriseAnalytics(
                "k", transport=httpx.MockTransport(boom), sleep=lambda s: None
            ).fetch(DAY)
        )


# ------------------------------------------------------------------- revisions


def test_an_unchanged_day_repeats_the_same_event_id_so_the_ledger_ignores_it():
    a = fetch(Api([urow()], [crow()]))[0]
    b = fetch(Api([urow()], [crow()], mark="2026-11-05T10:00:00Z"))[
        0
    ]  # a later refresh, same figures
    assert event_id(a) == event_id(b)


def test_a_revised_day_is_a_new_event_with_the_same_logical_key():
    a = fetch(Api([urow(out=500)], [crow(amount="41280")]))[0]
    b = fetch(Api([urow(out=900)], [crow(amount="43000")], mark="2026-11-06T10:00:00Z"))[0]
    assert a.facts["logical_key"] == b.facts["logical_key"]
    assert event_id(a) != event_id(b)  # sealed entries are never edited: the revision is added


def _row(rec, principal="p1"):
    details = {"period": rec.day.isoformat(), **{f"v_{k}": v for k, v in rec.facts.items()}}
    return from_event(principal, rec.model, details)


def test_only_the_newest_revision_is_counted_never_the_sum():
    a = fetch(Api([urow(out=500)], [crow(amount="41280")]))[0]
    b = fetch(Api([urow(out=900)], [crow(amount="43000")], mark="2026-11-06T10:00:00Z"))[0]
    rows = [_row(a), _row(b)]
    assert len(latest_revisions(rows)) == 1
    [(k, t)] = rollup(rows, "day").items()
    assert t.total_tokens == 1000 + 200 + 300 + 4000 + 900 and t.cost_micro == 430_000_000
    assert (
        rollup(list(reversed(rows)), "day")[k].total_tokens == t.total_tokens
    )  # order does not matter


# --------------------------------------------------------------------- rollups


def test_missing_figures_stay_not_available_and_partial_is_flagged():
    only_tokens = _row(fetch(Api([urow()], []))[0])
    [(k, t)] = rollup([only_tokens]).items()
    assert (
        t.total_tokens == 6000 and t.cost_micro is None and t.partial_cost is False
    )  # nothing reported: N/A
    only_cost = _row(fetch(Api([], [crow("user_B", email="bo@example.com")]))[0], "p2")
    t2 = next(iter(rollup([only_cost]).values()))
    assert t2.total_tokens is None and t2.cost_micro == 412_800_000
    both = rollup([only_tokens, only_cost], by="none")
    t3 = next(iter(both.values()))
    assert t3.total_tokens == 6000 and t3.cost_micro == 412_800_000
    assert t3.partial_tokens is True and t3.partial_cost is True  # some rows lacked each


def test_weeks_start_on_monday_in_utc_and_months_on_the_first():
    assert period_start(date(2026, 11, 3), "week") == date(2026, 11, 2)  # Tue -> Mon
    assert period_start(date(2026, 11, 8), "week") == date(2026, 11, 2)  # Sun -> Mon
    assert period_start(date(2026, 11, 9), "week") == date(2026, 11, 9)
    assert period_start(date(2026, 11, 20), "month") == date(2026, 11, 1)
    assert period_start(date(2026, 11, 20), "day") == date(2026, 11, 20)


def test_rollup_groups_by_employee_and_by_model_across_days():
    recs = []
    for uid, model, amount in [
        ("user_A", "m1", "10000"),
        ("user_A", "m2", "20000"),
        ("user_B", "m1", "30000"),
    ]:
        recs.append(_row(fetch(Api([urow(uid, model)], [crow(uid, model, amount=amount)]))[0], uid))
    by_emp = rollup(recs, "month", "employee")
    assert by_emp[(date(2026, 11, 1), "user_A")].cost_micro == 300_000_000
    assert by_emp[(date(2026, 11, 1), "user_B")].cost_micro == 300_000_000
    by_model = rollup(recs, "week", "model")
    assert by_model[(date(2026, 11, 2), "m1")].cost_micro == 400_000_000


def test_a_non_enterprise_event_is_ignored_by_the_reader():
    assert from_event("p", "m", {"v_source": "something_else", "period": "2026-11-03"}) is None
    assert from_event("p", "m", {"period": "2026-11-03"}) is None


# ------------------------------------------------- A -> B -> A revisions with stored state


class _Mem:
    """Stand-in for the worker's state store."""

    def __init__(self) -> None:
        self.d: dict[str, dict] = {}

    def get(self, key):
        return self.d.get(key)

    def mark(self, key, info):
        self.d[key] = info


def _bound(api: Api, store: _Mem) -> ClaudeEnterpriseAnalytics:
    imp = importer(api)
    imp.bind_revisions(store)
    return imp


def test_a_value_that_returns_to_an_earlier_figure_is_a_new_event_not_an_ignored_one():
    store = _Mem()
    a1 = list(_bound(Api([urow(out=500)], [crow()]), store).fetch(DAY))[0]
    same = list(
        _bound(Api([urow(out=500)], [crow()], mark="2026-11-05T01:00:00Z"), store).fetch(DAY)
    )[0]
    b = list(_bound(Api([urow(out=900)], [crow()], mark="2026-11-06T01:00:00Z"), store).fetch(DAY))[
        0
    ]
    a2 = list(
        _bound(Api([urow(out=500)], [crow()], mark="2026-11-07T01:00:00Z"), store).fetch(DAY)
    )[0]
    assert event_id(a1) == event_id(same)  # unchanged: the ledger will ignore the repeat
    assert len({event_id(x) for x in (a1, b, a2)}) == 3  # A, B, A are three distinct events
    assert a1.facts["logical_key"] == b.facts["logical_key"] == a2.facts["logical_key"]
    # the reader takes the newest revision, which is the return to A
    rows = [_row(r) for r in (a1, b, a2)]
    [(k, t)] = rollup(rows).items()
    assert t.total_tokens == 1000 + 200 + 300 + 4000 + 500


def test_a_failed_seal_is_retried_with_the_same_id():
    store = _Mem()
    first = list(_bound(Api([urow(out=900)], [crow()]), store).fetch(DAY))[0]
    retry = list(_bound(Api([urow(out=900)], [crow()]), store).fetch(DAY))[0]
    assert event_id(first) == event_id(retry)


def test_the_revision_state_is_per_user_day_and_model():
    store = _Mem()
    imp = _bound(
        Api([urow("user_A", "m1"), urow("user_B", "m1", email="bo@example.com")], []), store
    )
    list(imp.fetch(DAY))
    assert len(store.d) == 2
    assert all(v["n"] == 1 for v in store.d.values())


def test_products_stay_separate_and_each_keeps_its_own_cost():
    api = Api(
        [urow(product="chat", out=100), urow(product="claude_code", out=900)],
        [
            crow(product="chat", amount="10.000000"),
            crow(product="claude_code", amount="90.000000"),
        ],
    )
    recs = {r.facts["product"]: r for r in fetch(api)}
    assert set(recs) == {"chat", "claude_code"}
    assert recs["chat"].facts["output_tokens"] == 100 and recs["chat"].cost_micro == 100_000
    assert recs["claude_code"].facts["output_tokens"] == 900
    assert recs["claude_code"].cost_micro == 900_000
    assert recs["chat"].facts["logical_key"] != recs["claude_code"].facts["logical_key"]


def test_a_service_account_is_its_own_actor_and_never_a_person():
    svc = {
        "starting_at": f"{DAY}T00:00:00Z",
        "group": {
            "actor": {"type": "service_account_actor", "service_account_id": "svac_X"},
            "actor_type": "service_account_actor",
            "model": "claude-opus-5-5",
            "product": "other",
        },
        "usage": urow()["usage"],
    }
    recs = fetch(Api([urow(), svc], []))
    person = next(r for r in recs if r.actor == "jane@example.com")
    bot = next(r for r in recs if r.actor == "svac_X")
    assert person.facts["actor_type"] == "user_actor"
    assert bot.facts["actor_type"] == "service_account_actor"
    assert bot.facts["logical_key"] != person.facts["logical_key"]

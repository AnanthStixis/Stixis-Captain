"""ChatGPT Enterprise Daily Usage importer.

SYNTHETIC FIXTURES. Every response below is invented, but its field names are the ones OpenAI's
migration guide documents (see `captain/integrations/telemetry/chatgpt_enterprise.py`): the
email is `actor.email`, the tokens are `uncached_text_input_tokens` and friends, and the lists
are `models` and `clients[].client_id`. The one assumed name is the key that names a model inside
`models[]`. These tests prove the importer reads that shape; they do NOT prove OpenAI's real
answer matches it: run `--shape` once against a live workspace for that.

No network, no database, no credentials: httpx.MockTransport answers and nothing is ever
written to a ledger, so synthetic data cannot reach a development or production system.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from captain.api.admin_queries import usage_from_entries
from captain.api.vendor_usage import vendor_usage_from_entries
from captain.integrations.telemetry.base import (
    ActorMap,
    ImportFailure,
    ObservedRecord,
    event_id,
    import_records,
    to_event,
)
from captain.integrations.telemetry.chatgpt_enterprise import (
    ENABLE_ENV,
    ENABLE_VALUE,
    KEY_ENV,
    VENDOR,
    WORKSPACE_ENV,
    ChatGptEnterpriseUsage,
    from_settings,
)
from captain.integrations.telemetry.schedule import _source, jobs_from_env
from captain.integrations.telemetry.vendor_rollup import from_event, latest_revisions, rollup

DAY = date(2026, 11, 3)
NOW = datetime(2026, 11, 5, 9, tzinfo=UTC)  # DAY is complete
KEY = "sk-admin-SYNTHETIC-KEY-1234567890"
WORKSPACE = "ws_synthetic_1"


def metrics(**kw: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "uncached_text_input_tokens": 1000,
        "cached_text_input_tokens": 4000,
        "text_output_tokens": 500,
        "text_total_tokens": 5500,
        "cost_usd": "1.25",
        "credits": 30,
        "estimated_cost_usd": 9.99,
        "chats": 4,
        "messages": 20,
    }
    return {**base, **kw}


def row(
    uid: str = "user_1",
    email: str | None = "jane@acme.com",
    *,
    models: dict[str, dict[str, Any]] | None = None,
    totals: dict[str, Any] | None = None,
    clients: list[str] | None = None,
    day: date | None = DAY,
) -> dict[str, Any]:
    r: dict[str, Any] = {"user_id": uid, "totals": totals if totals is not None else metrics()}
    if email is not None:
        r["actor"] = {"email": email}
    if day is not None:
        r["start_time"] = int(datetime(day.year, day.month, day.day, tzinfo=UTC).timestamp())
    if models is not None:
        r["models"] = [{"model": n, **m} for n, m in models.items()]
    if clients is not None:
        r["clients"] = [{"client_id": c, "messages": 1} for c in clients]
    return r


class Api:
    """Answers pages in order; remembers every request."""

    def __init__(self, *pages: Any, status: int = 200) -> None:
        self.pages = list(pages)
        self.status = status
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.status != 200:
            return httpx.Response(self.status, json={"error": "x"}, headers={"retry-after": "0"})
        i = min(len(self.requests) - 1, len(self.pages) - 1)
        page = self.pages[i]
        if isinstance(page, httpx.Response):
            return page
        return httpx.Response(200, json=page)


def page(rows: list[dict[str, Any]], next_page: str | None = None) -> dict[str, Any]:
    return {"data": rows, "has_more": next_page is not None, "next_page": next_page}


def importer(api: Api, **kw: Any) -> ChatGptEnterpriseUsage:
    return ChatGptEnterpriseUsage(
        KEY,
        WORKSPACE,
        transport=httpx.MockTransport(api),
        sleep=lambda _s: None,
        clock=lambda: NOW,
        **kw,
    )


def fetch(api: Api, day: date = DAY, **kw: Any) -> list[ObservedRecord]:
    return list(importer(api, **kw).fetch(day))


class Mem:
    """Stand-in for the worker's state store."""

    def __init__(self) -> None:
        self.d: dict[str, dict[str, Any]] = {}

    def get(self, key: str) -> dict[str, Any] | None:
        return self.d.get(key)

    def mark(self, key: str, info: dict[str, Any]) -> None:
        self.d[key] = info


# --------------------------------------------------------------- normalization
def test_tokens_cost_and_credits_are_mapped_without_double_counting() -> None:
    [rec] = fetch(Api(page([row(clients=["chatgpt-web"])])))
    assert rec.vendor == VENDOR and rec.day == DAY and rec.actor == "jane@acme.com"
    assert rec.model is None  # no per-model breakdown in this row
    assert rec.tokens is not None
    # input_tokens is ALL prompt tokens (cached ones included); cached is the subset
    assert (rec.tokens.input_tokens, rec.tokens.cached_input_tokens) == (5000, 4000)
    assert rec.tokens.output_tokens == 500
    assert rec.cost_micro == 1_250_000  # reported dollars, not credits, not the estimate
    f = rec.facts
    assert f["total_tokens"] == 5500 and f["tokens_consistent"] is True
    assert f["uncached_input_tokens"] == 1000 and f["cache_read_tokens"] == 4000
    assert f["credits"] == 30  # separate vendor fact
    assert f["estimated_cost_usd"] == 9.99  # kept apart; never the cost
    assert f["product"] == "chatgpt-web" and f["tokens_reported"] and f["cost_reported"]
    assert f["logical_key"] == f"{DAY}|user_1|-"


def test_an_inconsistent_vendor_total_is_flagged_not_hidden() -> None:
    [rec] = fetch(Api(page([row(totals=metrics(text_total_tokens=9999))])))
    assert rec.facts["total_tokens"] == 9999 and rec.facts["tokens_consistent"] is False


def test_credits_are_never_turned_into_dollars_and_estimates_are_never_the_cost() -> None:
    only_credits = metrics(cost_usd=None, estimated_cost_usd=7.5)
    [rec] = fetch(Api(page([row(totals=only_credits)])))
    assert rec.cost_micro is None and rec.facts["cost_reported"] is False
    assert rec.facts["credits"] == 30 and rec.facts["estimated_cost_usd"] == 7.5
    ev = to_event(rec, ActorMap())
    assert ev.usage is not None and ev.usage.cost_basis is not None
    assert ev.usage.cost_basis.value == "UNAVAILABLE"  # stored 0 is not a zero


def test_missing_and_partial_metrics_stay_not_available_never_zero() -> None:
    nothing = {"chats": 2, "messages": 5}  # activity only: no tokens, no cost, no credits
    partial = metrics(
        cached_text_input_tokens=None, uncached_text_input_tokens=None, text_total_tokens=700
    )
    only_out = {"text_output_tokens": 0, "cost_usd": 0}  # a reported zero IS a zero
    recs = fetch(
        Api(
            page(
                [
                    row("u1", "a@acme.com", totals=nothing),
                    row("u2", "b@acme.com", totals=partial),
                    row("u3", "c@acme.com", totals=only_out),
                ]
            )
        )
    )
    a, b, c = recs
    assert a.tokens is None and a.cost_micro is None
    assert a.facts["tokens_reported"] is False and a.facts["cost_reported"] is False
    assert a.facts["credits"] is None and a.facts["messages"] == 5
    assert b.facts["total_tokens"] == 700 and b.facts["tokens_reported"] is True
    assert b.facts["uncached_input_tokens"] is None and b.facts["cache_read_tokens"] is None
    assert b.facts["tokens_consistent"] is None
    assert c.tokens is not None and c.tokens.output_tokens == 0 and c.cost_micro == 0
    assert c.facts["cost_reported"] is True  # a reported zero stays a zero


def test_garbage_figures_are_not_reported_and_never_become_numbers() -> None:
    bad = metrics(
        text_output_tokens="12", uncached_text_input_tokens=-5, cost_usd="abc", credits=True
    )
    [rec] = fetch(Api(page([row(totals=bad)])))
    assert rec.facts["output_tokens"] is None and rec.facts["uncached_input_tokens"] is None
    assert rec.cost_micro is None and rec.facts["credits"] is None


def test_one_record_per_employee_day_and_model() -> None:
    models = {"model-a": metrics(), "model-b": metrics(cost_usd="0.50", text_output_tokens=100)}
    recs = fetch(Api(page([row(models=models), row("user_2", "bob@acme.com", models=models)])))
    assert [(r.actor, r.model) for r in recs] == [  # ordered by vendor user id
        ("jane@acme.com", "model-a"),
        ("jane@acme.com", "model-b"),
        ("bob@acme.com", "model-a"),
        ("bob@acme.com", "model-b"),
    ]
    b = next(r for r in recs if r.model == "model-b")
    assert b.cost_micro == 500_000 and b.facts["logical_key"] == f"{DAY}|user_1|model-b"
    assert len({r.source_id for r in recs}) == 4


def test_several_clients_make_no_single_product_but_one_client_does() -> None:
    [multi] = fetch(Api(page([row(clients=["chatgpt-web", "codex"])])))
    assert multi.facts["product"] is None and multi.facts["clients"] == "chatgpt-web,codex"
    [none_] = fetch(Api(page([row()])))
    assert none_.facts["product"] is None and none_.facts["clients"] is None


def test_a_repeated_key_replaces_it_never_adds() -> None:
    [rec] = fetch(Api(page([row(totals=metrics(text_output_tokens=1)), row(totals=metrics())])))
    assert rec.facts["output_tokens"] == 500


# ------------------------------------------------------------------- identity
def test_identity_is_the_email_else_the_user_id_and_maps_through_the_actor_map() -> None:
    nomail = row("user_9", None)
    recs = fetch(Api(page([row(), nomail])))
    actors = {r.actor for r in recs}
    assert actors == {"jane@acme.com", "user_9"}
    people = ActorMap({"Jane@Acme.com": "emp-1"})
    by = {r.actor: to_event(r, people) for r in recs}
    assert by["jane@acme.com"].principal_id == "emp-1"
    assert by["jane@acme.com"].details and by["jane@acme.com"].details["principal_mapped"] is True
    unmapped = by["user_9"]
    assert (unmapped.principal_id or "").startswith("vendor-unmapped:")
    assert "user_9" not in (unmapped.principal_id or "")  # a hash, never the raw id


def test_a_row_nobody_can_be_named_for_is_not_recorded() -> None:
    nameless = {"totals": metrics()}
    recs = fetch(Api(page([nameless, "junk", 5, None, row()])))
    assert [r.actor for r in recs] == ["jane@acme.com"]  # only the named row is recorded


def test_the_email_is_read_from_actor_email_and_a_top_level_email_is_not_used() -> None:
    # OpenAI documents the email as `actor.email`; a guess like row["email"] would name nobody.
    wrong = {"user_id": "user_3", "email": "wrong@acme.com", "totals": metrics()}
    [rec] = fetch(Api(page([wrong])))
    assert rec.actor == "user_3"  # no actor.email: the user id is the identity


def test_rows_that_name_nobody_are_an_error_not_a_silent_empty_import() -> None:
    # A shape the importer does not understand must say so, with key names only.
    rows = [{"account": {"mail": "x@acme.com", "n": 1}, "totals": metrics()}]
    with pytest.raises(ImportFailure, match=r"none names a user.*account"):
        fetch(Api(page(rows)))
    assert "x@acme.com" not in str(
        pytest.raises(ImportFailure, fetch, Api(page(rows))).value
    )


def test_the_shape_probe_shows_structure_and_no_values() -> None:
    api = Api(page([row(models={"m1": metrics()}, clients=["chatgpt-web"])]))
    out = importer(api).shape(DAY)
    flat = str(out)
    assert out["rows"] == 1
    for secret in ("jane@acme.com", "user_1", "m1", "chatgpt-web", "1.25"):
        assert secret not in flat
    assert out["row_shape"][0]["actor"] == {"email": "str"}
    assert out["row_shape"][0]["totals"]["text_total_tokens"] == "int"


# ------------------------------------------------- same employee, two vendors
def _entry(rec: ObservedRecord, people: ActorMap) -> SimpleNamespace:
    ev = to_event(rec, people)
    return SimpleNamespace(event_type=ev.event_type.value, body=ev.model_dump(mode="json"))


def _claude_like(day: date = DAY) -> ObservedRecord:
    """What the Claude Enterprise importer records (the facts the Usage page reads)."""
    facts = {
        "tokens_reported": True,
        "cost_reported": True,
        "uncached_input_tokens": 1500,
        "cache_creation_5m_tokens": 0,
        "cache_creation_1h_tokens": 0,
        "cache_read_tokens": 0,
        "output_tokens": 500,
        "total_tokens": 2000,
        "cost_micro": 412_000_000,
        "logical_key": f"{day}|user_c|claude-opus-5-5|chat",
        "data_refreshed_at": "2026-11-05T00:00:00Z",
    }
    from captain.core.models import TokenUsage

    return ObservedRecord(
        "anthropic_claude_enterprise",
        "c-1",
        day,
        "jane@acme.com",
        model="claude-opus-5-5",
        tokens=TokenUsage(input_tokens=1500, output_tokens=500),
        cost_micro=412_000_000,
        facts=facts,
    )


def test_the_same_employee_on_claude_and_chatgpt_is_one_person_with_two_separate_sets() -> None:
    people = ActorMap({"jane@acme.com": "emp-1"})
    [gpt] = fetch(Api(page([row(models={"model-a": metrics()})])))
    entries = [_entry(_claude_like(), people), _entry(gpt, people)]
    out = vendor_usage_from_entries(entries, now=NOW, days=30, period="all")
    got = {(i["key"], i["provider"]): i for i in out["items"]}
    assert set(got) == {("emp-1", "Claude Enterprise"), ("emp-1", "ChatGPT Enterprise")}
    assert got[("emp-1", "Claude Enterprise")]["total_tokens"] == 2000  # unchanged by ChatGPT
    chat = got[("emp-1", "ChatGPT Enterprise")]
    assert chat["total_tokens"] == 5500 and chat["cache_read_tokens"] == 4000
    assert chat["input_tokens"] == 1000 and chat["output_tokens"] == 500
    assert chat["cost_micros"] == 1_250_000
    assert "ChatGPT Enterprise Daily Usage API" in out["source"]
    by_model = vendor_usage_from_entries(entries, now=NOW, days=30, period="all", group="model")
    assert {(i["key"], i["provider"]) for i in by_model["items"]} == {
        ("claude-opus-5-5", "Claude Enterprise"),
        ("model-a", "ChatGPT Enterprise"),
    }  # the same model name from two vendors is never merged (different keys here)


def test_chatgpt_alone_does_not_change_the_claude_view_and_vice_versa() -> None:
    people = ActorMap({"jane@acme.com": "emp-1"})
    [gpt] = fetch(Api(page([row()])))
    claude_only = vendor_usage_from_entries(
        [_entry(_claude_like(), people)], now=NOW, days=30, period="all"
    )["items"]
    both = vendor_usage_from_entries(
        [_entry(_claude_like(), people), _entry(gpt, people)], now=NOW, days=30, period="all"
    )["items"]
    assert [i for i in both if i["provider"] == "Claude Enterprise"] == claude_only


# ------------------------------------------------- gateway accounting stays apart
def test_vendor_reported_usage_never_enters_gateway_usage_or_spend() -> None:
    governed = SimpleNamespace(
        event_type="usage.settled",
        body={
            "principal_id": "emp-1",
            "details": {"scopes": "principal:emp-1"},
            "usage": {"cost": 2_000, "usage": {"input_tokens": 10, "output_tokens": 5}},
        },
    )
    people = ActorMap({"jane@acme.com": "emp-1"})
    [gpt] = fetch(Api(page([row()])))
    entries = [governed, _entry(gpt, people)]
    assert usage_from_entries(entries, "principal") == [("emp-1", 1, 10, 5, 2_000, 2_000, 0)]


def test_records_are_observed_evidence_only_and_import_through_the_shared_path() -> None:
    [gpt] = fetch(Api(page([row()])))
    ev = to_event(gpt, ActorMap({"jane@acme.com": "emp-1"}))
    assert ev.event_type.value == "call.observed" and ev.coverage.value == "OBSERVED"
    assert ev.register_id == f"observed:{VENDOR}"
    written: list[Any] = []
    core = SimpleNamespace(record=written.append)
    result = import_records(core, [gpt], ActorMap())  # type: ignore[arg-type]
    assert (result.recorded, result.failed, result.unmapped_actors) == (1, 0, 1)
    assert len(written) == 1  # an in-memory list: no ledger was touched


# ------------------------------------------------- duplicates and revisions
def test_an_unchanged_day_repeats_the_same_event_id_so_the_ledger_ignores_it() -> None:
    a = fetch(Api(page([row()])))
    b = fetch(Api(page([row()])))
    assert [event_id(r) for r in a] == [event_id(r) for r in b]


def test_a_revised_day_is_a_new_event_with_the_same_logical_key() -> None:
    [a] = fetch(Api(page([row()])))
    [b] = fetch(Api(page([row(totals=metrics(text_output_tokens=900, text_total_tokens=5900))])))
    assert event_id(a) != event_id(b)
    assert a.facts["logical_key"] == b.facts["logical_key"]


def _vd(rec: ObservedRecord, refreshed: str) -> Any:
    ev = to_event(rec, ActorMap({"jane@acme.com": "emp-1"}))
    d = {**(ev.details or {}), "v_data_refreshed_at": refreshed}
    r = from_event("emp-1", rec.model, d)
    assert r is not None
    return r


def test_only_the_newest_revision_is_counted_never_the_sum() -> None:
    [a] = fetch(Api(page([row()])))
    [b] = fetch(Api(page([row(totals=metrics(text_output_tokens=900, text_total_tokens=5900))])))
    rows = [_vd(a, "2026-11-05T09:00:00.000000Z"), _vd(b, "2026-11-06T09:00:00.000000Z")]
    assert len(latest_revisions(rows)) == 1
    (t,) = rollup(rows, "all", "employee").values()
    assert t.total_tokens == 5900 and t.output_tokens == 900  # replaced, not 11,400


def test_a_value_that_returns_to_an_earlier_figure_is_a_new_event_not_an_ignored_one() -> None:
    store = Mem()
    figs = [500, 900, 500]
    ids = []
    for out in figs:
        api = Api(page([row(totals=metrics(text_output_tokens=out))]))
        imp = importer(api)
        imp.bind_revisions(store)
        ids.append(event_id(next(iter(imp.fetch(DAY)))))
    assert len(set(ids)) == 3  # A, B, A again are three revisions
    again = importer(Api(page([row(totals=metrics(text_output_tokens=500))])))
    again.bind_revisions(store)
    assert event_id(next(iter(again.fetch(DAY)))) == ids[2]  # unchanged: the same id


# ---------------------------------------------------------------- HTTP contract
def test_the_request_is_one_utc_day_for_the_workspace_with_the_key_sent_only_as_bearer() -> None:
    api = Api(page([row()]))
    fetch(api)
    (req,) = api.requests
    assert req.url.path == f"/v1/analytics/workspaces/{WORKSPACE}/usage"
    assert req.url.host == "api.chatgpt.com"
    assert req.headers["authorization"] == f"Bearer {KEY}"
    q = dict(req.url.params)
    start = int(datetime(2026, 11, 3, tzinfo=UTC).timestamp())
    assert q["start_time"] == str(start) and q["end_time"] == str(start + 86400)
    assert "group" not in q  # per-employee rows, not the workspace-wide row
    assert KEY not in str(req.url)  # never in the URL


def test_pages_are_followed_and_the_cursor_is_sent_back() -> None:
    api = Api(
        page([row("u1", "a@acme.com")], "cur=1"),
        page([row("u2", "b@acme.com")], "cur=2"),
        page([row("u3", "c@acme.com")]),
    )
    recs = fetch(api)
    assert [r.actor for r in recs] == ["a@acme.com", "b@acme.com", "c@acme.com"]
    assert [r.url.params.get("page") for r in api.requests] == [None, "cur=1", "cur=2"]


def test_a_cursor_that_does_not_advance_stops_instead_of_looping() -> None:
    api = Api(page([row()], "same"), page([row()], "same"), page([row()], "same"))
    with pytest.raises(ImportFailure, match="did not advance"):
        fetch(api)


def test_too_many_pages_stops() -> None:
    api = Api(*[page([row()], f"c{i}") for i in range(10)])
    with pytest.raises(ImportFailure, match="too many pages"):
        fetch(api, max_pages=3)


def test_an_empty_page_records_nothing() -> None:
    assert fetch(Api(page([]))) == []


# --------------------------------------------------------- errors, invalid input
@pytest.mark.parametrize("status", [401, 403])
def test_a_refused_key_says_which_scope_is_needed_and_never_leaks_the_key(status: int) -> None:
    with pytest.raises(ImportFailure) as e:
        fetch(Api(status=status))
    assert "enterprise.analytics.usage.read" in str(e.value) and KEY not in str(e.value)


def test_an_unknown_workspace_or_disabled_endpoint_is_explained() -> None:
    with pytest.raises(ImportFailure, match="workspace id"):
        fetch(Api(status=404))


def test_other_server_errors_fail_without_leaking_the_key() -> None:
    with pytest.raises(ImportFailure) as e:
        fetch(Api(status=500))
    assert "500" in str(e.value) and KEY not in str(e.value)


def test_rate_limits_are_retried_then_succeed() -> None:
    api = Api(
        httpx.Response(429, headers={"retry-after": "0"}, json={}),
        httpx.Response(429, headers={"retry-after": "0"}, json={}),
        page([row()]),
    )
    assert len(fetch(api)) == 1 and len(api.requests) == 3


def test_a_rate_limit_that_never_clears_fails() -> None:
    api = Api(status=429)
    with pytest.raises(ImportFailure, match="429"):
        fetch(api, retries=2)
    assert len(api.requests) == 3  # tried, retried twice, then gave up


def test_a_dead_network_is_an_import_failure_without_the_key() -> None:
    def boom(_r: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("nope")

    imp = ChatGptEnterpriseUsage(
        KEY,
        WORKSPACE,
        transport=httpx.MockTransport(boom),
        sleep=lambda _s: None,
        clock=lambda: NOW,
    )
    with pytest.raises(ImportFailure) as e:
        list(imp.fetch(DAY))
    assert "unreachable" in str(e.value) and KEY not in str(e.value)


@pytest.mark.parametrize(
    "bad",
    [
        httpx.Response(200, content=b"<html>not json</html>"),
        httpx.Response(200, json=["a list"]),
        httpx.Response(200, json={"data": "not a list"}),
        httpx.Response(200, json={"rows": []}),
        httpx.Response(200, json=None),
    ],
)
def test_an_invalid_response_is_an_import_failure(bad: httpx.Response) -> None:
    with pytest.raises(ImportFailure):
        fetch(Api(bad))


def test_a_day_still_in_progress_records_nothing_and_asks_nothing() -> None:
    api = Api(page([row()]))
    assert fetch(api, day=NOW.date()) == [] and api.requests == []
    assert fetch(api, day=date(2026, 11, 6)) == [] and api.requests == []


# ------------------------------------------------------------------ construction
def test_plain_http_to_a_real_host_a_missing_key_and_a_bad_workspace_are_refused() -> None:
    with pytest.raises(ValueError, match="https"):
        ChatGptEnterpriseUsage(KEY, WORKSPACE, base_url="http://api.chatgpt.com")
    with pytest.raises(ValueError, match="enterprise.analytics.usage.read"):
        ChatGptEnterpriseUsage("", WORKSPACE)
    for bad in ("", "ws/../x", "ws?x=1", "a b"):
        with pytest.raises(ValueError, match="workspace id"):
            ChatGptEnterpriseUsage(KEY, bad)


# -------------------------------------------- real imports stay off until verified
def test_real_imports_are_disabled_unless_explicitly_switched_on() -> None:
    env = {KEY_ENV: KEY, WORKSPACE_ENV: WORKSPACE}
    with pytest.raises(ValueError, match="disabled"):
        from_settings(env, {})
    with pytest.raises(ValueError, match="disabled"):
        from_settings({**env, ENABLE_ENV: "yes"}, {})  # only the exact value counts
    on = {**env, ENABLE_ENV: ENABLE_VALUE}
    assert isinstance(from_settings(on, {}), ChatGptEnterpriseUsage)
    with pytest.raises(ValueError, match=KEY_ENV):
        from_settings({ENABLE_ENV: ENABLE_VALUE}, {})


def test_the_scheduler_builds_it_only_when_switched_on_and_reports_why_not() -> None:
    env = {KEY_ENV: KEY, WORKSPACE_ENV: WORKSPACE}
    with pytest.raises(ValueError, match="disabled"):
        _source({"source": "chatgpt-enterprise"}, env)
    src, name = _source({"source": "chatgpt-enterprise"}, {**env, ENABLE_ENV: ENABLE_VALUE})
    assert name == "chatgpt-enterprise" and src.vendor == VENDOR

    done = Mem()
    done.is_done = lambda key: False  # type: ignore[attr-defined]
    imports = '[{"source":"chatgpt-enterprise"}]'
    jobs, errors = jobs_from_env(
        {"CAPTAIN_IMPORTS": imports, **env}, object(), done, lambda *a: None
    )  # type: ignore[arg-type]
    assert jobs == [] and len(errors) == 1 and "disabled" in errors[0]
    jobs, errors = jobs_from_env(
        {"CAPTAIN_IMPORTS": imports, **env, ENABLE_ENV: ENABLE_VALUE},
        object(),  # type: ignore[arg-type]
        done,  # type: ignore[arg-type]
        lambda *a: None,
    )
    assert errors == [] and len(jobs) == 1
    assert jobs[0]._refresh == 3  # recent days are read again: they can be revised


def test_a_job_failure_for_one_source_does_not_stop_the_others() -> None:
    env = {"CAPTAIN_IMPORTS": '[{"source":"chatgpt-enterprise"},{"source":"nope"}]'}
    done = Mem()
    jobs, errors = jobs_from_env(env, object(), done, lambda *a: None)  # type: ignore[arg-type]
    assert jobs == [] and len(errors) == 2

"""Cursor, Claude Enterprise and the ChatGPT Enterprise export. Responses are shaped like the
vendors' documentation; no live vendor account is used."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest

from captain.integrations.telemetry.base import ImportFailure
from captain.integrations.telemetry.claude_enterprise import ClaudeEnterpriseAnalytics
from captain.integrations.telemetry.csv_import import read_csv
from captain.integrations.telemetry.cursor import CursorUsage
from captain.integrations.telemetry.schedule import InMemoryDone, jobs_from_env
from tests.harness.adapters import CaptainCoreHarness

DAY = date(2026, 12, 9)
MAPPING = Path(__file__).parents[3] / "docs" / "guides" / "chatgpt-enterprise-mapping.json"


def _event(who: str, model: str, cents: float) -> dict[str, Any]:
    return {
        "timestamp": "1796860800000",
        "userEmail": who,
        "model": model,
        "requestsCosts": 1.5,
        "chargedCents": cents,
        "tokenUsage": {
            "inputTokens": 100,
            "outputTokens": 20,
            "cacheReadTokens": 5,
            "cacheWriteTokens": 7,
        },
    }


def test_cursor_events_are_summed_per_person_and_model_across_pages() -> None:
    seen: list[dict[str, Any]] = []

    def handler(r: httpx.Request) -> httpx.Response:
        assert r.url == "https://api.cursor.com/teams/filtered-usage-events"
        assert r.headers["authorization"].startswith("Basic ")
        body = json.loads(r.content)
        seen.append(body)
        events = {
            1: [_event("a@x.com", "m1", 21.36232), _event("a@x.com", "m1", 1.0)],
            2: [_event("b@x.com", "m2", 0)],
        }[body["page"]]
        return httpx.Response(
            200, json={"usageEvents": events, "pagination": {"hasNextPage": body["page"] == 1}}
        )

    first, second = list(CursorUsage("k", transport=httpx.MockTransport(handler)).fetch(DAY))
    start = int(datetime(2026, 12, 9, tzinfo=UTC).timestamp() * 1000)
    assert seen[0]["startDate"] == start and seen[0]["endDate"] == start + 86_400_000 - 1
    assert first.actor == "a@x.com" and first.model == "m1" and first.facts["events"] == 2
    assert first.cost_micro == 223_623  # 22.36232 cents
    assert first.tokens is not None
    assert (first.tokens.input_tokens, first.tokens.cached_input_tokens) == (200, 10)
    assert second.actor == "b@x.com" and second.source_id == f"{DAY}|b@x.com|m2"


def test_claude_enterprise_records_active_people_only() -> None:
    def handler(r: httpx.Request) -> httpx.Response:
        assert r.url.path == "/v1/organizations/analytics/users"
        assert r.headers["authorization"] == "Bearer k" and r.url.params["date"] == "2026-12-09"
        if "page" not in r.url.params:
            row = {
                "user": {"email_address": "a@x.com", "id": "user_1"},
                "chat_metrics": {"message_count": 4},
                "claude_code_metrics": {"core_metrics": {"lines_of_code": {"added_count": 9}}},
                "web_search_count": None,
            }
            return httpx.Response(200, json={"data": [row], "next_page": "c2"})
        idle = {"user": {"email_address": "b@x.com"}, "chat_metrics": {"message_count": 0}}
        return httpx.Response(200, json={"data": [idle], "next_page": None})

    src = ClaudeEnterpriseAnalytics("k", transport=httpx.MockTransport(handler))
    (rec,) = list(src.fetch(DAY))
    assert rec.actor == "a@x.com" and rec.tokens is None and rec.cost_micro is None
    assert rec.facts["chat_messages"] == 4 and rec.facts["code_lines_added"] == 9


@pytest.mark.parametrize("source", [CursorUsage, ClaudeEnterpriseAnalytics])
def test_a_refusing_or_odd_vendor_is_a_failure_not_an_empty_day(source: Any) -> None:
    for answer in (httpx.Response(403), httpx.Response(200, json={"nope": 1})):
        src = source("k", transport=httpx.MockTransport(lambda _, a=answer: a))
        with pytest.raises(ImportFailure):
            list(src.fetch(DAY))
    with pytest.raises(ValueError):
        source("k", base_url="http://example.com")


def test_the_chatgpt_export_mapping_reads_the_documented_columns() -> None:
    text = (
        "cadence,period_start,period_end,account_id,public_id,email,messages,gpt_messages,"
        "tool_messages,project_messages\n"
        "daily,2026-12-09,2026-12-09,acc,u1,a@x.com,12,1,2,3\n"
        "daily,2026-12-09,2026-12-09,acc,u2,b@x.com,0,0,0,0\n"
    )
    (rec,) = list(read_csv(text, json.loads(MAPPING.read_text(encoding="utf-8"))))
    assert rec.vendor == "csv:chatgpt_enterprise" and rec.actor == "a@x.com" and rec.day == DAY
    assert rec.facts["messages"] == 12 and rec.facts["project_messages"] == 3


def test_the_worker_can_schedule_both() -> None:
    env = {
        "CAPTAIN_IMPORTS": '[{"source": "cursor"}, {"source": "claude-work"}]',
        "CURSOR_API_KEY": "k",
        "ANTHROPIC_ANALYTICS_KEY": "k",
    }
    core = CaptainCoreHarness().core
    jobs, errors = jobs_from_env(env, core, InMemoryDone(), lambda *_: None)
    assert [j.name for j in jobs] == ["cursor", "claude-work"] and not errors
    # 12:00 UTC: Cursor has yesterday; Claude Enterprise does not yet.
    noon = datetime(2026, 12, 11, 12, tzinfo=UTC)
    timed, _ = jobs_from_env(env, core, InMemoryDone(), lambda *_: None, clock=lambda: noon)
    assert [j.latest_complete_day().day for j in timed] == [10, 9]
    _, errors = jobs_from_env(
        {"CAPTAIN_IMPORTS": env["CAPTAIN_IMPORTS"]}, core, InMemoryDone(), lambda *_: None
    )
    assert len(errors) == 2

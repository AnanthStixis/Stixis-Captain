"""Browser usage per day: days are cut in the viewer's time zone and add up to the totals."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

from fastapi.testclient import TestClient

from captain.api.admin_auth import ChainAuthenticator, DevTokenAuthenticator
from captain.api.admin_http import create_admin_app
from captain.api.admin_queries import InMemoryAdminQueries, browser_usage_from_entries
from tests.unit.test_browser_usage import ESTIMATE_FIELDS, check, two_employees, usage


def _at(entries: list[Any], when: str) -> list[Any]:
    """The same ledger entries, stamped as made at `when` (UTC)."""
    t = datetime.fromisoformat(when).replace(tzinfo=UTC)
    return [replace(e, recorded_at=t) for e in entries]


def _employee_days() -> tuple[Any, list[Any]]:
    """Three prompts: two on 1 Dec (UTC) and one on 2 Dec (UTC), each stamped as made then."""
    h, tc, hdr, _ = two_employees()
    stamped: list[Any] = []
    for when, text in (
        ("2026-12-01T10:00:00", "x" * 30),
        ("2026-12-01T20:00:00", "x" * 60),  # 01:30 on 2 Dec in India
        ("2026-12-02T09:00:00", "x" * 90),
    ):
        ans = check(tc, hdr, "chatgpt.com", text)
        usage(tc, hdr, ans["receipt"])
        h.core.m.ledger.write_pending()
        mine = [
            e
            for e in h.built.infra.ledger_store.rows
            if e.body.get("request_id") == ans["request_id"]
        ]
        stamped += _at(mine, when)
    return h, stamped


def test_days_add_up_to_the_totals_and_are_cut_in_the_viewers_time_zone() -> None:
    h, entries = _employee_days()
    for offset, expected in (
        (0, ["2026-12-01", "2026-12-02"]),
        (330, ["2026-12-01", "2026-12-02"]),  # IST: the 20:00 UTC prompt moves to 2 Dec
    ):
        (p,) = browser_usage_from_entries(entries, tz_offset_minutes=offset)
        assert [d["date"] for d in p["daily"]] == expected
        assert sum(d["prompts"] for d in p["daily"]) == p["prompts"] == 3
        assert sum(d["submitted"] for d in p["daily"]) == p["submitted"] == 3
        assert all(not ESTIMATE_FIELDS & set(d) for d in p["daily"])
    (utc,) = browser_usage_from_entries(entries, tz_offset_minutes=0)
    (ist,) = browser_usage_from_entries(entries, tz_offset_minutes=330)
    assert [d["prompts"] for d in utc["daily"]] == [2, 1]
    assert [d["prompts"] for d in ist["daily"]] == [1, 2]


def test_a_day_with_no_activity_has_no_row_and_each_day_splits_by_platform() -> None:
    h, entries = _employee_days()
    (p,) = browser_usage_from_entries(entries)
    assert all(d["prompts"] > 0 for d in p["daily"])  # nothing is invented for quiet days
    first = p["daily"][0]
    assert [x["platform"] for x in first["platforms"]] == ["chatgpt"]
    assert first["platforms"][0]["prompts"] == first["prompts"]


def test_the_daily_report_over_http_takes_a_bounded_offset() -> None:
    h, tc, hdr, _ = two_employees()
    tok = "d" * 40
    admin = TestClient(
        create_admin_app(
            h.built,
            ChainAuthenticator(DevTokenAuthenticator(tok)),
            InMemoryAdminQueries(h.built.infra),
        )
    )
    head = {"Authorization": f"Bearer {tok}"}
    ans = check(tc, hdr, "chatgpt.com", "x" * 30)
    usage(tc, hdr, ans["receipt"])
    h.core.m.ledger.write_pending()
    url = "/admin/v1/usage/breakdown?module=browser&days=1&tz_offset_minutes="
    r = admin.get(url + "330", headers=head)
    assert r.status_code == 200 and r.json()["day_offset_minutes"] == 330
    (emp,) = r.json()["employees"]
    assert len(emp["daily"]) == 1 and emp["daily"][0]["prompts"] == 1
    assert admin.get(url + "9999", headers=head).status_code == 422
    assert admin.get(url + "abc", headers=head).status_code == 422

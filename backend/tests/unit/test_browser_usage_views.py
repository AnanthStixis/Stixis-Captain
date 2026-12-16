"""Browser usage on "Usage by..." and the Overview.

The same browser records feed three pages: Browser usage, Usage by... and the Overview. These
tests check that the pages agree, that browser counts sit beside the governed figures and never
inside them, and that a blocked prompt, which never reaches a usage record, is counted per
person only. The extension records counts only, so no page has a token or cost figure for it."""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient

from captain.api.admin_auth import ChainAuthenticator, DevTokenAuthenticator
from captain.api.admin_http import create_admin_app
from captain.api.admin_queries import (
    InMemoryAdminQueries,
    browser_usage_by_dimension,
    browser_usage_total,
)
from captain.core.identity.killswitch import KillScope
from tests.unit.test_browser_usage import ESTIMATE_FIELDS, check, sealed, two_employees, usage

HEAD = {"Authorization": "Bearer " + "d" * 40}


def admin_for(h: Any) -> TestClient:
    return TestClient(
        create_admin_app(
            h.built,
            ChainAuthenticator(DevTokenAuthenticator("d" * 40)),
            InMemoryAdminQueries(h.built.infra),
        )
    )


def send(tc: Any, hdr: dict[str, str], text: str) -> None:
    usage(tc, hdr, check(tc, hdr, "chatgpt.com", text)["receipt"])


def test_every_page_reads_the_same_numbers() -> None:
    h, tc, hdr_a, hdr_b = two_employees()
    send(tc, hdr_a, "x" * 30)
    send(tc, hdr_a, "x" * 300)
    send(tc, hdr_b, "x" * 60)
    h.core.m.ledger.write_pending()
    admin = admin_for(h)

    page = admin.get("/admin/v1/usage/breakdown?module=browser&days=7", headers=HEAD).json()
    people = {e["principal_id"]: e for e in page["employees"]}
    by_person = admin.get("/admin/v1/usage/breakdown?by=principal&days=7", headers=HEAD).json()
    rows = {r["key"]: r for r in by_person["browser_items"]}
    assert set(rows) == set(people) == {"app", "emp-b"}
    for who, e in people.items():
        for col in ("prompts", "submitted"):
            assert rows[who][col] == e[col], (who, col)

    overview = admin.get("/admin/v1/overview?days=7", headers=HEAD).json()["browser"]
    assert overview["submitted"] == sum(e["submitted"] for e in people.values()) == 3
    assert not ESTIMATE_FIELDS & set(overview)


def test_browser_counts_never_enter_the_governed_rows_or_totals() -> None:
    h, tc, hdr_a, _ = two_employees()
    admin = admin_for(h)
    before = admin.get("/admin/v1/usage/breakdown?by=principal&days=7", headers=HEAD).json()
    ov_before = admin.get("/admin/v1/overview?days=7", headers=HEAD).json()
    send(tc, hdr_a, "x" * 30)
    h.core.m.ledger.write_pending()
    after = admin.get("/admin/v1/usage/breakdown?by=principal&days=7", headers=HEAD).json()
    ov_after = admin.get("/admin/v1/overview?days=7", headers=HEAD).json()
    assert after["items"] == before["items"] and after["items"] == []
    assert after["total_cost_micros"] == before["total_cost_micros"] == 0
    assert len(after["browser_items"]) == 1
    for k in ("spend_micros", "estimated_spend_micros", "tokens", "spend_by_model"):
        assert ov_after[k] == ov_before[k], k


def test_other_groupings_use_the_attribution_and_there_is_no_model_grouping() -> None:
    h, tc, hdr_a, hdr_b = two_employees()
    send(tc, hdr_a, "x" * 30)
    send(tc, hdr_b, "x" * 30)
    h.core.m.ledger.write_pending()
    entries = sealed(h)
    for by, key in (("project", "proj-1"), ("team", "team-1"), ("cost_centre", "CC-100")):
        (row,) = browser_usage_by_dimension(entries, by)
        assert row["key"] == key and row["submitted"] == 2, by
        assert "prompts" not in row and "blocked" not in row  # a person's figures only
        assert not ESTIMATE_FIELDS & set(row)
    # the extension never learns which model answered, so there is nothing to group by
    assert browser_usage_by_dimension(entries, "model") == []


def test_a_blocked_prompt_is_counted_per_person_only() -> None:
    h, tc, hdr_a, _ = two_employees()
    send(tc, hdr_a, "hello")
    h.core.kill(KillScope.CHANNEL, "BROWSER", "stop", "admin")
    check(tc, hdr_a, "chatgpt.com", "blocked one")
    h.core.m.ledger.write_pending()
    entries = sealed(h)
    (person,) = browser_usage_by_dimension(entries, "principal")
    assert (person["prompts"], person["allowed"], person["blocked"]) == (2, 1, 1)
    (project,) = browser_usage_by_dimension(entries, "project")
    assert project["submitted"] == 1 and "blocked" not in project
    total = browser_usage_total(entries)
    assert (total["prompts"], total["blocked"], total["submitted"]) == (2, 1, 1)


def test_with_no_browser_usage_nothing_is_invented() -> None:
    h, _tc, _a, _b = two_employees()
    h.core.m.ledger.write_pending()
    admin = admin_for(h)
    r = admin.get("/admin/v1/usage/breakdown?by=team&days=7", headers=HEAD).json()
    assert r["browser_items"] == []
    t = admin.get("/admin/v1/overview?days=7", headers=HEAD).json()["browser"]
    assert t["submitted"] == 0 and not ESTIMATE_FIELDS & set(t)

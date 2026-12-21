"""Claude Compliance API importer: per-person activity counts from the audit log.

Source: `GET https://api.anthropic.com/v1/compliance/activities` (documentation read
2026-12-21). Facts taken from it, and nothing else is assumed:

- Auth: header `x-api-key` with a Compliance Access Key (scope `read:compliance_activities`)
  or an Admin API key, plus `anthropic-version`.
- Query: `created_at.gte` / `created_at.lt` (RFC 3339), `limit` (default 100, up to 5000),
  one cursor `after_id`; the response has `data`, `has_more` and `last_id`.
- An activity has `id`, `created_at`, `type` and an `actor`. A person is a `user_actor`
  with `email_address` and `user_id`. Other actor kinds (API keys, admin keys, system) are
  not people and are not recorded here.
- The log is kept six years, a new activity is queryable within about a minute, and there is
  no backfill before the customer enabled it. The documentation does not list every
  activity `type`, so this importer never depends on a particular one: it counts whatever
  types it is sent.

What this records, per person and UTC day: how many audit-log activities Anthropic logged
for them (`compliance_events`) and how many of each type (`type_<name>`). That is activity
evidence for compliance review. It has no tokens and no cost (those come from the Analytics
API importer) and it carries no prompt text. It never touches a budget and is not governed
usage, so it cannot double-count the hook decisions or the vendor token figures: it has its
own vendor name and no `logical_key`, so the usage rollups ignore it.

One id per person-day (`day|person`). The audit log is append-only, so a settled day is
imported once; a record sealed earlier is never edited (see `base`).
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from typing import Any

import httpx

from captain.integrations.telemetry.base import Facts, ImportFailure, ObservedRecord

VENDOR = "claude_compliance"
PAGE_SIZE = 1000  # the API allows up to 5000; a smaller page keeps one response modest
_BAD = re.compile(r"[^a-z0-9_]+")


def type_fact(activity_type: str) -> str:
    """A safe fact name for an activity type: `chat_created` becomes `type_chat_created`."""
    return "type_" + (_BAD.sub("_", activity_type.strip().lower()).strip("_")[:60] or "unknown")


def _person(activity: dict[str, Any]) -> str | None:
    actor = activity.get("actor")
    if not isinstance(actor, dict) or actor.get("type") != "user_actor":
        return None
    who = actor.get("email_address") or actor.get("user_id")
    return who.strip() if isinstance(who, str) and who.strip() else None


class ClaudeComplianceActivities:
    vendor = VENDOR

    def __init__(
        self,
        compliance_key: str,
        *,
        base_url: str = "https://api.anthropic.com",
        version: str = "2026-10-21",
        transport: httpx.BaseTransport | None = None,
        max_pages: int = 500,
    ) -> None:
        if not base_url.startswith("https://") and "127.0.0.1" not in base_url:
            raise ValueError("the Anthropic Compliance API must be reached over https")
        self._base = base_url.rstrip("/")
        self._headers = {"x-api-key": compliance_key, "anthropic-version": version}
        self._max_pages = max_pages
        self._c = httpx.Client(
            timeout=httpx.Timeout(30.0, connect=5.0), follow_redirects=False, transport=transport
        )

    def _get(self, params: dict[str, Any]) -> dict[str, Any]:
        try:
            r = self._c.get(
                f"{self._base}/v1/compliance/activities", params=params, headers=self._headers
            )
        except httpx.HTTPError as e:
            raise ImportFailure(f"Anthropic Compliance API unreachable: {type(e).__name__}") from e
        if r.status_code != 200:
            raise ImportFailure(f"Anthropic Compliance API answered HTTP {r.status_code}")
        try:
            body = r.json()
        except ValueError as e:
            raise ImportFailure("Anthropic Compliance API sent invalid JSON") from e
        if not isinstance(body, dict) or not isinstance(body.get("data"), list):
            raise ImportFailure("Anthropic Compliance API sent an unexpected response")
        return body

    def fetch(self, day: date) -> Iterator[ObservedRecord]:
        start = datetime(day.year, day.month, day.day, tzinfo=UTC)
        params: dict[str, Any] = {
            "created_at.gte": start.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "created_at.lt": (start + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "limit": PAGE_SIZE,
        }
        counts: dict[str, dict[str, int]] = {}
        seen: set[str] = set()  # an activity id seen twice (a cursor overlap) counts once
        for _ in range(self._max_pages):
            body = self._get(params)
            for act in body["data"]:
                if not isinstance(act, dict):
                    continue
                aid, who = act.get("id"), _person(act)
                if not who or not isinstance(aid, str) or aid in seen:
                    continue
                seen.add(aid)
                kind = act.get("type")
                per = counts.setdefault(who, {})
                key = type_fact(kind if isinstance(kind, str) else "")
                per[key] = per.get(key, 0) + 1
            last = body.get("last_id")
            if not body.get("has_more"):
                break
            if not isinstance(last, str) or not last or params.get("after_id") == last:
                raise ImportFailure("Anthropic Compliance API paging did not advance")
            params = {**params, "after_id": last}
        else:
            raise ImportFailure("too many pages; stopping")
        for who, per in counts.items():
            facts: Facts = {"compliance_events": sum(per.values()), **per}
            yield ObservedRecord(VENDOR, f"{day}|{who}", day, who, facts=facts)

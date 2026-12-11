"""Claude Enterprise (Claude for Work) analytics importer: per-person daily activity.

Source: `GET /v1/organizations/analytics/users` (documentation read 2026-12-11). Per the
documentation:
- Claude Enterprise organisations only, with an Analytics API key (scope `read:analytics`)
  created by the primary owner in claude.ai. Claude Team has no such API.
- `date` is one UTC day (from 2026-01-01); `limit` up to 1000; `next_page` is sent back
  as `page` until it is null.
- Each row has `user` (`email_address`, `id`) and activity counters per product. It has
  no tokens and no cost, so none are recorded.
- A day is typically available about 13:30 UTC the next day (a too-recent date answers 400)
  and may be revised by a few percent afterwards. A day already imported is not re-read.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date
from typing import Any

import httpx

from captain.integrations.telemetry.base import Facts, ImportFailure, ObservedRecord

VENDOR = "claude_enterprise"

# fact name -> path in a row. Counters that are missing or null count as 0.
COUNTERS = {
    "chat_messages": ("chat_metrics", "message_count"),
    "chat_conversations": ("chat_metrics", "distinct_conversation_count"),
    "files_uploaded": ("chat_metrics", "distinct_files_uploaded_count"),
    "connectors_used": ("chat_metrics", "connectors_used_count"),
    "code_sessions": ("claude_code_metrics", "core_metrics", "distinct_session_count"),
    "code_commits": ("claude_code_metrics", "core_metrics", "commit_count"),
    "code_pull_requests": ("claude_code_metrics", "core_metrics", "pull_request_count"),
    "code_lines_added": ("claude_code_metrics", "core_metrics", "lines_of_code", "added_count"),
    "cowork_sessions": ("cowork_metrics", "distinct_session_count"),
    "cowork_messages": ("cowork_metrics", "message_count"),
    "cowork_actions": ("cowork_metrics", "action_count"),
    "design_messages": ("design_metrics", "message_count"),
    "science_messages": ("science_metrics", "message_count"),
    "excel_messages": ("office_metrics", "excel", "message_count"),
    "outlook_messages": ("office_metrics", "outlook", "message_count"),
    "powerpoint_messages": ("office_metrics", "powerpoint", "message_count"),
    "word_messages": ("office_metrics", "word", "message_count"),
    "web_searches": ("web_search_count",),
}


def _count(row: Any, path: tuple[str, ...]) -> int:
    for key in path:
        row = row.get(key) if isinstance(row, dict) else None
    return int(row) if isinstance(row, int | float) and not isinstance(row, bool) else 0


class ClaudeEnterpriseAnalytics:
    vendor = VENDOR

    def __init__(
        self,
        analytics_key: str,
        *,
        base_url: str = "https://api.anthropic.com",
        version: str = "2026-10-21",
        transport: httpx.BaseTransport | None = None,
        max_pages: int = 200,
    ) -> None:
        if not base_url.startswith("https://") and "127.0.0.1" not in base_url:
            raise ValueError("the Anthropic Analytics API must be reached over https")
        self._base = base_url.rstrip("/")
        self._headers = {
            "Authorization": f"Bearer {analytics_key}",
            "anthropic-version": version,
        }
        self._max_pages = max_pages
        self._c = httpx.Client(
            timeout=httpx.Timeout(30.0, connect=5.0), follow_redirects=False, transport=transport
        )

    def _get(self, params: dict[str, Any]) -> dict[str, Any]:
        try:
            r = self._c.get(
                f"{self._base}/v1/organizations/analytics/users",
                params=params,
                headers=self._headers,
            )
        except httpx.HTTPError as e:
            raise ImportFailure(f"Anthropic Analytics API unreachable: {type(e).__name__}") from e
        if r.status_code != 200:
            raise ImportFailure(f"Anthropic Analytics API answered HTTP {r.status_code}")
        try:
            body = r.json()
        except ValueError as e:
            raise ImportFailure("Anthropic Analytics API sent invalid JSON") from e
        if not isinstance(body, dict) or not isinstance(body.get("data"), list):
            raise ImportFailure("Anthropic Analytics API sent an unexpected response")
        return body

    def fetch(self, day: date) -> Iterator[ObservedRecord]:
        params: dict[str, Any] = {"date": day.isoformat(), "limit": 1000}
        for _ in range(self._max_pages):
            body = self._get(params)
            for row in body["data"]:
                if not isinstance(row, dict):
                    continue
                user = row.get("user") or {}
                who = user.get("email_address") or user.get("id")
                facts: Facts = {name: _count(row, path) for name, path in COUNTERS.items()}
                if who and any(facts.values()):  # a seat with no activity is not usage
                    yield ObservedRecord(VENDOR, f"{day}|{who}", day, who, facts=facts)
            if not body.get("next_page"):
                return
            params = {**params, "page": body["next_page"]}
        raise ImportFailure("too many pages; stopping")

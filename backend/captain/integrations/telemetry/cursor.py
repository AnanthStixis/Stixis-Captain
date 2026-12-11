"""Cursor team usage importer (per person and model, per day).

Source: Cursor Admin API `POST /teams/filtered-usage-events` (documentation read 2026-12-11;
cursor.com redirects its Admin API page to docs.grok.com, which still names
`https://api.cursor.com`). Per the documentation:
- HTTP Basic: the team API key is the user name, the password is empty.
- `startDate` / `endDate` are epoch milliseconds, both inclusive; `page` / `pageSize`
  (max 1000); `pagination.hasNextPage`.
- Each event has `timestamp` (epoch ms, as a string), `userEmail` or a service account,
  `model`, optional `tokenUsage` (`inputTokens`, `outputTokens`, `cacheReadTokens`,
  `cacheWriteTokens`), `requestsCosts` (request units) and `chargedCents` (cents, may be
  fractional).
- 60 requests a minute per team; poll at most once an hour.

Events carry no id of their own, so a day is summed per person and model: the sum is the
record, and importing the day again changes nothing.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

import httpx

from captain.core.models import TokenUsage
from captain.integrations.telemetry.base import ImportFailure, ObservedRecord

VENDOR = "cursor"
CENTS_TO_MICRO = 10_000


def _num(v: Any) -> float:
    return float(v) if isinstance(v, int | float) and not isinstance(v, bool) else 0.0


@dataclass
class _Sum:
    events: int = 0
    input: int = 0
    output: int = 0
    cache_read: int = 0
    cache_write: int = 0
    cents: float = 0.0
    request_units: float = 0.0

    def add(self, e: dict[str, Any]) -> None:
        t = e.get("tokenUsage") or {}
        self.events += 1
        self.input += int(_num(t.get("inputTokens")))
        self.output += int(_num(t.get("outputTokens")))
        self.cache_read += int(_num(t.get("cacheReadTokens")))
        self.cache_write += int(_num(t.get("cacheWriteTokens")))
        self.cents += _num(e.get("chargedCents"))
        self.request_units += _num(e.get("requestsCosts"))


class CursorUsage:
    vendor = VENDOR

    def __init__(
        self,
        api_key: str,
        *,
        base_url: str = "https://api.cursor.com",
        transport: httpx.BaseTransport | None = None,
        max_pages: int = 200,
    ) -> None:
        if not base_url.startswith("https://") and "127.0.0.1" not in base_url:
            raise ValueError("the Cursor Admin API must be reached over https")
        self._base = base_url.rstrip("/")
        self._max_pages = max_pages
        self._c = httpx.Client(
            auth=(api_key, ""),
            timeout=httpx.Timeout(30.0, connect=5.0),
            follow_redirects=False,
            transport=transport,
        )

    def _post(self, body: dict[str, Any]) -> dict[str, Any]:
        try:
            r = self._c.post(f"{self._base}/teams/filtered-usage-events", json=body)
        except httpx.HTTPError as e:
            raise ImportFailure(f"Cursor Admin API unreachable: {type(e).__name__}") from e
        if r.status_code != 200:
            raise ImportFailure(f"Cursor Admin API answered HTTP {r.status_code}")
        try:
            out = r.json()
        except ValueError as e:
            raise ImportFailure("Cursor Admin API sent invalid JSON") from e
        if not isinstance(out, dict) or not isinstance(out.get("usageEvents"), list):
            raise ImportFailure("Cursor Admin API sent an unexpected response")
        return out

    def fetch(self, day: date) -> Iterator[ObservedRecord]:
        start = int(datetime.combine(day, time(), tzinfo=UTC).timestamp() * 1000)
        end = start + int(timedelta(days=1).total_seconds() * 1000) - 1
        sums: dict[tuple[str, str], _Sum] = {}
        for page in range(1, self._max_pages + 1):
            body = self._post({"startDate": start, "endDate": end, "page": page, "pageSize": 1000})
            for e in body["usageEvents"]:
                if not isinstance(e, dict):
                    continue
                who = (
                    e.get("userEmail")
                    or e.get("serviceAccountName")
                    or e.get("serviceAccountId")
                    or ""
                )
                sums.setdefault((str(who), str(e.get("model") or "")), _Sum()).add(e)
            if not (body.get("pagination") or {}).get("hasNextPage"):
                break
        else:
            raise ImportFailure("too many pages; stopping")
        for (who, model), s in sorted(sums.items()):
            yield ObservedRecord(
                VENDOR,
                f"{day}|{who}|{model}",
                day,
                who or None,
                model=model or None,
                tokens=TokenUsage(
                    input_tokens=s.input,
                    output_tokens=s.output,
                    cached_input_tokens=s.cache_read,
                ),
                cost_micro=round(s.cents * CENTS_TO_MICRO),
                facts={
                    "events": s.events,
                    "cache_write_tokens": s.cache_write,
                    "request_units": round(s.request_units, 4),
                },
            )

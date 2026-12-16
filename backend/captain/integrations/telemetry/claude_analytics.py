"""Claude Enterprise Analytics API importer: actual per-user, per-model tokens and cost.

Source: Anthropic's Claude Enterprise Analytics API, endpoints `GET
/v1/organizations/analytics/usage` and `GET /v1/organizations/analytics/cost`
(reference pages checked 2026-12; both are beta). Facts taken from those pages:

- Auth: an Analytics API key (scope `read:analytics`, created by the Primary Owner),
  sent in the `x-api-key` header as the Analytics API guide documents, with
  `anthropic-version` and the required `anthropic-beta: analytics-usage-cost-2026-08-24`.
  An Admin API key cannot call this API. (The endpoint reference pages show a Bearer header
  in their curl examples; `auth_header` switches to it if your organisation needs that.)
- Query: `starting_at` (inclusive), `ending_at` (exclusive, at most 31 days later),
  `time_bucket_width=1d`, `group_by[]`, `limit` (max 1000), cursor `page` from `next_page`.
  A stale cursor answers HTTP 410: start again from the first page.
- Usage rows: `group` (actor, model, ...) and `usage` {uncached_input_tokens,
  cache_creation {ephemeral_5m_input_tokens, ephemeral_1h_input_tokens},
  cache_read_input_tokens, output_tokens, total_tokens, requests, server_tool_use}.
- Cost rows: `cost` {amount, list_amount, currency, requests}. `amount` is a string in
  fractional CENTS of USD (post-discount, pre-credit).
- Data refreshes about every 4 hours and `data_refreshed_at` is the watermark: data after
  it is incomplete. Values can be revised until about 7 days after the end of the calendar
  month.

What this importer guarantees:

- Grouping is by actor, model and product only. `rbac_group_id` is never requested: a user
  in several groups could appear in each group's row, and the same usage would be counted
  twice. Rows are matched on (actor, day, model, product); a repeated key replaces, never
  adds. A service account or API key is its own actor: it is never merged into another
  one and never shown as a person.
- Not reported is never zero. A usage row without a cost row records `cost_reported`
  False and `cost_micro` None (and the reverse for tokens); the report shows "Not
  Available".
- Tokens follow Captain's canonical `TokenUsage` (see `base.vendor_tokens`): `input_tokens`
  is ALL prompt tokens (uncached + cache creation + cache reads), cache reads are the
  `cached_input_tokens` subset and cache creation the `cache_write_tokens` subset. The
  vendor's own `total_tokens` is kept as `provider_total_tokens`; nothing is re-added.
- A day is imported only when `data_refreshed_at` covers the whole day, so a half-filled
  day is never recorded.
- Revisions: the ledger ignores an event id it has already sealed and sealed entries are
  never edited. So every change in a day's figures must be a new id. The worker's state
  store remembers the last figures and a revision counter per user-day-model: unchanged
  figures repeat the same id (ignored), changed figures get the next number, so A, B, A
  again are three separate events. All revisions share one `logical_key`;
  `vendor_rollup.latest_revisions` keeps only the newest per key.
"""

from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Callable, Iterator
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any, Protocol

import httpx

from captain.core.models import TokenUsage
from captain.integrations.telemetry.base import (
    Facts,
    ImportFailure,
    ObservedRecord,
    vendor_tokens,
)

VENDOR = "anthropic_claude_enterprise"
BETA = "analytics-usage-cost-2026-08-24"
EARLIEST_DAY = date(2026, 1, 1)  # the API holds nothing earlier
CENTS_TO_MICRO = Decimal(10_000)  # 1 cent = 0.01 USD = 10,000 millionths
USAGE_PATH = "/v1/organizations/analytics/usage"
COST_PATH = "/v1/organizations/analytics/cost"


class RevisionStore(Protocol):
    """Remembers, per user-day-model, the figures last sealed and how many revisions there
    have been. The worker's shared state store provides it."""

    def get(self, key: str) -> dict[str, Any] | None: ...
    def mark(self, key: str, info: dict[str, Any]) -> None: ...


class _CursorExpired(Exception):
    """HTTP 410: the page cursor went stale after a data refresh."""


def _int(v: Any) -> int | None:
    return int(v) if isinstance(v, int | float) and not isinstance(v, bool) else None


def _micro(amount: Any) -> int | None:
    """Fractional cents (string or number) -> millionths of a dollar. None if unusable."""
    try:
        d = Decimal(str(amount))
    except (InvalidOperation, ValueError):
        return None
    if not d.is_finite() or d < 0:
        return None
    return int((d * CENTS_TO_MICRO).to_integral_value())


def _ts(v: Any) -> datetime | None:
    if not isinstance(v, str):
        return None
    try:
        t = datetime.fromisoformat(v.replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=UTC)


def _iso(t: datetime) -> str:
    return t.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


class ClaudeEnterpriseAnalytics:
    vendor = VENDOR
    # Values stay revisable for ~7 days after month end, so a scheduled run re-imports this
    # many recent days (see ScheduledImport.refresh_days). Re-imports are idempotent.
    default_refresh_days = 38

    def __init__(
        self,
        analytics_key: str,
        *,
        base_url: str = "https://api.anthropic.com",
        version: str = "2026-10-21",
        auth_header: str = "x-api-key",
        transport: httpx.BaseTransport | None = None,
        max_pages: int = 200,
        pace_s: float = 1.1,  # the API allows 60 requests a minute across the organisation
        retries: int = 3,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if not base_url.startswith("https://") and "127.0.0.1" not in base_url:
            raise ValueError("the Claude Enterprise Analytics API must be reached over https")
        if not analytics_key:
            raise ValueError("an Analytics API key is required")
        self._base = base_url.rstrip("/")
        self._headers = {
            auth_header: analytics_key,
            "anthropic-version": version,
            "anthropic-beta": BETA,
        }
        self._max_pages, self._pace, self._retries, self._sleep = max_pages, pace_s, retries, sleep
        self._rev: RevisionStore | None = None
        self._c = httpx.Client(
            timeout=httpx.Timeout(30.0, connect=5.0), follow_redirects=False, transport=transport
        )

    def bind_revisions(self, store: RevisionStore) -> None:
        """Give the importer a place to remember the last figures it sealed per key."""
        self._rev = store

    def _source_id(self, logical: str, digest: str) -> str:
        """Event id part that changes whenever the vendor's figures change, even back to an
        earlier value (A, then B, then A again is three revisions, not two). Sealed events are
        never edited, so each change must be a new id. Same figures again keep the same id."""
        if self._rev is None:  # one-off run without stored state: revisions are told by figures
            return f"{logical}|r:{digest}"
        key = "ce-rev|" + hashlib.sha256(logical.encode()).hexdigest()[:40]
        last = self._rev.get(key)
        n = 1
        if isinstance(last, dict) and isinstance(last.get("n"), int):
            n = last["n"] if last.get("hash") == digest else last["n"] + 1
        if not (isinstance(last, dict) and last.get("n") == n and last.get("hash") == digest):
            self._rev.mark(key, {"n": n, "hash": digest})
        return f"{logical}|r{n}:{digest}"

    # ------------------------------------------------------------------ HTTP
    def _get(self, path: str, params: dict[str, Any]) -> dict[str, Any]:
        for attempt in range(self._retries + 1):
            self._sleep(self._pace)
            try:
                r = self._c.get(f"{self._base}{path}", params=params, headers=self._headers)
            except httpx.HTTPError as e:
                raise ImportFailure(f"Claude Analytics API unreachable: {type(e).__name__}") from e
            if r.status_code in (429, 503) and attempt < self._retries:
                try:
                    wait = min(float(r.headers.get("retry-after", "5")), 30.0)
                except ValueError:
                    wait = 5.0
                self._sleep(wait)
                continue
            if r.status_code == 410:
                raise _CursorExpired
            if r.status_code != 200:
                raise ImportFailure(f"Claude Analytics API answered HTTP {r.status_code}")
            try:
                body = r.json()
            except ValueError as e:
                raise ImportFailure("Claude Analytics API sent invalid JSON") from e
            if not isinstance(body, dict) or not isinstance(body.get("data"), list):
                raise ImportFailure("Claude Analytics API sent an unexpected response")
            return body
        raise ImportFailure("Claude Analytics API kept refusing (rate limit); try later")

    def _pull(
        self, path: str, params: dict[str, Any]
    ) -> tuple[list[dict[str, Any]], datetime | None]:
        """Every row for the window, plus the data_refreshed_at watermark (oldest seen)."""
        for _ in range(3):  # a stale cursor restarts the whole listing
            try:
                return self._pull_once(path, params)
            except _CursorExpired:
                continue
        raise ImportFailure("Claude Analytics API page cursor kept expiring")

    def _pull_once(
        self, path: str, params: dict[str, Any]
    ) -> tuple[list[dict[str, Any]], datetime | None]:
        rows: list[dict[str, Any]] = []
        mark: datetime | None = None
        marks: list[datetime | None] = []
        p = dict(params)
        for _ in range(self._max_pages):
            body = self._get(path, p)
            rows.extend(r for r in body["data"] if isinstance(r, dict))
            marks.append(_ts(body.get("data_refreshed_at")))
            if not body.get("has_more") or not body.get("next_page"):
                mark = None if any(m is None for m in marks) else min(m for m in marks if m)
                return rows, mark
            p = {**params, "page": body["next_page"]}
        raise ImportFailure("too many pages; stopping")

    # ---------------------------------------------------------------- records
    def fetch(self, day: date) -> Iterator[ObservedRecord]:
        if day < EARLIEST_DAY:
            raise ImportFailure(f"the Analytics API holds nothing before {EARLIEST_DAY}")
        start = datetime(day.year, day.month, day.day, tzinfo=UTC)
        end = start + timedelta(days=1)
        params: dict[str, Any] = {
            "starting_at": _iso(start),
            "ending_at": _iso(end),
            "time_bucket_width": "1d",
            # Who, which model, which product (chat, Claude Code, Cowork ...). Never
            # rbac_group_id: groups overlap and the same usage would be counted twice.
            "group_by[]": ["actor", "model", "product"],
            "limit": 1000,
        }
        usage_rows, mark_u = self._pull(USAGE_PATH, params)
        cost_rows, mark_c = self._pull(COST_PATH, params)
        if mark_u is None or mark_c is None or min(mark_u, mark_c) < end:
            return  # no export covers this whole day yet: record nothing, retry on a later run
        refreshed = _iso(min(mark_u, mark_c))
        usage = self._index(usage_rows, day, "usage")
        cost = self._index(cost_rows, day, "cost")
        for key in sorted(usage.keys() | cost.keys(), key=lambda k: (k[0], k[1] or "", k[2] or "")):
            yield self._record(day, key, usage.get(key), cost.get(key), refreshed)

    @staticmethod
    def _identity(g: dict[str, Any]) -> tuple[str, str | None, str]:
        """(stable id, email if the actor is a person, actor type) for one row's group.

        A user is told apart by user id; a service account by its own id; any other actor
        (API key, federated identity) by whatever id the vendor gives it. Two different
        actors never share an id, and only a user can carry an email."""
        actor = g.get("actor") if isinstance(g.get("actor"), dict) else {}
        kind = str(actor.get("type") or g.get("actor_type") or "unattributed")
        ident = (
            actor.get("user_id")
            or actor.get("service_account_id")
            or actor.get("api_key_id")
            or actor.get("id")
            or actor.get("email_address")
        )
        if not ident:
            ident = g.get("actor_type") or "unattributed"
        email = actor.get("email_address") if kind == "user_actor" else None
        return str(ident), (email if isinstance(email, str) else None), kind

    @staticmethod
    def _index(
        rows: list[dict[str, Any]], day: date, field: str
    ) -> dict[tuple[str, str | None, str | None], dict[str, Any]]:
        """(actor, model, product) -> row. A repeated key replaces the earlier row, never
        adds to it."""
        out: dict[tuple[str, str | None, str | None], dict[str, Any]] = {}
        for row in rows:
            t = _ts(row.get("starting_at"))
            if t is not None and t.date() != day:
                continue  # a bucket that is not this day
            if not isinstance(row.get(field), dict):
                continue
            g = row.get("group") if isinstance(row.get("group"), dict) else {}
            ident, email, kind = ClaudeEnterpriseAnalytics._identity(g)
            row = {**row, "_email": email, "_kind": kind}
            model = g.get("model") if isinstance(g.get("model"), str) else None
            product = g.get("product") if isinstance(g.get("product"), str) else None
            out[(ident, model, product)] = row
        return out

    def _record(
        self,
        day: date,
        key: tuple[str, str | None, str | None],
        urow: dict[str, Any] | None,
        crow: dict[str, Any] | None,
        refreshed: str,
    ) -> ObservedRecord:
        ident, model, product = key
        email = (urow or crow or {}).get("_email")
        facts: Facts = {
            "source": "claude_enterprise_analytics",
            "data_refreshed_at": refreshed,
            "product": product,
            "actor_type": (urow or crow or {}).get("_kind"),
        }

        tokens: TokenUsage | None = None
        fig: dict[str, Any] = {}
        u = urow["usage"] if urow else None
        if isinstance(u, dict):
            cc = u.get("cache_creation") if isinstance(u.get("cache_creation"), dict) else {}
            unc = _int(u.get("uncached_input_tokens")) or 0
            c5 = _int(cc.get("ephemeral_5m_input_tokens")) or 0
            c1 = _int(cc.get("ephemeral_1h_input_tokens")) or 0
            cr = _int(u.get("cache_read_input_tokens")) or 0
            out = _int(u.get("output_tokens")) or 0
            vendor_total = _int(u.get("total_tokens"))
            tokens = vendor_tokens(
                uncached=unc,
                cache_read=cr,
                output=out,
                cache_write=c5 + c1,
                provider_total=vendor_total,
            )
            tool = u.get("server_tool_use") if isinstance(u.get("server_tool_use"), dict) else {}
            fig.update(
                uncached_input_tokens=unc,
                cache_creation_5m_tokens=c5,
                cache_creation_1h_tokens=c1,
                cache_read_tokens=cr,
                output_tokens=out,
                total_tokens=vendor_total,
                requests=_int(u.get("requests")),
                web_search_requests=_int(tool.get("web_search_requests")),
            )
            facts["tokens_consistent"] = (
                None if vendor_total is None else vendor_total == unc + c5 + c1 + cr + out
            )
        facts["tokens_reported"] = tokens is not None

        cost_micro: int | None = None
        c = crow["cost"] if crow else None
        if isinstance(c, dict) and c.get("currency") == "USD":
            cost_micro = _micro(c.get("amount"))
            fig["list_cost_micro"] = _micro(c.get("list_amount"))
        facts["cost_reported"] = cost_micro is not None
        fig["cost_micro"] = cost_micro

        facts.update(fig)
        logical = f"{day.isoformat()}|{ident}|{model or '-'}|{product or '-'}"
        facts["logical_key"] = logical
        digest = hashlib.sha256(json.dumps(fig, sort_keys=True, default=str).encode()).hexdigest()[
            :12
        ]
        return ObservedRecord(
            VENDOR,
            self._source_id(logical, digest),
            day,
            email or ident,
            model=model,
            tokens=tokens,
            cost_micro=cost_micro,
            facts=facts,
        )

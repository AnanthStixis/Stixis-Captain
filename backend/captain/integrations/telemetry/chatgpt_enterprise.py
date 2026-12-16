"""ChatGPT Enterprise Daily Usage importer: per-employee tokens and reported cost.

STATUS: THE ROUTE AND THE FIELD NAMES BELOW ARE CONFIRMED BY OPENAI'S OWN MIGRATION GUIDE
(learn.chatgpt.com/docs/enterprise/analytics-api-migration, checked 2026-12-14). The Admin API
reference itself is behind a sign-in; two details the guide does not give are still assumed and
are marked below. Real imports stay off until `ENABLE_ENV` is set, and the first live run is
checked with `--shape` (see `describe_shape`), which prints the response's structure with every
value removed.

Confirmed by OpenAI's documentation:
- base URL https://api.chatgpt.com, route /v1/analytics/workspaces/{workspace_id}/usage, header
  `Authorization: Bearer <admin key>`;
- a workspace-scoped Admin key with the scope `enterprise.analytics.usage.read` set to Read (the
  Codex-only scope does not work), and the endpoint must be enabled for the workspace first;
- `start_time` / `end_time` (unix seconds at UTC midnight, end exclusive), `limit` (default 1,000,
  at most 30,000), `page` (the previous `next_page`); `group=workspace` gives one row per day,
  leaving it out gives one row per user;
- the envelope `object`, `data`, `has_more`, `next_page`;
- on a row: `user_id`, `actor` (with `actor.email`), `totals` (with `chats`, `messages`,
  `credits`, `cost_usd`, `estimated_cost_usd` and the token fields `uncached_text_input_tokens`,
  `cached_text_input_tokens`, `text_output_tokens`, `text_total_tokens`), `clients` (each with
  `client_id`) and `models`, both at the row level;
- a token field may be left out: that means no figure is available, not zero;
  `estimated_cost_usd` is left out for USD-only usage.

STILL ASSUMED (check on the first live run): the key that names a model inside `models[]`
(`MODEL`), and whether the token and cost figures sit in `totals`, in each `models[]` item, or
both. Both cases are read; a row with no readable model name is recorded once for the day.

What this importer guarantees (the same rules as every vendor importer here):
- Reported figures only. A token or cost figure the vendor did not send is "not reported"
  (None), never 0, and is never estimated. Credits are kept as a separate fact and are never
  turned into dollars. `estimated_cost_usd` is kept as its own fact and is never used as the
  cost: only `cost_usd` becomes the cost.
- Tokens follow Captain's canonical `TokenUsage` (see `base.vendor_tokens`): cached input
  is a subset of `input_tokens`, and the vendor's own `total_tokens` is kept as
  `provider_total_tokens`; nothing is added on top of it.
- A repeated (employee, model) key in one day replaces, never adds.
- Only complete UTC days are read. Revisions: every change in a day's figures is a new event
  id with the same `logical_key` (see `_source_id`); readers keep only the newest.
"""

from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Callable, Iterator, Mapping
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any, Protocol

import httpx

from captain.integrations.telemetry.base import (
    Facts,
    ImportFailure,
    ObservedRecord,
    vendor_tokens,
)

VENDOR = "openai_chatgpt_enterprise"

# ---- Confirmed by OpenAI's own documentation -------------------------------------------
REQUIRED_SCOPE = "enterprise.analytics.usage.read"
BASE_URL = "https://api.chatgpt.com"
USAGE_PATH = "/v1/analytics/workspaces/{workspace_id}/usage"
AUTH_HEADER = "Authorization"  # sent as "Bearer <key>"
PARAM_START, PARAM_END = "start_time", "end_time"  # UTC-midnight unix seconds; end exclusive
PARAM_LIMIT, PARAM_PAGE = "limit", "page"
MAX_LIMIT = 30_000
ROWS = "data"  # list of per-user rows (per-day rows when group=workspace, which is not used)
HAS_MORE, NEXT_PAGE = "has_more", "next_page"
USER_ID, ACTOR, EMAIL = "user_id", "actor", "email"  # the email is `actor.email`
TOTALS, MODELS, CLIENTS, CLIENT_ID = "totals", "models", "clients", "client_id"
M_UNCACHED, M_CACHED = "uncached_text_input_tokens", "cached_text_input_tokens"
M_OUTPUT, M_TOTAL = "text_output_tokens", "text_total_tokens"
M_COST_USD, M_CREDITS, M_EST_COST = "cost_usd", "credits", "estimated_cost_usd"
M_CHATS, M_MESSAGES = "chats", "messages"
# ---- Still assumed: the guide does not name it -------------------------------------------
MODEL = "model"  # the key that names a model inside a `models[]` item
# -------------------------------------------------------------------------------------

# Real imports are off until someone has checked the contract above against OpenAI's
# reference and a live key. Setting this to exactly this value is the explicit "I did".
ENABLE_ENV = "CAPTAIN_CHATGPT_ENTERPRISE_IMPORT"
ENABLE_VALUE = "contract-verified"
KEY_ENV = "CHATGPT_ENTERPRISE_ADMIN_KEY"
WORKSPACE_ENV = "CHATGPT_ENTERPRISE_WORKSPACE_ID"

MICRO = Decimal(1_000_000)  # 1 USD = 1,000,000 Captain money units


def _merge(a: Any, b: Any) -> Any:
    if a is None:
        return b
    if isinstance(a, dict) and isinstance(b, dict):
        return {k: _merge(a.get(k), b.get(k)) for k in sorted(set(a) | set(b))}
    if a == b:
        return a
    return f"{a}|{b}" if isinstance(a, str) and isinstance(b, str) and b not in a.split("|") else a


def describe_shape(value: Any) -> Any:
    """The structure of a JSON value with every value removed: objects keep their keys, lists
    show the merged shape of their items, and a number or text becomes its type name. Safe to
    paste anywhere: no email, id, name or figure survives."""
    if isinstance(value, dict):
        return {k: describe_shape(value[k]) for k in sorted(value)}
    if isinstance(value, list):
        merged: Any = None
        for item in value[:200]:
            merged = _merge(merged, describe_shape(item))
        return [merged] if merged is not None else []
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "bool"
    return {int: "int", float: "float", str: "str"}.get(type(value), type(value).__name__)


class RevisionStore(Protocol):
    def get(self, key: str) -> dict[str, Any] | None: ...
    def mark(self, key: str, info: dict[str, Any]) -> None: ...


def _int(v: Any) -> int | None:
    """A reported whole number; None for missing, null, negative or non-numeric."""
    if isinstance(v, bool) or not isinstance(v, int | float) or v < 0:
        return None
    return int(v)


def _num(v: Any) -> int | float | None:
    if isinstance(v, bool) or not isinstance(v, int | float) or v < 0:
        return None
    return v


def _usd_micro(v: Any) -> int | None:
    """Reported dollars (string or number) -> millionths of a dollar. None if unusable."""
    if v is None or isinstance(v, bool):
        return None
    try:
        d = Decimal(str(v))
    except (InvalidOperation, ValueError):
        return None
    if not d.is_finite() or d < 0:
        return None
    return int((d * MICRO).to_integral_value())


def _str(v: Any) -> str | None:
    return v if isinstance(v, str) and v.strip() else None


class ChatGptEnterpriseUsage:
    vendor = VENDOR
    # OpenAI can revise recent days (reported by third parties), so a scheduled run reads
    # this many recent days again. Re-imports of unchanged figures are ignored by the ledger.
    default_refresh_days = 3

    def __init__(
        self,
        admin_key: str,
        workspace_id: str,
        *,
        base_url: str = BASE_URL,
        transport: httpx.BaseTransport | None = None,
        max_pages: int = 200,
        page_size: int = 1000,
        pace_s: float = 0.5,
        retries: int = 3,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        if not base_url.startswith("https://") and "127.0.0.1" not in base_url:
            raise ValueError("the ChatGPT Enterprise API must be reached over https")
        if not admin_key:
            raise ValueError(f"an Admin key with the scope {REQUIRED_SCOPE} is required")
        if not workspace_id or not all(c.isalnum() or c in "-_" for c in workspace_id):
            raise ValueError("a ChatGPT workspace id is required (letters, digits, - and _)")
        self._url = f"{base_url.rstrip('/')}{USAGE_PATH.format(workspace_id=workspace_id)}"
        self._headers = {AUTH_HEADER: f"Bearer {admin_key}"}
        self._max_pages, self._page_size = max_pages, min(max(page_size, 1), MAX_LIMIT)
        self._pace, self._retries, self._sleep, self._clock = pace_s, retries, sleep, clock
        self._rev: RevisionStore | None = None
        self._c = httpx.Client(
            timeout=httpx.Timeout(30.0, connect=5.0), follow_redirects=False, transport=transport
        )

    def bind_revisions(self, store: RevisionStore) -> None:
        self._rev = store

    def _source_id(self, logical: str, digest: str) -> str:
        """Changes whenever the vendor's figures change (A, B, A again is three revisions);
        sealed events are never edited, so each change must be a new id. Same figures again
        keep the same id. Same scheme as the Claude Enterprise importer."""
        if self._rev is None:
            return f"{logical}|r:{digest}"
        key = "cg-rev|" + hashlib.sha256(logical.encode()).hexdigest()[:40]
        last = self._rev.get(key)
        n = 1
        if isinstance(last, dict) and isinstance(last.get("n"), int):
            n = last["n"] if last.get("hash") == digest else last["n"] + 1
        if not (isinstance(last, dict) and last.get("n") == n and last.get("hash") == digest):
            self._rev.mark(key, {"n": n, "hash": digest})
        return f"{logical}|r{n}:{digest}"

    # ------------------------------------------------------------------ HTTP
    def _get(self, params: dict[str, Any]) -> dict[str, Any]:
        for attempt in range(self._retries + 1):
            self._sleep(self._pace)
            try:
                r = self._c.get(self._url, params=params, headers=self._headers)
            except httpx.HTTPError as e:
                raise ImportFailure(
                    f"ChatGPT Enterprise API unreachable: {type(e).__name__}"
                ) from e
            if r.status_code in (429, 503) and attempt < self._retries:
                try:
                    wait = min(float(r.headers.get("retry-after", "5")), 30.0)
                except ValueError:
                    wait = 5.0
                self._sleep(wait)
                continue
            if r.status_code in (401, 403):
                raise ImportFailure(
                    f"ChatGPT Enterprise API refused the key (HTTP {r.status_code}): check "
                    f"the Admin key has the scope {REQUIRED_SCOPE} and the endpoint is "
                    "enabled for the workspace"
                )
            if r.status_code == 404:
                raise ImportFailure(
                    "ChatGPT Enterprise API answered HTTP 404: check the workspace id and "
                    "that the Daily Usage endpoint is enabled"
                )
            if r.status_code != 200:
                raise ImportFailure(f"ChatGPT Enterprise API answered HTTP {r.status_code}")
            try:
                body = r.json()
            except ValueError as e:
                raise ImportFailure("ChatGPT Enterprise API sent invalid JSON") from e
            if not isinstance(body, dict) or not isinstance(body.get(ROWS), list):
                raise ImportFailure("ChatGPT Enterprise API sent an unexpected response")
            return body
        raise ImportFailure("ChatGPT Enterprise API kept refusing (rate limit); try later")

    def _pull(self, day: date) -> list[dict[str, Any]]:
        start = datetime(day.year, day.month, day.day, tzinfo=UTC)
        base: dict[str, Any] = {
            PARAM_START: int(start.timestamp()),
            PARAM_END: int((start + timedelta(days=1)).timestamp()),
            PARAM_LIMIT: self._page_size,
        }
        rows: list[dict[str, Any]] = []
        params = dict(base)
        seen: set[str] = set()
        for _ in range(self._max_pages):
            body = self._get(params)
            rows.extend(r for r in body[ROWS] if isinstance(r, dict))
            cursor = body.get(NEXT_PAGE)
            if not body.get(HAS_MORE) or not cursor:
                return rows
            if not isinstance(cursor, str) or cursor in seen:
                raise ImportFailure("ChatGPT Enterprise API paging did not advance; stopping")
            seen.add(cursor)
            params = {**base, PARAM_PAGE: cursor}
        raise ImportFailure("too many pages; stopping")

    def shape(self, day: date) -> dict[str, Any]:
        """What the API really sends for one finished day, values removed (see describe_shape).
        The check to run once on a live workspace before trusting an import."""
        rows = self._pull(day)
        return {"rows": len(rows), "row_shape": describe_shape(rows)}

    # ---------------------------------------------------------------- records
    def fetch(self, day: date) -> Iterator[ObservedRecord]:
        now = self._clock()
        if day >= now.astimezone(UTC).date():
            return  # a day still in progress is never recorded
        rows = self._pull(day)
        refreshed = now.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        found: dict[tuple[str, str | None], tuple[str | None, dict[str, Any], dict[str, Any]]] = {}
        for row in rows:
            ident, email = self._identity(row)
            if ident is None:
                continue  # a row nobody can be named for is not recorded
            for model, metrics in self._slices(row):
                found[(ident, model)] = (email, metrics, row)  # a repeated key replaces
        if rows and not found:
            # Rows came back but none names a person: the response is not shaped as expected.
            # Say so instead of quietly recording nothing (only key names, never values).
            seen = sorted({k for r in rows for k in r})[:12]
            raise ImportFailure(
                f"ChatGPT Enterprise API returned {len(rows)} row(s) but none names a user "
                f"({USER_ID} or {ACTOR}.{EMAIL}); keys on the rows: {seen}"
            )
        for (ident, model), (email, metrics, row) in sorted(
            found.items(), key=lambda kv: (kv[0][0], kv[0][1] or "")
        ):
            yield self._record(day, ident, email, model, metrics, row, refreshed)

    @staticmethod
    def _identity(row: dict[str, Any]) -> tuple[str | None, str | None]:
        """(stable id, email). The stable id keys revisions and ordering, so it is the user id
        (an email can change); the email is `actor.email` and is what a person is mapped by.
        A row with only an email is keyed by it."""
        actor = row.get(ACTOR) if isinstance(row.get(ACTOR), dict) else {}
        email = _str(actor.get(EMAIL))
        return (_str(row.get(USER_ID)) or email), email

    @staticmethod
    def _slices(row: dict[str, Any]) -> list[tuple[str | None, dict[str, Any]]]:
        """(model, metrics) pairs for one employee-day: one per model when the row breaks
        usage down by model, otherwise one for the day with no model."""
        models = row.get(MODELS)
        out: list[tuple[str | None, dict[str, Any]]] = []
        if isinstance(models, list):
            for m in models:
                name = _str(m.get(MODEL)) if isinstance(m, dict) else None
                if name is not None and isinstance(m, dict):
                    out.append((name, m.get(TOTALS) if isinstance(m.get(TOTALS), dict) else m))
        if out:
            return out
        totals = row.get(TOTALS)
        return [(None, totals if isinstance(totals, dict) else row)]

    @staticmethod
    def _clients(row: dict[str, Any]) -> list[str]:
        raw = row.get(CLIENTS)
        names = {
            n
            for c in (raw if isinstance(raw, list) else [])
            if isinstance(c, dict) and (n := _str(c.get(CLIENT_ID)))
        }
        return sorted(names)

    def _record(
        self,
        day: date,
        ident: str,
        email: str | None,
        model: str | None,
        m: dict[str, Any],
        row: dict[str, Any],
        refreshed: str,
    ) -> ObservedRecord:
        unc, cached = _int(m.get(M_UNCACHED)), _int(m.get(M_CACHED))
        out, total = _int(m.get(M_OUTPUT)), _int(m.get(M_TOTAL))
        credits, est = _num(m.get(M_CREDITS)), _num(m.get(M_EST_COST))
        cost_micro = _usd_micro(m.get(M_COST_USD))
        tokens_reported = any(v is not None for v in (unc, cached, out, total))

        tokens = vendor_tokens(uncached=unc, cache_read=cached, output=out, provider_total=total)
        clients = self._clients(row)
        facts: Facts = {
            "source": "chatgpt_enterprise_daily_usage",
            "data_refreshed_at": refreshed,  # when Captain read it; the API gives no watermark
            "product": clients[0] if len(clients) == 1 else None,
            "clients": ",".join(clients) or None,
            "actor_type": "user",
            "tokens_reported": tokens_reported,
            "cost_reported": cost_micro is not None,
            "uncached_input_tokens": unc,
            "cache_read_tokens": cached,
            "output_tokens": out,
            "total_tokens": total,
            "cost_micro": cost_micro,
            "credits": credits,  # a separate vendor fact, never converted to dollars
            "estimated_cost_usd": est,  # never used as the cost
            "chats": _int(m.get(M_CHATS)),
            "messages": _int(m.get(M_MESSAGES)),
            # only checkable when every part was reported; a missing part is not a zero
            "tokens_consistent": (
                None
                if total is None or unc is None or cached is None or out is None
                else total == unc + cached + out
            ),
        }
        logical = f"{day.isoformat()}|{ident}|{model or '-'}"
        facts["logical_key"] = logical
        figures = {k: v for k, v in facts.items() if k not in ("data_refreshed_at", "source")}
        digest = hashlib.sha256(
            json.dumps(figures, sort_keys=True, default=str).encode()
        ).hexdigest()[:12]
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


def from_settings(env: Mapping[str, str], item: Mapping[str, Any]) -> ChatGptEnterpriseUsage:
    """The importer as the CLI and the scheduler build it. Refuses to run unless the
    operator has explicitly switched ChatGPT Enterprise imports on."""
    if env.get(ENABLE_ENV) != ENABLE_VALUE:
        raise ValueError(
            "ChatGPT Enterprise import is disabled: its API contract is not verified yet. "
            f"After checking it against OpenAI's Admin API reference, set {ENABLE_ENV}="
            f"{ENABLE_VALUE}"
        )
    key = env.get(KEY_ENV)
    workspace = str(item.get("workspace_id") or env.get(WORKSPACE_ENV) or "")
    if not key or not workspace:
        raise ValueError(f"set {KEY_ENV} and {WORKSPACE_ENV} (or workspace_id) in the environment")
    kwargs = {"base_url": item["base_url"]} if "base_url" in item else {}
    return ChatGptEnterpriseUsage(key, workspace, **kwargs)

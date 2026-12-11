"""ChatGPT Enterprise Daily Usage importer: per-employee tokens and reported cost.

STATUS: BUILT WITHOUT ACCESS TO THE AUTHENTICATED API REFERENCE. Real imports stay disabled
until the contract below is checked against it and a workspace key exists (see `ENABLE_ENV`).

What OpenAI's own pages confirm (Analytics API guide, checked 2026-12):
- a unified Daily Usage Analytics API exists for ChatGPT, Codex and Work, scoped to one
  ChatGPT workspace;
- it needs a workspace-scoped Admin key with the scope `enterprise.analytics.usage.read`
  (the Codex-only scope does not work);
- the Admin API reference is the source of truth for routes, schemas, time semantics and
  pagination. That reference is behind a sign-in and was NOT available when this was written.

EVERYTHING in the section "ASSUMED CONTRACT" below comes from third-party descriptions of the
API, not from OpenAI's reference, and must be checked on the first live run. All of it is kept
in this one file; nothing else in Captain knows these names.

What this importer guarantees (the same rules as every vendor importer here):
- Reported figures only. A token or cost figure the vendor did not send is "not reported"
  (None), never 0, and is never estimated. Credits are kept as a separate fact and are never
  turned into dollars. `estimated_cost_usd` is kept as its own fact and is never used as the
  cost: only `cost_usd` becomes the cost.
- Cached input tokens are a subset of input tokens, as in Captain's `TokenUsage`; the vendor's
  own `total_tokens` is kept as the total and nothing is added on top of it.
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

from captain.core.models import TokenUsage
from captain.integrations.telemetry.base import Facts, ImportFailure, ObservedRecord

VENDOR = "openai_chatgpt_enterprise"

# ---- Confirmed by OpenAI's own documentation -------------------------------------------
REQUIRED_SCOPE = "enterprise.analytics.usage.read"

# ---- ASSUMED CONTRACT: unconfirmed, from third-party descriptions ------------------------
BASE_URL = "https://api.chatgpt.com"
USAGE_PATH = "/v1/analytics/workspaces/{workspace_id}/usage"
AUTH_HEADER = "Authorization"  # sent as "Bearer <key>"
PARAM_START, PARAM_END = "start_time", "end_time"  # UTC-midnight unix seconds; end exclusive
PARAM_LIMIT, PARAM_PAGE = "limit", "page"
ROWS = "data"  # list of per-user, per-day rows
HAS_MORE, NEXT_PAGE = "has_more", "next_page"
USER_ID, EMAIL, USER = "user_id", "email", "user"  # identity on a row (or inside `user`)
ROW_DATE = "date"  # optional YYYY-MM-DD on a row; rows for another day are skipped
TOTALS, BY_MODEL, BY_CLIENT, MODEL = "totals", "by_model", "by_client", "model"
CLIENT = "client"
M_UNCACHED, M_CACHED = "uncached_input_tokens", "cached_input_tokens"
M_OUTPUT, M_TOTAL = "output_tokens", "total_tokens"
M_COST_USD, M_CREDITS, M_EST_COST = "cost_usd", "credits", "estimated_cost_usd"
M_CHATS, M_MESSAGES = "chats", "messages"
# -------------------------------------------------------------------------------------

# Real imports are off until someone has checked the contract above against OpenAI's
# reference and a live key. Setting this to exactly this value is the explicit "I did".
ENABLE_ENV = "CAPTAIN_CHATGPT_ENTERPRISE_IMPORT"
ENABLE_VALUE = "contract-verified"
KEY_ENV = "CHATGPT_ENTERPRISE_ADMIN_KEY"
WORKSPACE_ENV = "CHATGPT_ENTERPRISE_WORKSPACE_ID"

MICRO = Decimal(1_000_000)  # 1 USD = 1,000,000 Captain money units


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
        self._max_pages, self._page_size = max_pages, page_size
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
            if (d := _str(row.get(ROW_DATE))) is not None and d[:10] != day.isoformat():
                continue
            for model, metrics in self._slices(row):
                found[(ident, model)] = (email, metrics, row)  # a repeated key replaces
        for (ident, model), (email, metrics, row) in sorted(
            found.items(), key=lambda kv: (kv[0][0], kv[0][1] or "")
        ):
            yield self._record(day, ident, email, model, metrics, row, refreshed)

    @staticmethod
    def _identity(row: dict[str, Any]) -> tuple[str | None, str | None]:
        user = row.get(USER) if isinstance(row.get(USER), dict) else {}
        ident = _str(row.get(USER_ID)) or _str(user.get(USER_ID)) or _str(user.get("id"))
        email = _str(row.get(EMAIL)) or _str(user.get(EMAIL))
        ident = ident or email
        return ident, email

    @staticmethod
    def _slices(row: dict[str, Any]) -> list[tuple[str | None, dict[str, Any]]]:
        """(model, metrics) pairs for one employee-day: one per model when the row breaks
        usage down by model, otherwise one for the day with no model."""
        models = row.get(BY_MODEL)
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
        raw = row.get(BY_CLIENT)
        names = {
            n
            for c in (raw if isinstance(raw, list) else [])
            if isinstance(c, dict) and (n := _str(c.get(CLIENT)))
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

        tokens: TokenUsage | None = None
        if any(v is not None for v in (unc, cached, out)):
            # input_tokens is all prompt tokens, cached ones included (TokenUsage's contract)
            tokens = TokenUsage(
                input_tokens=(unc or 0) + (cached or 0),
                output_tokens=out or 0,
                cached_input_tokens=cached or 0,
            )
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

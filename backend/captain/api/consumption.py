"""Budget used this period, by person, team, app, tool, AI model and cost centre.

The "Budget used" panel on Usage. One row for each person (team, app, ...) that spent
in the company budget's current period, or that has a spending limit of its own:
- what it spent, from the costs settled in the evidence ledger;
- that spend as a share of the company budget (of all spend when the company has none);
- how much of its own limit is used, where it has one. A limit's figures are the budget
  store's, exactly as Budgets shows them, so the two pages always agree.

Only AI calls that go through Captain count: they are the only ones a budget can stop.
A limit counts as a row's own only when its scope is exactly the one the gateway charges
(`principal:<id>`, `project:<team>`, ...), because only then does it stop that row's calls.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from captain.api.admin_queries import UsageRow

# Principal types that are not a person. An application, agent or service account owns keys
# like a person does, but it is not one: it is counted under Apps. The `app:<name>` id is the
# older way to say the same thing and is still honoured.
NON_PERSON_TYPES = frozenset({"APPLICATION", "AGENT", "SERVICE_ACCOUNT"})


def is_app(key: str, kind: str | None) -> bool:
    """True when a principal is an application, agent or service account, not a person."""
    return key.startswith("app:") or (kind or "") in NON_PERSON_TYPES


def _any(_: str, __: bool) -> bool:
    return True


def _same(k: str) -> str:
    return k


@dataclass(frozen=True, slots=True)
class Group:
    by: str  # the usage dimension (scope kind charged on every call)
    own: tuple[str, ...] = ()  # scope kinds that are a row's own limit, first match wins
    keep: Callable[[str, bool], bool] = _any  # (key, is it an app?) -> belongs to this group
    key: Callable[[str], str] = _same  # the row a key is counted in


# People and apps both own Captain keys (an app is an APPLICATION, AGENT or SERVICE_ACCOUNT
# principal, or an id like "app:<name>"; see `is_app`); teams are the team
# chosen on the key (as on Usage), or a people's-team limit of the same name; a tool is how
# the key connects (vscode, browser, claude-code, ...), so "vscode.payments.ai-dev" counts
# as vscode.
GROUPS: dict[str, Group] = {
    "people": Group("principal", ("principal",), lambda k, app: not app),
    "teams": Group("project", ("project", "team")),
    "apps": Group("principal", ("principal",), lambda k, app: app),
    "tools": Group("app", key=lambda k: k.split(".", 1)[0]),
    "models": Group("model", ("model",)),
    "cost_centres": Group("cost_centre", ("cost_centre",)),
}


def period_start(period: str, now: datetime) -> datetime:
    """The start of the budget period `now` is in, as budget buckets count it (UTC)."""
    day = now.astimezone(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    return day if period == "DAILY" else day.replace(day=1)


def _pct(part: int, whole: int) -> float | None:
    return round(100 * part / whole, 2) if whole > 0 else None


def limit_view(b: dict[str, Any]) -> dict[str, Any]:
    """A limit (as GET /budgets shows it) with its share used. Money held for calls still
    running counts as used, as on Budgets. Over 100 means an alert-only limit was passed."""
    return {
        "scope": b["scope"],
        "period": b["period"],
        "hard": b["hard"],
        "limit_micros": b["effective_limit_micros"],
        "spent_micros": b["spent_micros"],
        "reserved_micros": b["reserved_micros"],
        "used_pct": _pct(b["spent_micros"] + b["reserved_micros"], b["effective_limit_micros"])
        or 0.0,
    }


def consumption(
    budgets: list[dict[str, Any]],
    usage_by: Callable[[str, datetime], list[UsageRow]],
    now: datetime,
    limit: int = 100,
    principals: Mapping[str, tuple[str, str]] | None = None,
) -> dict[str, Any]:
    """`budgets` as GET /budgets lists them; `usage_by(dimension, since)` the settled spend
    per key from `since` until now (AdminQueries.usage_by). `principals` maps a principal id
    to (type, display name): it decides who is a person and who is an app, and the name a
    row shows. Without it a principal is an app only when its id starts with `app:`."""
    known = principals or {}

    def app_of(g: Group, key: str) -> bool:
        return g.by == "principal" and is_app(key, (known.get(key) or ("", ""))[0])

    def name_of(g: Group, key: str) -> str | None:
        return (known.get(key) or ("", ""))[1] or None if g.by == "principal" else None

    company = next((b for b in budgets if b["scope"].startswith("org:")), None)
    period = company["period"] if company else "MONTHLY"
    since = period_start(period, now)
    by_scope = {b["scope"]: b for b in budgets}
    cache: dict[str, list[UsageRow]] = {}

    def rows(by: str) -> list[UsageRow]:
        if by not in cache:
            cache[by] = usage_by(by, since)
        return cache[by]

    # Every settled call is charged to exactly one person or app.
    total = sum(r[4] for r in rows("principal"))
    company_limit = company["effective_limit_micros"] if company else 0
    groups: dict[str, dict[str, Any]] = {}
    for name, g in GROUPS.items():
        acc: dict[str, list[int]] = {}  # row -> [calls, spent, estimated]
        for key, calls, _tin, _tout, cost, est, _refused in rows(g.by):
            if calls and g.keep(key, app_of(g, key)):
                a = acc.setdefault(g.key(key), [0, 0, 0])
                a[0], a[1], a[2] = a[0] + calls, a[1] + cost, a[2] + est
        for b in budgets:  # a limit of its own shows even before anything is spent
            kind, _, target = b["scope"].partition(":")
            if kind in g.own and g.keep(target, app_of(g, target)):
                acc.setdefault(target, [0, 0, 0])
        items: list[dict[str, Any]] = []
        for k, (calls, spent, est) in acc.items():
            own = next(
                (by_scope[s] for s in (f"{kind}:{k}" for kind in g.own) if s in by_scope), None
            )
            items.append(
                {
                    "key": k,
                    "name": name_of(g, k),
                    "calls": calls,
                    "spent_micros": spent,
                    "estimated_micros": est,
                    "pct_of_company": _pct(spent, company_limit) if company else None,
                    "pct_of_spend": _pct(spent, total) or 0.0,
                    "own": limit_view(own) if own else None,
                }
            )
        items.sort(
            key=lambda i: (-i["spent_micros"], -(i["own"] or {}).get("used_pct", 0), i["key"])
        )
        groups[name] = {"items": items[:limit], "more": max(len(items) - limit, 0)}
    return {
        "period": period,
        "since": since.isoformat(),
        "company": limit_view(company) if company else None,
        "spent_micros": total,
        "groups": groups,
    }

"""Read side for vendor-reported usage: newest revision per day, then day/week/month totals.

Used by the Usage page query. Pure functions, no database.

- A vendor may revise a day after Captain imported it. The ledger keeps every sealed
  revision (they are never edited), so reading takes only the newest revision of each
  (vendor, `logical_key`) and never adds revisions together. `newest_revisions` is the one
  place that choice is made; the Usage page and the Observed page both use it. "Newest" is
  the latest `data_refreshed_at`; on an equal timestamp the entry written later to the
  ledger wins, so the answer never depends on read order.
- Weeks start on Monday; days are UTC days, as the vendor reports them. `all` is one total
  for the whole window.
- A total is None ("Not Available") when no contributing row reported it. It is never 0
  for a missing figure. `partial` is True when some, not all, contributing rows lacked it.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, Literal

# The fact every vendor-usage importer records (one id per employee, day and model). It is
# what marks an observed event as a vendor's DAILY AGGREGATE rather than one call.
LOGICAL_KEY = "v_logical_key"

Period = Literal["day", "week", "month", "all"]
GroupBy = Literal["none", "employee", "model", "employee_model"]


@dataclass(frozen=True, slots=True)
class VendorDay:
    logical_key: str
    day: date
    principal: str | None
    model: str | None
    refreshed_at: str  # vendor watermark of this revision (ISO, sorts as text)
    tokens_reported: bool
    cost_reported: bool
    # None = the vendor did not report tokens for this row (never 0). input_tokens already
    # includes cache creation (5m + 1h); cache_creation_tokens says how much of it that is.
    input_tokens: int | None
    output_tokens: int | None
    cache_read_tokens: int | None
    cache_creation_tokens: int | None
    total_tokens: int | None  # the vendor's own total
    cost_micro: int | None
    actor_type: str | None = None  # user / service account / API key, as the vendor says
    vendor: str = ""  # which importer reported it (details.vendor)


def from_event(
    principal: str | None, model: str | None, details: Mapping[str, Any]
) -> VendorDay | None:
    """Build a row from a ledger event's details; None if the importer did not record the
    vendor-usage facts. Any vendor importer qualifies by recording `logical_key` (one id per
    employee, day and model), `tokens_reported`, `cost_reported`, `data_refreshed_at` and the
    token and cost facts; nothing here is specific to one vendor."""
    if not details.get("v_logical_key"):
        return None
    tr, cr = bool(details.get("v_tokens_reported")), bool(details.get("v_cost_reported"))

    def n(k: str) -> int | None:
        v = details.get(k)
        return int(v) if tr and v is not None else None

    def add(*ks: str) -> int | None:
        parts = [n(k) for k in ks]
        return None if all(p is None for p in parts) else sum(p or 0 for p in parts)

    return VendorDay(
        logical_key=str(details["v_logical_key"]),
        day=date.fromisoformat(str(details["period"])),
        principal=principal,
        model=model,
        refreshed_at=str(details.get("v_data_refreshed_at") or ""),
        tokens_reported=tr,
        cost_reported=cr,
        input_tokens=add(
            "v_uncached_input_tokens", "v_cache_creation_5m_tokens", "v_cache_creation_1h_tokens"
        ),
        output_tokens=n("v_output_tokens"),
        cache_read_tokens=n("v_cache_read_tokens"),
        cache_creation_tokens=add("v_cache_creation_5m_tokens", "v_cache_creation_1h_tokens"),
        total_tokens=(
            int(details["v_total_tokens"])
            if tr and details.get("v_total_tokens") is not None
            else None
        ),
        cost_micro=(
            int(details["v_cost_micro"]) if cr and details.get("v_cost_micro") is not None else None
        ),
        actor_type=str(details["v_actor_type"]) if details.get("v_actor_type") else None,
        vendor=vendor_of(details),
    )


def vendor_of(details: Mapping[str, Any]) -> str:
    return str(details.get("vendor") or details.get("v_source") or "")


def newest_per_key[T](
    items: Iterable[T], key: Callable[[T], Any], rank: Callable[[T], Any]
) -> list[T]:
    """Keep, for each key, the item with the highest rank; a tie goes to the later item in
    `items`. The one revision-selection rule behind every vendor-usage report."""
    best: dict[Any, tuple[Any, int, T]] = {}
    for i, item in enumerate(items):
        k, r = key(item), rank(item)
        cur = best.get(k)
        if cur is None or (r, i) >= (cur[0], cur[1]):
            best[k] = (r, i, item)
    return [item for _r, _i, item in sorted(best.values(), key=lambda t: t[1])]


def latest_revisions(rows: Iterable[VendorDay]) -> list[VendorDay]:
    """Keep the newest revision of each (vendor, logical key). Revisions are never summed."""
    return newest_per_key(rows, lambda r: (r.vendor, r.logical_key), lambda r: r.refreshed_at)


def newest_revisions[T](entries: Iterable[T]) -> list[T]:
    """Ledger entries with every superseded vendor-usage revision removed. An entry that is
    not a vendor-usage record passes through untouched. Rank: the vendor's refresh time, then
    when the entry was written (time, partition, sequence), so equal refresh times resolve the
    same way on every read."""
    entries = list(entries)

    def details(e: Any) -> Mapping[str, Any]:
        return (getattr(e, "body", None) or {}).get("details") or {}

    def written(e: Any) -> tuple[float, str, int]:
        at = getattr(e, "recorded_at", None)
        return (
            at.timestamp() if at else 0.0,
            str(getattr(e, "partition", "")),
            int(getattr(e, "seq", 0) or 0),
        )

    revisioned = [e for e in entries if details(e).get(LOGICAL_KEY)]
    keep = {
        id(e)
        for e in newest_per_key(
            revisioned,
            lambda e: (vendor_of(details(e)), str(details(e)[LOGICAL_KEY])),
            lambda e: (str(details(e).get("v_data_refreshed_at") or ""), written(e)),
        )
    }
    return [e for e in entries if not details(e).get(LOGICAL_KEY) or id(e) in keep]


def canonical_tokens(row: VendorDay) -> tuple[int | None, int | None]:
    """(input, output) tokens in Captain's canonical sense (input includes cache creation and
    cache reads) from the vendor facts, so an event written by an older importer build reads
    the same as a new one. None for a figure the vendor did not report."""
    if row.input_tokens is None and row.cache_read_tokens is None:
        return None, row.output_tokens
    return (row.input_tokens or 0) + (row.cache_read_tokens or 0), row.output_tokens


def period_start(d: date, period: Period) -> date:
    if period == "all":
        return date.min  # one bucket for the whole window the caller chose
    if period == "day":
        return d
    if period == "week":
        return d - timedelta(days=d.weekday())  # Monday
    return d.replace(day=1)


_FIELDS = ("input_tokens", "output_tokens", "cache_read_tokens", "cache_creation_tokens")


@dataclass(slots=True)
class Totals:
    total_tokens: int | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    cache_read_tokens: int | None = None
    cache_creation_tokens: int | None = None
    cost_micro: int | None = None
    partial_tokens: bool = False
    partial_cost: bool = False
    rows: int = 0
    actor_type: str | None = None


def rollup(
    rows: Iterable[VendorDay], period: Period = "day", by: GroupBy = "none"
) -> dict[tuple[date, Any], Totals]:
    """(period start, group) -> totals, over the newest revision of each day only.

    The group is the employee, the model, nothing, or an (employee, model) pair."""
    out: dict[tuple[date, Any], Totals] = {}
    for r in latest_revisions(rows):
        group: Any = (
            r.principal
            if by == "employee"
            else r.model
            if by == "model"
            else (r.principal, r.model)
            if by == "employee_model"
            else None
        )
        t = out.setdefault((period_start(r.day, period), group), Totals())
        t.rows += 1
        t.actor_type = t.actor_type or r.actor_type
        if r.total_tokens is not None:
            t.total_tokens = (t.total_tokens or 0) + r.total_tokens
        else:
            t.partial_tokens = True
        for f in _FIELDS:
            v = getattr(r, f)
            if v is not None:
                setattr(t, f, (getattr(t, f) or 0) + v)
        if r.cost_micro is not None:
            t.cost_micro = (t.cost_micro or 0) + r.cost_micro
        else:
            t.partial_cost = True
    for t in out.values():  # partial only means something when something was reported
        t.partial_tokens = t.partial_tokens and t.total_tokens is not None
        t.partial_cost = t.partial_cost and t.cost_micro is not None
    return out

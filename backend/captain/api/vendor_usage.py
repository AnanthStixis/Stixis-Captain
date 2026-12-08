"""Vendor-reported tokens and cost for the Usage page (`module=vendor`).

Reads the OBSERVED events the Claude Enterprise importer sealed, keeps only the newest
revision of each user-day-model, and rolls them up by day, week (Monday start) or month,
per employee or per model. Actual vendor figures only: a figure the vendor did not report
is None and shows as "Not Available", never 0.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from typing import Any, cast

from captain.integrations.telemetry.vendor_rollup import Period, VendorDay, from_event, rollup

SOURCE = "Claude Enterprise Analytics API"
PROVIDER = "Claude Enterprise"
MAX_ITEMS = 500


def vendor_usage_from_entries(
    entries: Iterable[Any],
    days: int,
    period: str = "day",
    group: str = "employee",
    now: datetime | None = None,
) -> dict[str, Any]:
    since = ((now or datetime.now(UTC)) - timedelta(days=days)).date()
    rows: list[VendorDay] = []
    for e in entries:
        b = getattr(e, "body", None) or {}
        if getattr(e, "event_type", None) != "call.observed" or b.get("coverage") != "OBSERVED":
            continue
        try:
            row = from_event(b.get("principal_id"), b.get("model"), b.get("details") or {})
        except (ValueError, TypeError):  # a malformed record never breaks the page
            continue
        if row is not None and row.day >= since:
            rows.append(row)
    refreshed = max((r.refreshed_at for r in rows), default=None) or None
    # employee: one row per employee and model; model: one row per model.
    totals = rollup(
        rows, cast(Period, period), "employee_model" if group == "employee" else "model"
    )
    ordered = sorted(
        totals.items(),
        key=lambda kv: (kv[0][0], kv[1].cost_micro or 0, kv[1].total_tokens or 0),
        reverse=True,
    )
    items = [
        {
            "period_start": start.isoformat(),
            "key": key[0] if group == "employee" else key,
            "model": key[1] if group == "employee" else None,
            "provider": PROVIDER,
            "input_tokens": t.input_tokens,
            "output_tokens": t.output_tokens,
            "cache_read_tokens": t.cache_read_tokens,
            "cache_creation_tokens": t.cache_creation_tokens,
            "total_tokens": t.total_tokens,
            "cost_micros": t.cost_micro,
            "tokens_partial": t.partial_tokens,
            "cost_partial": t.partial_cost,
            "rows": t.rows,
        }
        for (start, key), t in ordered[:MAX_ITEMS]
    ]
    return {
        "module": "vendor",
        "source": SOURCE,
        "period_days": days,
        "period": period,
        "group": group,
        "week_starts_on": "monday",
        "timezone": "UTC",
        "data_refreshed_at": refreshed,
        "truncated": len(ordered) > MAX_ITEMS,
        "items": items,
    }

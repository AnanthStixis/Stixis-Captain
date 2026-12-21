"""Vendor-reported tokens and cost for the Usage page (`module=vendor`).

Reads the OBSERVED events that any vendor importer sealed with the vendor-usage facts, keeps
only the newest revision of each user-day-model, and rolls them up by day, week (Monday start)
or month, per employee or per model. Actual vendor figures only: a figure the vendor did not report
is None and shows as "Not Available", never 0.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from typing import Any, cast

from captain.integrations.telemetry.vendor_rollup import Period, VendorDay, from_event, rollup

# vendor id (details.vendor) -> (provider name, source name). An unlisted vendor is shown by its id.
_KNOWN = {
    "anthropic_claude_enterprise": ("Claude Enterprise", "Claude Enterprise Analytics API"),
    "claude_enterprise_analytics": ("Claude Enterprise", "Claude Enterprise Analytics API"),
    "openai_chatgpt_enterprise": ("ChatGPT Enterprise", "ChatGPT Enterprise Daily Usage API"),
    # Reported by the Codex app on the employee's own machine, not by the vendor's servers.
    "codex_desktop_hook": ("Codex Desktop (client-reported)", "Codex app hook reports"),
}
MAX_ITEMS = 500


def _names(vendor: str) -> tuple[str, str]:
    return _KNOWN.get(vendor) or (vendor or "Vendor", f"{vendor or 'Vendor'} analytics")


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
    # Each vendor is rolled up on its own, so two vendors are never added together, even for
    # the same employee. employee: one row per employee and model; model: one row per model.
    vendors = sorted({r.vendor for r in rows})
    items: list[dict[str, Any]] = []
    for vendor in vendors:
        totals = rollup(
            [r for r in rows if r.vendor == vendor],
            cast(Period, period),
            "employee_model" if group == "employee" else "model",
        )
        for (start, key), t in totals.items():
            items.append(
                {
                    "period_start": None if period == "all" else start.isoformat(),
                    "key": key[0] if group == "employee" else key,
                    "model": key[1] if group == "employee" else None,
                    "provider": _names(vendor)[0],
                    "input_tokens": t.input_tokens,
                    "output_tokens": t.output_tokens,
                    "cache_read_tokens": t.cache_read_tokens,
                    "cache_creation_tokens": t.cache_creation_tokens,
                    "total_tokens": t.total_tokens,
                    "cost_micros": t.cost_micro,
                    "tokens_partial": t.partial_tokens,
                    "cost_partial": t.partial_cost,
                    "rows": t.rows,
                    "actor_type": t.actor_type,
                }
            )
    items.sort(
        key=lambda i: (i["period_start"] or "", i["cost_micros"] or 0, i["total_tokens"] or 0),
        reverse=True,
    )
    shown = items[:MAX_ITEMS]
    source = " · ".join(_names(v)[1] for v in vendors) or _names("claude_enterprise_analytics")[1]
    return {
        "module": "vendor",
        "source": source,
        "period_days": days,
        "period": period,
        "group": group,
        "week_starts_on": "monday",
        "timezone": "UTC",
        "data_refreshed_at": refreshed,
        "truncated": len(items) > MAX_ITEMS,
        "items": shown,
    }

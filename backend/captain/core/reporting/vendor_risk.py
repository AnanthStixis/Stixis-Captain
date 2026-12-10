"""Usage by vendor and model, for a vendor risk register (UC-15).

Facts from the evidence ledger and the model registry only. Captain does not score the
risk: the client's own risk tool does that with these figures.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

FIELDS = ["provider", "provider_kind", "region", "model", "provider_model", "calls",
          "input_tokens", "output_tokens", "cost_micros", "estimated_calls",
          "output_blocks", "average_latency_ms", "first_used", "last_used"]  # fmt: skip


def vendor_rows(
    entries: Iterable[Any], providers: list[dict[str, Any]], models: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """`entries` are ledger entries of the period; `providers` and `models` are the
    registry documents. One row per (provider that answered, model asked for)."""
    kinds = {str(p["id"]): p for p in providers}
    names = {str(m["alias"]): m for m in models}
    rows: dict[tuple[str, str], dict[str, Any]] = {}
    answered: dict[str, tuple[str, str]] = {}  # request id -> row
    blocked: list[str] = []
    latency: dict[tuple[str, str], list[int]] = {}
    for e in entries:
        body = e.body
        if e.event_type == "call.refused" and body.get("reason_code") == "OUTPUT_BLOCKED":
            blocked.append(str(body.get("request_id")))
        if e.event_type != "usage.settled":
            continue
        usage = body.get("usage") or {}
        tokens = usage.get("usage") or {}
        provider = str(usage.get("provider") or "unknown")
        model = str(body.get("model") or "unknown")
        key = (provider, model)
        at = e.recorded_at.isoformat()
        row = rows.setdefault(key, {
            "provider": provider,
            "provider_kind": kinds.get(provider, {}).get("kind"),
            "region": kinds.get(provider, {}).get("region"),
            "model": model,
            "provider_model": names.get(model, {}).get("provider_model"),
            "calls": 0, "input_tokens": 0, "output_tokens": 0, "cost_micros": 0,
            "estimated_calls": 0, "output_blocks": 0, "average_latency_ms": None,
            "first_used": at, "last_used": at,
        })  # fmt: skip
        row["calls"] += 1
        row["input_tokens"] += int(tokens.get("input_tokens") or 0)
        row["output_tokens"] += int(tokens.get("output_tokens") or 0)
        row["cost_micros"] += int(usage.get("cost") or 0)
        row["estimated_calls"] += usage.get("source") != "PROVIDER_REPORTED"
        row["first_used"] = min(row["first_used"], at)
        row["last_used"] = max(row["last_used"], at)
        if usage.get("latency_ms") is not None:
            latency.setdefault(key, []).append(int(usage["latency_ms"]))
        answered[str(body.get("request_id"))] = key
    for rid in blocked:
        if rid in answered:
            rows[answered[rid]]["output_blocks"] += 1
    for key, values in latency.items():
        rows[key]["average_latency_ms"] = round(sum(values) / len(values))
    return [rows[k] for k in sorted(rows)]

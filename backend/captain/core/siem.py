"""Alerts to the client's SIEM (a Notifier).

Posts each alert as one JSON event to an HTTPS endpoint: either a generic collector
(`format="json"`, optional bearer token) or Splunk HTTP Event Collector (`format="splunk"`,
`Authorization: Splunk <token>`). Every alert at or above `min_severity` is sent (default
INFO, so the SIEM sees everything Captain raises). An event holds what an alert holds: ids,
counts and reason codes, never prompt or response content or keys. The address and token are
secrets, so errors never repeat them.

This sends Captain's ALERTS, not every ledger event. The ledger stays the full record.
Delivery follows the alert service rules: a failure raises, the alert is kept undelivered
and retried by the worker. Not verified against a live SIEM.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import httpx

from captain.core.alerts import Alert, Severity

_ORDER = {Severity.INFO: 0, Severity.WARNING: 1, Severity.CRITICAL: 2}


class SiemError(Exception):
    pass


class SiemNotifier:
    def __init__(
        self,
        url: str,
        token: str | None = None,
        fmt: str = "json",
        min_severity: Severity = Severity.INFO,
        client: httpx.Client | None = None,
    ) -> None:
        local = url.startswith(("http://127.0.0.1", "http://localhost"))
        if not url.startswith("https://") and not local:
            raise ValueError("SIEM URL must use https")
        if fmt not in ("json", "splunk"):
            raise ValueError("SIEM format must be json or splunk")
        if fmt == "splunk" and not token:
            raise ValueError("Splunk needs a token (CAPTAIN_SIEM_TOKEN)")
        self._url, self._token, self._fmt, self._min = url, token, fmt, min_severity
        self._http = client or httpx.Client(timeout=10.0, follow_redirects=False)

    def send(self, a: Alert) -> None:
        if _ORDER[a.severity] < _ORDER[self._min]:
            return
        event: dict[str, Any] = {
            "source": "captain",
            "time": datetime.now(UTC).isoformat(),
            "severity": str(a.severity),
            "kind": a.kind,
            "subject": a.subject,
            "alert_id": str(a.id),
            "details": {k: str(v) for k, v in sorted(a.details.items())},
        }
        headers: dict[str, str] = {}
        if self._fmt == "splunk":
            headers["Authorization"] = f"Splunk {self._token}"
            body: dict[str, Any] = {"event": event, "sourcetype": "captain:alert"}
        else:
            if self._token:
                headers["Authorization"] = f"Bearer {self._token}"
            body = event
        try:
            r = self._http.post(self._url, json=body, headers=headers)
        except httpx.HTTPError as e:
            raise SiemError(f"SIEM unreachable: {type(e).__name__}") from None
        if not r.is_success:
            raise SiemError(f"SIEM refused the event: HTTP {r.status_code}")

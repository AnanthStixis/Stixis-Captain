"""Microsoft Teams messages from Captain alerts (a Notifier).

Posts an Adaptive Card to a Teams webhook (a "Workflows" flow that posts to a channel).
Alerts at or above `min_severity` are sent (default WARNING). The card holds what an alert
holds: ids, counts and reason codes, never prompt or response content, keys or secrets.
The webhook address is itself a secret, so errors never repeat it.

Delivery follows the alert service rules: a failure raises, the alert is kept undelivered
and retried by the worker. Not verified against a live Teams channel.
"""

from __future__ import annotations

from typing import Any

import httpx

from captain.core.alerts import Alert, Severity

_ORDER = {Severity.INFO: 0, Severity.WARNING: 1, Severity.CRITICAL: 2}


class TeamsError(Exception):
    pass


class TeamsNotifier:
    def __init__(
        self,
        webhook_url: str,
        min_severity: Severity = Severity.WARNING,
        client: httpx.Client | None = None,
    ) -> None:
        local = webhook_url.startswith(("http://127.0.0.1", "http://localhost"))
        if not webhook_url.startswith("https://") and not local:
            raise ValueError("Teams webhook URL must use https")
        self._url, self._min = webhook_url, min_severity
        self._http = client or httpx.Client(timeout=10.0, follow_redirects=False)

    def send(self, a: Alert) -> None:
        if _ORDER[a.severity] < _ORDER[self._min]:
            return
        card: dict[str, Any] = {
            "$schema": "http://adaptivecards.io/schemas/adaptive-card.json",
            "type": "AdaptiveCard",
            "version": "1.4",
            "body": [
                {"type": "TextBlock", "weight": "Bolder", "wrap": True,
                 "text": f"[Captain {a.severity}] {a.subject}"},
                {"type": "FactSet",
                 "facts": [{"title": k, "value": str(v)} for k, v in sorted(a.details.items())]},
                {"type": "TextBlock", "isSubtle": True, "wrap": True,
                 "text": f"Type: {a.kind}. Alert id: {a.id}"},
            ],
        }  # fmt: skip
        body = {
            "type": "message",
            "attachments": [
                {"contentType": "application/vnd.microsoft.card.adaptive", "content": card}
            ],
        }
        try:
            r = self._http.post(self._url, json=body)
        except httpx.HTTPError as e:
            raise TeamsError(f"Teams unreachable: {type(e).__name__}") from None
        if not r.is_success:
            raise TeamsError(f"Teams refused the message: HTTP {r.status_code}")

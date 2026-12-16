"""Slack messages from Captain alerts (a Notifier).

Posts to a Slack incoming webhook. Alerts at or above `min_severity` are sent (default
WARNING). The message holds what an alert holds: ids, counts and reason codes, never prompt
or response content, keys or secrets. The webhook address is itself a secret, so errors never
repeat it.

Delivery follows the alert service rules: a failure raises, the alert is kept undelivered
and retried by the worker. Not verified against a live Slack workspace.
"""

from __future__ import annotations

from typing import Any

import httpx

from captain.core.alerts import Alert, Severity

_ORDER = {Severity.INFO: 0, Severity.WARNING: 1, Severity.CRITICAL: 2}


class SlackError(Exception):
    pass


class SlackNotifier:
    def __init__(
        self,
        webhook_url: str,
        min_severity: Severity = Severity.WARNING,
        client: httpx.Client | None = None,
    ) -> None:
        local = webhook_url.startswith(("http://127.0.0.1", "http://localhost"))
        if not webhook_url.startswith("https://") and not local:
            raise ValueError("Slack webhook URL must use https")
        self._url, self._min = webhook_url, min_severity
        self._http = client or httpx.Client(timeout=10.0, follow_redirects=False)

    def send(self, a: Alert) -> None:
        if _ORDER[a.severity] < _ORDER[self._min]:
            return
        facts = "\n".join(f"*{k}*: {v}" for k, v in sorted(a.details.items()))
        blocks: list[dict[str, Any]] = [
            {
                "type": "section",
                "text": {"type": "mrkdwn", "text": f"*[Captain {a.severity}]* {a.subject}"},
            },
        ]
        if facts:
            blocks.append({"type": "section", "text": {"type": "mrkdwn", "text": facts}})
        blocks.append(
            {
                "type": "context",
                "elements": [{"type": "mrkdwn", "text": f"Type: {a.kind}. Alert id: {a.id}"}],
            }
        )
        body = {"text": f"[Captain {a.severity}] {a.subject}", "blocks": blocks}
        try:
            r = self._http.post(self._url, json=body)
        except httpx.HTTPError as e:
            raise SlackError(f"Slack unreachable: {type(e).__name__}") from None
        if not r.is_success:
            raise SlackError(f"Slack refused the message: HTTP {r.status_code}")

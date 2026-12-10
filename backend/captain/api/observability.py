"""Metrics and traces for every Captain HTTP service (FR-24).

- `CAPTAIN_METRICS_TOKEN`: serves `GET /metrics` in the Prometheus text format to a caller
  sending `Authorization: Bearer <token>`. Without it the path does not exist.
- `CAPTAIN_OTLP_URL`: sends one span per request to an OpenTelemetry collector
  (OTLP/HTTP, JSON; the address without `/v1/traces`). Export runs in the background and
  drops spans rather than slow or fail a request.

Labels and span attributes hold route templates, methods, status codes and Captain's
decision, never paths with ids, content, keys or people. Counters are per process.
"""

from __future__ import annotations

import hmac
import logging
import queue
import re
import secrets
import threading
import time
from collections import Counter, defaultdict
from collections.abc import Mapping
from typing import Any, TypeVar

import httpx
from starlette.applications import Starlette

log = logging.getLogger("captain.observability")

BUCKETS = (0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0, 60.0)
_TRACEPARENT = re.compile(rb"^00-([0-9a-f]{32})-([0-9a-f]{16})-[0-9a-f]{2}$")
_METHODS = {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"}


class Metrics:
    def __init__(self, service: str) -> None:
        self.service = service
        self._lock = threading.Lock()
        self._requests: Counter[tuple[str, str, int]] = Counter()
        self._decisions: Counter[str] = Counter()
        self._buckets: dict[str, list[int]] = {}
        self._sum: defaultdict[str, float] = defaultdict(float)

    def record(
        self, method: str, route: str, status: int, seconds: float, decision: str | None
    ) -> None:
        with self._lock:
            self._requests[(method, route, status)] += 1
            if decision:
                self._decisions[decision] += 1
            counts = self._buckets.setdefault(route, [0] * (len(BUCKETS) + 1))
            for i, limit in enumerate(BUCKETS):
                if seconds <= limit:
                    counts[i] += 1
            counts[-1] += 1
            self._sum[route] += seconds

    def render(self) -> str:
        s = f'service="{self.service}"'
        out = ["# TYPE captain_http_requests_total counter"]
        with self._lock:
            for (method, route, status), n in sorted(self._requests.items()):
                out.append(
                    f'captain_http_requests_total{{{s},method="{method}",route="{route}",'
                    f'status="{status}"}} {n}'
                )
            out.append("# TYPE captain_decisions_total counter")
            for d, n in sorted(self._decisions.items()):
                out.append(f'captain_decisions_total{{{s},decision="{d}"}} {n}')
            out.append("# TYPE captain_http_request_duration_seconds histogram")
            name = "captain_http_request_duration_seconds"
            for route, counts in sorted(self._buckets.items()):
                labels = f'{s},route="{route}"'
                for limit, n in zip((*map(str, BUCKETS), "+Inf"), counts, strict=True):
                    out.append(f'{name}_bucket{{{labels},le="{limit}"}} {n}')
                out.append(f"{name}_sum{{{labels}}} {self._sum[route]:.6f}")
                out.append(f"{name}_count{{{labels}}} {counts[-1]}")
        return "\n".join(out) + "\n"


class OtlpExporter:
    def __init__(self, url: str, service: str, client: httpx.Client | None = None) -> None:
        self._url = url.rstrip("/") + "/v1/traces"
        self._service = service
        self._http = client or httpx.Client(timeout=5.0, follow_redirects=False)
        self._q: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=2000)
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()

    def add(self, span: dict[str, Any]) -> None:
        with self._lock:
            if self._thread is None:
                self._thread = threading.Thread(target=self._run, daemon=True)
                self._thread.start()
        try:
            self._q.put_nowait(span)
        except queue.Full:
            pass  # a slow collector must not slow Captain

    def _run(self) -> None:
        while True:
            batch = [self._q.get()]
            time.sleep(1.0)  # gather what arrives together
            while len(batch) < 200 and not self._q.empty():
                batch.append(self._q.get())
            self.send(batch)

    def send(self, spans: list[dict[str, Any]]) -> None:
        body = {
            "resourceSpans": [
                {
                    "resource": {"attributes": [_attr("service.name", self._service)]},
                    "scopeSpans": [{"scope": {"name": "captain"}, "spans": spans}],
                }
            ]
        }
        try:
            r = self._http.post(self._url, json=body)
            if not r.is_success:
                log.warning("trace export refused: HTTP %s", r.status_code)
        except httpx.HTTPError as e:
            log.warning("trace export failed: %s", type(e).__name__)


def _attr(key: str, value: str | int) -> dict[str, Any]:
    kind = {"intValue": str(value)} if isinstance(value, int) else {"stringValue": value}
    return {"key": key, "value": kind}


class ObservabilityMiddleware:
    def __init__(
        self,
        app: Any,
        metrics: Metrics,
        token: str | None = None,
        exporter: OtlpExporter | None = None,
    ) -> None:
        self.app, self.metrics, self.token, self.exporter = app, metrics, token, exporter

    async def _serve_metrics(self, scope: Any, send: Any) -> None:
        got = dict(scope["headers"]).get(b"authorization", b"")
        ok = hmac.compare_digest(got, f"Bearer {self.token}".encode())
        body = self.metrics.render().encode() if ok else b"unauthorized\n"
        await send(
            {
                "type": "http.response.start",
                "status": 200 if ok else 401,
                "headers": [(b"content-type", b"text/plain; version=0.0.4; charset=utf-8")],
            }
        )
        await send({"type": "http.response.body", "body": body})

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        if self.token and scope["path"] == "/metrics" and scope["method"] == "GET":
            await self._serve_metrics(scope, send)
            return
        started, began = time.time_ns(), time.perf_counter()
        seen: dict[str, Any] = {"status": 500, "decision": None}

        async def watch(message: Any) -> None:
            if message["type"] == "http.response.start":
                seen["status"] = message["status"]
                for k, v in message.get("headers", []):
                    if k.lower() == b"x-captain-decision":
                        seen["decision"] = v.decode("ascii", "replace")
            await send(message)

        try:
            await self.app(scope, receive, watch)
        finally:
            # The route TEMPLATE, so ids and probing paths cannot create new series.
            route = getattr(scope.get("route"), "path", "unmatched")
            method = scope["method"] if scope["method"] in _METHODS else "OTHER"
            status, decision = seen["status"], seen["decision"]
            self.metrics.record(method, route, status, time.perf_counter() - began, decision)
            if self.exporter:
                self.exporter.add(_span(scope, method, route, status, decision, started))


def _span(
    scope: Any, method: str, route: str, status: int, decision: str | None, started: int
) -> dict[str, Any]:
    parent = _TRACEPARENT.match(dict(scope["headers"]).get(b"traceparent", b""))
    span: dict[str, Any] = {
        "traceId": parent.group(1).decode() if parent else secrets.token_hex(16),
        "spanId": secrets.token_hex(8),
        "name": f"{method} {route}",
        "kind": 2,  # SERVER
        "startTimeUnixNano": str(started),
        "endTimeUnixNano": str(time.time_ns()),
        "attributes": [
            _attr("http.request.method", method),
            _attr("http.route", route),
            _attr("http.response.status_code", status),
            *([_attr("captain.decision", decision)] if decision else []),
        ],
        "status": {"code": 2} if status >= 500 else {},
    }
    if parent:
        span["parentSpanId"] = parent.group(2).decode()
    return span


App = TypeVar("App", bound=Starlette)


def instrument(app: App, service: str, env: Mapping[str, str]) -> App:
    """Add metrics and tracing to a service when its settings ask for them."""
    token = env.get("CAPTAIN_METRICS_TOKEN") or None
    url = env.get("CAPTAIN_OTLP_URL") or None
    if token and len(token) < 16:
        raise ValueError("CAPTAIN_METRICS_TOKEN must be at least 16 characters")
    if token or url:
        app.add_middleware(
            ObservabilityMiddleware,
            metrics=Metrics(service),
            token=token,
            exporter=OtlpExporter(url, service) if url else None,
        )
    return app

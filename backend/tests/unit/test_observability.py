"""Metrics and traces (FR-24), Teams alerts, output schema check, vendor risk feed."""

import json
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from captain.api.observability import Metrics, ObservabilityMiddleware, OtlpExporter, instrument
from captain.core.alerts import Alert, Severity
from captain.core.siem import SiemError, SiemNotifier
from captain.core.slack import SlackError, SlackNotifier
from captain.core.teams import TeamsError, TeamsNotifier
from captain.integrations.api_gateway.output_schema import matches, output_schema
from tests.unit.test_gateway import chat, gateway, ledger_types

TOKEN = "m" * 32
SECRET_URL = "https://example.invalid/hook?sig=topsecret"


def observed(exporter: Any = None) -> TestClient:
    app = FastAPI()

    @app.get("/things/{thing_id}")
    def thing(thing_id: str) -> dict[str, str]:
        return {"id": thing_id}

    app.add_middleware(
        ObservabilityMiddleware, metrics=Metrics("test"), token=TOKEN, exporter=exporter
    )
    return TestClient(app)


def test_metrics_need_the_token_and_use_route_templates() -> None:
    c = observed()
    c.get("/things/person-123")
    c.get("/probe/secret-path")
    assert c.get("/metrics").status_code == 401
    text = c.get("/metrics", headers={"Authorization": f"Bearer {TOKEN}"}).text
    assert 'route="/things/{thing_id}",status="200"} 1' in text
    assert 'route="unmatched",status="404"} 1' in text
    assert "person-123" not in text and "secret-path" not in text


def test_nothing_is_added_without_settings_and_short_tokens_are_refused() -> None:
    app = FastAPI()
    assert instrument(app, "x", {}).user_middleware == []
    with pytest.raises(ValueError):
        instrument(app, "x", {"CAPTAIN_METRICS_TOKEN": "short"})


def test_spans_continue_the_callers_trace() -> None:
    sent: list[dict[str, Any]] = []

    class Exporter:
        def add(self, span: dict[str, Any]) -> None:
            sent.append(span)

    trace, parent = "a" * 32, "b" * 16
    observed(Exporter()).get("/things/1", headers={"traceparent": f"00-{trace}-{parent}-01"})
    (span,) = sent
    assert (span["traceId"], span["parentSpanId"]) == (trace, parent)
    assert span["name"] == "GET /things/{thing_id}"


def test_otlp_export_posts_to_the_collector_and_survives_its_failure() -> None:
    seen: list[str] = []

    def handle(r: httpx.Request) -> httpx.Response:
        seen.append(str(r.url))
        raise httpx.ConnectError("down")

    client = httpx.Client(transport=httpx.MockTransport(handle))
    OtlpExporter("http://collector:4318/", "gateway", client).send([{"name": "x"}])
    assert seen == ["http://collector:4318/v1/traces"]


def teams(status: int, sent: list[Any]) -> TeamsNotifier:
    def handle(r: httpx.Request) -> httpx.Response:
        sent.append(json.loads(r.content))
        return httpx.Response(status)

    return TeamsNotifier(SECRET_URL, client=httpx.Client(transport=httpx.MockTransport(handle)))


def test_teams_card_for_warnings_and_up() -> None:
    sent: list[Any] = []
    n = teams(202, sent)
    n.send(Alert("x", Severity.INFO, "quiet", {}))
    n.send(Alert("budget.forecast", Severity.WARNING, "Budget low", {"spent": 5}))
    (body,) = sent
    card = body["attachments"][0]["content"]
    assert "Budget low" in card["body"][0]["text"]
    assert card["body"][1]["facts"] == [{"title": "spent", "value": "5"}]


def test_teams_failure_never_repeats_the_webhook_address() -> None:
    with pytest.raises(TeamsError) as e:
        teams(500, []).send(Alert("x", Severity.CRITICAL, "s", {}))
    assert "topsecret" not in str(e.value)
    with pytest.raises(ValueError):
        TeamsNotifier("http://example.invalid/hook")


def hooked(status: int, sent: list[Any], make: Any, **kw: Any) -> Any:
    def handle(r: httpx.Request) -> httpx.Response:
        sent.append((json.loads(r.content), dict(r.headers)))
        return httpx.Response(status)

    return make(SECRET_URL, client=httpx.Client(transport=httpx.MockTransport(handle)), **kw)


def test_slack_message_for_warnings_and_up() -> None:
    sent: list[Any] = []
    n = hooked(200, sent, SlackNotifier)
    n.send(Alert("x", Severity.INFO, "quiet", {}))
    n.send(Alert("budget.forecast", Severity.WARNING, "Budget low", {"spent": 5}))
    ((body, _),) = sent
    assert "Budget low" in body["text"]
    assert "*spent*: 5" in body["blocks"][1]["text"]["text"]


def test_slack_failure_never_repeats_the_webhook_address() -> None:
    with pytest.raises(SlackError) as e:
        hooked(500, [], SlackNotifier).send(Alert("x", Severity.CRITICAL, "s", {}))
    assert "topsecret" not in str(e.value)
    with pytest.raises(ValueError):
        SlackNotifier("http://example.invalid/hook")


def test_siem_sends_every_alert_as_json_with_a_bearer_token() -> None:
    sent: list[Any] = []
    n = hooked(200, sent, SiemNotifier, token="t0ken")
    n.send(Alert("x", Severity.INFO, "quiet", {"n": 1}))
    ((body, headers),) = sent
    assert body["source"] == "captain" and body["kind"] == "x" and body["details"] == {"n": "1"}
    assert headers["authorization"] == "Bearer t0ken"


def test_siem_splunk_format_and_guards() -> None:
    sent: list[Any] = []
    hooked(200, sent, SiemNotifier, token="t0ken", fmt="splunk").send(
        Alert("x", Severity.WARNING, "s", {})
    )
    ((body, headers),) = sent
    assert body["sourcetype"] == "captain:alert" and body["event"]["subject"] == "s"
    assert headers["authorization"] == "Splunk t0ken"
    with pytest.raises(SiemError) as e:
        hooked(503, [], SiemNotifier).send(Alert("x", Severity.INFO, "s", {}))
    assert "topsecret" not in str(e.value)
    with pytest.raises(ValueError):
        SiemNotifier("http://example.invalid/x")
    with pytest.raises(ValueError, match="token"):
        SiemNotifier(SECRET_URL, fmt="splunk")
    with pytest.raises(ValueError, match="json or splunk"):
        SiemNotifier(SECRET_URL, fmt="xml")


def fmt(schema: dict[str, Any]) -> dict[str, Any]:
    return {"type": "json_schema", "json_schema": {"name": "a", "schema": schema}}


def test_schema_matching_and_unsafe_schemas() -> None:
    schema = output_schema(fmt({"type": "object", "required": ["n"]}))
    assert schema and matches('{"n": 1}', schema)
    assert not matches("{}", schema) and not matches("not json", schema)
    assert output_schema({"type": "json_object"}) is None
    with pytest.raises(ValueError):
        output_schema(fmt({"$ref": "http://169.254.169.254/latest"}))
    with pytest.raises(ValueError):
        output_schema(fmt({"type": "nonsense"}))
    slow = output_schema(fmt({"type": "string", "pattern": "(a+)+$"}))
    assert slow and "pattern" not in slow


def test_gateway_withholds_an_answer_that_breaks_the_schema() -> None:
    h, c, hdr = gateway()
    r = chat(c, hdr, response_format=fmt({"type": "object"}))  # the mock answers plain text
    assert r.status_code == 403 and r.json()["error"]["code"] == "OUTPUT_BLOCKED"
    assert any(b.get("reason_code") == "OUTPUT_BLOCKED" for _, b in ledger_types(h))
    assert h.budget("org:org-1")["spent"] > 0  # the provider did the work
    assert chat(c, hdr, response_format=fmt({"$ref": "http://x/y"})).status_code == 400


def test_a_stream_reports_the_mismatch_at_the_end() -> None:
    _, c, hdr = gateway()
    r = chat(c, hdr, stream=True, response_format=fmt({"type": "object"}))
    assert "did not match the requested JSON schema" in r.text
    assert '"finish_reason": "stop"' not in r.text

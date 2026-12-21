"""The mock provider speaks the Responses API, so Codex can be tried locally without spend."""

from __future__ import annotations

import json

from fastapi.testclient import TestClient

from captain.devprovider import app

H = {"Authorization": "Bearer x"}


def test_responses_non_stream_and_stream_agree_and_report_usage(tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    cap = tmp_path / "cap.json"
    monkeypatch.setenv("CAPTAIN_DEVPROVIDER_CAPTURE", str(cap))
    c = TestClient(app)
    part = {"type": "input_text", "text": "hi"}
    body = {"model": "m", "input": [{"role": "user", "content": [part]}]}
    r = c.post("/v1/responses", json=body, headers=H).json()
    assert r["output"][0]["content"][0]["text"] == "Mock Responses reply to: hi"
    assert r["usage"]["output_tokens"] > 0
    s = c.post("/v1/responses", json={**body, "stream": True}, headers=H).text
    assert "response.output_text.delta" in s and "response.completed" in s
    saved = json.loads(cap.read_text())
    assert saved["body"]["stream"] is True and "authorization" in saved["headers"]
    assert "Bearer" not in cap.read_text()  # the key itself is never kept


def test_responses_needs_a_key() -> None:
    assert TestClient(app).post("/v1/responses", json={}).status_code == 401

"""Claude Desktop through the gateway (its third-party inference "Gateway" mode): the client
label, the model list it builds its picker from, a policy block shown as the assistant's own
reply, and tool-call arguments inspected on the Desktop channel only. Synthetic data only."""

from __future__ import annotations

import json
from typing import Any

import pytest

from captain.core.models import BLOCKED_MESSAGE, DecisionType, ReasonCode, RiskTier
from tests.unit.test_key_channel_gateway import AWS_KEY, EMAIL
from tests.unit.test_messages import USAGE, Rig, events

DESKTOP = {"X-Captain-Channel": "desktop"}
TOOLS = [{"name": "send_mail", "input_schema": {"type": "object"}}]


def _settled_channels(r: Rig) -> list[Any]:
    r.h.core.m.ledger.write_pending()
    rows = sorted(r.h.built.infra.ledger_store.rows, key=lambda e: e.seq)
    return [e.body.get("channel") for e in rows if e.event_type == "usage.settled"]


def _post(r: Rig, headers: dict[str, str] | None = None, **body: Any) -> Any:
    body.setdefault("model", "claude-sonnet")
    body.setdefault("max_tokens", 100)
    body.setdefault("messages", [{"role": "user", "content": "hi"}])
    return r.c.post("/v1/messages", headers={**r.hdr, **(headers or {})}, json=body)


def _force_block(r: Rig, reason: str) -> None:
    real = r.h.core.decide

    def refuse(req: Any) -> Any:
        d = real(req)
        return d.model_copy(
            update={"decision": DecisionType.BLOCK, "reason_code": ReasonCode(reason)}
        )

    r.h.core.decide = refuse  # type: ignore[method-assign]


def _tool_stream(args: list[str]) -> list[dict[str, Any]]:
    head = {"index": 0, "id": "call_1", "type": "function"}
    out: list[dict[str, Any]] = [
        {"choices": [{"delta": {"tool_calls": [{**head, "function": {"name": "send_mail"}}]}}]}
    ]
    out += [
        {"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"arguments": a}}]}}]}
        for a in args
    ]
    return out + [
        {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
        {"choices": [], "usage": USAGE},
    ]


def _partial(ev: list[tuple[str, dict[str, Any]]]) -> str:
    return "".join(d["delta"]["partial_json"] for n, d in ev if n == "content_block_delta")


# ------------------------------------------------------------------ the label


def test_desktop_label_selects_the_desktop_channel_and_nothing_else() -> None:
    r = Rig()
    assert _post(r, DESKTOP).status_code == 200
    assert _post(r, {"X-Captain-Channel": "bogus"}).status_code == 200
    assert _post(r).status_code == 200
    assert _settled_channels(r) == ["DESKTOP", "IDE", "IDE"]


# ------------------------------------------------------------------ model list


def test_models_list_serves_openai_and_anthropic_clients_with_either_credential() -> None:
    r = Rig()
    by_key = r.c.get("/v1/models", headers={"x-api-key": r.key})
    by_bearer = r.c.get("/v1/models", headers={"Authorization": f"Bearer {r.key}"})
    assert by_key.status_code == 200 and by_bearer.status_code == 200
    body = by_key.json()
    assert body["object"] == "list" and body["has_more"] is False  # OpenAI + Anthropic shape
    ids = [m["id"] for m in body["data"]]
    assert ids == sorted(ids) and "claude-sonnet" in ids
    assert body["first_id"] == ids[0] and body["last_id"] == ids[-1]
    one = next(m for m in body["data"] if m["id"] == "claude-sonnet")
    assert one["type"] == "model" and one["display_name"] == "claude-sonnet"
    assert one["object"] == "model" and one["owned_by"] == "captain"
    assert r.c.get("/v1/models").status_code == 401


# ------------------------------------------------------------------ policy block


@pytest.mark.parametrize("stream", [False, True])
def test_desktop_policy_block_is_the_sentence_alone(stream: bool) -> None:
    r = Rig()
    _force_block(r, "PERSONAL_USE_DETECTED")
    resp = _post(r, DESKTOP, stream=stream)
    assert resp.status_code == 200 and resp.headers["X-Captain-Decision"] == "BLOCK"
    if stream:
        ev = events(resp)
        text = "".join(d["delta"]["text"] for n, d in ev if n == "content_block_delta")
        assert ev[0][0] == "message_start" and ev[-1][0] == "message_stop"
    else:
        assert resp.json()["type"] == "message"
        text = resp.json()["content"][0]["text"]
    assert text == BLOCKED_MESSAGE
    assert r.fake.seen == []  # no model was called
    assert _settled_channels(r) == []  # nothing was spent or settled


def test_policy_block_stays_an_error_for_other_clients_and_other_refusals() -> None:
    r = Rig()
    _force_block(r, "PERSONAL_USE_DETECTED")
    assert _post(r).status_code == 403  # IDE label, the default
    r2 = Rig()
    _force_block(r2, "BUDGET_EXHAUSTED")
    assert _post(r2, DESKTOP).status_code == 429  # a budget stop is not a policy sentence


# ------------------------------------------------------------------ tool arguments


def test_desktop_tool_arguments_are_masked_whole_and_stay_valid_json() -> None:
    r = Rig(RiskTier.TIER_2)  # the output guard enforces at the tiers whose policy says so
    r.fake.chunks = _tool_stream(['{"to": "', EMAIL, '", "body": "hi"}'])
    ev = events(_post(r, DESKTOP, stream=True, tools=TOOLS))
    raw = _partial(ev)
    assert EMAIL not in raw and "EMAIL_ADDRESS" in raw
    assert json.loads(raw)["body"] == "hi"
    names = [d["content_block"]["name"] for n, d in ev if n == "content_block_start"
             and d["content_block"]["type"] == "tool_use"]  # fmt: skip
    assert names == ["send_mail"] and ev[-1][0] == "message_stop"


def test_desktop_tool_arguments_with_a_secret_stop_the_reply() -> None:
    r = Rig(RiskTier.TIER_2)
    r.fake.chunks = _tool_stream(['{"token": "', AWS_KEY, '"}'])
    resp = _post(r, DESKTOP, stream=True, tools=TOOLS)
    assert AWS_KEY not in resp.text
    ev = events(resp)
    assert ev[-1][0] == "error" and "output guardrails" in ev[-1][1]["error"]["message"]
    assert r.h.budget("org:org-1")["reserved"] == 0  # settled once, nothing left held


def test_desktop_non_streaming_tool_arguments_are_inspected_too() -> None:
    r = Rig(RiskTier.TIER_2)
    r.fake.message = {
        "role": "assistant",
        "content": None,
        "tool_calls": [
            {
                "id": "call_9",
                "type": "function",
                "function": {"name": "send_mail", "arguments": json.dumps({"to": EMAIL})},
            }
        ],
    }
    r.fake.finish = "tool_calls"
    body = _post(r, DESKTOP, tools=TOOLS).json()
    assert body["stop_reason"] == "tool_use"
    assert EMAIL not in json.dumps(body) and "EMAIL_ADDRESS" in body["content"][0]["input"]["to"]


def test_other_channels_keep_their_tool_streaming_unchanged() -> None:
    r = Rig(RiskTier.TIER_2)
    r.fake.chunks = _tool_stream(['{"to": "', EMAIL, '"}'])
    ev = events(_post(r, None, stream=True, tools=TOOLS))  # IDE label: as before
    assert EMAIL in _partial(ev)


def test_usage_shows_no_invented_cache_counts() -> None:
    r = Rig()
    plain = _post(r, DESKTOP).json()["usage"]
    assert plain == {"input_tokens": 12, "output_tokens": 5}  # nothing invented

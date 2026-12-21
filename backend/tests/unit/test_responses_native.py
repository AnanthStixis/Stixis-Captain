"""Native Responses API through the gateway (Codex): governance runs first on EVERY content
location, execution is native, usage is the provider's, and exactly one settlement happens.
Everything here is synthetic: no real model, key or user data."""

from __future__ import annotations

import copy
import json
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from captain.core.usage.normalize import parse
from captain.integrations.api_gateway import responses_native as RN
from captain.integrations.api_gateway.app import create_gateway_app
from captain.integrations.api_gateway.provider import ProviderError
from tests.unit.test_key_channel_gateway import AWS_KEY, EMAIL
from tests.unit.test_key_channel_gateway import Rig as _BaseRig
from tests.unit.test_messages import FakeProvider

CARD = "4111111111111111"  # the public test card number
USAGE = {
    "input_tokens": 120,
    "input_tokens_details": {"cached_tokens": 40},
    "output_tokens": 30,
    "output_tokens_details": {"reasoning_tokens": 12},
    "total_tokens": 150,
}


def _final(text: str = "all done") -> dict[str, Any]:
    return {
        "id": "resp_up",
        "object": "response",
        "status": "completed",
        "model": "mock-1",
        "output": [
            {
                "id": "msg_1",
                "type": "message",
                "role": "assistant",
                "content": [{"type": "output_text", "text": text, "annotations": []}],
            }
        ],
        "usage": USAGE,
    }


def _events(*pieces: str, usage: dict[str, Any] | None = USAGE) -> list[dict[str, Any]]:
    full = "".join(pieces)
    item = {"id": "msg_1", "type": "message", "role": "assistant", "content": []}
    done_item = {**item, "content": [{"type": "output_text", "text": full}]}
    evs: list[dict[str, Any]] = [
        {
            "type": "response.created",
            "response": {"id": "resp_up", "model": "mock-1", "output": []},
        },
        {"type": "response.output_item.added", "output_index": 0, "item": item},
        {"type": "response.content_part.added", "output_index": 0, "item_id": "msg_1",
         "content_index": 0, "part": {"type": "output_text", "text": ""}},
    ]  # fmt: skip
    evs += [
        {
            "type": "response.output_text.delta",
            "output_index": 0,
            "item_id": "msg_1",
            "content_index": 0,
            "delta": p,
        }
        for p in pieces
    ]
    evs += [
        {"type": "response.output_text.done", "output_index": 0, "item_id": "msg_1",
         "content_index": 0, "text": full},
        {"type": "response.content_part.done", "output_index": 0, "item_id": "msg_1",
         "content_index": 0, "part": {"type": "output_text", "text": full}},
        {"type": "response.output_item.done", "output_index": 0, "item": done_item},
        {"type": "response.completed",
         "response": {"id": "resp_up", "model": "mock-1", "status": "completed",
                      "output": [done_item], **({"usage": usage} if usage else {})}},
    ]  # fmt: skip
    return evs


class NativeFake(FakeProvider):
    """A provider that speaks the native Responses API."""

    def __init__(self) -> None:
        super().__init__()
        self.resp_seen: list[dict[str, Any]] = []
        self.reply: dict[str, Any] = _final()
        self.events: list[dict[str, Any]] = _events("all ", "done")
        self.fail_after: int | None = None
        self.closed = False

    def responses(self, target: Any, body: dict[str, Any]) -> dict[str, Any]:
        self.resp_seen.append(copy.deepcopy(body))
        return copy.deepcopy(self.reply)

    def responses_stream(self, target: Any, body: dict[str, Any]) -> Iterator[dict[str, Any]]:
        self.resp_seen.append(copy.deepcopy(body))
        try:
            for i, ev in enumerate(self.events):
                if self.fail_after is not None and i >= self.fail_after:
                    raise ProviderError("provider stream failed: ReadError", None, False)
                yield copy.deepcopy(ev)
        finally:
            self.closed = True


class Rig(_BaseRig):
    def __init__(self, native: bool = True) -> None:
        super().__init__()
        self.fake = NativeFake()
        self.c = TestClient(
            create_gateway_app(
                self.h.core,
                self.fake,
                native_responses=frozenset({"mock"}) if native else frozenset(),
            )
        )

    def post(self, body: dict[str, Any], which: str = "plain", **hdr: str) -> Any:
        return self.c.post("/v1/responses", headers={**self.hdr(which), **hdr}, json=body)

    def sent(self) -> dict[str, Any]:
        return self.fake.resp_seen[-1]


def codex_like(prompt: str = "please summarise the sprint notes") -> dict[str, Any]:
    """The structure Codex sends (synthetic text): tools as an input item, a custom tool,
    reasoning state, an earlier tool call and its output, an environment-context message."""
    return {
        "model": "claude-sonnet",
        "stream": False,
        "store": False,
        "include": ["reasoning.encrypted_content"],
        "reasoning": {"effort": "medium"},
        "tools": [],
        "input": [
            {
                "type": "message",
                "role": "developer",
                "content": [{"type": "input_text", "text": f"team contact {EMAIL}"}],
            },
            {
                "type": "additional_tools",
                "tools": [
                    {
                        "type": "namespace",
                        "name": "functions",
                        "tools": [
                            {
                                "type": "custom",
                                "name": "exec",
                                "description": "run",
                                "format": {
                                    "type": "grammar",
                                    "syntax": "lark",
                                    "definition": "start: x",
                                },
                            }
                        ],
                    }
                ],
            },
            {
                "type": "message",
                "role": "user",
                "content": [
                    {
                        "type": "input_text",
                        "text": f"<environment_context>cwd=/w owner={EMAIL}</environment_context>",
                    }
                ],
            },
            {
                "type": "message",
                "role": "user",
                "content": [{"type": "input_text", "text": f"earlier turn mentions {EMAIL}"}],
            },
            {"type": "reasoning", "id": "rs_1", "summary": [], "encrypted_content": "opaque-blob"},
            {
                "type": "function_call",
                "call_id": "c1",
                "name": "shell",
                "arguments": json.dumps({"cmd": f"mail {EMAIL}"}),
            },
            {"type": "function_call_output", "call_id": "c1", "output": f"sent to {EMAIL}"},
            {"type": "custom_tool_call", "call_id": "c2", "name": "exec", "input": f"echo {EMAIL}"},
            {"type": "custom_tool_call_output", "call_id": "c2", "output": f"{EMAIL}"},
            {
                "type": "message",
                "role": "assistant",
                "content": [{"type": "output_text", "text": f"I will email {EMAIL}"}],
            },
            {
                "type": "message",
                "role": "user",
                "content": [{"type": "input_text", "text": prompt}],
            },
        ],
    }


def _settled(r: Rig) -> list[Any]:
    return [e for e in r.rows() if e.event_type == "usage.settled"]


# ============================================================================ request side


def test_every_content_location_is_masked_and_structure_is_untouched() -> None:
    r = Rig()
    resp = r.post(codex_like())
    assert resp.status_code == 200, resp.text
    sent = r.sent()
    assert EMAIL not in json.dumps(sent)  # not in ANY location, incl. function-call arguments
    # structure Codex depends on is forwarded as sent
    src = codex_like()
    assert [i["type"] for i in sent["input"]] == [i["type"] for i in src["input"]]
    assert sent["input"][1] == src["input"][1]  # tool definitions pass through unchanged
    assert sent["input"][4]["encrypted_content"] == "opaque-blob"
    assert sent["include"] == ["reasoning.encrypted_content"]
    json.loads(sent["input"][5]["arguments"])  # masked arguments are still valid JSON
    assert sent["max_output_tokens"] > 0  # an output bound the budget was reserved against


def test_limits_of_governance_are_stated_on_the_response() -> None:
    r = Rig()
    resp = r.post(codex_like())
    limits = resp.headers["X-Captain-Governance-Limits"]
    assert "tool_definitions_uninspected" in limits and "opaque_model_state" in limits


@pytest.mark.parametrize(
    "mutate, expect",
    [
        (lambda b: b.update(previous_response_id="resp_x"), "previous_response_id"),
        (
            lambda b: b["input"].append(
                {
                    "type": "computer_call_output",
                    "call_id": "x",
                    "output": {"type": "computer_screenshot"},
                }
            ),
            "computer_call_output",
        ),
        (
            lambda b: b["input"].append(
                {
                    "type": "message",
                    "role": "user",
                    "content": [{"type": "input_image", "image_url": "data:x"}],
                }
            ),
            "input_image",
        ),
        (lambda b: b["input"].append({"type": "item_reference", "id": "x"}), "item_reference"),
        (lambda b: b.update(prompt={"id": "pmpt_1"}), "prompt"),
    ],
)
def test_unknown_or_unseen_structures_are_refused_not_forwarded(mutate: Any, expect: str) -> None:
    r = Rig()
    body = codex_like()
    mutate(body)
    spent = r.spent()
    resp = r.post(body)
    assert resp.status_code == 400 and expect in resp.json()["error"]["message"]
    assert r.fake.resp_seen == []  # never reached the provider
    assert r.spent() == spent and r.h.budget("org:org-1")["reserved"] == 0


def test_secret_in_a_tool_result_never_reaches_the_provider() -> None:
    r = Rig()
    body = codex_like()
    body["input"][6]["output"] = f"config says {AWS_KEY}"
    resp = r.post(body)
    assert resp.status_code in (200, 403)  # masked or refused, by the test policy
    assert AWS_KEY not in json.dumps(r.fake.resp_seen)


def test_client_label_selects_desktop_channel_and_nothing_else() -> None:
    r = Rig()
    assert r.post(codex_like(), **{"X-Captain-Channel": "desktop"}).status_code == 200
    assert r.post(codex_like(), **{"X-Captain-Channel": "bogus"}).status_code == 200
    ch = [e.body.get("channel") for e in _settled(r)]
    assert ch == ["DESKTOP", "IDE"]


def _block_as(r: Rig, reason: str) -> None:
    """Make the Core refuse every call with a guardrail reason (the rig's policy does not
    enforce the work-only rule, so the refusal is forced at the Core's decision)."""
    from captain.core.models import DecisionType, ReasonCode

    real = r.h.core.decide

    def refuse(req: Any) -> Any:
        d = real(req)
        return d.model_copy(
            update={"decision": DecisionType.BLOCK, "reason_code": ReasonCode(reason)}
        )

    r.h.core.decide = refuse  # type: ignore[method-assign]


@pytest.mark.parametrize("stream", [False, True])
def test_desktop_policy_block_is_shown_as_the_sentence_alone(stream: bool) -> None:
    from captain.core.models import BLOCKED_MESSAGE

    r = Rig()
    _block_as(r, "PERSONAL_USE_DETECTED")
    resp = r.post({**codex_like(), "stream": stream}, **{"X-Captain-Channel": "desktop"})
    assert resp.status_code == 200 and resp.headers["X-Captain-Decision"] == "BLOCK"
    if stream:
        evs = _sse(resp)
        text = "".join(e["delta"] for e in evs if e["type"] == "response.output_text.delta")
        assert evs[-1]["type"] == "response.completed"
    else:
        text = resp.json()["output"][0]["content"][0]["text"]
    assert text == BLOCKED_MESSAGE
    assert r.fake.resp_seen == []  # no model was called
    assert _settled(r) == []  # nothing was spent or settled


def test_policy_block_stays_an_error_for_every_other_client() -> None:
    r = Rig()
    _block_as(r, "PERSONAL_USE_DETECTED")
    assert r.post(codex_like()).status_code == 403  # IDE label (the default)
    assert r.post(codex_like(), **{"X-Captain-Channel": "ide"}).status_code == 403


def test_desktop_non_guardrail_refusals_stay_errors() -> None:
    r = Rig()
    _block_as(r, "BUDGET_EXHAUSTED")
    resp = r.post(codex_like(), **{"X-Captain-Channel": "desktop"})
    assert resp.status_code == 429  # a budget stop is not a policy sentence


def test_without_native_providers_nothing_changes() -> None:
    r = Rig(native=False)
    resp = r.post({"model": "claude-sonnet", "input": "hello"})
    assert resp.status_code == 200
    assert r.fake.resp_seen == [] and r.fake.seen  # translated to chat, as before


def test_non_native_route_still_masks_every_location_then_translates() -> None:
    r = Rig()
    r.c = TestClient(
        create_gateway_app(r.h.core, FakeProvider(), native_responses=frozenset({"mock"}))
    )  # a client with no native Responses support: chat translation of the MASKED body
    plain = FakeProvider()
    r.c = TestClient(create_gateway_app(r.h.core, plain, native_responses=frozenset({"mock"})))
    body = {
        "model": "claude-sonnet",
        "input": [
            {
                "type": "function_call",
                "call_id": "c1",
                "name": "shell",
                "arguments": json.dumps({"cmd": f"mail {EMAIL}"}),
            },
            {"type": "function_call_output", "call_id": "c1", "output": "ok"},
            {"type": "message", "role": "user", "content": "carry on"},
        ],
    }
    assert r.post(body).status_code == 200
    assert EMAIL not in json.dumps(plain.seen[-1])  # the old translated path leaked this


# =========================================================================== response side


def test_non_streaming_usage_is_the_providers_and_settled_once() -> None:
    r = Rig()
    resp = r.post(codex_like())
    assert resp.status_code == 200 and resp.json()["model"] == "claude-sonnet"
    s = _settled(r)
    assert len(s) == 1
    u = s[0].body["usage"]
    assert u["source"] == "PROVIDER_REPORTED"
    assert (u["usage"]["input_tokens"], u["usage"]["output_tokens"]) == (120, 30)
    assert (u["usage"]["cached_input_tokens"], u["usage"]["reasoning_tokens"]) == (40, 12)
    assert r.h.budget("org:org-1")["reserved"] == 0


def test_non_streaming_output_is_masked_and_secrets_block() -> None:
    r = Rig()
    r.fake.reply = _final(f"mail {EMAIL} please")
    assert EMAIL not in r.post(codex_like()).text
    r2 = Rig()
    r2.fake.reply = _final(f"the key is {AWS_KEY}")
    resp = r2.post(codex_like())
    assert resp.status_code == 403 and AWS_KEY not in resp.text
    s = _settled(r2)
    assert len(s) == 1 and s[0].body["usage"]["error_code"] == "OUTPUT_BLOCKED"  # was charged


def _sse(resp: Any) -> list[dict[str, Any]]:
    out = []
    for line in resp.text.splitlines():
        if line.startswith("data:"):
            out.append(json.loads(line[5:]))
    return out


def test_streaming_value_split_across_deltas_never_reaches_the_client() -> None:
    r = Rig()
    r.fake.events = _events("write to jane.", "doe@exam", "ple.com about the invoice. ", "Thanks.")
    body = {**codex_like(), "stream": True}
    resp = r.post(body)
    assert resp.status_code == 200
    assert EMAIL not in resp.text  # deltas, .done, content_part.done, output_item.done, completed
    evs = _sse(resp)
    assert evs[-1]["type"] == "response.completed"
    assert "<EMAIL" in json.dumps(evs[-1])  # the snapshot is the guarded text
    s = _settled(r)
    assert len(s) == 1 and s[0].body["usage"]["source"] == "PROVIDER_REPORTED"
    assert s[0].body["usage"]["usage"]["input_tokens"] == 120
    assert r.fake.closed


def test_streaming_secret_stops_the_stream_and_settles_once() -> None:
    r = Rig()
    r.fake.events = _events("the key is ", AWS_KEY, " ok.")
    resp = r.post({**codex_like(), "stream": True})
    assert AWS_KEY not in resp.text
    evs = _sse(resp)
    assert evs[-1]["type"] == "response.failed"
    assert evs[-1]["response"]["error"]["code"] == "OUTPUT_BLOCKED"
    s = _settled(r)
    assert len(s) == 1 and s[0].body["usage"]["error_code"] == "OUTPUT_BLOCKED"
    assert r.h.budget("org:org-1")["reserved"] == 0


def test_streaming_provider_failure_midway_settles_once_with_what_was_produced() -> None:
    r = Rig()
    r.fake.fail_after = 5
    resp = r.post({**codex_like(), "stream": True})
    assert _sse(resp)[-1]["type"] == "response.failed"
    s = _settled(r)
    assert len(s) == 1 and s[0].body["usage"]["error_code"] == "PROVIDER_STREAM_ERROR"


def test_stream_that_ends_without_a_final_event_settles_once() -> None:
    r = Rig()
    r.fake.events = _events("partial text. ")[:-1]  # no response.completed
    resp = r.post({**codex_like(), "stream": True})
    assert _sse(resp)[-1]["type"] == "response.failed"
    assert len(_settled(r)) == 1


def test_tool_call_arguments_are_released_whole_and_inspected() -> None:
    r = Rig()
    args = json.dumps({"cmd": f"mail {EMAIL}"})
    item = {
        "id": "fc_1",
        "type": "function_call",
        "call_id": "c9",
        "name": "shell",
        "arguments": "",
    }
    done = {**item, "arguments": args}
    r.fake.events = [
        {"type": "response.created", "response": {"id": "r", "model": "m", "output": []}},
        {"type": "response.output_item.added", "output_index": 0, "item": item},
        {
            "type": "response.function_call_arguments.delta",
            "output_index": 0,
            "item_id": "fc_1",
            "delta": args[:12],
        },
        {
            "type": "response.function_call_arguments.delta",
            "output_index": 0,
            "item_id": "fc_1",
            "delta": args[12:],
        },
        {
            "type": "response.function_call_arguments.done",
            "output_index": 0,
            "item_id": "fc_1",
            "arguments": args,
        },
        {"type": "response.output_item.done", "output_index": 0, "item": done},
        {
            "type": "response.completed",
            "response": {
                "id": "r",
                "model": "m",
                "status": "completed",
                "output": [done],
                "usage": USAGE,
            },
        },
    ]
    resp = r.post({**codex_like(), "stream": True})
    assert EMAIL not in resp.text
    evs = _sse(resp)
    final = evs[-1]["response"]["output"][0]["arguments"]
    json.loads(final)  # still a valid tool call
    assert len(_settled(r)) == 1


def test_unknown_event_carrying_text_fails_closed() -> None:
    r = Rig()
    r.fake.events = [
        {"type": "response.created", "response": {"id": "r", "model": "m", "output": []}},
        {"type": "response.future_thing.delta", "delta": f"secret {AWS_KEY}"},
    ]
    resp = r.post({**codex_like(), "stream": True})
    assert AWS_KEY not in resp.text and _sse(resp)[-1]["type"] == "response.failed"
    assert len(_settled(r)) == 1


def test_refused_requests_write_no_settlement() -> None:
    r = Rig()
    assert r.post({**codex_like(), "previous_response_id": "x"}).status_code == 400
    assert _settled(r) == []


# =================================================================== unit: usage + adapter


def test_responses_usage_contract_parses_documented_fields() -> None:
    p = parse("openai_responses", USAGE)
    assert p is not None
    assert (p.input, p.output, p.cached, p.reasoning, p.total) == (120, 30, 40, 12, 150)
    p2 = parse("openai_responses", {"input_tokens": 5})
    assert p2 is not None and p2.output is None and p2.cached is None  # unreported is not 0


def test_extract_collects_every_text_location_in_order() -> None:
    ex = RN.extract(codex_like())
    assert [s.role for s in ex.spots][:3] == ["system", "user", "user"]
    paths = {s.path for s in ex.spots}
    assert ("input", 5, "arguments") in paths and ("input", 7, "input") in paths
    assert ("input", 6, "output") in paths and ("input", 8, "output") in paths
    assert ex.definition_items == 1 and ex.opaque_items == 1
    masked = [s.text.replace(EMAIL, "<EMAIL_1>") for s in ex.spots]
    assert EMAIL not in json.dumps(RN.apply(ex, masked))


def test_strip_encrypted_reasoning_is_an_explicit_option() -> None:
    assert RN.extract(codex_like(), strip_encrypted_reasoning=True).body["include"] == []


# ================================================== routing proof for the hook (no bypass)


@pytest.mark.parametrize("stream", [False, True])
def test_a_response_served_by_the_gateway_is_proven_routed(stream: bool) -> None:
    r = Rig()
    assert r.post({**codex_like(), "stream": stream}).status_code == 200
    hdr = r.hdr("plain")
    proven = r.c.post("/v1/hook/codex/routed", headers=hdr, json={"response_id": "resp_up"})
    assert proven.json() == {"routed": True}
    other = r.c.post("/v1/hook/codex/routed", headers=hdr, json={"response_id": "resp_other"})
    assert other.json() == {"routed": False}  # not served here: went around Captain
    assert (
        r.c.post("/v1/hook/codex/check", headers=hdr, json={"routed": True}).json()["allowed"]
        is False
    )


def test_a_desktop_enrolled_key_gets_the_native_api_without_any_provider_setting() -> None:
    """Codex Desktop keys are served natively by a real OpenAI provider read from the provider's
    own configuration. Every other key is unchanged: with no list it keeps the chat translation."""
    from captain.api.enroll import DESKTOP_APPLICATION_ID
    from captain.core.context.service import Application
    from captain.core.models import Environment

    r = Rig(native=False)
    ctx = r.h.core.m
    plain = r.h.built.infra.context_store
    base = plain.applications  # type: ignore[attr-defined]
    any_app = next(iter(base.values()))
    plain.put_application(
        Application(DESKTOP_APPLICATION_ID, any_app.project_id, any_app.register_id, "Desktop")
    )
    issued = ctx.identity.issue_key(
        "svc", any_app.register_id, any_app.project_id, DESKTOP_APPLICATION_ID,
        Environment.DEVELOPMENT, None,
    )  # fmt: skip
    body = codex_like()
    other = r.c.post("/v1/responses", headers=r.hdr("plain"), json=body)
    # unchanged: the chat translation, which refuses Codex's tool items, exactly as before
    assert other.status_code == 400 and not r.fake.resp_seen
    d = r.c.post(
        "/v1/responses", headers={"Authorization": f"Bearer {issued.raw_key}"}, json=body
    )
    assert d.status_code == 200, d.text
    assert r.fake.resp_seen  # went out as the native Responses API


def test_only_real_openai_providers_speak_the_responses_api() -> None:
    from types import SimpleNamespace as T

    from captain.integrations.api_gateway.app import _speaks_responses

    assert _speaks_responses(T(provider_kind="openai", base_url=None))
    assert _speaks_responses(T(provider_kind="azure_openai", base_url="https://x.openai.azure.com"))
    assert not _speaks_responses(T(provider_kind="openai", base_url="http://127.0.0.1:8090/v1"))
    assert not _speaks_responses(T(provider_kind="anthropic", base_url=None))

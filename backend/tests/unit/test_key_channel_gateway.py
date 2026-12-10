"""Keys registered for the API or SDK, through every gateway wire format: content is not
inspected, masked, blocked or scored (request or response, streaming or not), while a normal
key on the same register entry is. Usage accounting, budget and evidence are identical."""

from __future__ import annotations

import json
from typing import Any

import pytest
from fastapi.testclient import TestClient

from captain.api.admin_queries import overview_from_entries, usage_from_entries
from captain.core.guardrails.service import GuardrailService
from captain.core.identity.keys import parse_key
from captain.core.ledger.service import InMemoryLedgerStore
from captain.core.models import AutonomyLevel, Channel, Environment, PrincipalType, RiskTier
from captain.core.policy.opa import PolicyResult
from captain.integrations.api_gateway.app import create_gateway_app
from tests.conftest import make_context
from tests.harness.adapters import CaptainCoreHarness
from tests.unit.test_engine import Guard, RedactPolicy
from tests.unit.test_gateway import ALIASES, prices, registry
from tests.unit.test_messages import USAGE, FakeProvider, text_chunks

EMAIL = "jane.doe@example.com"
AWS_KEY = "AKIAIOSFODNN7EXAMPLE"  # synthetic: the documented AWS example key
TEXT = f"please write to {EMAIL} about the invoice"
LATENCY = ("latency_ms", "time_to_first_token_ms")


class EnforcingPolicy(RedactPolicy):
    """Redacts PII like the real Tier 2+ policy and asks for an enforcing output guard
    ("buffer": secrets stop the reply, personal data is masked), so a normal key's output
    IS changed and a bound key's output not being changed proves the bypass."""

    def evaluate(self, payload: dict[str, Any]) -> PolicyResult:
        r = super().evaluate(payload)
        if r.decision.value.startswith("ALLOW"):
            return r.model_copy(update={"limits": {"streaming": "buffer"}})
        return r


class Fake(FakeProvider):
    def __init__(self) -> None:
        super().__init__()
        self.embedded: list[list[str]] = []

    def embed(self, target: Any, payload: dict[str, Any]) -> dict[str, Any]:
        self.embedded.append(list(payload["input"]))
        return {
            "object": "list",
            "data": [
                {"object": "embedding", "index": i, "embedding": [0.1, 0.2]}
                for i, _ in enumerate(payload["input"])
            ],
            "usage": {"prompt_tokens": 9, "total_tokens": 9},
        }


class Rig:
    def __init__(self, gate: bool = True, budget: int = 10_000_000) -> None:
        self.h = CaptainCoreHarness()
        m = self.h.core.m
        m.registry, m.prices, m.policy = registry(), prices(), EnforcingPolicy()
        m.guardrails = GuardrailService(Guard())
        m.inspection_exempt_keys = gate
        ctx = make_context("svc", RiskTier.TIER_3, AutonomyLevel.A2, PrincipalType.APPLICATION)
        ctx = ctx.model_copy(
            update={
                "register_entry": ctx.register_entry.model_copy(
                    update={"allowed_models": frozenset(ALIASES)}
                )
            }
        )
        self.h.register_key("plain", ctx)
        e = ctx.register_entry
        bound = m.identity.issue_key(
            "svc", e.id, ctx.project_id, ctx.application_id, Environment.DEVELOPMENT, None,
            channel=Channel.SDK,
        )  # fmt: skip
        self.h.set_budget("org:org-1", budget)
        self.fake = Fake()
        self.c = TestClient(create_gateway_app(self.h.core, self.fake))
        self.keys = {"plain": self.h._keys["plain"], "bound": bound.raw_key}  # noqa: SLF001

    def hdr(self, which: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.keys[which]}"}

    def sent_text(self) -> str:
        return json.dumps(self.fake.seen[-1])

    def rows(self) -> list[Any]:
        self.h.core.m.ledger.write_pending()
        store = self.h.built.infra.ledger_store
        assert isinstance(store, InMemoryLedgerStore)
        return sorted(store.rows, key=lambda e: e.seq)

    def spent(self) -> int:
        return self.h.budget("org:org-1")["spent"]


def chat(r: Rig, which: str, stream: bool = False, text: str = TEXT, **kw: Any) -> Any:
    body = {"model": "claude-sonnet", "stream": stream,
            "messages": [{"role": "user", "content": text}], **kw}  # fmt: skip
    if stream:
        body["stream_options"] = {"include_usage": True}
    return r.c.post("/v1/chat/completions", headers=r.hdr(which), json=body)


def messages(r: Rig, which: str, stream: bool = False, text: str = TEXT, **kw: Any) -> Any:
    return r.c.post(
        "/v1/messages",
        headers={"x-api-key": r.keys[which], "anthropic-version": "2023-06-01"},
        json={"model": "claude-sonnet", "max_tokens": 50, "stream": stream,
              "messages": [{"role": "user", "content": text}], **kw},
    )  # fmt: skip


def responses(r: Rig, which: str, stream: bool = False, text: str = TEXT, **kw: Any) -> Any:
    return r.c.post(
        "/v1/responses",
        headers=r.hdr(which),
        json={"model": "claude-sonnet", "input": text, "stream": stream, **kw},
    )


def gemini(r: Rig, which: str, stream: bool = False, text: str = TEXT, **kw: Any) -> Any:
    action = "streamGenerateContent?alt=sse" if stream else "generateContent"
    return r.c.post(
        f"/v1beta/models/claude-sonnet:{action}",
        headers={"x-goog-api-key": r.keys[which]},
        json={"contents": [{"role": "user", "parts": [{"text": text}]}], **kw},
    )


ENDPOINTS = [chat, messages, responses, gemini]


def reply(r: Rig, text: str) -> None:
    """The provider answers `text`, as one message and as a stream split mid-value."""
    r.fake.message = {"role": "assistant", "content": text}
    mid = len(text) // 2
    r.fake.chunks = text_chunks(text[:mid], text[mid:])


# --------------------------------------------------------------------------- request side
@pytest.mark.parametrize("call", ENDPOINTS)
@pytest.mark.parametrize("stream", [False, True])
def test_bound_key_request_is_not_masked_normal_key_is(call: Any, stream: bool) -> None:
    r = Rig()
    reply(r, "fine thanks")
    assert call(r, "plain", stream).status_code == 200
    assert EMAIL not in r.sent_text()  # a normal key is masked as before
    resp = call(r, "bound", stream)
    assert resp.status_code == 200
    assert EMAIL in r.sent_text()  # the bound key goes through unmodified
    assert "X-Captain-Risk" not in resp.headers
    assert resp.headers["X-Captain-Decision"] == "ALLOW"


def test_embeddings_request_is_not_masked_for_a_bound_key_on_every_wire_format() -> None:
    r = Rig()
    openai_body = {"model": "claude-sonnet", "input": [TEXT, "second"]}
    calls = {
        "openai": lambda w: r.c.post("/v1/embeddings", headers=r.hdr(w), json=openai_body),
        "gemini-one": lambda w: r.c.post(
            "/v1beta/models/claude-sonnet:embedContent",
            headers={"x-goog-api-key": r.keys[w]},
            json={"content": {"parts": [{"text": TEXT}]}},
        ),
        "gemini-batch": lambda w: r.c.post(
            "/v1beta/models/claude-sonnet:batchEmbedContents",
            headers={"x-goog-api-key": r.keys[w]},
            json={"requests": [{"content": {"parts": [{"text": TEXT}]}}]},
        ),
    }
    for name, call in calls.items():
        masked = call("plain")
        assert masked.status_code == 200, (name, masked.text)
        assert EMAIL not in json.dumps(r.fake.embedded[-1]), name
        raw = call("bound")
        assert raw.status_code == 200, (name, raw.text)
        assert EMAIL in json.dumps(r.fake.embedded[-1]), name
        assert "X-Captain-Risk" not in raw.headers and "X-Captain-Risk" in masked.headers
    marked = [e for e in r.rows() if (e.body.get("details") or {}).get("content_inspection")]
    assert len(marked) == 3 and all(e.body["channel"] == "SDK" for e in marked)


# -------------------------------------------------------------------------- response side
SENSITIVE = f"your key is {AWS_KEY} and you can reach {EMAIL} today. Thanks."


@pytest.mark.parametrize("call", ENDPOINTS)
@pytest.mark.parametrize("stream", [False, True])
def test_sensitive_output_is_blocked_or_masked_for_a_normal_key_and_untouched_for_a_bound_key(
    call: Any, stream: bool
) -> None:
    r = Rig()
    reply(r, SENSITIVE)
    control = call(r, "plain", stream)
    assert AWS_KEY not in control.text  # the enforcing output guard stopped the secret
    pii_only = f"you can reach {EMAIL} today. Thanks."
    reply(r, pii_only)
    assert EMAIL not in call(r, "plain", stream).text  # and masked the personal data
    reply(r, SENSITIVE)
    resp = call(r, "bound", stream)
    assert resp.status_code == 200 and AWS_KEY in resp.text and EMAIL in resp.text


def test_structured_json_output_is_returned_exactly_for_a_bound_key() -> None:
    r = Rig()
    obj = {"customer": {"email": EMAIL, "key": AWS_KEY}, "items": [1, 2, 3], "ok": True}
    text = json.dumps(obj)
    reply(r, text)
    assert chat(r, "plain").status_code == 403  # control: the secret in it stops the reply
    got = chat(r, "bound").json()["choices"][0]["message"]["content"]
    assert json.loads(got) == obj and got == text
    streamed = chat(r, "bound", stream=True)
    pieces = [
        json.loads(line.removeprefix("data: "))["choices"][0]["delta"].get("content") or ""
        for line in streamed.text.splitlines()
        if line.startswith("data: {") and json.loads(line[6:]).get("choices")
    ]
    assert json.loads("".join(pieces)) == obj
    for call in (messages, responses, gemini):
        assert EMAIL in call(r, "bound").text and AWS_KEY in call(r, "bound", True).text


TOOL_ARGS = json.dumps({"to": EMAIL, "token": AWS_KEY})


def test_chat_non_stream_tool_call_reply_keeps_null_content_and_arguments() -> None:
    r = Rig()
    r.fake.message = {
        "role": "assistant", "content": None,
        "tool_calls": [{"id": "c1", "type": "function",
                        "function": {"name": "send", "arguments": TOOL_ARGS}}],
    }  # fmt: skip
    for which in ("plain", "bound"):
        msg = chat(r, which).json()["choices"][0]["message"]
        assert msg["content"] is None
        assert msg["tool_calls"][0]["function"]["arguments"] == TOOL_ARGS


def tool_chunks() -> list[dict[str, Any]]:
    half = len(TOOL_ARGS) // 2

    def piece(args: str, first: bool) -> dict[str, Any]:
        fn: dict[str, Any] = {"arguments": args}
        if first:
            fn["name"] = "send"
        call = {"index": 0, "function": fn, **({"id": "c1", "type": "function"} if first else {})}
        return {"choices": [{"delta": {"tool_calls": [call]}}]}

    return [
        piece(TOOL_ARGS[:half], True), piece(TOOL_ARGS[half:], False),
        {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
        {"choices": [], "usage": USAGE},
    ]  # fmt: skip


def test_chat_stream_tool_call_arguments_are_preserved_for_a_bound_key() -> None:
    r = Rig()
    r.fake.chunks = tool_chunks()
    resp = chat(r, "bound", stream=True)
    args = ""
    for line in resp.text.splitlines():
        if line.startswith("data: {"):
            for ch in json.loads(line[6:]).get("choices") or []:
                for tc in ch["delta"].get("tool_calls") or []:
                    args += tc["function"].get("arguments") or ""
    assert args == TOOL_ARGS


@pytest.mark.parametrize("call", [messages, responses, gemini])
def test_translated_stream_tool_call_is_preserved_for_a_bound_key(call: Any) -> None:
    r = Rig()
    r.fake.chunks = tool_chunks()
    resp = call(r, "bound", True)
    assert resp.status_code == 200
    assert EMAIL in resp.text.replace("\\u0040", "@") and AWS_KEY in resp.text


@pytest.mark.parametrize("call", [messages, responses, gemini])
def test_translated_non_stream_tool_call_is_preserved_for_a_bound_key(call: Any) -> None:
    r = Rig()
    r.fake.message = {
        "role": "assistant", "content": None,
        "tool_calls": [{"id": "c1", "type": "function",
                        "function": {"name": "send", "arguments": TOOL_ARGS}}],
    }  # fmt: skip
    resp = call(r, "bound")
    assert resp.status_code == 200 and EMAIL in resp.text and AWS_KEY in resp.text


# ------------------------------------------------------------------- gate, size, evidence
def test_gate_off_inspects_the_bound_key_again_including_output() -> None:
    r = Rig(gate=False)
    reply(r, SENSITIVE)
    resp = chat(r, "bound")
    assert EMAIL not in r.sent_text() and AWS_KEY not in resp.text
    assert "X-Captain-Risk" in resp.headers


def test_size_limit_still_applies_to_a_bound_key() -> None:
    r = Rig()
    big = chat(r, "bound", text="x" * 400_001)
    assert big.status_code in (400, 403, 413) and "CONTENT_TOO_LARGE" in big.text
    assert chat(r, "bound", text="x" * 400_000).status_code == 200


# ------------------------------------------------- channel attribution (events, settlement)
def _channels(rows: list[Any]) -> dict[str, set[str]]:
    out: dict[str, set[str]] = {}
    for e in rows:
        if e.event_type.startswith(("call.", "usage.")):
            out.setdefault(e.event_type, set()).add(str(e.body.get("channel")))
    return out


@pytest.mark.parametrize("gate", [True, False])
@pytest.mark.parametrize("call", [chat, messages, responses, gemini])
def test_registered_channel_is_recorded_on_every_event_whether_or_not_inspected(
    call: Any, gate: bool
) -> None:
    r = Rig(gate=gate)
    reply(r, "fine thanks")
    assert call(r, "bound").status_code == 200
    ch = _channels(r.rows())
    decided = ch.get("call.allowed", set()) | ch.get("call.masked", set())
    assert decided == {"SDK"}  # masked (gate off) or allowed (gate on): SDK either way
    assert ch["usage.settled"] == {"SDK"}


def test_budget_refusal_event_carries_the_registered_channel() -> None:
    r = Rig(budget=1)
    resp = chat(r, "bound")
    assert resp.status_code in (402, 429)
    assert _channels(r.rows())["call.refused"] == {"SDK"}


def test_normal_key_keeps_its_endpoint_channel() -> None:
    r = Rig()
    chat(r, "plain")
    messages(r, "plain")
    ch = _channels(r.rows())
    assert ch["usage.settled"] == {"API", "IDE"}


def test_kill_switch_on_the_registered_channel_stops_a_bound_key_only() -> None:
    from captain.core.identity.killswitch import KillScope

    r = Rig()
    r.h.core.m.killswitch.activate(KillScope.CHANNEL, "SDK", "test", "admin")
    assert chat(r, "bound").status_code == 403
    assert chat(r, "plain").status_code == 200


# ----------------------------------------------------------- exact usage reconciliation
def _settled(rows: list[Any]) -> list[Any]:
    return [e for e in rows if e.event_type == "usage.settled"]


def _no_latency(usage: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in usage.items() if k not in LATENCY}


def _scopes(e: Any) -> set[str]:
    return set(str(e.body["details"]["scopes"]).split(","))


@pytest.mark.parametrize("stream", [False, True])
def test_identical_usage_gives_identical_accounting_for_bound_and_normal_keys(
    stream: bool,
) -> None:
    r = Rig()
    r.fake.chunks = text_chunks("Hello", " there")
    plain_id = parse_key(r.keys["plain"]).key_id
    bound_id = parse_key(r.keys["bound"]).key_id
    spent: list[int] = []
    for which in ("plain", "bound"):
        before = r.spent()
        assert chat(r, which, stream, text="hello").status_code == 200
        spent.append(r.spent() - before)
        assert r.h.budget("org:org-1")["reserved"] == 0  # the reservation was released
    assert spent[0] == spent[1] > 0  # same cost settled against the budget
    rows = r.rows()
    s0, s1 = _settled(rows)
    u0, u1 = s0.body["usage"], s1.body["usage"]
    assert _no_latency(u0) == _no_latency(u1)  # tokens, source, cost, price version, provider
    assert u0["usage"]["input_tokens"] == USAGE["prompt_tokens"]
    assert u0["usage"]["output_tokens"] == USAGE["completion_tokens"]
    assert u0["provider"] and u0["provider"] == u1["provider"]  # the serving provider is recorded
    assert u0["source"] == "PROVIDER_REPORTED" and u0["cost"] == spent[0]
    assert (s0.body["principal_id"], s0.body["register_id"], s0.body["model"]) == (
        s1.body["principal_id"], s1.body["register_id"], s1.body["model"],
    )  # fmt: skip
    assert {x for x in _scopes(s0) if not x.startswith("key:")} == {
        x for x in _scopes(s1) if not x.startswith("key:")
    }
    assert f"key:{plain_id}" in _scopes(s0) and f"key:{bound_id}" in _scopes(s1)
    assert (s0.body["channel"], s1.body["channel"]) == ("API", "SDK")  # only attribution differs
    # The dashboard's own totals see both calls identically.
    settled_rows = [x for x in overview_from_entries(rows) if x[1] == "usage.settled"]
    assert [(x[8], x[9], x[10], x[11]) for x in settled_rows] == [
        (2, 2 * u0["cost"], 2 * u0["usage"]["input_tokens"], 2 * u0["usage"]["output_tokens"])
    ]
    for dim in ("principal", "cost_centre", "model", "team", "app", "provider"):
        by = usage_from_entries(rows, dim)
        assert len(by) == 1 and by[0][1:5] == (
            2, 2 * u0["usage"]["input_tokens"], 2 * u0["usage"]["output_tokens"], 2 * u0["cost"]
        ), dim  # fmt: skip
    by_key = {k: v for k, *v in usage_from_entries(rows, "key")}
    assert by_key[plain_id] == by_key[bound_id]  # per-key attribution is equal too


def test_identical_embedding_usage_gives_identical_accounting() -> None:
    r = Rig()
    spent = []
    for which in ("plain", "bound"):
        before = r.spent()
        resp = r.c.post(
            "/v1/embeddings", headers=r.hdr(which), json={"model": "claude-sonnet", "input": "hi"}
        )
        assert resp.status_code == 200
        spent.append(r.spent() - before)
    assert spent[0] == spent[1] > 0 and r.h.budget("org:org-1")["reserved"] == 0
    s0, s1 = _settled(r.rows())
    assert _no_latency(s0.body["usage"]) == _no_latency(s1.body["usage"])
    assert s0.body["usage"]["usage"]["input_tokens"] == 9
    assert (s0.body["channel"], s1.body["channel"]) == ("API", "SDK")


def test_missing_provider_usage_is_estimated_the_same_for_both_keys() -> None:
    r = Rig()
    r.fake.message = {"role": "assistant", "content": "Hello there"}
    orig = r.fake.complete

    def no_usage(target: Any, body: dict[str, Any]) -> dict[str, Any]:
        data = orig(target, body)
        data.pop("usage", None)
        return data

    r.fake.complete = no_usage  # type: ignore[method-assign]
    for which in ("plain", "bound"):
        assert chat(r, which, text="hello").status_code == 200
    s0, s1 = _settled(r.rows())
    assert _no_latency(s0.body["usage"]) == _no_latency(s1.body["usage"])
    assert s0.body["usage"]["source"] != "PROVIDER_REPORTED"


# ------------------------------------------------------------------ admin API
def test_admin_api_issues_a_bound_key_only_with_gate_and_approval() -> None:
    from captain.api.admin_auth import ChainAuthenticator, DevTokenAuthenticator
    from captain.api.admin_http import create_admin_app
    from captain.api.admin_queries import InMemoryAdminQueries

    dev = "d" * 40
    h = CaptainCoreHarness()
    h.register_key(
        "svc", make_context("svc", RiskTier.TIER_3, AutonomyLevel.A2, PrincipalType.APPLICATION)
    )
    c = TestClient(
        create_admin_app(
            h.built,
            ChainAuthenticator(DevTokenAuthenticator(dev)),
            InMemoryAdminQueries(h.built.infra),
        )
    )
    hdr = {"Authorization": f"Bearer {dev}"}
    body = {
        "principal_id": "svc", "register_id": "AI-svc", "project_id": "proj-1",
        "application_id": "app-svc", "environment": "DEVELOPMENT", "channel": "API",
        "approval_ref": "CHG-9",
    }  # fmt: skip
    assert c.get("/admin/v1/me", headers=hdr).json()["inspection_exempt_keys"] is False
    off = c.post("/admin/v1/keys", headers=hdr, json=body)
    assert off.status_code == 400 and "not enabled" in off.text  # gate off by default
    h.core.m.inspection_exempt_keys = True
    assert c.get("/admin/v1/me", headers=hdr).json()["inspection_exempt_keys"] is True
    no_ref = c.post("/admin/v1/keys", headers=hdr, json={**body, "approval_ref": ""})
    assert no_ref.status_code == 409 and no_ref.json()["error"] == "APPROVAL_REQUIRED"
    ok = c.post("/admin/v1/keys", headers=hdr, json=body)
    assert ok.status_code == 200 and ok.json()["key"]["channel"] == "API"
    plain = c.post("/admin/v1/keys", headers=hdr, json={**body, "channel": None})
    assert plain.json()["key"]["channel"] is None
    assert plain.json()["key"]["content_checks"] == "normal"

    # Registered is not the same as unchecked: the key list says what happens to content now.
    def listing() -> dict[str, str]:
        rows = c.get("/admin/v1/keys", headers=hdr).json()
        return {k["key_id"]: k["content_checks"] for k in rows}

    kid = ok.json()["key"]["key_id"]
    assert ok.json()["key"]["content_checks"] == "not_checked" and listing()[kid] == "not_checked"
    h.core.m.inspection_exempt_keys = False  # gate off
    assert listing()[kid] == "checked"
    h.core.m.inspection_exempt_keys = True
    entry = h.built.register.get("AI-svc")
    h.built.register.upsert(entry.model_copy(update={"risk_tier": RiskTier.TIER_2}))
    assert listing()[kid] == "checked"  # raised to Tier 2: still registered, checked again
    bad = c.post("/admin/v1/keys", headers=hdr, json={**body, "channel": "BROWSER"})
    assert bad.status_code in (400, 422)

"""Phase 2 usage accounting: parsing by upstream contract, field-level basis, pricing buckets,
settlement of interrupted/failed calls, reconciliation and backward compatibility."""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import pytest

from captain.api.admin_queries import overview_from_entries, usage_from_entries
from captain.core.models import (
    ActualUsage,
    CostBasis,
    TokenBasis,
    TokenUsage,
    UsageSource,
)
from captain.core.usage.normalize import parse, parse_anthropic, parse_openai, resolve_usage
from captain.core.usage.pricing import (
    ModelPrice,
    cost_breakdown,
    cost_of,
    estimate_output_tokens,
)
from captain.core.usage.reports import cost_is_estimated, effective_cost_basis
from captain.integrations.api_gateway.messages import wire_usage
from captain.integrations.api_gateway.provider import ProviderError
from tests.unit.test_key_channel_gateway import Rig, chat, gemini, messages, responses
from tests.unit.test_messages import FakeProvider

T0 = datetime(2026, 1, 1, tzinfo=UTC)
PRICE = ModelPrice(
    "m", "p", "v1", T0,
    input_per_m=3_000_000, output_per_m=15_000_000,
    cached_input_per_m=300_000, cache_write_per_m=3_750_000,
)  # fmt: skip
PLAIN = ModelPrice("m", "p", "v1", T0, input_per_m=3_000_000, output_per_m=15_000_000)


# ------------------------------------------------------------------ parser by contract
def test_openai_reports_every_field_and_keeps_explicit_zero() -> None:
    p = parse_openai({
        "prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120,
        "prompt_tokens_details": {"cached_tokens": 0},
        "completion_tokens_details": {"reasoning_tokens": 7},
    })  # fmt: skip
    assert (p.input, p.output, p.cached, p.reasoning) == (
        100, 20, 0, 7,
    )  # fmt: skip


def test_openai_missing_or_null_details_are_unavailable_not_zero() -> None:
    for usage in (
        {"prompt_tokens": 10, "completion_tokens": 2},
        {"prompt_tokens": 10, "completion_tokens": 2, "prompt_tokens_details": None},
        {"prompt_tokens": 10, "completion_tokens": 2, "prompt_tokens_details": {}},
    ):
        p = parse_openai(usage)
        assert p.cached is None and p.reasoning is None


def test_anthropic_native_input_includes_cache_reads_and_writes() -> None:
    p = parse_anthropic(
        {"input_tokens": 10, "output_tokens": 5,
         "cache_read_input_tokens": 90, "cache_creation_input_tokens": 30}
    )  # fmt: skip
    assert p.input == 130 and p.cached == 90 and p.cache_write == 30


def test_litellm_top_level_cache_fields_are_read() -> None:
    p = parse_openai(
        {"prompt_tokens": 200, "completion_tokens": 10,
         "cache_read_input_tokens": 120, "cache_creation_input_tokens": 50}
    )  # fmt: skip
    assert p.cached == 120 and p.cache_write == 50 and p.input == 200


def test_unknown_contract_returns_nothing_and_selection_is_not_by_provider_name() -> None:
    assert parse("mystery", {"prompt_tokens": 1}) is None
    # An Anthropic model behind an OpenAI-shaped endpoint is read as OpenAI.
    r = resolve_usage("openai", {"prompt_tokens": 8, "completion_tokens": 3}, 0, 0)
    assert (r.usage.input_tokens, r.usage.output_tokens) == (8, 3)
    assert r.source == UsageSource.PROVIDER_REPORTED


# ------------------------------------------------------------- resolve: basis per field
def test_fully_reported_usage_marks_unreported_details_unavailable() -> None:
    r = resolve_usage("openai", {"prompt_tokens": 8, "completion_tokens": 3}, 100, 100)
    u = r.usage
    assert u.basis_of("input_tokens") == TokenBasis.REPORTED
    assert u.basis_of("cached_input_tokens") == TokenBasis.UNAVAILABLE
    assert u.basis_of("reasoning_tokens") == TokenBasis.UNAVAILABLE


def test_partial_usage_estimates_only_the_missing_side() -> None:
    r = resolve_usage("openai", {"prompt_tokens": 50}, 999, 30)
    assert r.source == UsageSource.PARTIAL
    assert r.usage.input_tokens == 50 and r.usage.basis_of("input_tokens") == TokenBasis.REPORTED
    assert r.usage.output_tokens == 10 and r.usage.basis_of("output_tokens") == TokenBasis.ESTIMATED


def test_no_usage_at_all_is_estimated_and_never_labelled_reported() -> None:
    r = resolve_usage("openai", None, 30, 30)
    assert r.source == UsageSource.ESTIMATED
    assert r.usage.basis_of("input_tokens") == TokenBasis.ESTIMATED


def test_embeddings_have_no_output_tokens_and_none_are_invented() -> None:
    r = resolve_usage(
        "openai", {"prompt_tokens": 9, "total_tokens": 9}, 0, 0, output_expected=False
    )
    assert r.usage.output_tokens == 0
    assert r.usage.basis_of("output_tokens") == TokenBasis.NOT_APPLICABLE
    assert r.source == UsageSource.PROVIDER_REPORTED


def test_output_estimate_has_no_overhead() -> None:
    assert estimate_output_tokens(0) == 0
    assert estimate_output_tokens(30) == 10
    assert estimate_output_tokens(31) == 11


# ------------------------------------------------------------------------------ pricing
def _u(i: int, o: int, cached: int | None = None, write: int | None = None) -> TokenUsage:
    basis = {
        "input_tokens": TokenBasis.REPORTED,
        "output_tokens": TokenBasis.REPORTED,
        "cached_input_tokens": TokenBasis.REPORTED
        if cached is not None
        else TokenBasis.UNAVAILABLE,
        "cache_write_tokens": TokenBasis.REPORTED if write is not None else TokenBasis.UNAVAILABLE,
    }
    return TokenUsage(
        input_tokens=i, output_tokens=o, cached_input_tokens=cached or 0,
        cache_write_tokens=write or 0, basis=basis,
    )  # fmt: skip


def test_buckets_are_disjoint_and_nothing_is_double_counted() -> None:
    # 1,000,000 input = 600k normal + 300k cached + 100k cache write; 1,000,000 output.
    c = cost_breakdown(_u(1_000_000, 1_000_000, cached=300_000, write=100_000), PRICE)
    assert (
        c.amount == 600_000 * 3 + 300_000 * 3 // 10 + 100_000 * 3_750_000 // 1_000_000 + 15_000_000
    )
    assert c.basis == CostBasis.CALCULATED and not c.caveats


def test_bucket_without_a_price_is_billed_as_normal_input_and_flagged() -> None:
    c = cost_breakdown(_u(1_000_000, 0, cached=400_000), PLAIN)
    assert c.amount == 3_000_000  # the whole input at the normal rate, nothing twice
    assert c.basis == CostBasis.ESTIMATED and "cached_price_missing" in c.caveats


def test_estimated_tokens_make_the_cost_an_estimate() -> None:
    u = TokenUsage(
        input_tokens=10, output_tokens=10,
        basis={"input_tokens": TokenBasis.REPORTED, "output_tokens": TokenBasis.ESTIMATED},
    )  # fmt: skip
    c = cost_breakdown(u, PLAIN)
    assert c.basis == CostBasis.ESTIMATED and "tokens_estimated:output" in c.caveats


def test_reported_tokens_do_not_by_themselves_prove_an_exact_cost_when_cache_is_unknown() -> None:
    c = cost_breakdown(_u(1000, 10), PRICE)  # price table has cache prices, usage lacks cache info
    assert c.basis == CostBasis.ESTIMATED and "cached_tokens_unavailable" in c.caveats


def test_cost_of_matches_breakdown() -> None:
    u = _u(1234, 567, cached=100, write=20)
    assert cost_of(u, PRICE) == cost_breakdown(u, PRICE).amount


# --------------------------------------------------------- serialization / compatibility
def test_default_token_usage_serializes_exactly_as_before() -> None:
    d = TokenUsage(input_tokens=5, output_tokens=2).model_dump(mode="json")
    assert set(d) == {"input_tokens", "output_tokens", "cached_input_tokens", "reasoning_tokens"}
    a = ActualUsage(
        usage=TokenUsage(input_tokens=5, output_tokens=2),
        source=UsageSource.PROVIDER_REPORTED, cost=7, price_version="v1",
    )  # fmt: skip
    assert "cost_basis" not in a.model_dump(mode="json")
    assert "cost_caveats" not in a.model_dump(mode="json")


def test_historical_records_load_and_classify_by_source() -> None:
    old = {"usage": {"input_tokens": 5, "output_tokens": 2, "cached_input_tokens": 0,
                     "reasoning_tokens": 0},
           "source": "PROVIDER_REPORTED", "cost": 7, "price_version": "v1"}  # fmt: skip
    a = ActualUsage.model_validate(old)
    assert a.cost_basis is None and effective_cost_basis(a.model_dump(mode="json")) == "CALCULATED"
    assert not cost_is_estimated(old)
    assert cost_is_estimated({**old, "source": "ESTIMATED"})


def test_wire_usage_never_invents_unreported_details() -> None:
    u = _u(10, 2)
    assert set(wire_usage(u)) == {"input_tokens", "output_tokens"}
    assert wire_usage(_u(10, 2, cached=4))["cached_tokens"] == 4


# --------------------------------------------------- gateway: settle + reconcile end to end
class UsageProvider(FakeProvider):
    """Returns the usage it is told to, or none, so the gateway's handling can be checked."""

    def __init__(self) -> None:
        super().__init__()
        self.usage: dict[str, Any] | None = {"prompt_tokens": 12, "completion_tokens": 5}
        self.fail_stream_after: int | None = None
        self.fail_all = False
        self.close_after: int | None = None

    def embed(self, target: Any, payload: dict[str, Any]) -> dict[str, Any]:
        return {
            "object": "list",
            "data": [{"object": "embedding", "index": 0, "embedding": [0.1, 0.2]}],
            "usage": {"prompt_tokens": 9, "total_tokens": 9},
        }

    def complete(self, target: Any, body: dict[str, Any]) -> dict[str, Any]:
        if self.fail_all:
            raise ProviderError("down", 503, True)
        d = super().complete(target, body)
        d.pop("usage", None)
        if self.usage is not None:
            d["usage"] = self.usage
        return d

    def stream(self, target: Any, body: dict[str, Any]) -> Iterator[dict[str, Any]]:
        if self.fail_all:
            raise ProviderError("down", 503, True)
        for i, ch in enumerate(super().stream(target, body)):
            if self.fail_stream_after is not None and i >= self.fail_stream_after:
                raise ProviderError("stream broke", 502, False)
            if self.close_after is not None and i >= self.close_after:
                raise GeneratorExit
            if "usage" in ch and self.usage is None:
                continue
            if "usage" in ch:
                ch = {**ch, "usage": self.usage}
            yield ch


def _rig() -> tuple[Rig, UsageProvider]:
    r = Rig()
    p = UsageProvider()
    r.fake = p  # type: ignore[assignment]
    from fastapi.testclient import TestClient

    from captain.integrations.api_gateway.app import create_gateway_app

    r.c = TestClient(create_gateway_app(r.h.core, p))
    return r, p


def _settled(r: Rig) -> list[Any]:
    return [e for e in r.rows() if e.event_type == "usage.settled"]


def _released(r: Rig) -> list[Any]:
    return [e for e in r.rows() if e.event_type == "usage.released"]


def test_reported_usage_reconciles_across_budget_ledger_and_reports() -> None:
    r, p = _rig()
    assert chat(r, "plain", text="hello").status_code == 200
    (s,) = _settled(r)
    u = s.body["usage"]
    assert u["source"] == "PROVIDER_REPORTED"
    assert (u["usage"]["input_tokens"], u["usage"]["output_tokens"]) == (12, 5)
    assert u["cost"] == r.spent() > 0 and r.h.budget("org:org-1")["reserved"] == 0
    # cached / reasoning were not sent, so they are not recorded as reported zeros
    assert u["usage"]["basis"]["cached_input_tokens"] == "UNAVAILABLE"
    rows = r.rows()
    ov = [x for x in overview_from_entries(rows) if x[1] == "usage.settled"]
    assert [(x[8], x[9], x[10], x[11]) for x in ov] == [(1, u["cost"], 12, 5)]
    by = usage_from_entries(rows, "model")
    assert by[0][1:5] == (1, 12, 5, u["cost"])


def test_missing_usage_is_estimated_and_never_shown_as_provider_reported() -> None:
    r, p = _rig()
    p.usage = None
    assert chat(r, "plain", text="hello").status_code == 200
    (s,) = _settled(r)
    u = s.body["usage"]
    assert u["source"] == "ESTIMATED" and u["cost_basis"] == "ESTIMATED"
    assert u["usage"]["basis"]["input_tokens"] == "ESTIMATED"
    assert r.spent() == u["cost"]


def test_partially_reported_usage_keeps_the_reported_side() -> None:
    r, p = _rig()
    p.usage = {"prompt_tokens": 40}
    assert chat(r, "plain", text="hello").status_code == 200
    u = _settled(r)[0].body["usage"]
    assert u["source"] == "PARTIAL" and u["usage"]["input_tokens"] == 40
    assert u["usage"]["basis"]["input_tokens"] == "REPORTED"
    assert u["usage"]["basis"]["output_tokens"] == "ESTIMATED"


@pytest.mark.parametrize("which", ["plain", "bound"])
def test_every_wire_format_settles_the_same_reported_numbers(which: str) -> None:
    r, p = _rig()
    p.message = {"role": "assistant", "content": "Hello there"}
    p.chunks = [
        {"choices": [{"delta": {"content": "Hello"}}]},
        {"choices": [{"delta": {}, "finish_reason": "stop"}]},
        {"choices": [], "usage": p.usage},
    ]
    for call in (chat, messages, responses, gemini):
        for stream in (False, True):
            assert call(r, which, stream, text="hi").status_code == 200, (call.__name__, stream)
    settled = _settled(r)
    assert len(settled) == 8
    assert {(s.body["usage"]["usage"]["input_tokens"], s.body["usage"]["usage"]["output_tokens"])
            for s in settled} == {(12, 5)}  # fmt: skip
    assert r.h.budget("org:org-1")["reserved"] == 0
    assert r.spent() == sum(s.body["usage"]["cost"] for s in settled)


def test_reasoning_and_cache_reported_by_provider_reach_the_client_unchanged() -> None:
    r, p = _rig()
    p.usage = {
        "prompt_tokens": 100, "completion_tokens": 20,
        "prompt_tokens_details": {"cached_tokens": 60},
        "completion_tokens_details": {"reasoning_tokens": 9},
    }  # fmt: skip
    resp = responses(r, "plain", text="hi").json()
    assert resp["usage"]["input_tokens_details"]["cached_tokens"] == 60
    assert resp["usage"]["output_tokens_details"]["reasoning_tokens"] == 9
    u = _settled(r)[0].body["usage"]["usage"]
    assert (u["cached_input_tokens"], u["reasoning_tokens"]) == (60, 9)


def test_unavailable_details_are_zero_only_at_the_responses_protocol_boundary() -> None:
    r, p = _rig()
    resp = responses(r, "plain", text="hi").json()
    assert resp["usage"]["input_tokens_details"]["cached_tokens"] == 0  # SDK requires the key
    ledger = _settled(r)[0].body["usage"]["usage"]
    assert ledger["basis"]["cached_input_tokens"] == "UNAVAILABLE"  # internally still unknown


def test_provider_failure_before_any_output_is_released_with_a_reason_and_charges_nothing() -> None:
    r, p = _rig()
    p.fail_all = True
    assert chat(r, "plain", text="hello").status_code >= 500
    assert not _settled(r) and r.spent() == 0 and r.h.budget("org:org-1")["reserved"] == 0
    (rel,) = _released(r)
    assert rel.body["details"]["release_reason"] == "PROVIDER_ERROR"


def test_stream_that_breaks_after_output_is_settled_as_an_estimate_with_its_error_code() -> None:
    r, p = _rig()
    p.chunks = [
        {"choices": [{"delta": {"content": "Hello "}}]},
        {"choices": [{"delta": {"content": "there my friend"}}]},
        {"choices": [], "usage": p.usage},
    ]
    p.fail_stream_after = 1
    chat(r, "plain", True, text="hello")
    (s,) = _settled(r)
    u = s.body["usage"]
    assert u["source"] in ("ESTIMATED", "PARTIAL") and u["cost_basis"] == "ESTIMATED"
    assert u["succeeded"] is False and u["error_code"] == "PROVIDER_STREAM_ERROR"
    assert r.spent() == u["cost"] and r.h.budget("org:org-1")["reserved"] == 0


def test_client_disconnect_is_settled_with_its_own_outcome() -> None:
    r, p = _rig()
    p.chunks = [{"choices": [{"delta": {"content": f"w{i} "}}]} for i in range(5)]
    p.close_after = 2  # the consumer going away closes the generator: GeneratorExit
    try:
        chat(r, "plain", True, text="hello")
    except BaseException:  # noqa: BLE001, S110 - the closed generator may surface to the client
        pass
    (s,) = _settled(r)
    u = s.body["usage"]
    assert u["succeeded"] is False and u["error_code"] == "CLIENT_DISCONNECTED"
    assert u["cost_basis"] == "ESTIMATED" and r.spent() == u["cost"] > 0
    assert r.h.budget("org:org-1")["reserved"] == 0


def test_output_blocked_call_is_settled_with_the_blocked_code() -> None:
    r, p = _rig()
    p.message = {"role": "assistant", "content": "key AKIAIOSFODNN7EXAMPLE here"}
    chat(r, "plain", text="hello")
    (s,) = _settled(r)  # the provider consumed tokens, so they are billed
    assert s.body["usage"]["error_code"] == "OUTPUT_BLOCKED"
    assert s.body["usage"]["usage"]["output_tokens"] == 5  # reported by the provider
    assert r.spent() == s.body["usage"]["cost"] and r.h.budget("org:org-1")["reserved"] == 0


def test_embeddings_are_charged_on_input_only() -> None:
    r, _ = _rig()
    r.c.post(
        "/v1/embeddings",
        headers=r.hdr("plain"),
        json={"model": "claude-sonnet", "input": ["a", "b"]},
    )
    (s,) = _settled(r)
    u = s.body["usage"]["usage"]
    assert u["output_tokens"] == 0 and u["basis"]["output_tokens"] == "NOT_APPLICABLE"


def test_tool_call_only_reply_output_is_not_zero_when_estimated() -> None:
    r, p = _rig()
    p.usage = None
    args = json.dumps({"city": "Paris" * 20})
    p.message = {
        "role": "assistant",
        "content": None,
        "tool_calls": [
            {"id": "c1", "type": "function", "function": {"name": "w", "arguments": args}}
        ],
    }
    chat(r, "plain", text="weather")
    assert _settled(r)[0].body["usage"]["usage"]["output_tokens"] > 0

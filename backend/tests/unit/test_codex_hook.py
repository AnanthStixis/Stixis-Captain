"""Codex desktop hook: prompt check (block, mask-means-block) and client-reported usage.

Only the gateway, Core and the in-memory ledger are involved. Checks that a prompt that needs
masking is blocked (Codex cannot rewrite it), that tokens are normalised the way every other
vendor's are, that a repeat is recorded once, that nothing leaks into governed totals, and
that the Usage page's vendor view shows the row with cost N/A."""

from __future__ import annotations

from typing import Any

from captain.api.admin_queries import coverage_from_entries, usage_from_entries
from captain.api.vendor_usage import vendor_usage_from_entries
from captain.core.identity.killswitch import KillScope
from tests.unit.test_engine import RedactPolicy
from tests.unit.test_gateway import gateway

USAGE = {
    "request_id": "req-1",
    "attempt_number": 1,
    "response_id": "resp_1",
    "session_id": "s1",
    "turn_id": "t1",
    "model": "gpt-6-luna",
    "status": "completed",
    "token_usage": {
        "input_tokens": 14446,
        "cached_input_tokens": 10496,
        "cache_write_input_tokens": 0,
        "output_tokens": 7,
        "reasoning_output_tokens": 0,
        "total_tokens": 14453,
    },
}


def check(tc: Any, hdr: dict[str, str], text: str = "hello") -> Any:
    return tc.post("/v1/hook/codex/check", headers=hdr, json={"text": text, "model": "m"})


def sealed(h: Any) -> list[Any]:
    h.core.m.ledger.write_pending()
    return list(h.built.infra.ledger_store.rows)


def test_a_work_prompt_is_allowed_and_a_stopped_channel_is_blocked() -> None:
    h, tc, hdr = gateway()
    ok = check(tc, hdr).json()
    assert ok["allowed"] is True and ok["decision"] == "ALLOW"
    h.core.kill(KillScope.CHANNEL, "HOOK", "stop", "admin")
    bad = check(tc, hdr).json()
    assert bad["allowed"] is False and bad["decision"] == "BLOCK" and bad["message"]


def test_a_prompt_that_needs_masking_is_blocked_not_forwarded() -> None:
    _h, tc, hdr = gateway(policy=RedactPolicy())  # policy says: mask personal data
    r = check(tc, hdr, "send it to jane.doe@example.com").json()
    assert r["allowed"] is False and r["decision"] == "BLOCK"
    assert "jane.doe@example.com" not in str(r)  # the text is never echoed back


def test_a_bad_key_is_refused() -> None:
    _h, tc, _hdr = gateway()
    r = check(tc, {"Authorization": "Bearer cpt_wrong"})
    assert r.status_code in (401, 403)


def test_usage_is_recorded_once_with_canonical_tokens_and_no_cost() -> None:
    h, tc, hdr = gateway()
    assert tc.post("/v1/hook/codex/usage", headers=hdr, json=USAGE).json() == {"recorded": True}
    tc.post("/v1/hook/codex/usage", headers=hdr, json=USAGE)  # a retry of the same request
    rows = [e for e in sealed(h) if e.event_type == "call.observed"]
    assert len(rows) == 1
    b = rows[0].body
    assert b["coverage"] == "OBSERVED" and b["channel"] == "HOOK"
    tok = b["usage"]["usage"]
    assert (tok["input_tokens"], tok["output_tokens"], tok["cached_input_tokens"]) == (
        14446, 7, 10496,
    )  # fmt: skip
    assert tok["input_tokens"] + tok["output_tokens"] == 14453
    assert b["usage"]["cost_basis"] == "UNAVAILABLE"  # Codex gives no cost: never invented


def test_each_attempt_and_request_counts_separately() -> None:
    h, tc, hdr = gateway()
    tc.post("/v1/hook/codex/usage", headers=hdr, json=USAGE)
    tc.post("/v1/hook/codex/usage", headers=hdr, json={**USAGE, "request_id": "req-2"})
    tc.post("/v1/hook/codex/usage", headers=hdr, json={**USAGE, "attempt_number": 2})
    assert len([e for e in sealed(h) if e.event_type == "call.observed"]) == 3


def test_a_malformed_report_is_refused() -> None:
    _h, tc, hdr = gateway()
    bad = {**USAGE, "token_usage": {"input_tokens": -1, "output_tokens": 1}}
    assert tc.post("/v1/hook/codex/usage", headers=hdr, json=bad).status_code == 422
    extra = {**USAGE, "cost": 5}
    assert tc.post("/v1/hook/codex/usage", headers=hdr, json=extra).status_code == 422


def test_hook_usage_never_enters_governed_totals_or_call_counts() -> None:
    h, tc, hdr = gateway()
    tc.post("/v1/hook/codex/usage", headers=hdr, json=USAGE)
    entries = sealed(h)
    assert usage_from_entries(entries, "principal") == []
    assert coverage_from_entries(entries, {"call.observed"}, set()) == []


def test_the_usage_page_vendor_view_shows_it_per_person_with_cost_na() -> None:
    h, tc, hdr = gateway()
    tc.post("/v1/hook/codex/usage", headers=hdr, json=USAGE)
    tc.post("/v1/hook/codex/usage", headers=hdr, json={**USAGE, "request_id": "req-2"})
    data = vendor_usage_from_entries(sealed(h), 30, "all", "employee")
    (item,) = data["items"]
    assert item["provider"] == "Codex Desktop (client-reported)"
    assert item["model"] == "gpt-6-luna"
    assert item["input_tokens"] == 2 * (14446 - 10496) and item["cache_read_tokens"] == 2 * 10496
    assert item["output_tokens"] == 14 and item["total_tokens"] == 2 * 14453
    assert item["cost_micros"] is None  # N/A, not zero


# ------------------------------------------------ evidence is OBSERVED, routed installs verified


def test_a_hook_checked_prompt_is_recorded_as_observed_not_governed() -> None:
    h, tc, hdr = gateway()
    assert check(tc, hdr).json()["allowed"] is True
    rows = [
        e for e in sealed(h) if (e.body.get("details") or {}).get("enforcement") == "prompt_check"
    ]
    assert rows, "the hook decision must be on the ledger"
    assert {e.body["coverage"] for e in rows} == {"OBSERVED"}
    assert all(e.body["details"]["routed_via_captain"] is False for e in rows)
    # and it is STILL enforced: a stopped channel blocks (coverage on the event is only a label)
    h.core.kill(KillScope.CHANNEL, "HOOK", "stop", "admin")
    assert check(tc, hdr).json()["allowed"] is False


def test_a_routed_check_sends_no_text_and_inspects_nothing_twice() -> None:
    h, tc, hdr = gateway()
    r = tc.post("/v1/hook/codex/check", headers=hdr, json={"routed": True, "model": "m"})
    assert r.status_code == 200 and r.json()["allowed"] is True
    assert not [e for e in sealed(h) if (e.body.get("details") or {}).get("enforcement")]


def test_a_text_check_without_text_is_still_refused() -> None:
    _h, tc, hdr = gateway()
    assert tc.post("/v1/hook/codex/check", headers=hdr, json={"model": "m"}).status_code == 422


def test_a_response_the_gateway_did_not_serve_is_detected_and_pauses_prompts() -> None:
    h, tc, hdr = gateway()
    r = tc.post("/v1/hook/codex/routed", headers=hdr, json={"response_id": "resp_direct"})
    assert r.json() == {"routed": False}
    alerts = [e for e in sealed(h) if e.event_type == "alert.raised"]
    assert alerts and alerts[-1].body["coverage"] == "BYPASS_DETECTED"
    nxt = tc.post("/v1/hook/codex/check", headers=hdr, json={"routed": True}).json()
    assert nxt["allowed"] is False and nxt["reason_code"] == "ROUTING_BYPASS_DETECTED"

"""ADR-016: the text of a request is kept, masked and encrypted, for a short time."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from captain.core.decision_api import BudgetExceededError
from captain.core.models import ContentRef, CostEstimate, GovernanceRequest, RiskTier
from captain.core.rejected import InMemoryRejectedStore, RejectedLog
from captain.core.secrets_store import LocalKeyWrapper
from tests.harness.adapters import CaptainCoreHarness
from tests.unit.test_engine import call, setup

SECRET = "sk-proj-abcdefghijklmnopqrstuvwxyz0123456789ABCD"  # noqa: S105 - a made-up key


def harness(
    days: int = 30,
) -> tuple[CaptainCoreHarness, Any, InMemoryRejectedStore, list[datetime]]:
    h, ctx = setup(RiskTier.TIER_3)
    store, now = InMemoryRejectedStore(), [datetime(2026, 12, 1, tzinfo=UTC)]
    m = h.built.core.m
    m.rejected = RejectedLog(
        store, LocalKeyWrapper(bytes(range(32))), m.guardrails, days, lambda: now[0]
    )
    return h, ctx, store, now


def request(ctx: Any, text: str, model: str = "not-approved") -> GovernanceRequest:
    return call(ctx, model=model).model_copy(update={"contents": (
        ContentRef(text="You are helpful.", role="system"),
        ContentRef(text="an earlier message", role="user"),
        ContentRef(text=text, role="user"),
    )})  # fmt: skip


def test_a_refused_request_keeps_the_latest_message_masked_and_encrypted() -> None:
    h, ctx, store, _ = harness()
    req = request(ctx, f"Use {SECRET} and mail ravi@example.com")
    d = h.built.core.decide(req)
    assert not d.permits_execution
    row = store.rows[str(req.request_id)]
    assert b"mail" not in row.ciphertext  # encrypted
    log = h.built.core.m.rejected
    assert log is not None
    kept = log.read(str(req.request_id))
    assert kept is not None
    assert SECRET not in kept["text"] and "ravi@example.com" not in kept["text"]
    assert kept["text"].startswith("Use <") and "earlier" not in kept["text"]
    assert "helpful" not in kept["text"]


def test_an_allowed_request_is_kept_too_but_never_the_answer() -> None:
    h, ctx, store, _ = harness()
    req = request(ctx, f"hello {SECRET}", model="claude-sonnet")
    assert h.built.core.decide(req).permits_execution
    log = h.built.core.m.rejected
    assert log is not None
    kept = log.read(str(req.request_id))
    assert kept is not None and kept["text"].startswith("hello <") and SECRET not in kept["text"]


def test_capture_in_the_background_does_not_hold_up_the_call() -> None:
    h, ctx, store, now = harness()
    m = h.built.core.m
    m.rejected = RejectedLog(store, LocalKeyWrapper(bytes(range(32))), m.guardrails, 30,
                             lambda: now[0], background=True)  # fmt: skip
    req = request(ctx, "hello", model="claude-sonnet")
    assert h.built.core.decide(req).permits_execution
    import time

    for _ in range(100):
        if str(req.request_id) in store.rows:
            break
        time.sleep(0.05)
    assert str(req.request_id) in store.rows


def test_kept_text_expires_and_is_forgotten_with_the_person() -> None:
    h, ctx, store, now = harness(days=30)
    log = h.built.core.m.rejected
    assert log is not None
    first = request(ctx, "one")
    h.built.core.decide(first)
    now[0] += timedelta(days=31)
    assert log.read(str(first.request_id)) is None and store.rows == {}
    second = request(ctx, "two")
    h.built.core.decide(second)
    assert log.forget(second.context.principal.id) == 1 and store.rows == {}


def test_a_budget_refusal_keeps_the_text_too() -> None:
    h, ctx, store, _ = harness()
    h.set_budget("org:org-1", 1)
    d = h.built.core.decide(request(ctx, "too dear", model="claude-sonnet"))
    assert d.permits_execution and str(d.request_id) in store.rows
    with pytest.raises(BudgetExceededError):
        big = CostEstimate(amount=100, input_tokens=1, max_output_tokens=1, price_version="1")
        h.built.core.reserve(d, big)
    assert str(d.request_id) in store.rows


def test_settings_file_secrets_are_masked_in_the_stored_text() -> None:
    from captain.core.rejected import scrub_secrets

    text = (
        "CAPTAIN_DEV_ADMIN_TOKEN=Zq3xT9vB2mK7pL4nR8wY1cD6fH0jS5uA-eG_iO2kQXz\n"
        "CAPTAIN_SECRETS_KEY=hex:" + "ab12cd34" * 8 + "\n"
        'api_key: "abcdef123456"\n'
        "CAPTAIN_PROVIDER_KEY_OPENAI=ask-proj-" + "Ab1Cd2Ef3Gh4Ij5Kl6Mn7Op8Qr9St0Uv1" * 2 + "\n"
        "bare token Zq3xT9vB2mK7pL4nR8wY1cD6fH0jS5uA-eG_iO2kQXz here\n"
        "CAPTAIN_OPA_URL=http://127.0.0.1:8181\n"
    )
    out = scrub_secrets(text)
    for leaked in ("Zq3xT9", "ab12cd34", "abcdef123456", "Ab1Cd2Ef3"):
        assert leaked not in out
    assert "CAPTAIN_DEV_ADMIN_TOKEN=<SECRET>" in out
    assert "CAPTAIN_OPA_URL=http://127.0.0.1:8181" in out  # not a secret: kept


def test_a_coding_tool_keeps_only_the_question_not_the_attached_files() -> None:
    h, ctx, _, _ = harness()
    attached = "<attachments>CAPTAIN_PEPPER=" + "f1d8" * 16 + " quarterly figures</attachments>"
    text = f"{attached}\n<userRequest>\nsay hello\n</userRequest>"
    req = request(ctx, text, model="claude-sonnet")
    assert h.built.core.decide(req).permits_execution
    log = h.built.core.m.rejected
    assert log is not None
    kept = log.read(str(req.request_id))
    assert kept is not None
    assert kept["text"].startswith("say hello")
    assert "quarterly" not in kept["text"] and "f1d8f1d8" not in kept["text"]
    assert "not kept" in kept["text"]


def test_how_long_text_is_kept_follows_the_risk_level_and_zero_keeps_none() -> None:
    h, ctx, store, now = harness()
    log = h.built.core.m.rejected
    assert log is not None
    log.tier_days = {"TIER_3": 90}  # the harness's AI use is Tier 3
    req = request(ctx, "hello there", model="claude-sonnet")
    h.built.core.decide(req)
    row = store.rows[str(req.request_id)]
    assert row.expires_at == row.at + timedelta(days=90)
    assert log.read(str(req.request_id))["expires_at"] == row.expires_at.isoformat()  # type: ignore[index]
    now[0] += timedelta(days=60)  # past the default 30 days, inside this level's 90
    assert log.purge() == 0 and str(req.request_id) in store.rows
    now[0] += timedelta(days=31)
    assert log.purge() == 1 and not store.rows
    # 0 days for the level: nothing at all is kept (metadata only)
    log.tier_days = {"TIER_3": 0}
    req2 = request(ctx, "another", model="claude-sonnet")
    h.built.core.decide(req2)
    assert not store.rows and log.read(str(req2.request_id)) is None


def test_a_row_from_before_per_level_expiry_follows_the_default() -> None:
    from dataclasses import replace

    h, ctx, store, now = harness()
    log = h.built.core.m.rejected
    assert log is not None
    req = request(ctx, "old row", model="claude-sonnet")
    h.built.core.decide(req)
    store.rows[str(req.request_id)] = replace(store.rows[str(req.request_id)], expires_at=None)
    now[0] += timedelta(days=31)
    assert log.purge() == 1


def test_the_setting_is_read_strictly() -> None:
    from captain.config import parse_tier_days

    assert parse_tier_days(None) == {} and parse_tier_days(" ") == {}
    assert parse_tier_days('{"TIER_1": 90, "TIER_4": 0}') == {"TIER_1": 90, "TIER_4": 0}
    for bad in (
        "nope",
        '{"TIER_9": 5}',
        '{"TIER_1": -1}',
        '{"TIER_1": 999}',
        '{"TIER_1": "7"}',
        "[1]",
    ):
        with pytest.raises(ValueError):
            parse_tier_days(bad)

"""One purpose layer for every channel: the check lives in Core and policy data says where it
applies. Real OPA (skipped if absent), the real API gateway, nothing faked but the provider.

Every channel is listed as shipped. Here the list is narrowed or widened by
changing policy data alone, which is the point: no per-channel code in Core or in policy.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from captain.core.models import RiskTier
from captain.core.policy.opa import OpaPolicyEngine
from captain.core.purpose import RulesPurposeClassifier
from tests.unit.test_gateway import chat, gateway
from tests.unit.test_purpose_check import enforcing_policies, serve_opa

EVERYONE = ["USER", "APPLICATION", "SERVICE_ACCOUNT", "AGENT"]
WORK = "Fix this SQL migration error in our backend"
PERSONAL = "Write a birthday message for my girlfriend"
VAGUE = "Summarize this text for me"


@pytest.fixture(scope="module")
def opa_api_on(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    """Enforced, and the API channel listed for applications (the gateway's caller kind)."""
    p = enforcing_policies(
        tmp_path_factory.mktemp("api_on"), {"BROWSER": EVERYONE, "API": ["APPLICATION"]}
    )
    yield from serve_opa(p)


@pytest.fixture(scope="module")
def opa_api_users_only(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    """Enforced, and the API channel listed for people only."""
    p = enforcing_policies(
        tmp_path_factory.mktemp("api_users"), {"BROWSER": EVERYONE, "API": ["USER"]}
    )
    yield from serve_opa(p)


@pytest.fixture(scope="module")
def opa_browser_only(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    """Enforced, with only the browser listed (a deployment that has not switched other
    channels on). The shipped list covers every channel."""
    yield from serve_opa(
        enforcing_policies(tmp_path_factory.mktemp("browser_only"), {"BROWSER": EVERYONE})
    )


def api(opa_url: str) -> tuple[TestClient, dict[str, str]]:
    policy = OpaPolicyEngine(opa_url, timeout_s=2.0)
    h, client, hdr = gateway(RiskTier.TIER_3, policy=policy)
    h.core.m.purpose = RulesPurposeClassifier()
    return client, hdr


def code(r: Any) -> str:
    return str(r.json()["error"]["code"])


def test_a_personal_prompt_through_the_api_gateway_is_blocked_when_the_channel_is_on(
    opa_api_on: str,
) -> None:
    c, hdr = api(opa_api_on)
    r = chat(c, hdr, text=PERSONAL)
    assert (r.status_code, code(r)) == (403, "PURPOSE_PERSONAL_USE")


def test_work_goes_through_the_api_gateway(opa_api_on: str) -> None:
    c, hdr = api(opa_api_on)
    assert chat(c, hdr, text=WORK).status_code == 200


def test_an_unclear_prompt_follows_the_tier_setting(opa_api_on: str) -> None:
    # Tier 3 lets an unclear prompt through (and records it); Tier 2 blocks it. Policy data.
    c, hdr = api(opa_api_on)
    assert chat(c, hdr, text=VAGUE).status_code == 200
    policy = OpaPolicyEngine(opa_api_on, timeout_s=2.0)
    h2, c2, hdr2 = gateway(RiskTier.TIER_2, policy=policy)
    h2.core.m.purpose = RulesPurposeClassifier()
    r = chat(c2, hdr2, text=VAGUE)
    assert (r.status_code, code(r)) == (403, "PURPOSE_UNCLEAR")


def test_only_the_newest_user_message_is_the_prompt(opa_api_on: str) -> None:
    c, hdr = api(opa_api_on)
    earlier_personal = [
        {"role": "user", "content": PERSONAL},
        {"role": "assistant", "content": "Sure."},
        {"role": "user", "content": WORK},
    ]
    system_first = [
        {"role": "system", "content": "You are a friendly assistant for birthdays and family."},
        {"role": "user", "content": WORK},
    ]
    for messages in (earlier_personal, system_first):
        r = c.post(
            "/v1/chat/completions",
            headers=hdr,
            json={"model": "claude-sonnet", "messages": messages, "max_tokens": 50},
        )
        assert r.status_code == 200, r.text


def test_a_channel_that_is_not_listed_is_not_checked(opa_browser_only: str) -> None:
    c, hdr = api(opa_browser_only)
    assert chat(c, hdr, text=PERSONAL).status_code == 200


def test_only_the_listed_kinds_of_caller_are_checked(opa_api_users_only: str) -> None:
    # the gateway test key is an APPLICATION; the channel is listed for USER only
    c, hdr = api(opa_api_users_only)
    assert chat(c, hdr, text=PERSONAL).status_code == 200


def test_without_a_classifier_the_gateway_is_untouched(opa_api_on: str) -> None:
    policy = OpaPolicyEngine(opa_api_on, timeout_s=2.0)
    _, c, hdr = gateway(RiskTier.TIER_3, policy=policy)  # no classifier configured
    assert chat(c, hdr, text=PERSONAL).status_code == 200

# ---- the same prompt, the same verdict, whichever entry point carries it
PARITY_PROMPTS = [WORK, PERSONAL, VAGUE]


def test_every_entry_point_reaches_the_same_verdict_for_the_same_prompt(opa_api_on: str) -> None:
    """Core's own endpoint (SDK / IDE-via-endpoint), the API gateway and the browser check all
    reach the same purpose label, confidence and allow/block decision, because the check lives
    in Core and nothing per-adapter changes it."""
    from captain.api.core_http import create_app
    from captain.core.guardrails.service import GuardrailService
    from captain.core.models import AutonomyLevel, PrincipalType
    from tests.conftest import make_context
    from tests.unit.test_engine import Guard
    from tests.unit.test_purpose_check import PURPOSE, browser

    policy = OpaPolicyEngine(opa_api_on, timeout_s=2.0)
    for tier in (RiskTier.TIER_2, RiskTier.TIER_3):
        # 1. the API gateway
        h, gw, hdr = gateway(tier, policy=policy)
        h.core.m.purpose = RulesPurposeClassifier()
        # 2. Core's own HTTP endpoint, on the API channel, on the same kind of caller
        h2, _, _ = gateway(tier, policy=policy)
        h2.core.m.purpose = RulesPurposeClassifier()
        ctx = make_context("sdk", tier, AutonomyLevel.A2, PrincipalType.APPLICATION)
        ctx = ctx.model_copy(
            update={"register_entry": ctx.register_entry.model_copy(update={"purpose": PURPOSE})}
        )
        h2.register_key("sdk", ctx)
        h2.core.m.guardrails = GuardrailService(Guard())
        core_http = TestClient(create_app(h2.core))
        # 3. the browser check
        _, check = browser(opa_api_on, tier=tier)
        for text in PARITY_PROMPTS:
            g = chat(gw, hdr, text=text)
            gw_blocked = g.status_code == 403
            c = core_http.post(
                "/core/v1/decide",
                headers={"Authorization": f"Bearer {h2._keys['sdk']}"},  # noqa: SLF001
                json={
                    "channel": "API", "action": "MODEL_CALL", "model": "claude-sonnet",
                    "contents": [{"text": text, "is_prompt": True}],
                },
            ).json()  # fmt: skip
            b = check(text)
            assert c["purpose"]["prompt"]["label"] == b["purpose"]["label"], (tier, text)
            assert c["purpose"]["prompt"]["confidence"] == b["purpose"]["confidence"], (tier, text)
            assert (c["decision"] == "BLOCK") == gw_blocked == (not b["allowed"]), (tier, text)


def test_a_tool_call_carries_no_prompt_so_it_is_never_purpose_checked(opa_api_on: str) -> None:
    """MCP tool arguments are not the person's prompt: the check does not run on them."""
    from captain.core.models import (
        ActionType,
        AutonomyLevel,
        Channel,
        ContentRef,
        GovernanceRequest,
        PrincipalType,
    )
    from tests.conftest import make_context

    policy = OpaPolicyEngine(opa_api_on, timeout_s=2.0)
    h, _, _ = gateway(RiskTier.TIER_2, policy=policy)
    h.core.m.purpose = RulesPurposeClassifier()
    ctx = make_context("mcp", RiskTier.TIER_2, AutonomyLevel.A2, PrincipalType.APPLICATION)
    req = GovernanceRequest(
        trace_id="mcp-1", context=ctx, channel=Channel.MCP, action=ActionType.TOOL_CALL,
        tool="search", contents=(ContentRef(text=PERSONAL),),
    )  # fmt: skip
    assert h.core.decide(req).purpose is None

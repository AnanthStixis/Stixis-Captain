"""Purpose governance end to end: browser extension request -> gateway -> Core -> REAL OPA
(local binary; skipped if absent) -> answer. Nothing but the policy is faked.

Run: opa on PATH, or CAPTAIN_OPA_BIN, or <repo>/tools/opa/opa.exe.
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from captain.core.guardrails.service import GuardrailService
from captain.core.models import AutonomyLevel, PrincipalType, PurposeAssessment, RiskTier
from captain.core.policy.opa import OpaPolicyEngine
from captain.core.purpose import PurposeInput, RulesPurposeClassifier
from captain.devprovider import mock_transport
from captain.integrations.api_gateway.app import create_gateway_app
from captain.integrations.api_gateway.provider import OpenAICompatibleClient
from tests.conftest import make_context
from tests.harness.adapters import CaptainCoreHarness
from tests.unit.test_engine import Guard
from tests.unit.test_gateway import FixedSecrets

REPO = Path(__file__).resolve().parents[3]
PURPOSE = "Engineering assistant for Stixis product development"


def _opa_bin() -> str | None:
    cand = os.environ.get("CAPTAIN_OPA_BIN") or str(REPO / "tools" / "opa" / "opa.exe")
    return cand if Path(cand).exists() else shutil.which("opa")


def enforcing_policies(
    dest: Path, applies_to: dict[str, list[str]] | None = None, mode: str = "enforce"
) -> Path:
    """A copy of the shipped policies with the purpose check switched to `mode` (default
    enforce). The shipped mode is "log"; enforcement is exercised here without changing what
    ships. `applies_to` overrides which channels and kinds of caller the check covers.

    The copy also switches off the shared personal-use and non-technical checks. They decide
    the same traffic first and would hide the purpose rules, so this isolates the feature under
    test. The shipped data.json is not touched."""
    shutil.copytree(REPO / "policies", dest, dirs_exist_ok=True)
    f = dest / "captain" / "data.json"
    data = json.loads(f.read_text(encoding="utf-8"))
    for tier, t in data["tiers"].items():
        if tier != "TIER_4" and "purpose" in t:
            t["purpose"]["mode"] = mode
            t["personal_use"] = "log"
            t["non_technical"] = "log"
            if applies_to is not None:
                t["purpose"]["applies_to"] = applies_to
    f.write_text(json.dumps(data), encoding="utf-8")
    return dest


def serve_opa(policies: Path) -> Iterator[str]:
    binary = _opa_bin()
    if not binary:
        pytest.skip("OPA binary not found")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = int(s.getsockname()[1])
    proc = subprocess.Popen(  # noqa: S603 - fixed args, local verified binary
        # Relative path on purpose: OPA reads "C:\..." as "<prefix>:<path>" on Windows.
        [binary, "run", "--server", f"--addr=127.0.0.1:{port}", "--log-level=error", policies.name],
        cwd=policies.parent, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )  # fmt: skip
    url = f"http://127.0.0.1:{port}"
    deadline = time.monotonic() + 15
    while True:
        try:
            if httpx.get(f"{url}/health?bundles", timeout=0.5).status_code == 200:
                break
        except httpx.HTTPError:
            pass
        if time.monotonic() > deadline:
            proc.kill()
            pytest.fail("OPA did not start")
        time.sleep(0.1)
    yield url
    proc.kill()


@pytest.fixture(scope="module")
def opa_url(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    """OPA with purpose ENFORCED (a temporary copy of the shipped policies)."""
    yield from serve_opa(enforcing_policies(tmp_path_factory.mktemp("policies")))


@pytest.fixture(scope="module")
def opa_log_url(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    """OPA with purpose in log mode, as shipped (the shared personal-use and non-technical
    checks are off in this copy, so only the purpose rules are under test)."""
    yield from serve_opa(enforcing_policies(tmp_path_factory.mktemp("policies_log"), mode="log"))


def browser(opa_url: str, tier: RiskTier = RiskTier.TIER_3, classifier: Any = "rules"):  # type: ignore[no-untyped-def]
    h = CaptainCoreHarness()
    m = h.core.m
    m.policy = OpaPolicyEngine(opa_url, timeout_s=2.0)
    m.purpose = RulesPurposeClassifier() if classifier == "rules" else classifier
    m.guardrails = GuardrailService(Guard())  # Tier 1-2 fail closed without a guard model
    ctx = make_context("browser", tier, AutonomyLevel.A1, PrincipalType.APPLICATION)
    ctx = ctx.model_copy(
        update={"register_entry": ctx.register_entry.model_copy(update={"purpose": PURPOSE})}
    )
    h.register_key("k", ctx)
    app = create_gateway_app(
        h.core, OpenAICompatibleClient(FixedSecrets(), transport=mock_transport())
    )
    tc = TestClient(app)
    hdr = {"Authorization": f"Bearer {h._keys['k']}"}  # noqa: SLF001

    def check(text: str, **extra: Any) -> dict[str, Any]:
        r = tc.post(
            "/v1/browser/check", headers=hdr, json={"site": "chatgpt.com", "text": text, **extra}
        )
        assert r.status_code == 200, r.text
        return r.json()  # type: ignore[no-any-return]

    return h, check


WORK = "Fix this SQL migration error in our backend"
PERSONAL = "Plan my birthday party"
VAGUE = "Summarize this text for me"
UNCLEAR = "PURPOSE_UNCLEAR"  # not clearly work, on a tier whose policy data says block


def test_work_is_allowed_with_a_score_and_reasons(opa_url: str) -> None:
    _, check = browser(opa_url)
    a = check(WORK)
    assert (a["decision"], a["allowed"], a["reason_code"]) == ("ALLOW", True, "ALLOWED")
    assert a["purpose"]["label"] == "WORK" and a["purpose"]["confidence"] >= 0.7
    assert "WORK:ENGINEERING" in a["purpose"]["signals"]
    assert "review" not in a


def test_personal_is_blocked(opa_url: str) -> None:
    _, check = browser(opa_url)
    a = check(PERSONAL)
    assert (a["decision"], a["allowed"], a["reason_code"]) == (
        "BLOCK", False, "PURPOSE_PERSONAL_USE",
    )  # fmt: skip
    assert a["purpose"]["label"] == "PERSONAL"


def test_unclear_is_blocked_on_tier_2_because_policy_data_says_so(opa_url: str) -> None:
    _, check = browser(opa_url, tier=RiskTier.TIER_2)
    a = check(VAGUE)
    assert (a["decision"], a["allowed"], a["reason_code"]) == ("BLOCK", False, UNCLEAR)


def test_unclear_is_allowed_and_recorded_on_tier_3_because_policy_data_says_so(
    opa_url: str,
) -> None:
    h, check = browser(opa_url, tier=RiskTier.TIER_3)
    a = check(VAGUE)
    assert (a["decision"], a["allowed"]) == ("ALLOW", True)
    assert a["purpose"]["label"] == "UNCLEAR"
    assert "purpose_label" in _ledger(h)


def test_the_unclear_setting_is_policy_data_not_code(tmp_path: Path) -> None:
    """Flip Tier 3 to "block" in data.json alone: same code, different outcome."""
    dest = enforcing_policies(tmp_path / "p")
    f = dest / "captain" / "data.json"
    data = json.loads(f.read_text(encoding="utf-8"))
    data["tiers"]["TIER_3"]["purpose"]["unclear"] = "block"
    f.write_text(json.dumps(data), encoding="utf-8")
    url = next(serve_opa(dest))
    _, check = browser(url, tier=RiskTier.TIER_3)
    assert check(VAGUE)["reason_code"] == UNCLEAR


def test_no_justification_field_exists_any_more(opa_url: str) -> None:
    _, check = browser(opa_url)
    with pytest.raises(AssertionError):  # 422: unknown field
        check(VAGUE, justification="it is for work")


def test_secrets_are_still_caught_before_the_purpose_check(opa_url: str) -> None:
    _, check = browser(opa_url, tier=RiskTier.TIER_2)
    a = check("Fix this SQL error, key AKIAABCDEFGHIJKLMNOP")
    assert a["allowed"] is False and a["reason_code"] != "PURPOSE_UNCLEAR"


def test_work_with_personal_data_is_still_masked(opa_url: str) -> None:
    _, check = browser(opa_url)
    a = check("Fix this SQL migration error, contact test.person@example.com")
    assert (
        a["decision"] == "ALLOW_WITH_REDACTION"
        and "test.person@example.com" not in a["masked_text"]
    )


def test_with_no_classifier_the_browser_check_behaves_as_before(opa_url: str) -> None:
    _, check = browser(opa_url, classifier=None)
    a = check(VAGUE)
    assert (a["decision"], a["allowed"], a["purpose"]) == ("ALLOW", True, None)


class Broken:
    name, version = "broken", "b-0"

    def classify(self, item: PurposeInput) -> PurposeAssessment:
        raise RuntimeError("model down")


def test_a_broken_classifier_never_becomes_an_allow_on_tier_2(opa_url: str) -> None:
    h, check = browser(opa_url, tier=RiskTier.TIER_2, classifier=Broken())
    a = check(WORK)
    assert (a["reason_code"], a["allowed"]) == (UNCLEAR, False)
    assert a["purpose"]["signals"] == ["CLASSIFIER_ERROR"] and a["purpose"]["confidence"] == 0.0
    assert "CLASSIFIER_ERROR" in _ledger(h)


def test_a_broken_classifier_on_tier_3_lets_it_through_and_records_it(opa_url: str) -> None:
    h, check = browser(opa_url, tier=RiskTier.TIER_3, classifier=Broken())
    a = check(WORK)
    assert a["allowed"] is True and a["purpose"]["signals"] == ["CLASSIFIER_ERROR"]
    assert "CLASSIFIER_ERROR" in _ledger(h)


def test_a_swapped_in_classifier_changes_nothing_else(opa_url: str) -> None:
    """The plug-in point: any object with classify() works, and the policy and the endpoint
    stay exactly as they are."""

    class AlwaysWork:
        name, version = "stub-model", "m-1"

        def classify(self, item: PurposeInput) -> PurposeAssessment:
            return PurposeAssessment(label="WORK", confidence=0.99, signals=("MODEL:WORK",),  # type: ignore[arg-type]
                                     classifier=self.name, version=self.version)  # fmt: skip

    _, check = browser(opa_url, classifier=AlwaysWork())
    a = check(PERSONAL)
    assert a["decision"] == "ALLOW" and a["purpose"]["classifier"] == "m-1"


def _ledger(h: Any) -> str:
    return json.dumps(
        [b for (_p, _t, b) in h.built.infra.ledger_store.outbox.values()], default=str
    )


def test_evidence_records_the_verdict_but_never_the_text(opa_url: str) -> None:
    h, check = browser(opa_url, tier=RiskTier.TIER_2)
    check(VAGUE)
    check(PERSONAL)
    dump = _ledger(h)
    assert "purpose_label" in dump and "PURPOSE_UNCLEAR" in dump and "PURPOSE_PERSONAL_USE" in dump
    assert VAGUE not in dump and PERSONAL not in dump


def test_a_prompt_with_no_content_is_recorded_as_not_assessed(opa_url: str) -> None:
    """A channel that carries only a hash has nothing to judge. The decision is unchanged, and
    the evidence says the purpose check did not run, so it is never read as "checked"."""
    from captain.core.models import (
        ActionType,
        Channel,
        ContentRef,
        GovernanceRequest,
    )  # fmt: skip

    h, _ = browser(opa_url, tier=RiskTier.TIER_2)
    key_ctx = make_context("browser", RiskTier.TIER_2, AutonomyLevel.A1, PrincipalType.APPLICATION)
    req = GovernanceRequest(
        trace_id="np-1", context=key_ctx, channel=Channel.BROWSER, action=ActionType.WEB_SUBMIT,
        contents=(ContentRef(content_hmac="a" * 64, is_prompt=True),),
    )  # fmt: skip
    d = h.core.decide(req)
    assert d.purpose is None and d.permits_execution
    assert '"purpose_assessed": false' in _ledger(h)


# ---- log mode: what ships. Judged and recorded, never binding.
def test_log_mode_changes_no_decision_but_records_what_enforcement_would_do(
    opa_log_url: str,
) -> None:
    _, check = browser(opa_log_url, tier=RiskTier.TIER_2)
    work, vague, personal = check(WORK), check(VAGUE), check(PERSONAL)
    assert [a["decision"] for a in (work, vague, personal)] == ["ALLOW", "ALLOW", "ALLOW"]
    assert [a["purpose"]["would_decide"] for a in (work, vague, personal)] == [
        "ALLOW", "BLOCK", "BLOCK",
    ]  # fmt: skip
    assert all(a["purpose"]["mode"] == "log" for a in (work, vague, personal))


def test_log_mode_records_the_shadow_verdict_in_the_ledger(opa_log_url: str) -> None:
    h, check = browser(opa_log_url)
    check(PERSONAL)
    dump = _ledger(h)
    assert "purpose_would_decide" in dump and "BLOCK" in dump and PERSONAL not in dump


def test_the_response_contract_does_not_depend_on_which_classifier_ran(opa_url: str) -> None:
    """The browser extension and the policy see the same shape from any classifier."""

    class Stub:
        name, version = "stub-model", "m-1"

        def classify(self, item: PurposeInput) -> PurposeAssessment:
            return PurposeAssessment(label="UNCLEAR", confidence=0.4, signals=("MODEL:LOW",),  # type: ignore[arg-type]
                                     classifier=self.name, version=self.version)  # fmt: skip

    rules = browser(opa_url)[1](VAGUE)
    stub = browser(opa_url, classifier=Stub())[1](VAGUE)
    assert set(rules) == set(stub) and set(rules["purpose"]) == set(stub["purpose"])

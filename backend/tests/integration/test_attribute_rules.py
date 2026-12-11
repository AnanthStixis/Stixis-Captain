"""Attribute rules (ADR-011) with a real local OPA binary: the input Python builds, the rule
in the bundle data and the result Python reads must agree. No PostgreSQL needed."""

from __future__ import annotations

import json
import shutil
import subprocess
import time
from collections.abc import Iterator

import httpx
import pytest

from captain.core.models import (
    ActionType,
    AutonomyLevel,
    Channel,
    CoverageClass,
    DecisionType,
    GovernanceRequest,
    PrincipalType,
    ReasonCode,
    ResolvedContext,
    RiskTier,
)
from captain.core.policy.opa import OpaPolicyEngine, build_input
from tests.conftest import make_context
from tests.integration.test_core_real import REPO, _free_port, _opa_bin

pytestmark = pytest.mark.integration

RULES = [
    {
        "id": "hr-no-restricted-data",
        "effect": "block",
        "message": "AI systems with restricted data are not open to HR.",
        "when": [
            {"attr": "principal.department", "any_of": ["HR"]},
            {"attr": "register.data_classification", "any_of": ["restricted"]},
        ],
    },
    {
        "id": "contractor-tool-approval",
        "effect": "require_approval",
        "message": "Contractors need approval before an agent acts for them.",
        "when": [{"attr": "principal.employment", "any_of": ["contractor"]}],
    },
]


@pytest.fixture(scope="module")
def opa(tmp_path_factory: pytest.TempPathFactory) -> Iterator[OpaPolicyEngine]:
    binary = _opa_bin()
    if not binary:
        pytest.skip("OPA binary not found")
    root = tmp_path_factory.mktemp("rules")
    shutil.copytree(REPO / "policies", root / "policies")
    data = root / "policies" / "captain" / "data.json"
    doc = json.loads(data.read_text("utf-8"))
    data.write_text(json.dumps({**doc, "attribute_rules": RULES}), "utf-8")
    port = _free_port()
    proc = subprocess.Popen(  # noqa: S603 — fixed args, local verified binary
        [binary, "run", "--server", f"--addr=127.0.0.1:{port}", "--log-level=error", "policies"],
        cwd=root,  # relative path: OPA reads "C:\..." as "<prefix>:<path>" on Windows
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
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
    yield OpaPolicyEngine(url, timeout_s=2.0)
    proc.terminate()
    proc.wait(timeout=10)


def _ctx(person: dict[str, str], system: dict[str, str]) -> ResolvedContext:
    c = make_context("ana", RiskTier.TIER_3, AutonomyLevel.A1, PrincipalType.USER)
    return c.model_copy(
        update={
            "principal": c.principal.model_copy(update={"attributes": person}),
            "register_entry": c.register_entry.model_copy(update={"attributes": system}),
        }
    )


def _ask(opa: OpaPolicyEngine, ctx: ResolvedContext, tool: bool = False):  # type: ignore[no-untyped-def]
    req = GovernanceRequest(
        trace_id="t-attr",
        context=ctx,
        channel=Channel.MCP if tool else Channel.API,
        action=ActionType.TOOL_CALL if tool else ActionType.MODEL_CALL,
        coverage=CoverageClass.GOVERNED,
        model=None if tool else "claude-sonnet",
        tool="jira.create_issue" if tool else None,
        contents=(),
    )
    return opa.evaluate(build_input(req, ()))


def test_a_matching_rule_blocks_with_its_own_message(opa: OpaPolicyEngine) -> None:
    r = _ask(opa, _ctx({"department": "hr"}, {"data_classification": "Restricted"}))
    assert (r.decision, r.reason_code) == (DecisionType.BLOCK, ReasonCode.ATTRIBUTE_RULE_BLOCKED)
    assert r.explanation == "AI systems with restricted data are not open to HR."
    assert "captain.rule.attr.hr-no-restricted-data" in r.policy_ids


def test_other_people_and_systems_are_not_affected(opa: OpaPolicyEngine) -> None:
    # Allowed (a model call without max_output_tokens gets the tier's output cap).
    finance = _ask(opa, _ctx({"department": "finance"}, {"data_classification": "restricted"}))
    assert finance.reason_code is ReasonCode.ALLOWED
    assert _ask(opa, _ctx({"department": "HR"}, {})).reason_code is ReasonCode.ALLOWED


def test_an_approval_rule_holds_a_tool_call(opa: OpaPolicyEngine) -> None:
    r = _ask(opa, _ctx({"employment": "contractor"}, {}), tool=True)
    assert (r.decision, r.reason_code) == (
        DecisionType.REQUIRE_APPROVAL,
        ReasonCode.APPROVAL_REQUIRED,
    )
    chat = _ask(opa, _ctx({"employment": "contractor"}, {}))
    assert chat.reason_code is ReasonCode.ALLOWED  # a model call cannot wait for approval

"""Attributes and attribute rules (ADR-011). The rules themselves are evaluated by OPA and
tested in policies/captain/decision_test.rego; these tests cover what Python owns: the
attributes, the policy input, the reason code and the check before a bundle is signed."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from captain.core.attributes import (
    RESERVED_PERSON_KEYS,
    RESERVED_SYSTEM_KEYS,
    clean_attributes,
    describe_rule,
    fact_name_ok,
    rule_problems,
)
from captain.core.models import (
    ActionType,
    AutonomyLevel,
    Channel,
    ContextHints,
    CoverageClass,
    Credential,
    GovernanceRequest,
    PrincipalType,
    RiskTier,
)
from captain.core.policy.opa import PolicyResult, build_input
from captain.policy_bundle import check_attribute_rules
from tests.conftest import make_context
from tests.harness.adapters import CaptainCoreHarness

REPO = Path(__file__).resolve().parents[3]

GOOD_RULE = {
    "id": "hr-no-restricted-data",
    "effect": "block",
    "message": "AI systems with restricted data are not open to HR.",
    "description": "Agreed with the DPO, May.",
    "when": [
        {"attr": "principal.department", "any_of": ["HR"]},
        {"attr": "register.data_classification", "none_of": ["public"]},
        {"attr": "request.channel", "any_of": ["API", "IDE"]},
    ],
}


def test_attributes_are_cleaned_and_checked() -> None:
    assert clean_attributes(
        {" Department ": " HR ", "location": "DE", "blank": "  "}, RESERVED_PERSON_KEYS
    ) == {"department": "HR", "location": "DE"}
    assert clean_attributes(None, RESERVED_PERSON_KEYS) == {}
    for bad in (
        {"team": "x"},  # built in: principal.team
        {"9lives": "x"},
        {"a-b": "x"},
        {"a": "x" * 101},
        {"a": 3},
        {f"k{i}": "v" for i in range(21)},
    ):
        with pytest.raises(ValueError):
            clean_attributes(bad, RESERVED_PERSON_KEYS)
    # The reserved names differ: a person has no tier, a system has no team.
    assert clean_attributes({"team": "x"}, RESERVED_SYSTEM_KEYS) == {"team": "x"}
    with pytest.raises(ValueError, match="built in"):
        clean_attributes({"tier": "x"}, RESERVED_SYSTEM_KEYS)


def test_an_ai_system_keeps_its_attributes_and_refuses_bad_ones() -> None:
    entry = make_context("svc", RiskTier.TIER_2, AutonomyLevel.A2, PrincipalType.USER)
    reg = entry.register_entry.model_dump()
    with_attrs = type(entry.register_entry).model_validate(
        {**reg, "attributes": {"Data_Classification": " restricted "}}
    )
    assert with_attrs.attributes == {"data_classification": "restricted"}
    assert entry.register_entry.attributes == {}  # older entries have none
    with pytest.raises(ValidationError):
        type(entry.register_entry).model_validate({**reg, "attributes": {"autonomy": "A4"}})


def test_the_policy_input_carries_the_attributes_of_the_person_and_system() -> None:
    h = CaptainCoreHarness()
    ctx = make_context("ana", RiskTier.TIER_3, AutonomyLevel.A1, PrincipalType.USER)
    ctx = ctx.model_copy(
        update={
            "principal": ctx.principal.model_copy(update={"attributes": {"department": "HR"}}),
            "register_entry": ctx.register_entry.model_copy(
                update={"attributes": {"data_classification": "restricted"}}
            ),
        }
    )
    h.register_key("k-ana", ctx)
    resolved = h.resolve(Credential(kind="virtual_key", secret="k-ana"), ContextHints())
    assert resolved.principal.attributes == {"department": "HR"}
    req = GovernanceRequest(
        trace_id="t-attr",
        context=resolved,
        channel=Channel.API,
        action=ActionType.MODEL_CALL,
        coverage=CoverageClass.GOVERNED,
        model="claude-sonnet",
        contents=(),
    )
    inp = build_input(req, ())
    assert inp["principal"]["attributes"] == {"department": "HR"}
    assert inp["register"]["attributes"] == {"data_classification": "restricted"}


def test_the_engine_understands_the_attribute_rule_reason() -> None:
    r = PolicyResult.model_validate(
        {
            "decision": "BLOCK",
            "reason_code": "ATTRIBUTE_RULE_BLOCKED",
            "explanation": "AI systems with restricted data are not open to HR.",
            "policy_ids": ["captain.tier.TIER_3", "captain.rule.attr.hr-no-restricted-data"],
            "policy_bundle": "captain-tier-policies",
            "policy_version": "0.6.0",
        }
    )
    assert r.reason_code == "ATTRIBUTE_RULE_BLOCKED"


def test_fact_names() -> None:
    for ok in ("principal.role", "principal.department", "register.data_classification",
               "request.model", "environment", "project"):  # fmt: skip
        assert fact_name_ok(ok), ok
    for bad in ("principal.Department", "register.tier.x", "person.department", "model", 3):
        assert not fact_name_ok(bad), bad
    # A built-in name is not an attribute: principal.team means the team, always.
    assert fact_name_ok("principal.team") and not fact_name_ok("register.autonomy_x-y")


def test_rules_are_checked_before_they_can_be_signed() -> None:
    assert rule_problems([GOOD_RULE]) == []
    assert rule_problems([]) == [] and rule_problems(None) == []
    assert rule_problems({"id": "x"}) == ["attribute_rules must be a list"]
    cases = {
        "id must be": {**GOOD_RULE, "id": "Has Spaces"},
        "effect must be": {**GOOD_RULE, "effect": "allow"},
        "message must be": {**GOOD_RULE, "message": ""},
        "unknown field": {**GOOD_RULE, "priority": 1},
        "at least one condition": {**GOOD_RULE, "when": []},
        "attr must be": {**GOOD_RULE, "when": [{"attr": "person.dept", "any_of": ["x"]}]},
        "exactly one of": {
            **GOOD_RULE,
            "when": [{"attr": "project", "any_of": ["a"], "none_of": ["b"]}],
        },  # fmt: skip
        "non-empty list": {**GOOD_RULE, "when": [{"attr": "project", "any_of": []}]},
        "every value": {**GOOD_RULE, "when": [{"attr": "project", "any_of": [""]}]},
    }
    for expected, rule in cases.items():
        problems = rule_problems([rule])
        assert any(expected in p for p in problems), (expected, problems)
    assert any("used twice" in p for p in rule_problems([GOOD_RULE, GOOD_RULE]))


def test_the_shipped_rules_are_valid_and_a_bad_rule_stops_the_bundle(tmp_path: Path) -> None:
    shipped = json.loads((REPO / "policies" / "captain" / "data.json").read_text("utf-8"))
    assert rule_problems(shipped.get("attribute_rules")) == []
    check_attribute_rules(REPO / "policies")
    bad = tmp_path / "policies" / "captain"
    bad.mkdir(parents=True)
    (bad / "data.json").write_text(
        json.dumps({"attribute_rules": [{**GOOD_RULE, "effect": "maybe"}]}), "utf-8"
    )
    with pytest.raises(RuntimeError, match="effect must be"):
        check_attribute_rules(tmp_path / "policies")


def test_a_rule_reads_as_a_sentence() -> None:
    assert describe_rule(GOOD_RULE) == (
        "principal.department is HR and register.data_classification is not public "
        "and request.channel is API or IDE"
    )

"""Plain-language event descriptions for the dashboard (requirement: Activity, Audit and
Alerts understandable by everyone)."""

from __future__ import annotations

from typing import Any

import pytest

from captain.api.describe import (
    ALERTS,
    CATEGORIES,
    OUTCOMES,
    REASONS,
    describe,
    describe_alert,
    found_label,
    money,
    scope_label,
    who_label,
)
from captain.core.models import EventType, ReasonCode


def ev(event_type: str, **kw: Any) -> dict[str, Any]:
    base: dict[str, Any] = {"event_type": event_type, "principal_id": "ravi@corp.example",
                            "register_id": "AI-DEV", "details": {}}  # fmt: skip
    return {**base, **kw}


def test_every_reason_code_and_event_type_has_wording() -> None:
    """A new code cannot reach the dashboard without plain-language text."""
    assert {r.value for r in ReasonCode} <= set(REASONS)
    assert {e.value for e in EventType} <= set(CATEGORIES)
    for e in EventType:
        out = describe(ev(e.value, reason_code="ALLOWED"))
        assert out["headline"] and out["outcome"] and out["outcome_tone"]
        assert "_" not in out["outcome"] and out["outcome"] in {w for w, _ in OUTCOMES.values()}
        assert (
            out["headline"][0].isupper() or out["headline"][0].isdigit() or "@" in out["headline"]
        )


def test_texts_are_plain_sentences_without_codes() -> None:
    for text in REASONS.values():
        assert text.endswith(".") and not any(c.isupper() and "_" in text for c in text)
    assert all("_" not in t for t in REASONS.values())


@pytest.mark.parametrize(
    ("event", "outcome", "words"),
    [
        (ev("call.allowed", model="claude-sonnet"), "Allowed",
         "ravi@corp.example sent a message to claude-sonnet. It went through."),
        (ev("call.masked", model="vscode", reason_code="PII_REDACTED",
            details={"detected": "PII:EMAIL_ADDRESS x1"}),
         "Allowed, data hidden", "Captain hid an email address before passing it on."),
        (ev("call.masked", model="gpt-4o", reason_code="PII_REDACTED",
            details={"detected": "PII:CREDIT_CARD x1, PII:EMAIL_ADDRESS x1, PII:PHONE_NUMBER x1"}),
         "Allowed, data hidden",
         "Captain hid a card number, an email address and a phone number before passing it on."),
        (ev("call.refused", model="vscode", reason_code="BUDGET_EXHAUSTED"),
         "Blocked", "tried to send a message to vscode, but Captain stopped it."),
        (ev("call.refused", tool="demo.create_issue", reason_code="APPROVAL_REQUIRED"),
         "Waiting for approval",
         "wants to use the tool demo.create_issue. It is waiting for someone"),
        (ev("call.refused", model="x", reason_code="INJECTION_DETECTED",
            details={"detected": "INJECTION:prompt_injection x1"}),
         "Blocked", "It had a prompt-injection attempt in it."),
        (ev("usage.settled", model="vscode", cost_micros=40_000, usage_source="PROVIDER_REPORTED"),
         "Charged", "ravi@corp.example's message to vscode cost $0.04."),
        (ev("tool.held", tool="demo.create_issue"), "Waiting for approval",
         "It is waiting for someone to approve it."),
        (ev("key.revoked", principal_id="priya@corp.example",
            details={"key_id": "910c", "reason": "left the company"}),
         "Settings change", "priya@corp.example revoked the Captain key 910c."),
        (ev("killswitch.changed", principal_id="priya@corp.example",
            details={"action": "activate", "scope": "channel", "target": "IDE", "reason": "x"}),
         "Alert", "switched on the emergency stop for the IDE channel."),
        (ev("budget.defined", principal_id="priya@corp.example",
            details={"scope": "principal:dev-app", "period": "MONTHLY", "limit": 50_000_000}),
         "Settings change", "set a monthly budget of $50.00 for person dev-app."),
        (ev("approval.decided", details={"state": "APPROVED", "reason": "C6 test"}),
         "Approved", "ravi@corp.example approved an action that was waiting for approval."),
        (ev("call.observed", coverage="BYPASS_DETECTED",
            details={"vendor": "desktop:mcp-config", "v_app": "cursor", "v_server": "jira",
                     "v_remote_host": "mcp.atlassian.com"}),
         "Possible bypass", "without going through Captain"),
        (ev("evaluation.scored", details={"overall": 0.3, "low": True}), "Low score",
         "which is below the alert level."),
        (ev("subject.erased", principal_id="priya@corp.example", details={"reason": "DSR-1"}),
         "Erased", "erased a person's identity"),
    ],
)  # fmt: skip
def test_examples_read_naturally(event: dict[str, Any], outcome: str, words: str) -> None:
    out = describe(event)
    assert out["outcome"] == outcome
    assert words in out["headline"], out["headline"]


def test_an_app_key_reads_as_the_app_never_its_raw_id() -> None:
    out = describe(ev("call.masked", principal_id="app:sumotest", model="gpt-4o",
                      reason_code="PII_REDACTED",
                      details={"detected":
                               "PII:EMAIL_ADDRESS x1, PII:PHONE_NUMBER x1"}))  # fmt: skip
    assert out["headline"] == (
        "The sumotest app sent a message to gpt-4o. Captain hid an email address and a phone "
        "number before passing it on."
    )
    assert out["who"] == "sumotest (app)" and "app:" not in out["headline"]
    cost = describe(ev("usage.settled", principal_id="app:sumotest", model="gpt-4o",
                       cost_micros=4005, usage_source="PROVIDER_REPORTED"))  # fmt: skip
    assert cost["headline"] == "The sumotest app's message to gpt-4o cost $0.0040."
    assert who_label("app:sumotest") == "the sumotest app"


def test_reason_is_explained_and_raw_codes_never_appear_in_the_headline() -> None:
    out = describe(ev("call.refused", model="vscode", reason_code="MODEL_NOT_ALLOWED"))
    assert out["why"] == "This AI model is not approved for this system."
    assert "MODEL_NOT_ALLOWED" not in out["headline"] and "call.refused" not in out["headline"]


def test_helpers() -> None:
    assert money(120) == "$0.0001" and money(1_234_567) == "$1.23" and money(None) == ""
    assert who_label(None) == "someone not identified"
    assert who_label("vendor-unmapped:ab12") == "an unrecognised user"
    inv = describe(ev("call.observed", principal_id="vendor-unmapped:ab12", coverage="OBSERVED",
                      details={"vendor": "desktop:inventory", "v_app": "vscode",
                               "v_running": True}))  # fmt: skip
    assert inv["headline"] == "VS Code was running on a computer used by an unrecognised user."
    assert inv["who"] == "An unrecognised user"
    nobody = describe(ev("call.refused", principal_id=None, reason_code="AUTH_INVALID"))
    assert nobody["headline"] == "Someone not identified tried to use AI, but Captain stopped it."
    assert nobody["who"] == "Someone not identified"
    assert scope_label("ptool:ravi:jira.x") == "person ravi using tool jira.x"
    assert scope_label("org:dev-org") == "the whole organisation"
    assert found_label("PII:EMAIL_ADDRESS x1, PII:PHONE_NUMBER x2") == (
        "an email address and a phone number"
    )


def test_every_alert_kind_raised_by_captain_has_a_title_and_advice() -> None:
    kinds = ["budget.threshold", "budget.override", "register.downgrade", "approval.escalated",
             "evaluation.low_score", "ledger.lag", "import.failed"]  # fmt: skip
    assert set(kinds) <= set(ALERTS)
    for k in kinds:
        d = describe_alert(k)
        assert d["title"] and d["what_to_do"]
    assert describe_alert("something.new")["title"] == "Something new"


def test_activity_sentences_are_short_and_say_why_something_stopped() -> None:
    def summary(event_type: str, reason: str, **details: object) -> str:
        event = {"event_type": event_type, "model": "gpt-4o", "reason_code": reason}
        return str(describe({**event, "details": details})["summary"])

    # A missing guard model on a lower-risk system: nothing to puzzle the reader with.
    assert summary("call.allowed", "ALLOWED", fail_open=True) == "Went through."
    # But if the policy itself was skipped, no rule ran: say so.
    assert summary("call.allowed", "CONTROL_UNAVAILABLE_FAIL_OPEN", fail_open=True) == (
        "Went through without the policy check."
    )
    assert summary("call.refused", "BUDGET_EXHAUSTED") == ("Stopped: the budget is used up.")


def test_a_noticed_prompt_injection_is_not_called_hidden() -> None:
    both = describe(
        {"event_type": "call.masked", "principal_id": "u@x.com",
         "details": {"detected": "INJECTION:prompt_injection x1, PII:IP_ADDRESS x10"}}
    )  # fmt: skip
    assert "hid an IP address before passing it on" in both["headline"]
    assert "logged, not stopped" in both["headline"]
    assert "injection" not in both["headline"].split("also noticed")[0]
    assert (
        both["summary"]
        == "IP address hidden before sending. Prompt injection noticed, not stopped."
    )
    alone = describe(
        {"event_type": "call.masked", "principal_id": "u@x.com",
         "details": {"detected": "INJECTION:prompt_injection x1"}}
    )  # fmt: skip
    assert " hid " not in alone["headline"] and alone["outcome"] == "Allowed"


def test_an_editor_report_reads_as_a_sentence() -> None:
    fine = {"editor": "vscode", "editor_version": "1.96.2", "extension_version": "0.2.0"}
    ok = describe(ev("ide.reported", details=fine))
    assert ok["headline"].endswith(
        "VS Code 1.96.2 has the Captain extension 0.2.0. It is set up correctly."
    )
    assert ok["outcome"] == "Connected" and ok["why"] is None
    assert ok["category"] == "Connected tools"
    found = {
        "editor": "cursor",
        "editor_version": "0.44",
        "extension_version": "0.2.0",
        "problems": "plain_http,project_mismatch",
    }
    bad = describe(ev("ide.reported", details=found))
    assert bad["outcome"] == "Needs attention" and "Cursor 0.44" in bad["headline"]
    assert "plain http" in bad["why"] and "charged to the key's project" in bad["why"]

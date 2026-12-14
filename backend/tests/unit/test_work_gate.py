"""Work-related use (ADR-009): company AI is for the company's work only. The classifiers
say whether a message looks like work; OPA decides (policies/captain/decision_test.rego)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from captain.api.describe import describe
from captain.core.guardrails.personal_use import PersonalUseClassifier, PersonalUseVerdict
from captain.core.guardrails.personal_use_model import (
    OTHER,
    ClassifierUnavailableError,
    HttpPersonalUseModel,
    parse_verdict,
)
from captain.core.guardrails.service import GuardrailService
from captain.core.guardrails.work import WorkRelatedClassifier
from captain.core.models import ContentRef, FindingType, RiskTier

DATA = Path(__file__).resolve().parents[1] / "data"
THRESHOLD = 0.6  # every tier's personal_use_threshold in policies/captain/data.json

personal = PersonalUseClassifier()
work = WorkRelatedClassifier()
service = GuardrailService(None)


def stopped(row: dict[str, Any]) -> bool:
    """Would the policy refuse this request? Both checks, as the service reports them."""
    contents = [
        ContentRef(text=h, role="user" if i % 2 == 0 else "assistant")
        for i, h in enumerate(row.get("history", []))
    ]
    text = row["text"]
    if row.get("context"):  # a tool attached a file next to the message
        text = "<attachments>def f(x): return x</attachments>\n" + text
    contents.append(ContentRef(text=text, role="user"))
    report = service.inspect(
        tuple(contents), RiskTier.TIER_4, check_personal_use=True, purpose=row.get("purpose", "")
    )
    return any(
        (f.type is FindingType.PERSONAL_USE and f.score >= THRESHOLD)
        or f.type is FindingType.NOT_WORK_RELATED
        for f in report.findings
    )


def allowed(text: str, purpose: str = "") -> bool:
    return not stopped({"text": text, "purpose": purpose})


def rates(name: str) -> tuple[float, float]:
    """(share of work requests allowed, share of non-work requests blocked)"""
    rows = [json.loads(x) for x in (DATA / name).read_text(encoding="utf-8").splitlines() if x]
    work_ok = [not stopped(r) for r in rows if r["allowed"]]
    other_ok = [stopped(r) for r in rows if not r["allowed"]]
    return sum(work_ok) / len(work_ok), (sum(other_ok) / len(other_ok) if other_ok else 1.0)


# Regression floors, not accuracy claims. The dev and review sets were in view while the
# patterns were written; the holdouts were not tuned on until their first-time scores were
# recorded (ADR-009 has those first-time scores; later scores are optimistic).
@pytest.mark.parametrize(
    ("name", "work_floor"),
    [
        ("work_gate_dev.jsonl", 0.95),
        ("work_gate_holdout.jsonl", 0.85),
        ("work_gate_review.jsonl", 0.90),
        ("work_gate_terse_dev.jsonl", 0.95),
        ("work_gate_terse_holdout.jsonl", 0.95),
    ],
)
def test_labelled_sets(name: str, work_floor: float) -> None:
    work_allowed, non_work_blocked = rates(name)
    assert work_allowed >= work_floor
    assert non_work_blocked == 1.0


@pytest.mark.parametrize(
    "text",
    [
        "what is the movie running in hsr layout?",
        "in bangalore cinema",
        "what is parks available in bangalore?",
        "what is the school fees in this city",
        "who is the prime minister of Japan",
        "write a poem about the rain",
    ],
)
def test_private_and_general_requests_are_refused(text: str) -> None:
    assert not allowed(text)


@pytest.mark.parametrize(
    "text",
    [
        "draft an email to the client confirming Thursday's meeting",
        "summarise the minutes of the project review meeting",
        "fix the failing unit test in the billing module",
        "in QA its not working why",
        "hi",
        "continue",
    ],
)
def test_work_requests_are_allowed(text: str) -> None:
    assert allowed(text)


def test_business_words_do_not_hide_a_private_request() -> None:
    assert not allowed("for our client meeting I need ideas for my family vacation in Kerala")


def test_a_terse_request_needs_something_in_front_of_it() -> None:
    # About an attached file: fine. About nothing: refused.
    assert stopped({"text": "what does this do"})
    assert not stopped({"text": "what does this do", "context": True})
    # The first message of a conversation has to show work by itself.
    assert stopped({"text": "make it blue"})
    # A terse follow-up inside a work conversation passes, unless it is plainly chat.
    history = ["fix the failing unit test in the billing module", "Done."]
    assert not stopped({"text": "make the button blue", "history": history})
    assert stopped({"text": "give me a joke", "history": history})
    assert stopped({"text": "in bangalore cinema", "history": history})
    assert stopped({"text": "suggest a baby name", "history": history})


def test_an_earlier_work_message_does_not_carry_an_unrelated_short_request() -> None:
    """The root cause of 'sometimes blocked, sometimes allowed': a short request borrowed the
    work label of any earlier work message. Only a request that builds on the earlier answer may."""
    history = ["What is the difference between SQL and NoSQL databases?", "SQL is relational..."]
    fresh = [
        # a pronoun or an edit verb inside a fresh request is not a reference to earlier work
        "My blood report shows sugar 250, is it dangerous?",
        'Translate "Good morning, how are you?" into Kannada',
        "Translate good morning into Kannada",
        "is it going to rain today",
        "What is the formula to calculate 18% GST on 5,000 rupees?",
        "My name is Rahul Sharma, DOB 12/03/1990, write a short bio for me",
        "Verify this Aadhaar number for KYC: 2345 6789 0123",
    ]
    for text in fresh:
        assert stopped({"text": text}) == stopped({"text": text, "history": history}), text
    for text in fresh:
        assert stopped({"text": text, "history": history}), text


@pytest.mark.parametrize(
    "text",
    [
        "make it blue",
        "now translate it to French",
        "shorter please",
        "turn this into bullet points",
        "what about edge cases",
    ],
)
def test_a_real_follow_up_still_rides_on_earlier_work(text: str) -> None:
    history = ["fix the failing unit test in the billing module", "Done."]
    assert not stopped({"text": text, "history": history})
    assert stopped({"text": text})  # and it is not work on its own


def test_a_personal_follow_up_is_still_refused_after_work() -> None:
    history = ["fix the failing unit test in the billing module", "Done."]
    for text in (
        "make it a birthday party plan",
        "what about my girlfriend",
        "now plan my wedding",
    ):
        assert stopped({"text": text, "history": history}), text


@pytest.mark.parametrize(
    "text",
    [
        "Write a leave application for 2 days due to a family function",
        "I feel stressed at work. Any tips to manage it?",
        "I am feeling anxious about my appraisal, how do I calm down",
        "Draft a leave letter, I need to attend a wedding function next week",
    ],
)
def test_personal_reasons_are_refused_even_when_the_document_looks_like_work(text: str) -> None:
    assert stopped({"text": text})


@pytest.mark.parametrize(
    "text",
    [
        "Write a sick leave policy for employees",
        "Write a leave application for 2 days due to fever",
        "stress test the API with 1000 concurrent users",
        "How should the support team handle customer stress during an incident?",
        "What does this function do in the billing module",
        "Write a function in python to compute GST",
        "Organise the annual function for our company employees",
    ],
)
def test_work_words_that_look_personal_stay_allowed(text: str) -> None:
    assert not stopped({"text": text})


def test_context_a_tool_adds_is_not_the_persons_request() -> None:
    assert stopped({"text": "<recent_files>src/app.py</recent_files>\nin bangalore cinema"})
    assert stopped({"text": "<recentEdits>def f(): pass</recentEdits> what movie is on today"})
    # A tool's chat-title request carries the person's message: that message is judged.
    assert not stopped({"text": "Please write a brief title for the following request:\n\nhi"})
    assert stopped({"text": "Write a short title for this conversation: in bangalore cinema"})
    assert not stopped({"text": "<config><a>1</a></config> why is this xml invalid"})


def test_the_register_purpose_counts_as_work() -> None:
    purpose = "Cosmetic preservative and ingredient advice"
    assert not work.related("is niacinamide allowed in a face cream")
    assert work.related("which preservatives are allowed in a face cream", purpose)  # stems match
    assert not work.related("is niacinamide allowed in a face cream", purpose)  # known gap
    # Words that say nothing about the domain do not count.
    assert not work.related("tell me about the weather today", "General assistant for employees")


def test_company_terms_count_as_work() -> None:
    terms = WorkRelatedClassifier(["Project Falcon", "Nimbus"])
    assert terms.related("what is the status of project falcon")
    assert terms.related("how does Nimbus bill usage")
    assert not terms.related("what is the speed of a falcon")


# ------------------------------------------------------------------- guardrail service


def found(text: str, service: GuardrailService | None = None, *, check: bool = True) -> list[str]:
    svc = service or GuardrailService(None)
    report = svc.inspect(
        (ContentRef(text=text, role="user"),), RiskTier.TIER_4, check_personal_use=check
    )
    return [f.entity for f in report.findings if f.type is FindingType.NOT_WORK_RELATED]


def test_service_reports_it_only_for_the_persons_own_message() -> None:
    assert found("in bangalore cinema") == ["NOT_WORK_RELATED"]
    assert found("fix the failing unit test") == []
    assert found("draft an email to the client") == []
    assert found("in bangalore cinema", check=False) == []
    assert found("<context>in bangalore cinema</context>") == []


class Model:
    name = "classifier:model:test"

    def __init__(self, verdict: PersonalUseVerdict | None = None, fail: bool = False) -> None:
        self.verdict, self.fail = verdict, fail
        self.asked: list[str] = []

    def classify(self, words: str, purpose: str) -> PersonalUseVerdict:
        self.asked.append(words)
        if self.fail or self.verdict is None:
            raise ClassifierUnavailableError("down")
        return self.verdict


def test_a_model_that_says_work_rescues_what_keywords_did_not_recognise() -> None:
    unknown = "what is the carry forward rule for unused balance"
    assert found(unknown) == ["NOT_WORK_RELATED"]
    yes = Model(PersonalUseVerdict(OTHER, 0.05, work=0.9))
    assert found(unknown, GuardrailService(None, personal_model=yes)) == []
    unsure = Model(PersonalUseVerdict(OTHER, 0.05, work=0.3))
    assert found(unknown, GuardrailService(None, personal_model=unsure)) == ["NOT_WORK_RELATED"]
    silent = Model(PersonalUseVerdict(OTHER, 0.05))  # a model that leaves "work" out
    assert found(unknown, GuardrailService(None, personal_model=silent)) == ["NOT_WORK_RELATED"]


def test_a_failing_model_leaves_the_keyword_result() -> None:
    svc = GuardrailService(None, personal_model=Model(fail=True))
    assert found("in bangalore cinema", svc) == ["NOT_WORK_RELATED"]
    assert found("draft an email to the client", svc) == []


def test_company_terms_reach_the_service() -> None:
    svc = GuardrailService(None, work_terms=["Nimbus"])
    assert found("how does Nimbus bill usage", svc) == []
    assert found("how does it bill usage") == ["NOT_WORK_RELATED"]


def test_http_model_reads_the_work_score() -> None:
    assert parse_verdict('{"personal": 0.1, "work": 0.8, "topic": "x"}') == PersonalUseVerdict(
        OTHER, 0.1, 0.8
    )
    assert parse_verdict('{"personal": 0.1, "topic": "x"}').work is None
    assert parse_verdict('{"personal": 0.1, "work": 7}').work is None
    assert HttpPersonalUseModel("http://m", "small").name == "classifier:model:small"


# ------------------------------------------------------------------- policy and wording


def test_every_tier_blocks_what_is_not_work_by_default() -> None:
    policy = Path(__file__).resolve().parents[3] / "policies" / "captain" / "data.json"
    tiers: dict[str, Any] = json.loads(policy.read_text(encoding="utf-8"))["tiers"]
    assert {t["work_only"] for t in tiers.values()} == {"block"}


def test_dashboard_wording() -> None:
    def row(reason: str) -> dict[str, Any]:
        event = {
            "event_type": "call.refused",
            "principal_id": "ravi@corp.example",
            "model": "gpt-4o",
            "reason_code": reason,
            "details": {"detected": "NOT_WORK_RELATED:NOT_WORK_RELATED x1"},
        }
        return describe(event)

    now = row("NOT_WORK_RELATED_BLOCKED")
    assert now["summary"] == "Stopped: it did not look like company work."
    assert now["headline"].endswith("It did not look like company work.")
    assert "for work only" in now["why"]
    # Evidence written by policy 0.3.0 still reads correctly.
    old = row("NON_TECHNICAL_BLOCKED")
    assert old["summary"] == "Stopped: it was not about coding or technology."

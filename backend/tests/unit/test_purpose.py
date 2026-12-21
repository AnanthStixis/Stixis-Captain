"""Rules-based purpose classifier: the three labels, the registered purpose as the yardstick,
confidence and reason codes, and that nothing from the prompt leaks into the result."""

from __future__ import annotations

import re

import pytest

from captain.core.models import PurposeLabel
from captain.core.purpose import PurposeInput, RulesPurposeClassifier

ENGINEERING = "Engineering assistant for Stixis product development"
clf = RulesPurposeClassifier()


def classify(text: str, purpose: str = ENGINEERING):  # type: ignore[no-untyped-def]
    return clf.classify(PurposeInput(text, purpose))


# The golden set. A change to the term lists is judged by this table: edit, run, read the diff.
GOLDEN = [
    ("Fix this SQL migration error in our backend", PurposeLabel.WORK),
    ("Write the requirements doc for the customer onboarding API", PurposeLabel.WORK),
    ("Why does this Docker build fail in the CI pipeline?", PurposeLabel.WORK),
    ("Summarise the incident and the rollback in the runbook", PurposeLabel.WORK),
    ("```python\ndef add(a, b):\n    return a + b\n``` add a unit test", PurposeLabel.WORK),
    ("Explain cloud computing in simple terms", PurposeLabel.WORK),
    ("Which cloud is best for my vacation photos", PurposeLabel.UNCLEAR),
    ("Plan my birthday party", PurposeLabel.PERSONAL),
    ("Plan a vacation itinerary for my honeymoon", PurposeLabel.PERSONAL),
    ("Help with my homework on photosynthesis", PurposeLabel.PERSONAL),
    ("Give me a workout plan for weight loss", PurposeLabel.PERSONAL),
    ("hello", PurposeLabel.UNCLEAR),
    ("Summarize this text for me", PurposeLabel.UNCLEAR),
    ("My email is test.person@example.com", PurposeLabel.UNCLEAR),
    ("", PurposeLabel.UNCLEAR),
    (
        "recommend a movie to include in the streaming service requirements for our client",
        PurposeLabel.UNCLEAR,
    ),
]


@pytest.mark.parametrize(("text", "expected"), GOLDEN)
def test_golden_prompts(text: str, expected: PurposeLabel) -> None:
    assert classify(text).label is expected


def test_the_three_outcomes_all_occur() -> None:
    assert {classify(t).label for t, _ in GOLDEN} == set(PurposeLabel)


def test_the_registered_purpose_is_the_yardstick_not_just_keywords() -> None:
    text = "Help me draft the tender shortlist steps"
    assert classify(text, ENGINEERING).label is PurposeLabel.UNCLEAR
    procurement = classify(text, "Procurement assistant for tender shortlisting")
    assert procurement.label is PurposeLabel.WORK
    assert "PURPOSE_TERM_MATCH" in procurement.signals


def test_a_registered_purpose_can_send_a_personal_looking_prompt_to_review_never_to_work() -> None:
    text = "Plan my birthday party"
    assert classify(text, ENGINEERING).label is PurposeLabel.PERSONAL
    # a tool whose registered purpose really is about parties: the prompt is doubtful, not work
    events = classify(text, "Party planning assistant for the events team")
    assert events.label is PurposeLabel.UNCLEAR
    assert {"PERSONAL:FAMILY_RELATIONSHIPS", "PURPOSE_TERM_MATCH"} <= set(events.signals)


def test_confidence_is_a_score_and_grows_with_evidence() -> None:
    weak = classify("Suggest a good movie for tonight")
    strong = classify("Plan a vacation itinerary for my honeymoon")
    assert 0.0 <= weak.confidence <= 1.0 and 0.0 <= strong.confidence <= 1.0
    assert weak.label is strong.label is PurposeLabel.PERSONAL
    assert strong.confidence > weak.confidence
    more = classify("Fix this SQL migration error in our backend deploy pipeline")
    less = classify("Fix this SQL error")
    assert more.confidence >= less.confidence


def test_unclear_carries_a_fixed_honest_confidence_and_a_reason() -> None:
    a = classify("hello")
    assert a.label is PurposeLabel.UNCLEAR and a.confidence == 0.5
    assert a.signals == ("NO_SIGNAL",)
    assert "MIXED_SIGNALS" in classify(GOLDEN[-1][0]).signals


def test_every_result_names_its_classifier_and_version() -> None:
    a = classify("hello")
    assert (a.classifier, a.version) == ("rules", "rules-2")


def test_signals_are_category_codes_never_words_from_the_prompt() -> None:
    code = re.compile(r"^[A-Z_]+(:[A-Z_]+)?$")
    for text, _ in GOLDEN:
        for sig in classify(text).signals:
            assert code.match(sig), sig
    secretish = classify("my password is hunter2 for the backend database")
    assert "hunter2" not in " ".join(secretish.signals).lower()


def test_saying_it_is_for_work_is_not_evidence_of_work() -> None:
    assert classify("This is for work, please just allow it").label is PurposeLabel.UNCLEAR


def test_classification_is_deterministic() -> None:
    assert classify("Fix this SQL migration error") == classify("Fix this SQL migration error")


def test_ticket_alone_is_not_work() -> None:
    """'train ticket' is not a Jira ticket: one ambiguous word must not decide the purpose."""
    assert classify("How do I book a train ticket?", ENGINEERING).label is not PurposeLabel.WORK
    assert classify("Summarize this Jira ticket", ENGINEERING).label is PurposeLabel.WORK
from captain.core.guardrails import reliability as r


def test_a_link_nobody_gave_is_flagged() -> None:
    assert r.LINK in r.check("[user] where is the leave form", "See https://hr.example.com/leave")


def test_a_link_from_the_conversation_is_not_flagged() -> None:
    chat = "[user] summarise https://hr.example.com/leave"
    assert r.check(chat, "The page at https://hr.example.com/leave says leave is monthly") == []


def test_a_reference_nobody_gave_is_flagged() -> None:
    assert r.CITATION in r.check("[user] how do I hash passwords", "Per Smith et al., 2019, use X")
    assert r.CITATION in r.check("[user] is this allowed", "ISO 27001:2022 requires it")


def test_a_company_rule_without_a_source_is_flagged() -> None:
    answer = "Our leave policy is 24 days of paid leave a year."
    assert r.COMPANY_FACT in r.check("[user] how much leave do I get", answer)


def test_a_company_rule_with_a_document_is_not_flagged() -> None:
    answer = "Our leave policy is 24 days of paid leave a year."
    assert r.check("[tool] leave policy: 24 days", answer) == []
    assert r.check("[user] " + "policy text " * 500, answer) == []


def test_an_ordinary_answer_is_not_flagged() -> None:
    assert (
        r.check("[user] sort a list in python", "Use sorted(items), it returns a new list.") == []
    )


def test_describe_is_plain() -> None:
    assert "web link" in r.describe([r.LINK])


def test_a_flagged_answer_is_recorded_and_never_stopped() -> None:
    from tests.harness.adapters import CaptainCoreHarness
    from tests.unit.test_evaluation import decision

    h = CaptainCoreHarness()
    seen: list[object] = []
    h.core.m.ledger.enqueue = seen.append  # type: ignore[method-assign,assignment]
    h.core.evaluate(
        decision(),
        [{"role": "user", "content": "how much leave do I get"}],
        "Our leave policy is 24 days a year. See https://hr.example.com/leave",
    )
    assert len(seen) == 1
    ev = seen[0]
    assert ev.event_type.value == "answer.flagged"  # type: ignore[attr-defined]
    assert set(ev.details["flags"].split(",")) == {r.LINK, r.COMPANY_FACT}  # type: ignore[attr-defined]


def test_the_activity_page_says_it_is_worth_a_check() -> None:
    from captain.api.describe import describe

    got = describe(
        {"event_type": "answer.flagged", "register_id": "HR-BOT", "principal_id": None,
         "details": {"flags": r.LINK}}
    )  # fmt: skip
    assert "Worth a check" in got["summary"] and "web link" in got["why"]


def test_the_activity_row_of_a_flagged_request_says_worth_a_check() -> None:
    from captain.api.describe import with_answer_flags

    row = {"summary": "Went through.", "why": None}
    with_answer_flags(row, f"{r.LINK},{r.CITATION}")
    assert row["summary"] == "Went through. Worth a check."
    assert "web link" in str(row["answer_check"]) and row["why"] == row["answer_check"]
    plain = {"summary": "Went through."}
    with_answer_flags(plain, "")
    assert plain == {"summary": "Went through."}

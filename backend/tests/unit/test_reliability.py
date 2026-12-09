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
    assert r.check("[user] " + "policy text " * 500 + "24 days", answer) == []


_DOC = "[tool] Q3 report: revenue grew 12% to $1,200 with 30 employees on leave 5 days."


def test_a_figure_not_in_the_document_is_flagged() -> None:
    chat = "[user] summarise\n" + _DOC
    assert r.UNSOURCED_FIGURE in r.check(chat, "Revenue grew 15% in Q3.")
    assert r.UNSOURCED_FIGURE in r.check(chat, "Revenue was $1,500.")


def test_figures_from_the_document_are_not_flagged() -> None:
    chat = "[user] summarise\n" + _DOC
    assert r.check(chat, "Revenue grew 12% to $1200; 5 days of leave.") == []


def test_figures_are_only_checked_when_there_is_a_document() -> None:
    assert r.UNSOURCED_FIGURE not in r.check("[user] growth rate?", "It grew 15% last year.")


def test_numbers_inside_code_are_ignored() -> None:
    chat = "[user] fix it\n" + _DOC
    assert r.check(chat, "Use:\n```py\nwait = 45 seconds\nx = '99%'\n```") == []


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


def test_the_overview_counts_answers_worth_a_check() -> None:
    from fastapi.testclient import TestClient

    from captain.api.admin_auth import ChainAuthenticator, DevTokenAuthenticator
    from captain.api.admin_http import create_admin_app
    from captain.api.admin_queries import InMemoryAdminQueries
    from tests.harness.adapters import CaptainCoreHarness
    from tests.unit.test_evaluation import decision

    h = CaptainCoreHarness()
    h.core.evaluate(
        decision(),
        [{"role": "user", "content": "how much leave do I get"}],
        "Our leave policy is 24 days a year.",
    )
    h.core.m.ledger.write_pending()
    dev = "d" * 40
    app = create_admin_app(
        h.built, ChainAuthenticator(DevTokenAuthenticator(dev)), InMemoryAdminQueries(h.built.infra)
    )
    got = TestClient(app).get("/admin/v1/overview", headers={"Authorization": f"Bearer {dev}"})
    assert got.json()["answers_flagged"] == 1


def test_the_answer_check_can_be_turned_off() -> None:
    from tests.harness.adapters import CaptainCoreHarness
    from tests.unit.test_evaluation import decision

    h = CaptainCoreHarness()
    h.core.m.answer_check = False
    seen: list[object] = []
    h.core.m.ledger.enqueue = seen.append  # type: ignore[method-assign,assignment]
    h.core.evaluate(
        decision(),
        [{"role": "user", "content": "how much leave do I get"}],
        "Our leave policy is 24 days a year.",
    )
    assert seen == []


def test_the_setting_reads_off_and_defaults_on(tmp_path) -> None:  # type: ignore[no-untyped-def]
    from captain.config import load_settings

    base = {
        "CAPTAIN_DATABASE_URL": "postgresql+psycopg://u@h/d",
        "CAPTAIN_KEY_PEPPER": "ab" * 32,
        "CAPTAIN_LEDGER_KEY": f"pem:{tmp_path}/k.pem",
        "CAPTAIN_WORM": f"dir:{tmp_path}",
    }
    assert load_settings(base).answer_check is True
    assert load_settings({**base, "CAPTAIN_ANSWER_CHECK": "off"}).answer_check is False
    assert load_settings({**base, "CAPTAIN_ANSWER_CHECK": "on"}).answer_check is True
    blocking = load_settings({**base, "CAPTAIN_ANSWER_CHECK": "block"})
    assert blocking.answer_check is True and blocking.answer_block is True
    assert load_settings(base).answer_block is False

"""Is a message technical? One signal for the work-related gate (test_work_gate.py)."""

from __future__ import annotations

import pytest

from captain.core.guardrails.personal_use import person_words
from captain.core.guardrails.technical import is_technical


@pytest.mark.parametrize(
    "text",
    [
        "write a python function to reverse a list",
        "how do I centre a div in CSS",
        "in QA the docker container is not starting",
        "why does getUserName return null",
        "explain what user_service.py does",
        "git push is rejected, what should I do",
        "SELECT name FROM users returns duplicates",
        "TypeError: cannot read properties of undefined",
        "add pagination to the orders API",
        "the test is failing on the server",
        "write a function to calculate school fees for each student",
        "how to set up an nginx reverse proxy",
        "Explain cloud computing in simple terms",
        "what is serverless and when should we use it",
        "what is the difference between TCP and UDP ports on a server",
        "in QA its not working why?",
        "fix this",
        "can you explain this",
        "why is this not working",
        "still the same error",
        "/explain",
        "add comments",
        "hi",
        "ok, go ahead",
        "yes please continue",
        "thanks",
    ],
)
def test_technical_and_small_talk_are_let_through(text: str) -> None:
    assert is_technical(text)


@pytest.mark.parametrize(
    "text",
    [
        "what is the movie running in hsr layout?",
        "in bangalore cinema",
        "what is the school fees in this city",
        "suggest a good restaurant near me",
        "who is the prime minister of Japan",
        "write an email asking my manager for leave",
        "what is the weather tomorrow",
        "tell me about the history of Mysore",
        "what is the dress code for the wedding",
        "what is the pin code of koramangala",
        "hi, what is the movie running today",
        "ok now book two tickets",
        "can you explain this wedding ritual to me",
        "which class should my daughter join",
        "give me a java coffee recipe",
        "which cloud storage is best for my family photos",
    ],
)
def test_everything_else_is_not_technical(text: str) -> None:
    assert not is_technical(text)


def test_context_added_by_the_tool_does_not_count() -> None:
    wrapped = "<attachments>def get_user(): pass</attachments>\nin bangalore cinema"
    assert not is_technical(person_words(wrapped))

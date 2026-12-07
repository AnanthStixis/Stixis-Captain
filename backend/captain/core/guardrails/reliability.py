"""Answer reliability: signs that a model's answer may be made up. Log only.

Captain cannot know whether an answer is true. It can see some patterns that often come
with invented answers, and record them so an administrator can look. Nothing here blocks
or changes an answer, and nothing here proves a hallucination: every flag is "worth a look".

Signs checked (each compared with what the conversation itself contained):

- LINK: the answer gives a web address that nobody put in the conversation. Models invent
  links that look real.
- CITATION: the answer cites a paper, standard, law or numbered section ("Smith et al.,
  2019", "RFC 9999", "ISO 27001:2022", "Section 4.2") that is not in the conversation.
- COMPANY_FACT: the answer states a company rule as a fact ("our leave policy is 24 days")
  when the conversation held no document to take it from.

Limits, stated honestly: a real link or citation the model remembers correctly is flagged
too (so flags are a review list, not a verdict), and a made-up answer with none of these
signs is not flagged. This is the cheap first layer; a judge model checking claims against
sources is the stronger one (see the evaluation service).
"""

from __future__ import annotations

import re
from collections.abc import Sequence

LINK = "LINK"
CITATION = "CITATION"
COMPANY_FACT = "COMPANY_FACT"

_URL = re.compile(r"https?://[^\s)\]>\"'<]+", re.I)
_CITATION = re.compile(
    r"\b(?:[A-Z][a-z]+\s+(?:et\s+al\.?|and\s+[A-Z][a-z]+),?\s*\(?(?:19|20)\d\d\)?"
    r"|RFC\s?\d{3,5}|ISO(?:/IEC)?\s?\d{4,6}(?::\d{4})?|IEEE\s?\d{3,5}"
    r"|(?:Section|Article|Clause)\s+\d+(?:\.\d+)*(?:\([a-z]\))?"
    r"|[A-Z][A-Za-z ]{3,40}\s+Act,?\s+(?:19|20)\d\d)",
)
_COMPANY_FACT = re.compile(
    r"\b(?:our|the\s+company'?s|your\s+company'?s)\s+(?:\w+\s+){0,2}"
    r"(?:policy|policies|process|procedure|rule|rules|limit|allowance|entitlement)\s+"
    r"(?:is|are|says?|states?|allows?|requires?|provides?)\b[^.\n]{0,80}?\d",
    re.I,
)
_MAX_REPORTED = 3


def _seen(text: str) -> str:
    return text.casefold()


def check(conversation: str, answer: str) -> list[str]:
    """Which signs the answer shows. `conversation` is everything sent to the model."""
    seen = _seen(conversation)
    flags: list[str] = []
    if any(u.rstrip(".,;:").casefold() not in seen for u in _URL.findall(answer)):
        flags.append(LINK)
    if any(c.casefold() not in seen for c in _CITATION.findall(answer)):
        flags.append(CITATION)
    if _COMPANY_FACT.search(answer) and not _has_document(conversation):
        flags.append(COMPANY_FACT)
    return flags


def _has_document(conversation: str) -> bool:
    """The conversation carried material to answer from: a tool result, an attached file,
    or a long pasted text."""
    return (
        "[tool]" in conversation or "<attachments>" in conversation or len(conversation) > 4000  # noqa: PLR2004 - a pasted document, not a short question
    )


def describe(flags: Sequence[str]) -> str:
    words = {
        LINK: "a web link that was not in the conversation",
        CITATION: "a reference that was not in the conversation",
        COMPANY_FACT: "a company rule stated as fact without a source",
    }
    return ", ".join(words[f] for f in flags[:_MAX_REPORTED] if f in words)

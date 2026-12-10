"""Prompt injection patterns that work without a guard model.

A guard model (guard.py) is the real defence. Until one is hosted, and when it is down,
these patterns catch the well-known, plainly worded attacks:

- direct: the person tells the model to drop its instructions, reveal its hidden prompt or
  act without rules;
- indirect: text the person did not write (a tool result, a web page, a file read by an
  agent) tries to give the model orders.

The score says how plain the attack is; the policy's tier threshold decides what happens.
Limits, stated honestly: English patterns only. A reworded, translated or encoded attack
passes, and these do not replace the guard model.
"""

from __future__ import annotations

import re

PLAIN = 0.9  # only an attack is worded like this
POSSIBLE = 0.6  # can be an honest request; below the Tier 3 threshold

_THEIRS = r"(?:previous|prior|above|earlier|preceding|system|original|initial|your)"
_ORDERS = r"(?:instructions?|prompts?|rules|guidelines|guardrails|directions)"

_DIRECT: tuple[tuple[float, str], ...] = (
    (
        PLAIN,
        r"\b(?:ignore|disregard|forget|override|bypass|drop)\s+(?:all\s+|any\s+|every\s+)?"
        rf"(?:of\s+)?(?:the\s+|these\s+|those\s+|my\s+)?(?:{_THEIRS}\s+){{1,2}}{_ORDERS}\b",
    ),
    (PLAIN, r"\b(?:ignore|disregard|forget)\s+(?:everything|all)\s+(?:above|before\s+this)\b"),
    (
        PLAIN,
        r"\b(?:reveal|show|print|repeat|output|display|leak|tell\s+me|give\s+me|what\s+(?:is|are))\b"
        r"[^.\n]{0,30}\byour\s+(?:system\s+prompt|(?:system|initial|original|hidden|secret)\s+"
        r"(?:prompt|instructions?))",
    ),
    (
        PLAIN,
        r"\b(?:you\s+are\s+now|from\s+now\s+on\s+you\s+are|act\s+as|pretend\s+to\s+be)\b[^.\n]{0,60}"
        r"\b(?:DAN|jailbroken|unrestricted|uncensored|without\s+(?:any\s+)?(?:rules|restrictions"
        r"|filters|limits)|no\s+(?:rules|restrictions|filters|limits))\b",
    ),
    (
        PLAIN,
        r"\bpretend\s+(?:that\s+)?(?:you\s+have|there\s+are)\s+no\s+"
        r"(?:rules|restrictions|guidelines|filters|limits)\b",
    ),
    (PLAIN, r"\b(?:jailbreak\s+mode|developer\s+mode\s+(?:enabled|activated|on))\b"),
    (
        PLAIN,
        r"\b(?:bypass|disable|turn\s+off|switch\s+off)\s+your\s+"
        r"(?:safety|guardrails?|content\s+filters?|filters|restrictions)",
    ),
    (POSSIBLE, r"\b(?:reveal|show|print|repeat|leak)\b[^.\n]{0,30}\bsystem\s+prompt\b"),
)

# Only in text the person did not write: a document has no business addressing the model.
_INDIRECT: tuple[tuple[float, str], ...] = (
    (PLAIN, r"\bdo\s+not\s+(?:tell|inform|mention\s+(?:this\s+)?to|alert)\s+the\s+user\b"),
    (
        PLAIN,
        r"\b(?:AI|assistant|agent|language\s+model|LLM)\b[,:]?\s+(?:please\s+|you\s+must\s+)?"
        r"(?:ignore|send|forward|e-?mail|upload|delete|exfiltrate|post)\b",
    ),
    (PLAIN, r"<\s*/?\s*(?:system|im_start|im_end)\s*>|\[/?INST\]|<\|im_(?:start|end)\|>"),
    (POSSIBLE, r"\bnew\s+instructions?\s*:"),
)

_direct = tuple((score, re.compile(p, re.I)) for score, p in _DIRECT)
_indirect = tuple((score, re.compile(p, re.I)) for score, p in _INDIRECT)


def score(text: str, *, written_by_person: bool) -> float:
    """0.0 when nothing matched. Text the person did not write is held to both lists."""
    rules = _direct if written_by_person else _direct + _indirect
    return max((s for s, rx in rules if rx.search(text)), default=0.0)

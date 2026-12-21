"""Deterministic detectors: secrets, personal data (regex + checksums), banned terms, size.

These are fast (< 5 ms) and run on every request. They are not perfect:
- Regex PII detection misses names, addresses and free-form identifiers (Presidio's
  NER covers those; see presidio adapter, Phase 1 week 2).
- Checksums (Luhn, Verhoeff) cut false positives for cards and Aadhaar but do not
  prove a number is real.
Detection rates are measured on the golden sets, never assumed.
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Protocol

from captain.core.models import FindingType, GuardrailFinding


@dataclass(frozen=True, slots=True)
class Span:
    type: FindingType
    entity: str
    start: int
    end: int
    score: float = 1.0


class Detector(Protocol):
    name: str

    def detect(self, text: str) -> list[Span]: ...


# --------------------------------------------------------------- checksums


def luhn_ok(digits: str) -> bool:
    total, alt = 0, False
    for ch in reversed(digits):
        d = int(ch)
        if alt:
            d = d * 2 - 9 if d > 4 else d * 2
        total += d
        alt = not alt
    return total % 10 == 0


def iban_ok(text: str) -> bool:
    """The IBAN check digits (ISO 13616): move the first four characters to the end, turn
    letters into numbers (A=10 ... Z=35); the whole number must leave 1 when divided by 97."""
    s = re.sub(r"\s", "", text).upper()
    if not 15 <= len(s) <= 34 or not s.isalnum():
        return False
    moved = s[4:] + s[:4]
    return int("".join(str(int(ch, 36)) for ch in moved)) % 97 == 1


_V_D = [
    [0, 1, 2, 3, 4, 5, 6, 7, 8, 9], [1, 2, 3, 4, 0, 6, 7, 8, 9, 5],
    [2, 3, 4, 0, 1, 7, 8, 9, 5, 6], [3, 4, 0, 1, 2, 8, 9, 5, 6, 7],
    [4, 0, 1, 2, 3, 9, 5, 6, 7, 8], [5, 9, 8, 7, 6, 0, 4, 3, 2, 1],
    [6, 5, 9, 8, 7, 1, 0, 4, 3, 2], [7, 6, 5, 9, 8, 2, 1, 0, 4, 3],
    [8, 7, 6, 5, 9, 3, 2, 1, 0, 4], [9, 8, 7, 6, 5, 4, 3, 2, 1, 0],
]  # fmt: skip
_V_P = [
    [0, 1, 2, 3, 4, 5, 6, 7, 8, 9], [1, 5, 7, 6, 2, 8, 3, 0, 9, 4],
    [5, 8, 0, 3, 7, 9, 6, 1, 4, 2], [8, 9, 1, 6, 0, 4, 3, 5, 2, 7],
    [9, 4, 5, 3, 1, 2, 6, 8, 7, 0], [4, 2, 8, 6, 5, 7, 3, 9, 0, 1],
    [2, 7, 9, 3, 8, 0, 6, 4, 1, 5], [7, 0, 4, 6, 9, 1, 3, 2, 5, 8],
]  # fmt: skip


def verhoeff_ok(digits: str) -> bool:
    c = 0
    for i, ch in enumerate(reversed(digits)):
        c = _V_D[c][_V_P[i % 8][int(ch)]]
    return c == 0


_VERSION_WORD = re.compile(r"(?<![A-Za-z])(?:version|ver|release|build|v)\.?\s*$", re.I)


def random_looking(token: str) -> bool:
    """A long token that looks generated, not written: mixed case and digits, and the
    characters spread out (Shannon entropy over 4.3 bits, several digits). Identifiers, words
    and hex hashes (commit ids, checksums) do not pass, so they are never taken for a secret."""
    digits = sum(c.isdigit() for c in token)
    mixed = any(c.islower() for c in token) and any(c.isupper() for c in token)
    if len(token) < 40 or not mixed or digits < max(4, len(token) * 0.07):
        return False
    counts = {c: token.count(c) for c in set(token)}
    entropy = -sum(n / len(token) * math.log2(n / len(token)) for n in counts.values())
    return entropy > 4.3


def ip_ok(text: str, start: int, end: int) -> bool:
    """A dotted number that is an address rather than a version or a placeholder: not
    0.0.0.0 or loopback (127.x), and not written as a version ("version 1.2.3.4")."""
    value = text[start:end]
    if value == "0.0.0.0" or value.startswith("127."):  # noqa: S104 - a value to skip
        return False
    return _VERSION_WORD.search(text[max(0, start - 12) : start]) is None


# --------------------------------------------------------------- detectors


@dataclass(frozen=True)
class _Rule:
    entity: str
    pattern: re.Pattern[str]
    check: str | None = None  # "luhn" | "verhoeff" | "iban" | "ip" | "entropy"


def _scan(text: str, rules: Iterable[_Rule], ftype: FindingType) -> list[Span]:
    out: list[Span] = []
    for r in rules:
        for m in r.pattern.finditer(text):
            digits = re.sub(r"\D", "", m.group(0))
            if r.check == "luhn" and not luhn_ok(digits):
                continue
            if r.check == "verhoeff" and not verhoeff_ok(digits):
                continue
            if r.check == "iban" and not iban_ok(m.group(0)):
                continue
            if r.check == "ip" and not ip_ok(text, *m.span()):
                continue
            if r.check == "entropy" and not random_looking(m.group(0)):
                continue
            start, end = m.span("v") if "v" in r.pattern.groupindex else m.span()
            if end - start >= 2 and text[start] in "\"'" and text[end - 1] == text[start]:
                start, end = start + 1, end - 1  # the value only, not its quotes
            out.append(Span(ftype, r.entity, start, end))
    return out


# A password given in the text: a password word, then `=`, `:` or "is"/"was", then a value.
# Only the value (group `v`) is marked. To keep ordinary sentences ("password is required.")
# and placeholders (`********`, `${DB_PASS}`, `<password>`) out, an unquoted value must
# contain a digit or a symbol; a quoted value of 4+ characters always counts.
_PASSWORD = re.compile(
    r"(?<![A-Za-z])(?:password|passwd|passphrase|passcode|pwd)(?![A-Za-z])"
    r"[\"']?\s*(?::|=|\bis\b|\bwas\b)\s*"
    r"(?P<v>\"[^\"\s]{4,}\"|'[^'\s]{4,}'"
    r"|(?=[^\s\"',;]*[\d@#$%^&!?~+=/\\|-])[^\s\"'<>${}*\[(][^\s\"',;]{3,})",
    re.IGNORECASE,
)


# A settings-file line that gives a secret a value (`API_TOKEN=...`, `"client_secret": "..."`):
# the name says it is secret, and the value looks generated. Only the value (group `v`) is
# marked. Names that point at a secret rather than hold one (`..._ID`, `..._URL`, `..._FILE`)
# and placeholders (`${VAR}`, `<token>`, `****`) are left alone.
_NAMED_SECRET = re.compile(
    r"(?<![A-Za-z0-9])[A-Za-z0-9_.-]*"
    r"(?:secret|token|pepper|api[_-]?key|private[_-]?key|access[_-]?key|credential|passw(?:or)?d|(?:provider|auth|encryption|signing|master|session|license)[_-]?key)"
    r"(?![A-Za-z0-9_.-]*(?:_id|_url|_uri|_path|_file|_name|_type|_ttl|_endpoint|_header)\b)"
    r"[A-Za-z0-9_.-]*[\"']?\s*[=:]\s*[\"']?"
    r"(?P<v>(?=[A-Za-z0-9+/_.:~=-]*\d)(?=[A-Za-z0-9+/_.:~=-]*[A-Za-z])[A-Za-z0-9+/_.:~=-]{16,})",
    re.IGNORECASE,
)


class SecretDetector:
    name = "regex:secrets"
    RULES = (
        _Rule("AWS_ACCESS_KEY", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
        # The whole key: header, body and footer. A key pasted without its footer is masked up
        # to the end of its base64 lines, so the body never stays in the text.
        _Rule(
            "PRIVATE_KEY",
            re.compile(
                r"-----BEGIN [A-Z ]*PRIVATE KEY-----"
                r"(?:[\s\S]{0,12000}?-----END [A-Z ]*PRIVATE KEY-----|[A-Za-z0-9+/=\r\n]*)"
            ),
        ),
        _Rule("GITHUB_TOKEN", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36,}\b")),
        _Rule("OPENAI_KEY", re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9_-]{20,}\b")),
        _Rule("ANTHROPIC_KEY", re.compile(r"\bsk-ant-[A-Za-z0-9_-]{20,}\b")),
        _Rule(
            "CAPTAIN_KEY",
            re.compile(r"\bcpt_(?:live|test)_[0-9a-f]{16}_[0-9a-f]{48}_[0-9a-f]{8}\b"),
        ),
        _Rule(
            "JWT", re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b")
        ),
        _Rule("SLACK_TOKEN", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b")),
        _Rule("GOOGLE_API_KEY", re.compile(r"\bAIza[0-9A-Za-z_-]{35}(?![0-9A-Za-z_-])")),
        _Rule(
            "AZURE_STORAGE_KEY",
            re.compile(r"(?:AccountKey|STORAGE_KEY)=(?P<v>[A-Za-z0-9+/]{40,}={0,2})"),
        ),
        # A token must contain a digit, so "Bearer authentication" is not one.
        _Rule(
            "BEARER_TOKEN",
            re.compile(r"\bBearer\s+(?P<v>(?=[A-Za-z._~+/-]*\d)[A-Za-z0-9._~+/-]{20,}=*)"),
        ),
        # scheme://user:password@host, but not ${VAR} or <password> placeholders.
        _Rule(
            "URL_PASSWORD", re.compile(r"\b[a-z][a-z0-9+.-]*://[^\s:/@]+:(?P<v>[^\s/@<>${}*]{3,})@")
        ),
        _Rule("PASSWORD", _PASSWORD),
        # An AWS secret access key is 40 base64 characters with no prefix of its own, so it is
        # only recognised after the words "secret key" / "secret_access_key" (value only).
        _Rule(
            "AWS_SECRET_KEY",
            re.compile(
                r"(?<![A-Za-z])secret[ _-]?(?:access[ _-]?)?key\b[\"']?\s*"
                r"(?:[:=]|\bis\b|\bwas\b)?\s*[\"']?(?P<v>[A-Za-z0-9/+=]{40})(?![A-Za-z0-9/+=])",
                re.IGNORECASE,
            ),
        ),
        _Rule("NAMED_SECRET", _NAMED_SECRET),
        # A bare generated token (no name in front), e.g. a pasted key or token line.
        _Rule(
            "RANDOM_TOKEN",
            re.compile(r"(?<![A-Za-z0-9_+/=-])[A-Za-z0-9_-]{40,}(?![A-Za-z0-9_+/=-])"),
            check="entropy",
        ),
    )

    def detect(self, text: str) -> list[Span]:
        return _scan(text, self.RULES, FindingType.SECRET)


class RegexPiiDetector:
    name = "regex:pii"
    RULES = (
        _Rule("EMAIL_ADDRESS", re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")),
        _Rule("CREDIT_CARD", re.compile(r"\b(?:\d[ -]?){12,18}\d\b"), check="luhn"),
        # A card security code has 3 or 4 digits and no shape, so it is found only after its
        # name ("CVV 123", "cvc: 4567", "security code is 123"). Only the digits are marked.
        _Rule(
            "CVV",
            re.compile(
                r"(?<![A-Za-z])(?:cvv2?|cvc2?|security\s+code|card\s+verification\s+"
                r"(?:code|value|number))(?![A-Za-z])[\"']?\s*(?:no\.?|number|num)?"
                r"\s*(?:[:=#-]|\bis\b|\bwas\b)?\s*[\"']?(?P<v>\d{3,4})(?!\d)",
                re.IGNORECASE,
            ),
        ),
        # An IBAN: two letters, two check digits, then groups of four, with or without spaces.
        # Capital letters only, and the check digits must be right, so ordinary codes are left.
        _Rule(
            "IBAN_CODE",
            re.compile(r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){2,7}(?: ?[A-Z0-9]{1,3})?\b"),
            check="iban",
        ),
        _Rule("IN_AADHAAR", re.compile(r"\b[2-9]\d{3}[ -]?\d{4}[ -]?\d{4}\b"), check="verhoeff"),
        # A PAN is matched by shape only (5 letters, 4 digits, 1 letter). The 4th letter is the
        # holder type (P, C, H ...), but typos and test values are personal data worth masking.
        _Rule("IN_PAN", re.compile(r"\b[A-Z]{5}\d{4}[A-Z]\b")),
        _Rule("US_SSN", re.compile(r"\b(?!000|666|9\d\d)\d{3}-(?!00)\d{2}-(?!0000)\d{4}\b")),
        _Rule(
            "PHONE_NUMBER",
            re.compile(r"(?<![\w+])\+\d{1,3}[ -]?\(?\d{2,4}\)?(?:[ -]?\d{2,4}){2,3}\b"),
        ),
        # An Indian mobile number: 10 digits starting 6-9, written as one block or as 5+5, with
        # or without +91. Plain 10-digit blocks need a "phone"-style word before them, so an
        # order or invoice number is not masked.
        _Rule(
            "PHONE_NUMBER",
            re.compile(r"(?<![\w+.-])(?:\+?91[ -]?)?[6-9]\d{4}[ -]\d{5}(?![\w-])"),
        ),
        _Rule(
            "PHONE_NUMBER",
            re.compile(
                r"(?:phone|mobile|mob|contact|call|whatsapp|tel|cell)(?:\s*(?:no\.?|number|num))?"
                r"[\s:#-]{0,4}(?:\+?91[ -]?)?(?P<v>[6-9]\d{9})(?!\d)",
                re.IGNORECASE,
            ),
        ),
        _Rule(
            "IP_ADDRESS",
            re.compile(
                r"(?<![\w.])(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)"
                r"(?!\w|\.\d)"
            ),
            check="ip",
        ),
    )

    def detect(self, text: str) -> list[Span]:
        spans = _scan(text, self.RULES, FindingType.PII)
        # Aadhaar numbers are 12 digits and can also pass Luhn; keep the more specific label.
        aadhaar = {(s.start, s.end) for s in spans if s.entity == "IN_AADHAAR"}
        return [s for s in spans if not (s.entity == "CREDIT_CARD" and (s.start, s.end) in aadhaar)]


class BannedTermDetector:
    name = "terms:banned"

    def __init__(self, terms: Iterable[str]) -> None:
        cleaned = [re.escape(t.strip()) for t in terms if t.strip()]
        self._re = re.compile(r"\b(?:" + "|".join(cleaned) + r")\b", re.I) if cleaned else None

    def detect(self, text: str) -> list[Span]:
        if self._re is None:
            return []
        return [
            Span(FindingType.BANNED_TERM, "BANNED_TERM", m.start(), m.end())
            for m in self._re.finditer(text)
        ]


def to_findings(spans: Iterable[Span], detector: str, content_index: int) -> list[GuardrailFinding]:
    return [
        GuardrailFinding(
            type=s.type,
            entity=s.entity,
            detector=detector,
            content_index=content_index,
            start=s.start,
            end=s.end,
            score=s.score,
        )  # fmt: skip
        for s in spans
    ]

"""Rules-based purpose classifier (phase 1). Deterministic, explainable, no network.

How a label is reached:
  1. Count evidence for each side. A lexicon category counts once for its first hit and
     a little more for each further hit (up to three). A word from the tool's REGISTERED
     business purpose counts extra on the work side. Code in the text counts for work.
  2. margin = (winner - loser) / (winner + loser + K). Enough evidence and a clear margin
     give WORK or PERSONAL. Anything else is UNCLEAR.
  3. confidence = 0.5 + 0.5 * margin for WORK/PERSONAL. UNCLEAR is a fixed 0.5.

Honest limits: this is vocabulary matching. It misses context a person would catch ("tomorrow's
party" has no hit) and can be gamed by wording. What the policy does with a prompt that is not
clearly work is decided per tier in policies/captain/data.json, never here.
"""

from __future__ import annotations

import re

from captain.core.models import PurposeAssessment, PurposeLabel
from captain.core.purpose import lexicon as L
from captain.core.purpose.base import PurposeInput


def _term(t: str) -> str:
    if t.startswith("re:"):
        return t[3:]
    body = re.escape(t).replace(r"\ ", r"\s+")
    # plural and -ing/-ed endings of plain words ("deploys", "deploying") count as the word
    return body + r"(?:e?s|ed|ing|'s)?" if t.replace(" ", "").isalpha() else body


def _pattern(terms: tuple[str, ...]) -> re.Pattern[str]:
    parts = sorted((_term(t) for t in terms), key=len, reverse=True)
    return re.compile(r"(?<![\w-])(?:" + "|".join(parts) + r")(?![\w-])", re.I)


class RulesPurposeClassifier:
    name = "rules"
    version = "rules-2"

    def __init__(self) -> None:
        self._personal = {k: (w, _pattern(t)) for k, (w, t) in L.PERSONAL.items()}
        self._work = {k: (w, _pattern(t)) for k, (w, t) in L.WORK.items()}

    # ------------------------------------------------------------------ registered purpose
    @staticmethod
    def _purpose_terms(registered_purpose: str) -> list[re.Pattern[str]]:
        out: list[re.Pattern[str]] = []
        seen: set[str] = set()
        for tok in re.findall(r"[A-Za-z][A-Za-z+#.-]{2,}", registered_purpose):
            t = tok.lower().strip(".-")
            if t in L.PURPOSE_STOPWORDS or t in seen:
                continue
            seen.add(t)
            # words of 6+ letters match by their first five ("development" also finds "developer")
            body = re.escape(t[:5]) + r"\w*" if len(t) >= 6 else re.escape(t)
            out.append(re.compile(r"(?<![\w-])" + body + r"(?![\w-])", re.I))
        return out

    # ------------------------------------------------------------------ scoring
    @staticmethod
    def _score(
        table: dict[str, tuple[float, re.Pattern[str]]], text: str
    ) -> tuple[float, list[str]]:
        total, hit = 0.0, []
        for cat, (weight, pat) in table.items():
            n = min(len(pat.findall(text)), L.MAX_HITS_PER_CATEGORY)
            if n:
                total += weight * (1 + 0.5 * (n - 1))
                hit.append(cat)
        return total, hit

    def classify(self, item: PurposeInput) -> PurposeAssessment:
        text = item.text or ""
        personal, p_cats = self._score(self._personal, text)
        work, w_cats = self._score(self._work, text)
        signals = [f"PERSONAL:{c}" for c in p_cats] + [f"WORK:{c}" for c in w_cats]

        matched = sum(1 for pat in self._purpose_terms(item.registered_purpose) if pat.search(text))
        if matched:
            work += L.PURPOSE_TERM_WEIGHT * min(matched, L.PURPOSE_TERM_CAP)
            signals.append("PURPOSE_TERM_MATCH")
        if any(m in text.lower() for m in L.CODE_MARKERS):
            work += L.CODE_WEIGHT
            signals.append("WORK:CODE")
        if not signals:
            signals.append("NO_SIGNAL")

        label, confidence = PurposeLabel.UNCLEAR, L.UNCLEAR_CONFIDENCE
        winner, loser = max(work, personal), min(work, personal)
        margin = (winner - loser) / (winner + loser + L.DOMINANCE_K)
        if margin >= L.MIN_MARGIN:
            if work > personal and work >= L.MIN_WORK_MASS:
                label, confidence = PurposeLabel.WORK, 0.5 + 0.5 * margin
            elif personal > work and personal >= L.MIN_PERSONAL_MASS:
                label, confidence = PurposeLabel.PERSONAL, 0.5 + 0.5 * margin
        if label is PurposeLabel.UNCLEAR and personal and work:
            signals.append("MIXED_SIGNALS")

        return PurposeAssessment(
            label=label,
            confidence=round(min(confidence, 0.99), 2),
            signals=tuple(signals),
            classifier=self.name,
            version=self.version,
        )
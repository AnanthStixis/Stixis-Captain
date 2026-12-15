"""Guardrail pipeline by tier (CTO table, Problem 3).

| Stage              | T1    | T2    | T3   | T4  |
|--------------------|-------|-------|------|-----|
| Deterministic      | run   | run   | run  | run |
| Injection patterns | run   | run   | run  | run |
| Personal data      | run   | run   | run  | run |
| Guard model        | run   | run   | run  | off |
| Personal use       | run   | run   | run  | run |
| Work related       | run   | run   | run  | run |

Detection only: this module reports findings. The OPA policy decides block / mask /
log from the findings, and `apply_redaction` performs masking when told to.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

from captain.core.guardrails import injection
from captain.core.guardrails.detectors import (
    BannedTermDetector,
    Detector,
    RegexPiiDetector,
    SecretDetector,
    Span,
    to_findings,
)
from captain.core.guardrails.guard import GuardModel, GuardUnavailableError
from captain.core.guardrails.masking import MaskMap, mask
from captain.core.guardrails.personal_use import (
    PersonalUseClassifier,
    PersonalUseVerdict,
    person_message,
    person_turn,
    person_words,
)
from captain.core.guardrails.personal_use_model import (
    ClassifierUnavailableError,
    PersonalUseModel,
)
from captain.core.guardrails.work import NOT_WORK_RELATED, WorkRelatedClassifier
from captain.core.models import (
    ContentRef,
    FindingType,
    GuardrailFinding,
    RiskTier,
)

GUARD_TIERS = {RiskTier.TIER_1, RiskTier.TIER_2, RiskTier.TIER_3}
# A keyword score this high is clear enough that the model is not asked.
KEYWORDS_SETTLE = 0.7
# A model that rates a message this work-related overrules the keywords' doubt.
WORK_RESCUE = 0.6


@dataclass
class GuardrailReport:
    findings: list[GuardrailFinding] = field(default_factory=list)
    guard_unavailable: bool = False
    oversize: bool = False


class GuardrailService:
    def __init__(
        self,
        guard: GuardModel | None,
        pii: Detector | None = None,
        banned_terms: Sequence[str] = (),
        max_content_chars: int = 400_000,
        personal_model: PersonalUseModel | None = None,
        work_terms: Sequence[str] = (),
    ) -> None:
        self._guard = guard
        self._personal = PersonalUseClassifier()
        self._personal_model = personal_model
        self._work = WorkRelatedClassifier(work_terms)
        self._secrets: Detector = SecretDetector()
        self._pii: Detector = pii or RegexPiiDetector()
        self._banned: Detector = BannedTermDetector(banned_terms)
        self._max = max_content_chars

    @property
    def pii_detector(self) -> Detector:
        return self._pii

    def _flag_oversize(self, text: str, index: int, report: GuardrailReport) -> bool:
        """The per-part size limit; the one place it is decided, for both paths."""
        if len(text) <= self._max:
            return False
        report.oversize = True
        report.findings.append(
            GuardrailFinding(
                type=FindingType.SIZE_LIMIT,
                entity="CONTENT_TOO_LARGE",
                detector="size",
                content_index=index,
            )  # fmt: skip
        )
        return True

    def check_size(self, contents: Sequence[ContentRef]) -> GuardrailReport:
        """Only the size limit; no detector, no guard model, no personal-use check. Used
        for calls whose content is not inspected (an approved API/SDK-bound key)."""
        report = GuardrailReport()
        for i, c in enumerate(contents):
            if c.text is not None:
                self._flag_oversize(c.text, i, report)
        return report

    def inspect(
        self,
        contents: Sequence[ContentRef],
        tier: RiskTier,
        *,
        check_personal_use: bool = False,
        purpose: str = "",
    ) -> GuardrailReport:
        report = GuardrailReport()
        self._run_injection_patterns(contents, report)
        if check_personal_use:
            self._run_personal_use(contents, purpose, report)
        turn = person_turn(contents)
        start = turn[0][0] if turn else 0
        for i, c in enumerate(contents):
            if c.text is None:  # hash-only content cannot be inspected; policy sees no findings
                continue
            if self._flag_oversize(c.text, i, report):
                continue
            for d in (self._secrets, self._pii, self._banned):
                report.findings += to_findings(d.detect(c.text), d.name, i)
            if tier in GUARD_TIERS and _guard_reads(c, before_turn=i < start):
                self._run_guard(c, i, report)
        return report

    def _run_injection_patterns(
        self, contents: Sequence[ContentRef], report: GuardrailReport
    ) -> None:
        """The person's latest message, and what tools brought in since. Earlier turns are
        left alone, so one refused message does not block the rest of the conversation."""
        turn = person_turn(contents)
        start = turn[0][0] if turn else 0
        for i, c in enumerate(contents):
            if i < start or c.text is None or len(c.text) > self._max:
                continue
            if turn and i in turn[0]:
                found = injection.score(person_words(c.text), written_by_person=True)
                entity = "prompt_injection"
            elif not c.trusted and c.role not in ("system", "assistant", "user"):
                found = injection.score(c.text, written_by_person=False)
                entity = "indirect_prompt_injection"
            else:
                continue
            if found:
                report.findings.append(
                    GuardrailFinding(
                        type=FindingType.INJECTION,
                        entity=entity,
                        detector="patterns:injection",
                        content_index=i,
                        score=found,
                    )
                )

    def _run_personal_use(
        self, contents: Sequence[ContentRef], purpose: str, report: GuardrailReport
    ) -> None:
        """Is the message personal, and is it work? Only the person's latest message is
        read: see personal_use.person_turn."""
        turn = person_turn(contents)
        if turn is None:
            return
        picked, text = turn
        found: list[tuple[str, PersonalUseVerdict]] = [
            (self._personal.name, v) for v in self._personal.classify(text, purpose)
        ]
        words, wrapped = person_message(text)
        earlier = any(
            self._work.clearly(person_words(c.text or ""))
            for c in contents[: picked[0]]
            if c.role == "user"
        )
        work = (
            self._work.related(
                words,
                purpose,
                context=wrapped or any(c.role == "tool" for c in contents),
                earlier_work=earlier,
                personal_hint=bool(found),
            )
            if words
            else True
        )
        settled = any(v.score >= KEYWORDS_SETTLE for _, v in found)
        if self._personal_model is not None and words and not settled:
            try:
                verdict = self._personal_model.classify(words, purpose)
            except ClassifierUnavailableError:
                pass  # the keyword result stands
            else:
                found.append((self._personal_model.name, verdict))
                work = work or (verdict.work is not None and verdict.work >= WORK_RESCUE)
        if not work:
            report.findings.append(
                GuardrailFinding(
                    type=FindingType.NOT_WORK_RELATED,
                    entity=NOT_WORK_RELATED,
                    detector=self._work.name,
                    content_index=picked[-1],
                    score=1.0,
                )
            )
        report.findings += [
            GuardrailFinding(
                type=FindingType.PERSONAL_USE,
                entity=v.topic,
                detector=detector,
                content_index=picked[-1],
                score=v.score,
            )
            for detector, v in found
        ]

    def _run_guard(self, c: ContentRef, i: int, report: GuardrailReport) -> None:
        if self._guard is None:
            report.guard_unavailable = True
            return
        try:
            s = self._guard.classify(c.text or "")
        except GuardUnavailableError:
            report.guard_unavailable = True
            return
        # Untrusted content (retrieved docs, tool results, web pages) is the main
        # injection vector; report its score as-is. Policy thresholds decide.
        report.findings.append(
            GuardrailFinding(
                type=FindingType.INJECTION,
                entity="prompt_injection" if c.trusted else "indirect_prompt_injection",
                detector=f"guard:{s.model}",
                content_index=i,
                score=s.injection,
            )  # fmt: skip
        )
        if s.unsafe > 0:
            report.findings.append(
                GuardrailFinding(
                    type=FindingType.UNSAFE,
                    entity="unsafe_content",
                    detector=f"guard:{s.model}",
                    content_index=i,
                    score=s.unsafe,
                )  # fmt: skip
            )


def _guard_reads(c: ContentRef, *, before_turn: bool) -> bool:
    """What the guard model scores. Not the application's own instructions or the model's
    replies: an injection classifier reads any instruction as an attack. Not earlier turns,
    so one refused message does not block the rest of the conversation."""
    if c.trusted and c.role in ("system", "assistant"):
        return False
    return not (before_turn and c.role in ("user", "tool"))


def apply_redaction(
    contents: Sequence[ContentRef], findings: Sequence[GuardrailFinding], mapping: MaskMap
) -> tuple[ContentRef, ...]:
    """Mask PII and secrets in place, using the findings' character offsets."""
    out: list[ContentRef] = []
    for i, c in enumerate(contents):
        if c.text is None:
            out.append(c)
            continue
        spans = [
            Span(f.type, f.entity, f.start, f.end)
            for f in findings
            if f.content_index == i
            and f.type in (FindingType.PII, FindingType.SECRET)
            and f.start is not None
            and f.end is not None
        ]
        out.append(c.model_copy(update={"text": mask(c.text, spans, mapping)}))
    return tuple(out)

"""The contract every purpose classifier implements (rules now, a model later)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from captain.core.models import PurposeAssessment


@dataclass(frozen=True, slots=True)
class PurposeInput:
    """What a classifier is given. `registered_purpose` is the business purpose recorded
    for the AI tool in the AI Register: the yardstick the text is judged against."""

    text: str
    registered_purpose: str
    site: str | None = None


class PurposeClassifier(Protocol):
    name: str
    version: str

    def classify(self, item: PurposeInput) -> PurposeAssessment:
        """Must not raise for ordinary input. Must never put the text, or any word taken
        from it, into the result: signals are category codes only."""
        ...
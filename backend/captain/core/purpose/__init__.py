"""Purpose governance: is this prompt company work, personal use, or unclear?

The classifier only REPORTS (label, confidence, reason codes). It never decides. OPA decides
what to do with that report (policies/captain/decision.rego), the same split as the
guardrail detectors. The rules classifier (rules.py, word lists) is the only one; what happens
to a prompt that is not clearly work is a per-tier setting in the policy data.
"""

from captain.core.purpose.base import PurposeClassifier, PurposeInput
from captain.core.purpose.rules import RulesPurposeClassifier

__all__ = [
    "PurposeClassifier",
    "PurposeInput",
    "RulesPurposeClassifier",
]

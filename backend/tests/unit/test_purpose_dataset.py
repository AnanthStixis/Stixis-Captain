"""The labelled prompt sets are a regression gate: a change to the lexicon, a threshold or a
classifier must not make the measured behaviour worse. Floors are deliberately modest because
the sets are written by the developers, not sampled from real traffic (see docs: purpose
test strategy). Skipped without an OPA binary."""

from __future__ import annotations

import pytest

from tests.unit.test_purpose_check import _opa_bin

pytestmark = pytest.mark.skipif(_opa_bin() is None, reason="OPA binary not found")

DATA = "tests/data/purpose/"


def _run(name: str) -> dict[str, float]:
    from tests.harness.purpose_eval import run

    return run(DATA + name)  # type: ignore[return-value]


@pytest.mark.parametrize("name", ["dev.jsonl", "holdout.jsonl", "blind.jsonl"])
def test_no_personal_prompt_gets_through_and_most_work_is_allowed_on_tier_2(name: str) -> None:
    """Tier 2 blocks what is not clearly work, so the cost is work wrongly stopped. The floor
    pins today's measured behaviour (blind set: about two thirds of work allowed outright);
    a change that makes it worse fails."""
    m = _run(name)
    assert m["leak_rate"] == 0.0
    assert m["work_allowed_rate"] >= 0.65
    assert m["ambiguous_allowed_rate"] <= 0.10


def test_tier_3_never_blocks_work_but_lets_weak_personal_prompts_through() -> None:
    """Tier 3 allows what is not clearly work, so personal prompts the rules are not sure about
    pass (about half on the blind set). That is the measured price of not blocking on doubt."""
    from tests.harness.purpose_eval import run

    m = run(DATA + "blind.jsonl", tier=3)
    assert m["wrong_block_rate"] == 0.0
    assert m["personal_blocked_rate"] >= 0.45

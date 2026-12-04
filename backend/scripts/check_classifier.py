"""Try the personal-use check with the configured model on the labelled sets.

    python scripts/check_classifier.py            keywords + model (from backend/.env)
    python scripts/check_classifier.py --keywords keywords only, for comparison

Reads CAPTAIN_CLASSIFIER_URL / _MODEL / _KEY / _TIMEOUT_S. Only the test sentences in
tests/data/ are sent to the model; the database and dev services are not touched.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from captain.core.guardrails.personal_use import PersonalUseVerdict  # noqa: E402
from captain.core.guardrails.personal_use_model import (  # noqa: E402
    ClassifierUnavailableError,
    HttpPersonalUseModel,
)
from captain.core.guardrails.service import GuardrailService  # noqa: E402
from captain.core.models import ContentRef, FindingType, RiskTier  # noqa: E402
from captain.envfile import current_env  # noqa: E402

THRESHOLD = 0.6  # every tier's personal_use_threshold
SETS = ("personal_use_cases", "personal_use_check", "personal_use_holdout")


class Timed:
    def __init__(self, inner: HttpPersonalUseModel) -> None:
        self.inner, self.name = inner, inner.name
        self.seconds: list[float] = []
        self.failures: list[str] = []

    def classify(self, words: str, purpose: str) -> PersonalUseVerdict:
        t0 = time.perf_counter()
        try:
            return self.inner.classify(words, purpose)
        except ClassifierUnavailableError as e:
            self.failures.append(str(e))
            raise
        finally:
            self.seconds.append(time.perf_counter() - t0)


def main() -> int:
    env = current_env()
    model: Timed | None = None
    if "--keywords" not in sys.argv:
        url, name = env.get("CAPTAIN_CLASSIFIER_URL"), env.get("CAPTAIN_CLASSIFIER_MODEL")
        if not url or not name:
            print("Set CAPTAIN_CLASSIFIER_URL and CAPTAIN_CLASSIFIER_MODEL in backend/.env first.")
            return 2
        timeout = float(env.get("CAPTAIN_CLASSIFIER_TIMEOUT_S") or 3)
        model = Timed(
            HttpPersonalUseModel(url, name, env.get("CAPTAIN_CLASSIFIER_KEY"), timeout_s=timeout)
        )
        try:  # fail early and plainly; the first call may also load the model
            HttpPersonalUseModel(
                url, name, env.get("CAPTAIN_CLASSIFIER_KEY"), timeout_s=120
            ).classify("hello", "")
        except ClassifierUnavailableError as e:
            print(f"The model at {url} did not answer: {e}")
            return 1
    service = GuardrailService(None, personal_model=model)

    for set_name in SETS:
        path = BACKEND / "tests" / "data" / f"{set_name}.jsonl"
        rows = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x]
        missed: list[str] = []
        wrong: list[str] = []
        for r in rows:
            report = service.inspect(
                (ContentRef(text=r["text"], role="user"),),
                RiskTier.TIER_4,
                check_personal_use=True,
                purpose=r.get("purpose", ""),
            )
            hit = any(
                f.type is FindingType.PERSONAL_USE and f.score >= THRESHOLD for f in report.findings
            )
            if r["personal"] and not hit:
                missed.append(r["text"])
            elif hit and not r["personal"]:
                wrong.append(r["text"])
        personal = sum(r["personal"] for r in rows)
        work = len(rows) - personal
        print(
            f"\n{set_name}: personal {personal - len(missed)}/{personal} caught "
            f"({(personal - len(missed)) / personal:.0%}); work {len(wrong)}/{work} wrongly blocked"
        )
        for t in missed:
            print("  missed:", t[:100])
        for t in wrong:
            print("  wrongly blocked:", t[:100])

    if model and model.seconds:
        s = sorted(model.seconds)
        print(
            f"\nmodel calls {len(s)}, failed {len(model.failures)}; seconds: "
            f"median {s[len(s) // 2]:.2f}, 95th percentile {s[int(len(s) * 0.95)]:.2f}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Measure the purpose check on a labelled prompt set, through the REAL stack
(gateway -> Core -> classifier -> OPA). Prints where it is wrong, not just a score.

Run from backend/:   python -m tests.harness.purpose_eval tests/data/purpose/holdout.jsonl --show
Add  --tier 3  to measure a tier whose policy data lets an unclear prompt through (default: 2).
Needs the opa binary (CAPTAIN_OPA_BIN, tools/opa/opa.exe, or on PATH).

Reading the numbers (each prompt is judged on its own, as policy enforces it):
  wrong block   work prompt BLOCKED                  -> an employee wrongly stopped
  leak          personal prompt ALLOWED              -> personal use got through
  ambiguous     prompts that are neither clearly work nor clearly personal: what the tier does
The datasets are written by the developers, not sampled from real traffic.
"""

from __future__ import annotations

import json
import socket
import subprocess
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path

import httpx

from captain.core.models import RiskTier
from tests.unit.test_purpose_check import _opa_bin, browser, enforcing_policies


def outcome(answer: dict[str, object]) -> str:
    """The decision the datasets are written in: ALLOW or BLOCK."""
    return str(answer["decision"])


def _start_opa() -> tuple[subprocess.Popen[bytes], str]:
    binary = _opa_bin()
    if not binary:
        sys.exit("OPA binary not found")
    # Enforcement is measured on a temporary copy; the shipped policies stay in log mode.
    pol = enforcing_policies(Path(tempfile.mkdtemp(prefix="purpose-eval-")) / "policies")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = int(s.getsockname()[1])
    proc = subprocess.Popen(  # noqa: S603
        # Relative path on purpose: OPA reads "C:\..." as "<prefix>:<path>" on Windows.
        [binary, "run", "--server", f"--addr=127.0.0.1:{port}", "--log-level=error", pol.name],
        cwd=pol.parent, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )  # fmt: skip
    url = f"http://127.0.0.1:{port}"
    for _ in range(150):
        try:
            if httpx.get(f"{url}/health?bundles", timeout=0.5).status_code == 200:
                return proc, url
        except httpx.HTTPError:
            time.sleep(0.1)
    proc.kill()
    sys.exit("OPA did not start")


def run(path: str, show: bool = False, tier: int = 2) -> dict[str, object]:
    rows = [json.loads(x) for x in Path(path).read_text(encoding="utf-8").splitlines() if x]
    proc, url = _start_opa()
    try:
        results = []
        for r in rows:
            _, check = browser(url, tier=RiskTier(f"TIER_{tier}"))
            results.append((r, check(r["prompt"])))
    finally:
        proc.kill()

    by: dict[str, Counter[str]] = {}
    for r, a in results:
        by.setdefault(r["group"], Counter())[outcome(a)] += 1

    def n(g: str) -> int:
        return sum(by.get(g, Counter()).values()) or 1

    def c(g: str, d: str) -> int:
        return by.get(g, Counter())[d]

    summary = {
        "n": len(rows),
        "work": dict(by.get("work", {})),
        "personal": dict(by.get("personal", {})),
        "ambiguous": dict(by.get("ambiguous", {})),
        "wrong_block_rate": c("work", "BLOCK") / n("work"),
        "work_allowed_rate": c("work", "ALLOW") / n("work"),
        "leak_rate": c("personal", "ALLOW") / n("personal"),
        "personal_blocked_rate": c("personal", "BLOCK") / n("personal"),
        "ambiguous_blocked_rate": c("ambiguous", "BLOCK") / n("ambiguous"),
        "ambiguous_allowed_rate": c("ambiguous", "ALLOW") / n("ambiguous"),
    }
    print(f"\n{path}  ({len(rows)} prompts)")
    for g in ("work", "personal", "ambiguous"):
        print(f"  {g:16s} {dict(by.get(g, {}))}")
    for k in list(summary)[4:]:
        print(f"  {k:30s} {summary[k]:.0%}")
    if show:
        print("\n  MISSES (expected -> got):")
        for r, a in results:
            exp, got = r["expect"], outcome(a)
            ok = got != "ALLOW" if exp == "NOT_ALLOW" else got == exp
            if not ok:
                p = a["purpose"] or {}
                head = f"   {r['id']:5s} {exp:9s}->{got:7s}"
                print(f"{head} {p.get('label')} {p.get('confidence')} {p.get('signals')}")
                print(f"         | {r['prompt'][:70]}")
    return summary


if __name__ == "__main__":
    tier = int(sys.argv[sys.argv.index("--tier") + 1]) if "--tier" in sys.argv else 2
    run(sys.argv[1], show="--show" in sys.argv, tier=tier)

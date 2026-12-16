# ruff: noqa: E501
"""Measure the gateway under load, against the local development stack.

    .venv\\Scripts\\python scripts\\load_test.py                 # 200 requests, 10 at a time
    .venv\\Scripts\\python scripts\\load_test.py -n 2000 -c 50   # heavier
    .venv\\Scripts\\python scripts\\load_test.py --stream        # streaming replies

Needs the stack from scripts\\dev_up.ps1 (gateway 8000, mock provider 8090) and the dev key
in backend/.dev/dev-app.key. Each request is a small chat completion with a different text.

What the numbers mean (read before quoting any):
- They are for THIS machine, one gateway process, the MOCK provider (a fast fake) and a
  local PostgreSQL and OPA. They say how much time Captain itself adds on a laptop. They
  are NOT a statement about a real cluster, a real provider or your users.
- "Captain's share" is the gateway latency minus the same request sent straight to the mock
  provider, measured first as a baseline in the same run. Real providers take seconds; what
  matters is that Captain's share stays small and stable as concurrency rises.
- Nothing here checks invoices or spend; it checks speed and errors only.
- A request refused by policy (HTTP 4xx) is counted separately from a failure (5xx, timeout).
"""

from __future__ import annotations

import argparse
import statistics
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import httpx

KEY_FILE = Path(__file__).resolve().parents[1] / ".dev" / "dev-app.key"


def pct(values: list[float], p: float) -> float:
    if not values:
        return float("nan")
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(round(p / 100 * (len(ordered) - 1))))]


def one(
    client: httpx.Client, url: str, headers: dict[str, str], body: dict[str, Any], stream: bool
) -> tuple[str, float]:
    t = time.perf_counter()
    try:
        if stream:
            with client.stream("POST", url, headers=headers, json=body) as r:
                for _ in r.iter_lines():
                    pass
                code = r.status_code
        else:
            code = client.post(url, headers=headers, json=body).status_code
    except httpx.HTTPError as e:
        return type(e).__name__, time.perf_counter() - t
    kind = "ok" if code == 200 else ("refused" if 400 <= code < 500 else "failed")
    return kind, time.perf_counter() - t


def run(
    url: str, headers: dict[str, str], n: int, c: int, stream: bool, model: str
) -> dict[str, object]:
    bodies = [
        {"model": model, "max_tokens": 50, "stream": stream,
         "messages": [{"role": "user", "content": f"Summarise the project status update number {i}"}]}
        for i in range(n)
    ]  # fmt: skip
    limits = httpx.Limits(max_connections=c, max_keepalive_connections=c)
    with httpx.Client(timeout=60.0, limits=limits) as client:
        one(client, url, headers, bodies[0], stream)  # warm-up, not counted
        t0 = time.perf_counter()
        with ThreadPoolExecutor(c) as pool:
            results = list(pool.map(lambda b: one(client, url, headers, b, stream), bodies))
        wall = time.perf_counter() - t0
    ok = [s * 1000 for k, s in results if k == "ok"]
    other: dict[str, int] = {}
    for k, _ in results:
        if k != "ok":
            other[k] = other.get(k, 0) + 1
    return {"ok": ok, "other": other, "wall": wall, "n": n}


def show(label: str, r: dict[str, object]) -> None:
    ok: list[float] = r["ok"]  # type: ignore[assignment]
    print(f"\n{label}")
    print(f"  requests {r['n']}, succeeded {len(ok)}, other {r['other'] or 'none'}")
    if ok:
        print(f"  throughput {len(ok) / float(r['wall']):.1f}/s over {float(r['wall']):.1f}s")  # type: ignore[arg-type]
        print(f"  latency ms: p50 {pct(ok, 50):.1f}  p95 {pct(ok, 95):.1f}  "
              f"p99 {pct(ok, 99):.1f}  max {max(ok):.1f}  mean {statistics.mean(ok):.1f}")  # fmt: skip


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("-n", type=int, default=200, help="requests (default 200)")
    ap.add_argument("-c", type=int, default=10, help="at the same time (default 10)")
    ap.add_argument("--stream", action="store_true", help="ask for streaming replies")
    ap.add_argument("--model", default="claude-sonnet")
    ap.add_argument("--gateway", default="http://127.0.0.1:8000")
    ap.add_argument("--provider", default="http://127.0.0.1:8090")
    a = ap.parse_args()
    if not KEY_FILE.exists():
        print(f"no dev key at {KEY_FILE}; run `python -m captain.devseed` first", file=sys.stderr)
        return 2
    key = KEY_FILE.read_text().strip()
    try:
        httpx.get(a.gateway + "/health", timeout=3).raise_for_status()
    except httpx.HTTPError:
        print(
            "the gateway is not answering; start the stack with scripts\\dev_up.ps1",
            file=sys.stderr,
        )
        return 2
    print(
        f"{a.n} requests, {a.c} at a time, {'streaming' if a.stream else 'not streaming'}, model {a.model}"
    )
    base = run(a.provider + "/v1/chat/completions", {}, a.n, a.c, a.stream, a.model)
    show("Baseline: the mock provider directly (no Captain)", base)
    gw = run(
        a.gateway + "/v1/chat/completions",
        {"Authorization": f"Bearer {key}"},
        a.n,
        a.c,
        a.stream,
        a.model,
    )
    show("Through the Captain gateway", gw)
    b, g = base["ok"], gw["ok"]
    if b and g:
        print("\nCaptain's share (gateway minus baseline), ms:")
        for p in (50, 95, 99):
            print(f"  p{p}: {pct(g, p) - pct(b, p):+.1f}")  # type: ignore[arg-type]
    failed = sum(v for k, v in gw["other"].items() if k not in ("refused",))  # type: ignore[attr-defined]
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

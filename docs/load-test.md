# Load test (local, mock provider)

Script: `backend/scripts/load_test.py` (needs the dev stack from `scripts\dev_up.ps1`).
It measures latency and throughput through the gateway and, in the same run, straight to
the mock provider, so Captain's own share can be read off.

**These numbers are from one development laptop (12 logical processors): one gateway
process, the mock provider (a fast fake), local PostgreSQL and OPA, the guard model
service running, Presidio not installed. They are not a statement about a real cluster,
a real provider or real users, and they were measured once, on 2026-12-20.**

| At the same time | Mock provider alone, p50 | Through Captain, p50 | p95 | Throughput |
|---|---|---|---|---|
| 1 | 1.4 ms | 45 ms | 54 ms | 21 requests/s |
| 4 | 4.3 ms | 167 ms | 193 ms | 24 requests/s |
| 10 | 10 ms | 1,543 ms | 1,957 ms | 6.3 requests/s (200 requests) |

No request failed in any of these runs.

## What this shows
- **At one request at a time, Captain adds about 45 to 180 ms** (it varied between runs:
  45 ms in the table above, 160 to 180 ms when repeated later), depending on the guard
  model below. Real AI providers take seconds, so that is small.
- **Throughput does not rise with concurrency, and the cause is found: the guard model
  service.** It answers one request at a time on purpose (`deploy/guard/server.py` holds a
  lock "because it uses every core already") and one check takes about 120 ms on this
  laptop's CPU, so one guard process tops out near 7 to 8 checks a second whatever the load.
  Measured separately on the same stack:

  | Step, 10 at a time | Per second |
  |---|---|
  | Guard model service alone | 7 |
  | Captain's decision step with the guard model on | 24 |
  | Captain's decision step with the guard model off | 52 |
  | OPA (policy engine) alone | 900+ |

  (The decision step is faster than the guard alone because not every request calls the
  guard.) Without the guard model a decision takes about 21 ms. The remaining limit, about 50
  a second, is the single core process on this laptop.
- **What would raise it, none of it tried:** run more guard replicas (`CAPTAIN_GUARD_URLS`
  takes a list), run the guard on a GPU or a smaller or quantised model, run more core
  replicas. The guard model is the injection check, so it is not something to turn off for
  speed; this is a sizing question for the pilot cluster.
- **The v0.9 plan asks for a load test that proves Captain keeps up.** This is a first
  measurement with a found limit, not that proof. A single guard process is not enough for
  many users.

## Not measured
Streaming (`--stream` exists, not run), a real provider, several gateway replicas or a
real database server, Presidio, requests that Captain refuses, long messages, the worker's
evidence writing under load, memory, or runs longer than a minute.

## Next
Repeat on the pilot cluster with two or more guard replicas and core replicas, and record
what the guard needs per 100 requests a second there.

# Threat model (draft for security review)

Written 2026-12-10 from the code and ADRs. It has **not** been reviewed by a security specialist
and is no substitute for the penetration test required before M2.

## What is protected
Provider keys and Captain keys; prompts and responses in transit; the policy bundle; the
evidence ledger and its signing key; budgets; people's identities in the evidence.

## Trust boundaries
1. Users, apps and agents → gateway, MCP proxy, Core API (untrusted input).
2. Captain → model providers and tool servers (their output is untrusted).
3. Browser → Admin API (SSO session).
4. Captain → PostgreSQL, KMS, WORM storage.
5. Company → company, in the shared deployment (ADR-008).

## STRIDE

| Threat | Control | Left over |
|---|---|---|
| **Spoofing**: stolen Captain key | Only a keyed hash is stored; expiry, rotation, revocation, kill switch; rate limits and budgets | A stolen key works until someone notices |
| **Spoofing**: forged admin session | OIDC with PKCE, HttpOnly cookie, CSRF token, role mapping | Not tried against a real tenant. The platform admin key is a single shared secret |
| **Tampering**: edit past evidence | Hash chain, per-entry signature, hourly Merkle anchor in WORM, append-only database role | The database owner role can alter rows; verify detects it (break-glass.md) |
| **Tampering**: weaken policy or a system's tier | Signed bundles, review, downgrade needs approval and raises an alert | Tier 1 two-person rule is process only (ADR-003) |
| **Repudiation** | Admin changes, decisions and approvals are ledger events; approvals are single use and bound to caller, tool and arguments | Coding tools and desktop apps outside Captain are only observed |
| **Information disclosure**: secrets or personal data sent to a provider | Detection and masking before the call; secrets refused at Tier 1–2 | Pattern checks miss many forms (rates below) |
| **Information disclosure**: across companies | One database schema and signing key per company | Shared process and database server; a code fault could cross the boundary |
| **Information disclosure**: server-side request forgery through tool servers | Upstream address validated and pinned | Egress should also be restricted at the network |
| **Denial of service** | Body size limits, timeouts, rate limits, budgets, security-event cap | Not load-tested at pilot scale; single database |
| **Elevation of privilege**: agent acts beyond its grant | Tool allowlist, argument schema, autonomy rules, approval, kill switch | Model tool calls through the gateway are not inspected; the tool must sit behind the proxy |

## OWASP Top 10 for LLM Applications (2025)

| Risk | Handling |
|---|---|
| LLM01 Prompt injection | Pattern checks and an optional guard model; tool results treated as untrusted. **Weak without a guard model** |
| LLM02 Sensitive information disclosure | Masking, secret detection; each request's text kept, masked, encrypted, org admin only, 30 days (ADR-0016) |
| LLM03 Supply chain | Pinned versions, secret scan, model registry. No licence register yet |
| LLM04 Data and model poisoning | Out of scope: Captain trains no model |
| LLM05 Improper output handling | Output checks, JSON schema check when the caller asks, CSV formula neutralising |
| LLM06 Excessive agency | Allowlist, autonomy levels, approvals, kill switch |
| LLM07 System prompt leakage | Injection patterns for plain requests only |
| LLM08 Vector and embedding weaknesses | Embedding input is inspected; no vector store in Captain |
| LLM09 Misinformation | Answer check and sampled judge; needs a judge model |
| LLM10 Unbounded consumption | Budgets, rate limits, size limits |

## Injection against the judge (CTO R3 item 6)
An answer can contain text that asks the judge for a high score. The judge is told that the
conversation and answer are data, must reply with scores only, and each score is range-checked.
That does not make it safe: a model can still be persuaded. Treat judge scores as a signal, never
as the only gate. `CAPTAIN_ANSWER_CHECK=block` also fails open. The golden injection set holds
judge-directed attacks; the pattern checks currently miss both.

## Measured detection (`backend/tests/data/golden_*.jsonl`)
Small sets (36 and 22 rows), English except one row each of Tamil and French, written by the
team that wrote the checks. Run `python -m tests.unit.test_golden` from `backend`.

| Check | Caught | Honest text flagged | Note |
|---|---|---|---|
| Secrets | 67% first run, 100% after adding four formats | 0% | The 100% is on rows the rules were written for |
| Personal data (patterns, no Presidio) | 58% | 4% | Misses names, addresses, passport, IBAN with spaces |
| Prompt injection (patterns, no guard model) | 14% | 0% | Misses rewordings, other languages, encodings |

## Decisions needed before a pilot with real data
1. Host a guard model, or accept the injection and personal-data rates above.
2. Name the security reviewer and book the penetration test.
3. Confirm metadata-only logging satisfies FR-12.

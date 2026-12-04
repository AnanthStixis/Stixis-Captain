# ADR-009: Block personal use (company AI is for work only)

- Status: Accepted 2026-12-04. Keyword layer: built. Model layer: built, not yet tried with a real model.
- Related: ADR-003 (signed policy), ADR-005 (in-perimeter judge)
- Not in the reference documents: added for a client requirement.

## Requirement
A Captain key must not be used for personal work, for example "what is the school fees in this city". Such requests are refused with a clear message.

## Decision
1. Captain classifies, OPA decides. The detector emits `PERSONAL_USE` findings (a topic and a score). `decision.rego` blocks with `PERSONAL_USE_DETECTED` when a score reaches the tier's `personal_use_threshold` (0.6) and the tier's `personal_use` is `block`. All four tiers block by default; set a tier to `log` to record only.
2. Only the person's latest message is read. System prompts, replies, tool results, tool calls, text sent for embedding, and the context blocks coding tools add are skipped.
3. The AI Register **purpose** exempts its own topic: a travel desk may plan trips.
4. Two layers:
   - Keyword topics (`captain/core/guardrails/personal_use.py`): always on, fast, no dependency.
   - Optional model (`CAPTAIN_CLASSIFIER_URL`, `CAPTAIN_CLASSIFIER_MODEL`): an OpenAI-compatible chat model inside the client's perimeter, asked only when keywords do not settle it. Never a hosted model. If it fails, the keyword result stands.
5. The refusal reads: "Blocked: this looks like personal use (<topics>). Company AI access through Captain is for work only. If this request is for your work, please contact your Captain administrator."
6. Evidence records the topic and count, never the text.

## How good the keyword layer is
Measured on sets in `backend/tests/data/`, all written by us, not taken from real traffic.

| Set | When first scored | Personal requests caught | Work requests blocked |
|---|---|---|---|
| `personal_use_check.jsonl` | before the patterns were widened for it | 20 of 58 (34%) | 1 of 48 |
| `personal_use_holdout.jsonl` | before the last widening | 25 of 37 (68%) | 0 of 26 |

After widening, all three sets score higher (99%, 98%, 76%) with no work request blocked, but those figures include patterns written after reading the misses. **Expect keywords alone to miss a third or more of new phrasings, and most requests in other languages.** For wider coverage, configure the model layer.

Before relying on a model, run `backend/scripts/check_classifier.py` against it and look at the wrongly blocked work requests and the failed calls, not only the catch rate.

## Consequences
- Some work that sounds personal will be refused. The person is told why; the administrator can exempt it through the register purpose, or set the tier to `log`.
- In a shared chat, only the latest message counts, so one refused message does not block the ones after it. A tool that merges a refused message into the next one may be refused twice.
- Policy bundle version is 0.2.0. OPA must be restarted (development) or a new signed bundle published (production).
- Tell staff this check exists before switching it on.

## Addendum: technical use only
The client then asked that only coding and technical chats be allowed. This is an allow-list added beside the personal-use topics:
- `captain/core/guardrails/technical.py` reads the person's latest message and emits a `NON_TECHNICAL` finding when nothing marks it as technical. OPA blocks with `NON_TECHNICAL_BLOCKED` when the tier's `non_technical` is `block` (all four tiers). A personal-use refusal is reported first.
- Only a message made entirely of greetings or short go-aheads passes without a technical signal. Earlier turns are not carried over.
- No register-purpose exemption: a system used for non-technical business work needs its tier set to `log`, which affects every system of that tier.
- Keywords only, English only, and not measured on real traffic. The classifier model is not asked.
- Policy bundle version is 0.3.0.

## Rollout advice
Start with `personal_use: "log"` for a week, read what would have been blocked on the Activity page, then switch to `block`.

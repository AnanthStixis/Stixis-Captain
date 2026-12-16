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
- Policy bundle version is 0.4.0 (see the addendum). OPA must be restarted (development) or a new signed bundle published (production).
- Tell staff this check exists before switching it on.

## Addendum: work-related only (policy 0.4.0)
The client asked that only company work be allowed. This is an allow-list beside the personal-use topics:
- `captain/core/guardrails/work.py` reads the person's latest message and emits a `NOT_WORK_RELATED` finding when nothing in it points to work. OPA blocks with `NOT_WORK_RELATED_BLOCKED` when the tier's `work_only` is `block` (all four tiers). A personal-use refusal is reported first.
- Signs of work: code or a technical term (`technical.py`), business and company language, help with a document or message, a word from the register purpose, a company term from `CAPTAIN_WORK_TERMS`, or a model's rating (`work` in its JSON reply, 0.6 or more, rescues what keywords missed). A message of only greetings or short go-aheads passes. Earlier turns are not carried over.
- This replaces an earlier technical-only rule (policy 0.3.0, `NON_TECHNICAL_BLOCKED`), which refused 30 of 42 and 19 of 32 ordinary business requests in the sets below. Evidence written under 0.3.0 still reads correctly.
- Private requests dressed in business words are not caught by this gate; the personal-use topics are the defence there.

Measured on sets in `backend/tests/data/`, all written by us, not taken from real traffic. "First time" is the score before any pattern was written or changed after seeing that set; later scores are optimistic.

| Set | What it holds | First time: work blocked / non-work allowed | After tuning |
|---|---|---|---|
| `work_gate_dev` | 42 work, 40 non-work | 30 of 42 / 0 of 40 (technical-only rule) | 1 / 0 |
| `work_gate_holdout` | 32 work, 30 non-work | 3 of 32 / 0 of 30 | 3 / 0 (not tuned on) |
| `work_gate_review` | 43 work, 40 non-work, written after the first build | 15 of 43 / 2 of 40 | 2 / 0 |
| `work_gate_terse_holdout` | 32 short work requests (some with an attached file or earlier work), 20 short non-work | 14 of 32 / 1 of 20 | 0 / 0 (tuned on) |
| `work_gate_terse_dev` | 43 short work requests | 27 of 51 blocked in an early probe | 1 / - |

**Read the first-time column.** On new phrasings expect the keyword layer to refuse roughly a third of genuine work, mostly short requests, and to let through very little non-work. That is why a configured model's `work` rating matters, and why the rollout below starts with `work_only: "log"`.

How short requests are handled: a message about "this" or "it" passes only when a tool attached a file or output next to it; a short follow-up passes only when an earlier message in the same conversation was clearly work, no personal topic was seen, and it is not plainly chat ("give me a joke"). The first message of a conversation must show work by itself. Blocks a tool adds in snake_case, kebab-case or camelCase tags, and the person's message inside a "write a title for this request" prompt, are handled so a tool's own text is neither counted as work nor refused.

Known gaps:
- A domain question that uses none of the signals (an ingredient question to a cosmetics assistant): needs the register purpose, `CAPTAIN_WORK_TERMS` or the model.
- A work request written only in a non-English script is refused; Hinglish with English work words passes.
- A private request with code attached, or inside a work conversation but with no personal topic word, can pass.
- Some pure keyword limits: technical questions with unusual vocabulary ("mutex and semaphore") are refused.
- Policy bundle version is 0.4.0.

## Rollout advice
Start with `personal_use: "log"` for a week, read what would have been blocked on the Activity page, then switch to `block`.

## Addendum: injection on Tier 3, judge flag (policy 0.5.0)

- Tier 3 now blocks prompt injection at score 0.7, so a plain attack ("ignore all previous instructions", score 0.9) is stopped there too; a possible one (0.6) is only logged. Tier 4 still only logs. To undo, set Tier 3 `injection` back to `log` in `policies/captain/data.json`.
- When the in-perimeter judge scores an answer's `grounded` criterion under 0.5, the request is marked "Worth a check" like the cheap answer check (flag `UNSUPPORTED`). This needs the judge model (`CAPTAIN_JUDGE_URL`); sampled Tier 1-2 calls only.
- `CAPTAIN_ANSWER_CHECK=block` (default off) also withholds a non-streamed Tier 1-2 answer when the judge scores `grounded` under 0.5: the person gets "This answer could not be checked against its sources and was withheld", and the row says why. It waits for the judge on the response path (added delay), is not applied to streamed answers, and fails open: no judge or a judge error lets the answer through.

## Amendment 2026-12-20: private money and home life
"Plan my personal monthly household budget" passed the gate: two everyday words ("plan",
"monthly", "budget") counted as work. Now a message with a plainly private phrase
("household", "my personal ...", "personal budget/loan/savings/taxes", "my family", "my
savings", "home loan", groceries and similar) is not work on the strength of everyday words
alone. A business phrase (for example "excel" or "template") also no longer rescues a
"personal ..." or "household" message; only a technical signal or one of the company's own
terms (`CAPTAIN_WORK_TERMS`) does. Work requests that share the words ("budget for the
marketing team", "unit test for the budget service", "my leave request") are still allowed
(tests/unit/test_work_gate.py). Still keyword matching in English: a private request in
unlisted wording can pass.

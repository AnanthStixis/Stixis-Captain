# ADR-009: Purpose governance, one check for every AI entry point (log-only by default)

- Status: Proposed for team-lead review. **Ships in log-only mode. Enforcement is not enabled and must not be until the gates in section 7 are met.**
- Date: 2026-12-01
- Related: ADR-002 (Core decision API), ADR-003 (signed policy), ADR-005 (what the ledger may hold)

## 1. Problem

Company AI access is for work. Captain already inspects content for secrets, personal data and injection, but not for **purpose**: is this prompt company work, personal use, or unclear? The AI Register already records a business purpose per AI tool (`RegisterEntry.purpose`).

## 2. Design

A classifier **reports**; OPA **decides**. This is the same split the guardrail detectors use. There is one classifier, inside Core, for every entry point. No adapter has its own.

```
adapter marks the person's own prompt (ContentRef.is_prompt) ──► core.decide
   guardrails (secrets, PII, injection) ──► purpose classifier (label, confidence, category codes)
   ──► OPA: secrets/injection first, then
         personal (>= block_min)            → BLOCK  PURPOSE_PERSONAL_USE
         not clearly work, tier says block  → BLOCK  PURPOSE_UNCLEAR
         not clearly work, tier says allow  → continues, recorded
         work (>= allow_min)                → continues
```

- `captain/core/purpose/`: `PurposeClassifier` protocol and `RulesPurposeClassifier` (version `rules-2`): word lists, the AI Register purpose, code markers. No model, no embedding, no external call.
- No new decision type. Decisions stay ALLOW / BLOCK / REQUIRE_APPROVAL / ALLOW_WITH_REDACTION / ALLOW_WITH_LIMITS / OBSERVE_ONLY. Two reason codes: `PURPOSE_PERSONAL_USE`, `PURPOSE_UNCLEAR`.
- `policies/captain/data.json`, per tier: `purpose.mode` (`log` | `enforce`), `applies_to` (channel to kinds of caller), `allow_min`, `block_min`, `unclear` (`block` | `allow`).
- **What happens to a prompt that is not clearly work is the same fail-mode idea as every other control.** Tier 1-2: `unclear: "block"` (what cannot be confirmed does not pass). Tier 3-4: `unclear: "allow"` (it passes and is recorded).
- `POST /v1/browser/check` returns a `purpose` object (label, confidence, signals, classifier, mode, `would_decide`), or `null` when the check is off. There is no justification or review step.

## 3. Entry points

The check runs on any request whose adapter marked the person's own prompt and whose channel and caller kind policy lists in `applies_to`. Switching a channel on is a data change.

| Entry point | Prompt text available | Purpose checked |
|---|---|---|
| Browser extension | yes | yes (listed as shipped) |
| API gateway / SDK | yes (newest user message) | yes, once the channel is listed |
| Core `/core/v1/decide` (SDK, IDE via endpoint) | yes, if the caller marks `is_prompt` | yes, once listed |
| MCP | tool arguments only | no (not a prompt) |
| Claude Code hook | prompt length only | no |
| Desktop agent, vendor telemetry | none | no |

When the check is on and a governed request has no prompt text, the evidence records `purpose_assessed: false`. It is not recorded as "checked".

## 4. Decisions taken (product owner)

1. No REVIEW or justification workflow. Clearly personal prompts are blocked; prompts that are not clearly work follow the tier setting above.
2. Prompt text never reaches the ledger or OPA. The ledger holds label, confidence, category codes, classifier version, mode and `would_decide`.
3. Pilot: a small volunteer team, with management and HR approval, collecting anonymised classification metrics, not raw prompts.
4. Company-account identification is a separate workstream (section 9).

## 5. Behaviour that matters for review

- **Mode.** Every tier ships with `purpose.mode = "log"`. The verdict is recorded and returned, but the decision does not change. `would_decide` (ALLOW / BLOCK) is what enforcement would have done, so false blocks and misses are measured without affecting anyone.
- **A failing classifier never becomes a silent allow.** An exception yields UNCLEAR with confidence 0 and the signal `CLASSIFIER_ERROR`, which follows the tier's `unclear` setting: Tier 1-2 block, Tier 3-4 allow and record.
- **Security findings come first.** Secrets and injection are decided before purpose; work with personal data is still masked.

## 6. Test strategy

- **OPA**: `opa test policies` covers enforcement, log mode, the per-tier `unclear` setting, channel and caller-kind lists.
- **Unit**: classifier golden set; browser, gateway and Core endpoint reaching the same verdict for the same prompt; classifier failure per tier; no-content case; ledger holds no prompt text.
- **Measurement**: three labelled sets in `backend/tests/data/purpose/` (`dev`, `holdout`, `blind`), run by `python -m tests.harness.purpose_eval <file> --show [--tier 3]`; `test_purpose_dataset.py` pins today's numbers as a regression gate.

Measured with enforcement simulated on a temporary copy of the policies:

| | Tier 2 (unclear blocks) | Tier 3 (unclear allows) |
|---|---|---|
| Work allowed outright (blind set) | 68% | 100% |
| Work wrongly blocked (blind set) | 32% | 0% |
| Personal allowed (blind set) | 0% | 50% |

Caveats: all sets were written by the developers, not sampled from real traffic, and are small. A separate check on 91 independent prompts found the rules caught about a third of personal prompts. These numbers are **not** evidence of production accuracy. They show the trade-off: blocking on doubt stops personal use and also stops real work; allowing on doubt does the reverse.

## 7. Gates before enforcement (all required)

1. Validate the classifier on representative real data from the pilot team (anonymised metrics; no raw prompts kept unnecessarily).
2. Measure false blocks and misses on that data, per tier, and agree acceptable limits.
3. Review the reporting that still names the old review counts or lacks `PURPOSE_UNCLEAR` wording (monthly, pilot and evidence reports, `control_map.json`).
4. Decide per channel which `applies_to` entries to switch on, as a signed policy change.

## 8. Known limits

- The rules are vocabulary matching. They miss personal prompts that use no personal wording, and cannot separate a personal project that sounds like work. The lexicon favours engineering and business language, so on Tier 1-2 a work prompt with no recognised words is blocked.
- Channels that carry no prompt text (hook, desktop, telemetry) cannot be purpose-checked.
- A person who works around the extension (another browser or profile, a phone, a direct API call) is outside this check.

## 9. Out of scope: company-account identification

Whether the employee is using an organisation-provided AI account is a separate question from whether a prompt is work. It is a separate workstream with its own implementation and enforcement strategy. Direction for that work: a second, independent signal into OPA (company / personal / unknown account) with its own reason code; network-level enforcement where the vendor supports it (for example ChatGPT Enterprise's allowed-workspace header, added by a proxy), with any browser-side hint treated as advisory because the user controls their own browser.

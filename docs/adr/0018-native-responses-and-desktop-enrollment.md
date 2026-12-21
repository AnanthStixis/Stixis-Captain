# ADR-018: Native Responses API for Codex Desktop, and automatic desktop enrollment

Status: implemented, awaiting live validation (see "Not yet validated").

## 1. Native Responses API through the existing gateway

Codex Desktop speaks the OpenAI Responses API. Captain's `/v1/responses` used to translate it to
chat completions, which loses structure Codex needs (tool calls, reasoning items, long outputs).
With `CAPTAIN_RESPONSES_NATIVE_PROVIDERS=<provider ids>` the gateway forwards the request natively
to those providers. Empty (the default) keeps the old behaviour exactly.

Governance is not duplicated. The request is walked once; every piece of text in it (messages,
earlier turns, tool-call arguments, tool results) becomes a synthetic chat message handed to the
SAME `prepare()` that API/SDK/IDE use (inspection, personal-use rule, masking, policy, budget, rate
limit, route). Masked text is written back by position. Responses are guarded by the same Core
output guard, event by event, for streaming and not. Tool-call arguments are held and released whole
so masked arguments stay valid JSON.

Usage is the provider's own count (`openai_responses` contract), settled exactly once, never
estimated. Desktop traffic is labelled by `X-Captain-Channel: desktop` (a label only).

Fail closed: unknown request structures, images/files, `previous_response_id`, `conversation`
and unknown text-bearing stream events are refused (request) or end the stream with a failure
event (response).

### Limits (stated, also sent in `X-Captain-Governance-Limits`)
- Tool DEFINITIONS and opaque model state (encrypted reasoning, compaction) are forwarded uninspected.
- Inspection of tool-call arguments finds personal data and secrets. It does not decide whether a
  command is allowed to run; use Codex managed rules for that.
- Images are refused (this breaks screenshot-based Computer Use).
- Masked placeholders are not restored in answers.

## 2. Automatic enrollment (device-code pattern)

No employee copies a key or sets an environment variable. The agent asks the gateway for a short
code (`POST /v1/desktop/enroll/start`, fleet key, with a one-time RSA public key), opens
`<console>/enroll?code=…`, the employee signs in as usual and approves, and the agent receives
THAT employee's own key, encrypted to its public key (`poll`). The key is never stored in clear;
codes are hashed, single-use, valid 10 minutes. Approval needs the `desktop:enroll` permission
(role `employee`; admins have all permissions). The issued key is an ordinary inspected key and
is recorded as KEY_ISSUED with `self_service: true`.

Server settings: `CAPTAIN_ENROLL_REGISTER_ID` (required; unset = enrollment refused),
`CAPTAIN_ENROLL_PROJECT_ID`, `CAPTAIN_ENROLL_ENVIRONMENT`, `CAPTAIN_ENROLL_TTL_DAYS`,
`CAPTAIN_PUBLIC_CONSOLE_URL`. No database migration: state uses the existing `api_state` table.

## 3. Provisioning, health and repair (agent 1.2.0)

`desktop/windows` agent: `Captain-Provisioning.ps1` (enrollment, key file, health) and one file per
app in `apps\` (`codex.ps1`: Detect / Provision / Health / Repair). For Codex it writes two marked
blocks into the user's `~/.codex/config.toml` (custom provider = the gateway, key read by Codex's
own `auth.command`). Everything outside the markers is kept. The agent reports
`provisioning` facts; the gateway records `desktop:codex-routing` evidence (OBSERVED when routed,
BYPASS_DETECTED otherwise).

Enforcement honesty: the agent is a provisioning and monitoring component, not a governance engine.
Policy is enforced only in the gateway. Removing the config block is DETECTED (agent at next run, and
the routed hook per request) and repaired, not prevented: no verified Codex managed-requirements key
pins the model provider.

Adding Claude Desktop: add `apps\claude.ps1` with the same four functions. It needs a native
Anthropic Messages adapter in the gateway first (today `/v1/messages` translates to chat).

## Not yet validated (needs a live machine)
- A real OpenAI endpoint accepting Codex's request through the gateway (mock provider only so far).
- That Codex honours `auth.command`, `http_headers` and HTTP-only transport as documented.
- That the `response_id` Codex gives its hook equals the one the gateway served.
- Codex model catalog handling; Windows managed requirements; the PowerShell scripts themselves.

## Separate pending improvement: work/personal classifier
Findings from the scratch study (not implemented, existing classifier unchanged): the keyword
classifier blocks roughly 57-63% of unseen legitimate work questions that use no listed keyword,
and wrongly allows 60-73% of personal prompts that contain technical words. A word-list extension
gave no real gain; a personal-anchor rule halved false allows but wrongly blocked about 40% of
consumer-product work prompts. No keyword-only variant reaches low error on both sides; a
model-based classifier is a separate decision.

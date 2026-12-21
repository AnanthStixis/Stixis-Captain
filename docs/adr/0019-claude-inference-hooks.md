# ADR-0019: Claude Enterprise inference hooks

Status: accepted (mock-validated; not yet validated against a live Claude Enterprise organisation)

## Context
Employees use the signed-in Claude Desktop app with a company Claude subscription. Anthropic does not let a signed-in app be routed through a gateway: the desktop app sets its own base URL, and gateway use needs third-party mode, which replaces the sign-in and bills the company's own API account. So for subscription users Captain cannot be Mode 1 (Inline). Anthropic's own pre-inference control for Claude Enterprise is **Inference hooks**: Anthropic POSTs the conversation to a customer endpoint and waits for `allow` or `deny`.

## Decision
Add one thin adapter, `POST /v1/hook/claude/inference`, to the existing gateway. It translates; the Core decides.

- **Protocol only in the adapter** (`api_gateway/claude_hook.py`): Standard Webhooks signature, frame reading, verdict shape. No inspection, scoring or policy lives there.
- **One decision path:** the frame becomes a `GovernanceRequest` (channel `HOOK`, action `WEB_SUBMIT`, the person's text as the prompt, attachments and tool results as untrusted content) and goes through `core.decide`, so the guardrails, OPA policy, personal-use and purpose checks, kill switches and evidence are the ones every other channel uses.
- **Verdict:** allow only when the Core permits and nothing needs masking. Anthropic cannot rewrite a prompt, so a decision of "allow with redaction" becomes **deny** with a reason that says the message was not sent. The adapter never says it masked anything.
- **Two credentials, two jobs:** the signature proves the caller is Anthropic; a custom header `Authorization: Bearer <key>` (Anthropic supports static custom headers) selects the Captain context, through the existing key authentication and a `claude-hook` role. Neither identifies the employee.
- **Who is the employee:** the frame's `actor.email_address` (or tagged id) goes through the existing `ActorMap`, the same `CAPTAIN_ACTOR_MAP_FILE` the Claude usage importers use. A new Core method `acting_as(ctx, principal_id)` re-binds the key's context to that person (team, roles, attributes), so policy, kill switches and evidence apply to them. An unmapped person is still inspected, under the hook's context, and recorded as a hash.
- **Evidence:** the decision is recorded as `OBSERVED` (the prompt is not routed through Captain). The hook records **no tokens, no cost and no call count**. Usage and spend come only from the existing vendor importers (`anthropic_claude_enterprise`), which stay separate from governed usage, so nothing is counted twice.
- **Failure:** an internal fault answers `deny` (200) by default, because Anthropic's own default failure handling is allow. A bad signature or key is a plain 401/403 (a configuration error, not a decision).
- Unknown event types, the connection test and the circuit-breaker recovery prompt (`source.application == "config-test"`) get `allow`, as the protocol requires. File frames also get `allow`: file checks are not implemented, and Anthropic's **Check files** must stay off.

## Consequences
- Claude Desktop under subscription is **Mode 2 (Connected) plus a vendor-side pre-send check**, not Mode 1. It cannot mask, cannot see responses, and cannot tell Claude Desktop from claude.ai in a browser (`source.application` is `claude-ai` for both).
- Only Claude Enterprise with an Owner can turn it on, and the gateway must be publicly reachable over HTTPS on port 443.
- The Core gains one small additive method (`acting_as`) on the gateway contract. No existing channel changes.
- No new classifier, model, risk tier or engine.

## Not validated live
Field names and behaviour come from Anthropic's beta documentation (read 2026-12-21). Not yet observed against a real organisation: the exact frames Claude Desktop sends, which `source.application` Desktop reports, whether `actor.email_address` is always present, the effect of the failure setting, Cowork and Claude Code coverage, and latency.

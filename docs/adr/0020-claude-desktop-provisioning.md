# ADR-020: Claude Desktop (Code tab) prompt check, provisioned by the desktop agent

Status: implemented; awaiting live validation (see "Not yet validated").

## Decision
Governing a person's own Claude subscription cannot route through the gateway (Claude Desktop's
signed-in app has no gateway setting outside third-party mode). The one documented, local
prompt-interception mechanism is a Claude Code hook: Anthropic documents that the Desktop app and
the CLI read the same settings, hooks included, and that a `UserPromptSubmit` hook can block a
prompt. So:

- `POST /v1/hook/claude/check` (gateway) decides a prompt with the same Core, OPA policies and
  guardrails as every other channel. Channel HOOK, coverage OBSERVED, `routed_via_captain: false`,
  no tokens or cost. The hook cannot rewrite, so "mask" becomes a block that says it was not sent.
- `desktop\windows\claude\Captain-ClaudeHook.ps1` (and `ide/claude-code/captain_hook.py` with
  `CAPTAIN_PROMPT_CHECK=1`) call it. Both fail closed and never cut an over-long prompt.
- `desktop\windows\apps\claude.ps1` provisions it: detect, provision, health, repair, remove.
  The agent is a provisioning and monitoring component; it decides nothing about prompts.
- One personal key per employee for all desktop apps (`~/.captain/key`). Enrollment accepts the
  `claude` app and issues the same kind of key; an existing key is reused, never duplicated, and
  the machine-level fleet key is never used for prompts.
- The daily report gains `claude_provisioning`, recorded as `desktop:claude-hook` evidence
  (OBSERVED when entry, script, address and key all hold; otherwise BYPASS_DETECTED).

## Limits (stated, not hidden)
- Code tab only. The Chat and Cowork tabs run no local hooks: unsupported, not governed.
- A first message of a session is sent separately to title the session. Anthropic documents that
  a blocked first message can still reach the inference provider (stated for third-party mode;
  not documented for a personal account, so treat it as possible). No supported setting prevents it.
- A person can edit their own settings. Detected and repaired at the next agent run, not prevented.
  For enforcement, IT deploys the hook in Claude Code managed settings.
- `CLAUDE_CODE_ENTRYPOINT` (which app ran the hook) is undocumented by Anthropic: it is kept as a
  client-reported detail and never used to decide anything or to relabel the channel as Desktop.
- No usage, tokens or cost come from this path. Usage for subscriptions comes only from vendor
  importers (Enterprise) and is never estimated here.

## Not yet validated
PowerShell scripts parse-checked and run only on a Windows machine; hook execution inside the real
Desktop Code tab, Windows shell behaviour, and monitoring/repair are validated live, not in unit tests.

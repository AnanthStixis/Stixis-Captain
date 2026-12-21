# Claude Desktop: what Captain governs today, and what is still unproven

Status written 2026-12-21. Terms: **implemented** (code exists), **unit-tested** (automated tests with isolated fixtures, no live system), **live-validated** (seen working on a real machine or account), **vendor-limited** (Anthropic offers no supported mechanism).

## Coverage by account and tab

| Claude Desktop surface | Personal / Team account | Enterprise account |
|---|---|---|
| **Code tab** prompt check (work allowed; personal-use, secrets, personal data, injection blocked) | Local hook through the Desktop Agent. Implemented, unit-tested. **Not live-validated in Claude Desktop**: the Free plan has no Code tab | Same local hook, plus the organisation-wide inference hook. Implemented, unit-tested, awaiting Enterprise validation |
| **Chat tab** prompts | **No supported interception mechanism identified.** Not governed. The agent can only report that Claude Desktop is installed or running | Inference hook. Implemented, unit-tested, awaiting Enterprise validation |
| **Cowork** prompts | Not governed (no local hook is documented for Cowork) | Inference hook (Anthropic lists `cowork` as a source). Implemented, unit-tested, awaiting Enterprise validation |
| Per-person model, token and vendor-reported cost | Not available | Analytics importer. Implemented, unit-tested, awaiting Enterprise validation |
| Per-person activity and audit evidence | Not available | Activity importer and Compliance API importer. Implemented, unit-tested, awaiting Enterprise validation |

Captain does **not** claim full governance of Claude Desktop on a personal account. Personal-use blocking is applied wherever a supported local hook exists, for every account type; the account-type setting never switches governance off.

## What was live-validated on a real machine (personal account, Free plan)
- The Desktop Agent detected Claude Desktop, moved the person's invalid `~/.claude/settings.json` to a uniquely named backup (nothing overwritten), and wrote one Captain `UserPromptSubmit` hook (block on failure). The hook script and its config were installed and reuse the person's existing key.
- The installed hook script was run by hand against the live gateway with a personal-use prompt and was blocked (exit 2, company-policy message).
- A work prompt and a personal prompt typed into the **Chat** tab were not blocked. That is expected: Chat has no local hook.

**The manual hook run is not Claude Desktop activity.** It was started from PowerShell with a placeholder session id and without the `CLAUDE_CODE_ENTRYPOINT` value Claude Desktop sets, so its Activity record has an empty entrypoint. It proves the hook script, gateway, policy and attribution path. It does not prove that Claude Desktop runs the hook.

## Not live-validated
- Claude Desktop executing the hook, and a real Claude reply being allowed through it (needs a plan with the Code tab).
- The first-message title request: Anthropic says Desktop sends a session's first message separately to generate its title, so a blocked first prompt may still reach Anthropic. Not tested here.
- Everything in the Enterprise column above.

## Existing provisioning gap: the desktop-agent service identity (independent of account type)
- The agent's daily report (`POST /v1/desktop/report`) and enrollment start require a key whose principal has the role `desktop-agent`.
- In this repository nothing supported creates that principal. The console Keys page issues keys for people and apps only, the role is not assignable through the Users page or the admin API, and only `backend/captain/devseed_desktop.py` (a development seed script) creates it. The agent guide says to ask Stixis or the platform team.
- Observed: the agent run with a person's key was rejected with HTTP 403 `this key may not send desktop reports`.
- Effect: hook provisioning works, but the agent's report is rejected, so no `desktop:claude-hook` configuration evidence (OBSERVED or BYPASS_DETECTED) reaches the dashboard, and agent-started enrollment cannot start.
- The Claude inference-hook key has the same gap: it needs a principal with the role `claude-hook`.
- No change has been made. Closing the gap is a product decision about how service identities are created.

## When the Enterprise account is available
1. Decide how the `claude-hook` and `desktop-agent` service identities are provisioned (gap above). Live validation of the hook cannot start without the first.
2. Gateway: public HTTPS address; set `CAPTAIN_CLAUDE_ACCOUNT_TYPE=enterprise`, the hook signing secret, optional tenant id and `CAPTAIN_ACTOR_MAP_FILE` (Claude account email to Captain person).
3. In claude.ai (Owner or Primary owner): configure the inference hook with the endpoint and the `Authorization` header (see `claude-inference-hooks.md`), start in Shadow mode, run Test connection.
4. Send a work prompt, a personal-use prompt and a prompt containing a secret in Chat, Cowork and Code. Check Activity: decision, person, source application, and that no tokens or cost appear on hook records.
5. Importers: set `ANTHROPIC_ANALYTICS_KEY` and `ANTHROPIC_COMPLIANCE_KEY` in the environment and add `claude-enterprise`, `claude-work` and `claude-compliance` to `CAPTAIN_IMPORTS`. Analytics data for a day appears about 13:30 UTC the next day. Check per-person tokens and cost on the Usage pages ("Not Available" where Anthropic reports none).
6. Raise rollout to 100 % and switch off Shadow mode only after the checks above.

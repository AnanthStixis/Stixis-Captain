# Claude Enterprise: prompt checks with Inference hooks

**What Captain gets:** before a governed prompt reaches Claude, Anthropic sends it to Captain and waits for **allow** or **deny**. Captain checks it with the same guardrails and policies as every other channel (secrets, personal data, prompt injection, personal use). Employees keep signing in to Claude with their own company Claude account: nothing is installed on their computers and no separately billed API is used.

**What it is not:** it is a pre-send check on what Anthropic sends, not a gateway. Claude's traffic does not pass through Captain.

| | Supported |
|---|---|
| Work prompt allowed, personal-use or prohibited prompt blocked | Yes |
| Secrets, personal data, prompt injection found | Yes, and **denied** |
| **Masking** sensitive text before it reaches Claude | **No.** Anthropic's hooks cannot rewrite a prompt. Where policy says "mask", Captain denies the prompt and tells the employee it was **not sent**. It never says it was masked |
| Who sent it | The employee's Claude account email, matched to a Captain person (see below) |
| Tokens, model usage and spend | Not from the hook. They come from the **vendor usage importers** (Analytics API), shown separately as vendor-reported |
| Claude's answers | Not checked (Anthropic sends prompts and tool calls, not the final answer) |
| File uploads | Not checked (leave Anthropic's **Check files** off) |
| Images only, voice, saved preferences, project documents | Not sent by Anthropic, so not checked |

Claude Desktop, claude.ai on the web, the mobile apps, Cowork and Claude Code all use the same organisation-wide hook. Anthropic reports `claude-ai` for web, desktop and mobile alike, so Captain cannot tell Claude Desktop from claude.ai in a browser.

## Before you start
- **Claude Enterprise.** Not available on Team, Pro, the API, Amazon Bedrock or Google Cloud.
- A person with the **Owner** or **Primary owner** role in claude.ai (Admin cannot configure it).
- A **public HTTPS address on port 443** for Captain's gateway, with a certificate from a public authority. Private addresses, `localhost`, redirects and tunnel services (ngrok and similar) are refused by Anthropic. Allow inbound requests from Anthropic's outbound ranges `160.79.104.0/21` and `153.61.216.0/21`.
- A Captain **hook key**: a key whose person has the role `claude-hook` and whose AI system allows no models (ask Stixis or your platform team). Developers: `python -m captain.devseed_claude_hook`.
- **Who is who** (see next section).

## Who is who
Anthropic sends the employee's Claude account email. Captain matches it to a Captain person with the **same map file the Claude usage importers use** (`CAPTAIN_ACTOR_MAP_FILE`, JSON: `{"alice@company.com": "<captain person id>"}`, case-insensitive), so a person's prompt checks and imported usage land on one person. The map may also list Anthropic's account id.

A Claude user who is **not in the map** is still checked with all the same rules. They are recorded under the hook's own system and as a short hash, never as an email. Fix it by adding them to the map.

## Set up
1. Set on the gateway (the secret is shown once in step 5, so set these after it):
   - `CAPTAIN_CLAUDE_HOOK_SECRET`: the `whsec_...` signing secret (or `CAPTAIN_CLAUDE_HOOK_SECRET_FILE`: a path to a file holding it). While rotating, keep the old one in `CAPTAIN_CLAUDE_HOOK_SECRET_PREVIOUS`.
   - `CAPTAIN_CLAUDE_HOOK_TENANT_ID` (optional): Anthropic's organisation id; other organisations' requests are refused.
   - `CAPTAIN_ACTOR_MAP_FILE`: the people map above.
   - `CAPTAIN_CLAUDE_HOOK_FAIL_CLOSED` (default on): if Captain itself cannot decide, answer **deny**.
2. In claude.ai: **Organization settings → Data and privacy → Allow for your organization**, then **Inference hooks → Configure**.
3. **Endpoint URL:** `https://<your-captain-gateway>/v1/hook/claude/inference`
4. **Custom request headers:** add `Authorization` with the value `Bearer <the hook key>`. (Anthropic stores it encrypted and never shows it again.)
5. Save, store the **signing secret** (shown once), then set it on the gateway (step 1) and restart.
6. **Test connection** must report an allow verdict.
7. **Failure handling:** Anthropic's default is **Allow the request**, which lets prompts through uninspected if Captain cannot be reached. Choose **Block the request** if that is not acceptable. Keep **Validate tool calls** and **Check files** off unless you have tested them (files are not checked by Captain).
8. Start in **Shadow mode** (verdicts are recorded, nothing is blocked), review **Activity**, then turn on enforcement and raise **Requests inspected** to 100 %.

## Test it
Send in Claude: a normal work question (allowed), a personal request such as "Plan my birthday party" (denied with the company-policy message), and a message with a secret (denied with "was not sent"). Each decision is recorded as **Observed** (Captain did not route the prompt) against the right person, and appears on **Activity**. **Usage → vendor** shows that person's tokens and cost from the Analytics API, with cost "Not Available" when Anthropic did not report one.

## What the numbers mean
- **Prompt checks** (Activity): Captain's decisions on prompts Anthropic sent. They carry no tokens and no cost, and are never added to governed spend or call counts.
- **Vendor-reported usage** (Usage): tokens and cost as Anthropic reports them through the Analytics API. Cost is Anthropic's figure, not Captain's calculation. If Anthropic reports none, it shows **Not Available**, never 0 and never an estimate.
- Captain does not calculate an "API-equivalent" cost for subscription usage.

## Which Claude account type, and what it can supply
Anthropic has no API that reports a key's account type, so state it once on the gateway and worker: `CAPTAIN_CLAUDE_ACCOUNT_TYPE=personal|team|enterprise`. When it is set, a Claude source that account type cannot supply is refused at start-up with a clear message (and the hook secret is refused on a non-Enterprise account). When it is not set nothing is checked.

| What | Personal | Team | Enterprise |
|---|---|---|---|
| Code tab / Claude Code local hook (Desktop Agent installs it; blocks work/personal/sensitive prompts on the employee's computer) | Yes | Yes | Yes |
| Inference hook: Chat, Cowork, Claude Code, set once for the whole organisation (this page) | No | No | Yes |
| Claude Code analytics (`claude-code`, Admin API key) | No | Yes | Yes |
| Per-person, per-model tokens and vendor-reported cost (`claude-enterprise`, Analytics key) | No | No | Yes |
| Per-person activity counters (`claude-work`, Analytics key) | No | No | Yes |
| Audit-log activity per person (`claude-compliance`, Compliance Access Key) | No | No | Yes |

On a personal or Team account the **Chat and Cowork tabs are not governed**: Claude Desktop has no local hook for them. Captain reports that as a gap; it does not claim coverage.

## Compliance API importer (activity evidence)
Add `{"source": "claude-compliance"}` to `CAPTAIN_IMPORTS` and set `ANTHROPIC_COMPLIANCE_KEY` (a Compliance Access Key with `read:compliance_activities`, or an Admin API key; never inside `CAPTAIN_IMPORTS`). Per person and day it records how many audit-log activities Anthropic logged and how many of each type. It reads only people (`user_actor`); API-key and admin actors are not people and are skipped. It carries no tokens, no cost and no prompt text, so it can never double-count the hook decisions or the Analytics figures. The log has no backfill before your organisation enabled it. The same command-line importer works: `python -m captain.integrations.telemetry claude-compliance --day YYYY-MM-DD`.

## Tokens, model usage and cost
Per person and model, from the Analytics API (`claude-enterprise`), shown as **vendor-reported**: Captain does not calculate or estimate either figure; an unreported figure is **Not Available**, never 0.

## Duplicates: what is prevented and what is a deliberate overlap
Prevented: Anthropic retrying a hook delivery (same answer, one record); re-running an importer day (one id per vendor, person and day; the ledger ignores a repeat); Analytics revisions (newest revision only, never summed); the Compliance, activity and token importers each have their own vendor name and are never added together.
Not merged: on an Enterprise organisation a prompt typed in the Code tab can be checked twice, once by the organisation-wide inference hook (`platform: claude`, `enforcement: inference_hook`) and once by the local hook (`platform: claude-code`, `enforcement: prompt_check`). Both are kept on purpose: the local hook also covers a computer where the person is signed in with an account outside your organisation, which the inference hook cannot see. They are labelled differently so they can be told apart.

## Limits to know
- **Beta.** Anthropic says field names, request shapes and headers may change.
- A prompt over the gateway's body limit (10 MB) is rejected and handled by Anthropic's failure setting.
- Only **new** content is checked on each request (the new message and tool results since the last reply). Earlier turns were checked when sent, so anything sent before the hook was on, or outside the inspected percentage, is not rechecked.
- An employee can still use a personal Claude account on a computer: that is outside your organisation's hook. Use the desktop agent and your identity provider to find it.
- Responses and file uploads are not checked.

# Captain desktop agent for Windows (v1)

Observe-only: it reports which AI desktop apps are installed or running and which MCP servers they use outside Captain. It never blocks anything and never sends content. Full description, decisions and limits: `docs/adr/0006-desktop-agent-feasibility.md`.

**Before deploying to employees:** the client must confirm employee notice (and consultation where required) for device-level metadata.

## Try it (no sending)
```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\Invoke-CaptainDesktopAgent.ps1 -CaptainUrl https://captain.corp.example -DryRun
```
It prints exactly what would be sent.

## Install for an employee (no key, no commands)
Download the agent from **Connect Your Tools** and double-click `Install-CaptainDesktopAgent.cmd`. A page opens where the person signs in and approves the code; Codex Desktop and Claude Desktop are then set up and reporting, using the person's own key. The package carries a time-limited install code that can only *ask* to enrol: a signed-in person must still approve, and the code opens nothing else.

No server settings are needed. The package address is the company's own address. The register entry is the one already authorised on the person's own Captain key (an administrator's `CAPTAIN_ENROLL_REGISTER_ID` still wins when set). Codex Desktop keys use the native Responses API on any real OpenAI or Azure OpenAI provider (`CAPTAIN_RESPONSES_NATIVE_PROVIDERS` still works for other keys).

Closed QA network over plain http only: when the deployment is already in its explicit QA mode (`CAPTAIN_PUBLIC_SCHEME=http`, or `CAPTAIN_DESKTOP_QA_ALLOW_HTTP=1`), the package carries `allowInsecureHttp`, and only the desktop agent, its Claude hook and its Codex check accept http. Production stays https-only.

## Install for a user with a fleet key (existing deployments)
```powershell
.\Register-CaptainDesktopAgent.ps1 -CaptainUrl https://captain.corp.example -KeyFile \share\captain\desktop-fleet.key
```
Runs at logon and daily at 12:00. Remove with `.\Register-CaptainDesktopAgent.ps1 -Uninstall`.

**Intune:** deploy `Register-CaptainDesktopAgent.ps1` as a PowerShell script in **user** context (or as a Win32 app with `-Uninstall` as the uninstall command), with the fleet key placed where the script can read it.

## The fleet key
One key for the whole fleet. Its principal has the `desktop-agent` role and its AI Register entry allows **no models and no tools**, so the key can only send desktop reports. Revoking it stops all agents at once.

Server settings (gateway): `CAPTAIN_PUBLIC_HOSTS` (comma list of Captain host names: MCP servers on these are correctly governed and not reported) and optionally `CAPTAIN_DESKTOP_ACTOR_MAP` (a JSON file mapping `user@corp` or `DOMAIN\user` to Captain principal ids; unmapped users are hashed).


## Automatic setup of AI apps (agent 1.2.0)

Besides reporting, the agent connects supported apps (Codex Desktop first) to the Captain gateway.
Per person it needs nothing typed: on the first run it opens a Captain page with a short code, the
person signs in and approves, and the agent receives that person's own key. Afterwards it checks
every run that the app is still pointed at Captain, and puts Captain's block back if it was removed.

Server first: set `CAPTAIN_ENROLL_REGISTER_ID` (and the other `CAPTAIN_ENROLL_*`), `CAPTAIN_PUBLIC_CONSOLE_URL`,
`CAPTAIN_RESPONSES_NATIVE_PROVIDERS`; give employees the `employee` role (they see only the approval page).
Then deploy `Register-CaptainDesktopAgent.ps1` with the package (user context; it copies
`Captain-Provisioning.ps1` and `apps\`). `-NoProvision` keeps the agent report-only; `-ProvisionApps claude` (or `codex`) limits one run to that app. Details and
limits: `docs/adr/0018-native-responses-and-desktop-enrollment.md`.

Check the scripts parse on a Windows machine before rollout:
`Get-ChildItem -Recurse -Filter *.ps1 | % { $e=$null; [void][Management.Automation.Language.Parser]::ParseFile($_.FullName,[ref]$null,[ref]$e); "$($_.Name): $($e.Count) errors" }`


## Claude Desktop (agent 1.3.0)

The same agent also sets up Claude Desktop's **Code tab** (`apps\claude.ps1`): it adds one
`UserPromptSubmit` hook to `~/.claude/settings.json` that asks the Captain gateway whether each
prompt may go to Claude (work allowed; personal use, secrets, personal data and prompt injection
blocked). It reuses the person's existing Captain key (`%USERPROFILE%\.captain\key`), so a
person who already connected Codex is not asked again, and nothing about their Claude sign-in or
subscription changes. No model request is routed through Captain.

- Their other settings and hooks are kept; running it twice adds nothing; a `settings.json` that
  is not valid JSON is moved to a new, never-overwritten `settings.json.captain-invalid-<time>`.
- The agent re-checks every run (entry, hook script, Captain's address, key) and puts Captain's
  entry back if it was removed or changed. This is detection and repair, not prevention.
- The hook fails closed: if Captain cannot be reached, the prompt is not sent.
- Remove Captain's entry again: dot-source `apps\claude.ps1` and run `Remove-ClaudeProvision`.
- **Not covered:** Claude Desktop's Chat and Cowork tabs run no local hooks. Claude also sends the
  first message of a session separately to title it, so a first prompt can reach Anthropic even if
  the hook blocks the turn. `onFailure` needs Claude Code 2.1.295 or later.

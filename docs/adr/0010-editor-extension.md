# ADR-010: The editor extension: stops, folder projects, agent tools and daily reports

- Status: Accepted 2026-12-10. Built and unit-tested (extension 0.2.0); not yet run inside VS Code.
- Related: ADR-002 (Core Decision API), ADR-004 (MCP proxy), ADR-008 (shared Captain)
- Source: Master Prompt §5 (IDE Adapter) and the gaps in `docs/ide-test-plan.md`.

## Requirement
Extension 0.1.0 showed the AI system and tier of the developer's key. It left four gaps:
1. It said "Captain: AI-DEV · Tier 3" while an emergency stop or a used-up budget refused every call, and showed only "gateway error" when the AI system had been retired.
2. It used one key whatever folder was open. The reference asks for the project and application to come from the workspace.
3. Agent tools (MCP) were set up by hand.
4. Administrators could not see which extension versions run, or which editors are set up wrongly.

## Decision
1. **Stops in the status.** `GET /v1/governance/status` adds two fields:
   - `stops`: the emergency stops that refuse some or all of the caller's calls. That means stops on the caller, its key, application, project, AI system or organisation, any channel stop, and stops on models it may use. Each gives scope, target, reason and since, never who switched it on. Stops on a single tool or tool server are not listed; they show when that tool is called.
   - `mcp_url`: the address the console's downloads use for agent tools (`CAPTAIN_PUBLIC_MCP_URL`).

   The extension also reads `/v1/usage` and turns both into warnings:
   - **Red:** a stop on its own scope or on every model it may use, a stop on the API channel (Copilot's Captain model, Continue), or a used-up budget.
   - **Yellow:** a stop on the IDE or MCP channel (Claude Code, agent tools: the chat still works), one stopped model, or a budget 80% used.
   - **"Access refused":** status itself answers 403 (a retired AI system, or a project or application switched off). The gateway's reason is shown.
2. **Keys stay bound to one project.** A key still binds to exactly one project, application and environment, and the Core still refuses conflicting hints.
   - The folder declares what it is for in `.vscode/settings.json` (`captain.project`, `captain.application`, `captain.environment`), written by **Captain: Link Folder to Key's Project**.
   - The extension keeps one key per project. In a linked folder it uses that project's key; otherwise it uses the default key, the one set most recently. It warns when the key in use is for another project, application or environment.
   - The folder never changes what a call is charged to: the key does. Letting a folder choose the project for one key would let anyone who can edit a repository charge AI use to another project, and the key's fixed binding is what makes the evidence trustworthy.
3. **Where the key goes is a user setting only.** `captain.gatewayUrl`, `captain.allowPlainHttp` and `captain.mcpUrl` have `application` scope. A repository's committed settings cannot send the key to another address.
4. **Agent tools.** **Captain: Set Up Agent Tools (MCP) for This Folder** writes a `captain` server to the folder's `.vscode/mcp.json`:
   - The key is a VS Code input (`Authorization: Bearer ${input:captain-key}`). VS Code asks for it once and keeps it in its secret storage, so the file never holds a key and can be committed.
   - Other servers are kept. Those that do not go through Captain are named before an existing file changes, and an existing file changes only after the developer agrees.
   - A file with comments is never rewritten. The result is opened for the developer to copy in instead.
   - An MCP address on this computer is refused when the gateway is on another one, because an install that never set `CAPTAIN_PUBLIC_MCP_URL` hands out the local default.
5. **Daily report.** The extension sends `POST /v1/ide/report` once a day, and again the same day only with something not yet sent that day.
   - **Contents:** extension version, editor and editor version, a hash of the editor's own machine id, and setup problems from a closed list (`plain_http`, `project_mismatch`, `application_mismatch`, `environment_mismatch`). Never folder names, file paths, setting values or the key.
   - **Recorded as:** `ide.reported` evidence for the key's own person (channel IDE, no usage). The same report is recorded once a day, and at most 20 a person a day.
   - **Not AI use:** `call.observed` would count it as AI use in coverage and call counts.
   - **Console:** **Connect your tools → VS Code** shows the latest report per person and computer.
   - **Opt-out:** each person can turn it off with `captain.reportHealth`.

## Not done
- Not run inside VS Code. The logic and the wiring are unit-tested against a fake `vscode` module, and the report format was checked against the gateway's validation.
- Copilot's custom model and Continue keep their own key. A folder's project changes what the extension checks and warns about, not what those tools send.
- The MCP command writes VS Code's file. Cursor and Windsurf read agent tools from their own files.
- The console shows the last report, not proof that the extension is still installed: a developer can turn reports off or remove the extension.

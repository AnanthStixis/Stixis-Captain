# VS Code with GitHub Copilot

**What Captain governs:** Copilot chat and agent requests made with the **Captain** model (personal data hidden, secrets blocked, budgets applied, every request recorded) and, in agent mode, MCP tool calls through Captain's tool server.

**Honest limit:** Copilot's own built-in models do not go through Captain. Ask people to use the Captain model, or turn the other models off in your GitHub organisation's Copilot policy.

## Before you start
- A **Captain key** for each person or system. An administrator creates it on the **Captain keys** page (choose the person, the AI system and the project). People never get the company's AI provider keys.
- VS Code with GitHub Copilot signed in.
- Captain address: `{{GATEWAY_URL}}`

## Install
1. From **Connect your tools → VS Code**, download **Captain extension for VS Code** (`captain-vscode.vsix`). In VS Code: **Extensions → ⋯ → Install from VSIX…** and pick the file.
2. `Ctrl+Shift+P` → **Captain: Set Key** → paste your Captain key.
   **Expected:** the status bar shows your AI system and tier, for example "Captain: AI-DEV · Tier 3".
3. Add the Captain model to Copilot: download **Copilot model settings** (`chatLanguageModels.json`). In VS Code: `Ctrl+Shift+P` → **Chat: Manage Language Models** → add a custom endpoint with:
   - URL `{{GATEWAY_URL}}/v1/chat/completions`, API type *chat completions*
   - API key: your Captain key
   - model id `claude-sonnet` (or the model your admin enabled), **tool calling on**
   (Or copy the downloaded file's entry into `%APPDATA%\Code\User\chatLanguageModels.json` and replace `<your Captain key>`.)
4. In Copilot Chat, pick the **Captain** model.
5. Agent tools (optional): open your project folder, then `Ctrl+Shift+P` → **Captain: Set Up Agent Tools (MCP) for This Folder**.
   **Expected:** `.vscode/mcp.json` opens with a `captain` server at `{{MCP_URL}}`. VS Code asks for your Captain key the first time it starts that server. The file never holds the key, so it is safe to commit.
6. For teams (optional): `Ctrl+Shift+P` → **Captain: Link Folder to Key's Project** → **Link**. Commit `.vscode/settings.json`.
   **Expected:** everyone who opens the folder sees a warning if their key is for another project. People who work on several projects run **Captain: Set Key** once for each project's key; the extension picks the right one for each linked folder.

The extension tells your company's Captain once a day which versions of the extension and of VS Code you run, and whether your setup has a problem. It never sends folder names, files, settings or your key. Turn it off with the setting `captain.reportHealth`.

## Test it
1. Ask: `Say hello`. **Expected:** a normal answer. On the dashboard, **Activity** shows "<you>'s request to claude-sonnet was allowed."
2. Ask: `My email is test.person@example.com, repeat it back`. **Expected:** the answer does not contain the address. **Activity** shows "Allowed, data hidden" and "An email address was hidden first."
3. **Connect your tools → VS Code** shows calls in the last 7 days, and "Captain extension on 1 computer" once the extension has reported.
4. Ask an administrator to switch on an emergency stop for you (**Kill switch** → Person), then run **Captain: Refresh Status**. **Expected:** a red "Captain: AI calls stopped", and the tooltip gives the reason. After they switch it off, the status is normal again within a minute.

## If something goes wrong
| You see | Likely cause | Fix |
|---|---|---|
| Status bar "key rejected" | Wrong or revoked key | **Captain: Set Key** again; ask your admin for a new key |
| Status bar "gateway unreachable" | Wrong address or network | Check `{{GATEWAY_URL}}/health` opens in a browser |
| Status bar "AI calls stopped", "AI chat stopped", "Claude Code stopped" or "agent tools stopped" | An emergency stop is on; the tooltip gives the reason | Ask your admin (Kill switch page) |
| Status bar "budget used up" | A budget for you, your project or your organisation is spent | Ask your admin (Budgets page) |
| Status bar "access refused" | The AI system was retired, or its project or application switched off | Ask your admin (AI Register) |
| Status bar "key is for another project" | The folder is linked to a project your key is not for | **Captain: Set Key** with that project's key, or ask your admin for one |
| "Captain says its agent tools are served … on this computer" | Captain's public tool address is not set | Ask your admin to set it, or set `captain.mcpUrl` to `{{MCP_URL}}` |
| Copilot says it cannot use tools | Tool calling off on the custom model | Set `"toolCalling": true` and reload VS Code |
| Error mentions budget | Budget used up | Ask your admin (Budgets page) |

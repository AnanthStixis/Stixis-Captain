# Cursor

**What Captain covers:** agent tool calls (MCP), and chat that uses your own base URL.

**Before you choose chat:** Cursor sends requests through Cursor's own servers. So chat works only if your Captain address (`{{GATEWAY_URL}}`) is a public `https://` address, and your text reaches Cursor before Captain can check or mask it. A `localhost` or internal address will not work. Cursor's built-in models do not go through Captain.

**You need:** Cursor, and your Captain key (from your administrator).

## Install agent tools
1. Above these steps, download **MCP settings for Cursor**.
2. Save it as `%USERPROFILE%\.cursor\mcp.json` (if the file exists, add the `captain` entry inside `mcpServers`).
3. Set your key once, then restart Cursor:
```powershell
[Environment]::SetEnvironmentVariable("CAPTAIN_AGENT_KEY", "<your Captain key>", "User")
```

## Install chat (public address only)
1. In Cursor open **Settings**, then **Models**.
2. Paste your Captain key as the **OpenAI API key**, and turn on **Override OpenAI Base URL** with `{{GATEWAY_URL}}/v1`.
3. Add a custom model with the exact model name your AI use allows.

## Optional: status extension
Open **Extensions**, choose **Install from VSIX…**, pick `captain-vscode.vsix`, then run **Captain: Set Key**.

## Test it
1. In Agent mode ask the agent to use a Captain tool. **Expected:** it runs, and **Activity** shows the tool call.
2. If you set up chat, pick your custom model and ask `Say hello`. **Expected:** an answer, and the request appears on **Activity**.

## If something goes wrong
| You see | Fix |
|---|---|
| "Problem reaching OpenAI" | The address is not reachable from the internet. Use a public one, or use agent tools only |
| The tool server asks you to sign in | `CAPTAIN_AGENT_KEY` is not set; set it and restart Cursor |

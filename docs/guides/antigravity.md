# Google Antigravity

**What Captain covers:** agent tool calls (MCP) only. Antigravity has no documented setting for your own chat model, so its own chat does **not** go through Captain.

**You need:** Antigravity, your Captain key (from your administrator), and tools allowed on your AI use.

## Install
1. Above these steps, paste your Captain key and download **MCP settings for Antigravity**.
2. In Antigravity open the agent panel's **…** menu, choose **MCP Servers**, **Manage MCP Servers**, then **View raw config**.
3. Put the `captain` entry from the downloaded file inside `mcpServers`, and save. The file now holds your key: do not share or commit it.
4. Optional status extension: open **Extensions**, choose **Install from VSIX…**, pick `captain-vscode.vsix`, then run **Captain: Set Key**.

## Test it
1. Ask the agent to use a Captain tool. **Expected:** it runs, and **Activity** in Captain shows the tool call.

## If something goes wrong
| You see | Fix |
|---|---|
| No Captain tools | Restart the server from **Manage MCP Servers**; check the tool is allowed on your AI use |
| The server is refused | The key is wrong or revoked; download the file again with a new key |

# VS Code with GitHub Copilot

**What Captain covers:** Copilot chat and agent requests made with a **Captain** model. Copilot's own built-in models do not go through Captain.

**You need:** VS Code with Copilot signed in, and your Captain key (from your administrator, on the **Captain keys** page).

## Install
1. Above these steps, paste your Captain key and download both files.
2. In VS Code open **Extensions**, click **⋯**, choose **Install from VSIX…** and pick `captain-vscode.vsix`.
3. Press `Ctrl+Shift+P`, run **Captain: Set Key** and paste your key. **Expected:** the status bar says "Captain" with your AI use.
4. Press `Win+R`, type `%APPDATA%\Code\User` and press Enter. Put `chatLanguageModels.json` in that folder. If the file is already there, open it and add the Captain entry inside the outer `[ ]`.
5. Restart VS Code, open Copilot Chat and pick a **Captain** model.

## Test it
1. Ask `Say hello`. **Expected:** a normal answer, and it appears on **Activity** in Captain.
2. Ask `My email is test.person@example.com, repeat it back`. **Expected:** the answer does not contain the address, and Activity shows "Allowed, data hidden".

## Optional: agent tools
Download **MCP settings for VS Code** (`mcp.json`) into your project's `.vscode` folder. It reads your key from the `CAPTAIN_AGENT_KEY` environment variable, so the file never holds a key. Set it once, then restart VS Code:
```powershell
[Environment]::SetEnvironmentVariable("CAPTAIN_AGENT_KEY", "<your Captain key>", "User")
```

## If something goes wrong
| You see | Fix |
|---|---|
| "key rejected" | Run **Captain: Set Key** again, or ask for a new key |
| "gateway unreachable" | Check `{{GATEWAY_URL}}/health` opens in a browser |
| "budget used up" or "AI calls stopped" | Ask your administrator |
| The model says it is not approved | Pick a model your AI use allows |

The extension tells your company's Captain once a day which versions you run and whether setup has a problem, never files, folder names or your key. Turn it off with the setting `captain.reportHealth`.

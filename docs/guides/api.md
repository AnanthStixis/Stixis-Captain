# Direct API (any tool whose AI address you can change)

**What Captain governs:** any tool or code that speaks the OpenAI, Anthropic or Gemini API: point it at Captain instead of the provider, with a Captain key instead of the provider key.

| Format | Address to use |
|---|---|
| OpenAI chat completions / responses / embeddings | `{{GATEWAY_URL}}/v1` |
| OpenAI image generation / text to speech | `{{GATEWAY_URL}}/v1` (`images.generate`, `audio.speech.create`) |
| Anthropic messages | `{{GATEWAY_URL}}` (Anthropic SDK `base_url`) |
| Gemini | `{{GATEWAY_URL}}` (google-genai `http_options.base_url`) |

Image generation and text to speech need the model allowed for your AI system and a price per image or per 1M characters (or token prices, for image models that report tokens). Transcription and image edits are not offered: Captain cannot check audio or image input before it reaches the provider.

## Test it
```powershell
curl.exe {{GATEWAY_URL}}/v1/chat/completions -H "Authorization: Bearer <your Captain key>" -H "Content-Type: application/json" -d '{"model":"claude-sonnet","messages":[{"role":"user","content":"Say hello"}],"max_tokens":20}'
```
**Expected:** a normal answer, and the response headers include `X-Captain-Decision: ALLOW`. **Activity** shows the request.

## Keys without content checks (off by default)
An administrator can register a key for **a direct API application** or **an application using the SDK**. Captain then does not check that key's prompts and replies (no personal-data or secret detection, no masking, no risk score). Usage, budgets, rate limits, the kill switch, the model allow-list, the size limit and the evidence record still apply, and the record says the content was not checked.

- It is **off unless your platform team has switched it on** (setting `CAPTAIN_ALLOW_INSPECTION_EXEMPT_KEYS=1`) and the architecture owner has approved it. While it is off, every key is checked as usual, including keys registered earlier.
- **The setting is read when each Captain process starts.** Changing it needs a restart of every Captain gateway and admin process; it is not reloaded live. Until a process is restarted it keeps its old behaviour, so after switching it off, restart the gateways first (see runbooks.md, section 10).
- It is not available for Tier 1-2 or EU AI Act high-risk AI systems. If a system is raised to Tier 1-2 later, its keys are checked again straight away.
- **The key records what the administrator registered it for, not which program actually calls.** Captain cannot tell, so give such a key only to the application it was registered for. A key registered this way and used inside a coding tool would not be checked.
- Creating one needs an approval reference, is recorded, and raises a critical alert.
- **Rolling back the database migration that adds this (0020) permanently removes every key's registration.** Those keys then become normal, checked keys; re-registering means issuing new keys.
- The Keys page shows two different things: what a key was **registered for**, and whether its content is **checked right now**. A registered key is still checked when the setting is off or its AI system is Tier 1-2 or high-risk.

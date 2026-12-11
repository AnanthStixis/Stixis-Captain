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

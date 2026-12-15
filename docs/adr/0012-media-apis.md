# ADR-012: Image generation and text to speech through the gateway

- Status: Accepted 2026-12-10. Built and tested against the mock provider; not yet tried with a real image or speech model.
- Related: ADR-001 (Core first), ADR-009 (personal use)
- Source: `IMPLEMENTATION_PLAN.md` §7, E3 ("More API types: ... media").

## Requirement
The gateway governed chat, embeddings, the Anthropic Messages API, the Responses API and Gemini. Image and audio requests had no route, so teams that needed them went to the provider directly, outside Captain.

## Decision
1. **Govern what Captain can inspect first.** Two endpoints are offered, both OpenAI-compatible, so the official SDKs work unchanged:
   - `POST /v1/images/generations`: the prompt is text.
   - `POST /v1/audio/speech`: the text to speak, and the optional voice instructions, are text.

   They go through the same path as chat. The key resolves the AI system; the model must be allowed for it; kill switches, attribute rules and guardrails apply. Personal data is masked before the provider sees the text, the budget is reserved first and settled afterwards, and the call is recorded.
2. **Refuse what Captain cannot inspect.** These answer `501 NOT_SUPPORTED` with the reason, instead of passing content through unchecked:
   - `POST /v1/audio/transcriptions` and `/v1/audio/translations`: audio input.
   - `POST /v1/images/edits` and `/v1/images/variations`: image input.

   Image or audio parts inside chat messages, realtime and batch remain refused, as before.
3. **Prices.** A model's price gains two optional fields, set on **Models & tools → Set price**:
   - **Per image**: for image models that report no token usage (for example dall-e-3). When set, it is used instead of token prices.
   - **Per 1M characters**: for speech. The provider reports no usage for speech, so the cost is computed from the characters sent and marked as estimated.

   Token-priced image models (for example gpt-image-1, which reports token usage) need only the normal token prices. A model with no price of the right kind is refused with `MODEL_NOT_PRICED` before the provider is called.
4. **Budget.** The reservation is the most the call can cost:
   - **Per image:** the images requested × the price per image.
   - **Per token:** the prompt, plus the largest image's output tokens (6,240) × the images requested.
   - **Speech:** the characters × the price per 1M characters.

   The call is then settled on what came back: the images returned, or the tokens the provider reports.
5. **Limits.** At most 4 images per request and 32,000 prompt characters; at most 4,096 characters to speak. Unknown fields are refused, because one could carry an image or text Captain has not inspected. Streaming partial images and speech as server-sent events are not offered.

## Consequences
- **Masked speech:** masked personal data in speech is spoken as its placeholder (for example "PERSON_1"). Audio cannot be unmasked afterwards. Image prompts are masked the same way.
- **Output not inspected:** generated images and audio are not checked. Their input was checked before it left Captain.
- **Models have no kind:** an image or speech model that an AI system allows also appears in `/v1/models` and in the Continue configuration, which list every allowed model.

## Not done
- Transcription, image edits and image variations: they need an audio or image check that runs inside the client's boundary.
- Inspecting generated images or audio.
- Image and speech helpers in Captain's own SDKs. The official OpenAI SDKs already work against the gateway.

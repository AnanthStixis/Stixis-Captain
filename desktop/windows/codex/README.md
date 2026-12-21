# Captain hook for the Codex desktop app

Checks each prompt before it reaches the model and reports each request's tokens. Employees keep their own ChatGPT sign-in; nothing about authentication or billing changes.

- `Captain-CodexHook.ps1`: the hook. Fails closed for prompts: any error blocks the prompt.
- `requirements.toml.sample`: pins hooks on and ignores user-defined hooks (managed form: not yet tested; the user-level form was tested live).

Needs, per person: `%USERPROFILE%\.captain\key` (that person's Captain key) and `%ProgramData%\Captain\codex-hook.json` (`{"captain_url": "https://..."}`).

Limits: Codex gives the hook no employee identity (the key identifies the person), no cost, and no way to rewrite a prompt (masking becomes a block). Codex lets a prompt through if the hook script is missing, killed or hooks are switched off; the Windows agent reports that as a bypass (`codex` in the desktop report).


## Routed mode

When the agent has connected Codex to the gateway it writes `"routed": true` into `codex-hook.json`.
The hook then sends no prompt text and no token counts (the gateway already inspects and meters
them); it only proves that each model request went through the gateway. A request that did not is
detected after the fact and pauses prompts for 15 minutes. This is detection, not prevention.

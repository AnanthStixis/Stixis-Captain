# Captain browser extension (Chrome / Edge, Manifest V3)

Checks a message with Captain **before it is submitted** to a watched AI website (ChatGPT, Claude, Gemini, Microsoft 365 Copilot and consumer Copilot by default). Captain answers ALLOW, ALLOW with the personal data masked, or BLOCK, and the decision is recorded on the `BROWSER` channel (never the message text).

## What it can and cannot do (read this first)

- It governs messages submitted **in a browser profile where it is installed and active**, on the sites you list. It does **not** see another browser, an unmanaged profile, a direct API call, a desktop app, a mobile app, file uploads or anything typed outside a text box. Treat it as a control at one supported point, not as full coverage. The Coverage page counts it as governed only for what it actually checked.
- **Live verification status:** only **Claude** (`claude.ai`) has been verified on the live site: sending with Enter and with the Send button, masking, personal-use blocking and follow-ups. **ChatGPT, Gemini, Microsoft 365 Copilot (`m365.cloud.microsoft` and `copilot.cloud.microsoft`) and Microsoft Copilot are pending live verification.** Sites change their pages often. The detector is generic (Enter in an editable box, or a form submit) and releases an approved message by re-sending Enter. Expect to adjust per site before relying on an unverified one. `sites.json` marks each site `verified: true` or `false`.
- It cannot stop a determined user (disable the extension, use another browser). Pair it with managed-browser policy and network controls.

## Build for one deployment

```powershell
node build.mjs --captain https://captain.example.com            # all sites in sites.json
node build.mjs --captain https://captain.example.com --sites claude.ai,chatgpt.com
```

`sites.json` can limit a site to some paths (`"paths": ["/chat"]`). Microsoft 365's chat shares its host (`m365.cloud.microsoft`) with the rest of Microsoft 365, so it is limited to `/chat`: the extension ignores every other page there. The path is checked when a message is submitted (these sites are single-page apps and do not reload when you move between pages). `build.mjs` writes the limits to `scope.js`.

`sites.json` can also give a site a Send-button selector (`"send": "button[aria-label='Send']"`) for pages whose Send button is not a form submit button, as on Copilot (`copilot.cloud.microsoft`). A click on that button is then checked like Enter, and an approved message is released by clicking it instead of re-sending Enter; the page must empty its message box for Captain to count the message as submitted. Take the selector from the live page (browser developer tools); if the site renames the button, Enter is blocked with a visible note until the selector is updated, but a click on the renamed button is not seen. Sites without a `send` entry use the generic detector, unchanged.

The manifest only lists the sites you watch and the one Captain address it may contact. `dist/` is the extension; load it unpacked to try it (`chrome://extensions`, Developer mode).

## Managed deployment (IT)

1. Pack and host the extension, then force-install it with the browser policy `ExtensionInstallForcelist` (Chrome Enterprise / Edge policy).
2. Configure it per user or device with the policy `3rdparty.extensions.<id>` (managed storage, schema in `managed_schema.json`): `captainUrl`, `captainKey`, `failMode` (`closed` default: if Captain cannot be reached the message is **not** sent; `open`: it is sent).
3. **The key in managed policy is readable by anyone who can read the policy and by the user's profile.** Issue each employee a separate virtual key with a small budget (Captain can revoke or rotate it), never a shared admin key.
4. Without managed settings the employee can paste the address and key on the extension's options page (stored in the browser profile).

## Behaviour

| Captain says | The user sees |
|---|---|
| ALLOW | Message is sent normally |
| ALLOW_WITH_REDACTION | Personal data is replaced in the box, a blue note appears, then it is sent |
| BLOCK (secret, kill switch, policy) | Red note with the reason; the text stays in the box, nothing is sent |
| Captain unreachable | `failMode`: closed = blocked with a note; open = sent |
| Unreadable answer, bad key, text over 100,000 characters | Blocked with a note |

## Follow-up messages

The background worker keeps, per tab and conversation, the last three prompts the extension released (the masked text if it was masked) in `chrome.storage.session` (memory only), and sends them with the next check together with the receipt Captain issued for each. Captain ignores any entry that does not match its receipt. See `docs/guides/browser.md`. `src/page.js` decides when a conversation has changed (another address, a reload).

## Tests

`npm test` covers the logic (site matching, path scope, conversation tracking, follow-up history, answer handling, request building, manifest limits). The page behaviour (intercept, mask, block) was checked by hand on a local test page against the live gateway; there is no automated browser test yet.

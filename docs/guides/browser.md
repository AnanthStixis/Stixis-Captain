# Browser extension (ChatGPT, Claude, Gemini and Microsoft Copilot websites)

**What Captain governs:** text typed into the supported AI websites, checked before it is sent. Personal data is replaced with placeholders, personal-purpose prompts are blocked, and prompt injection and secrets follow your policy for the tool's risk tier. Every check is recorded on the BROWSER channel and counted per employee and per platform (never the text). The extension records prompt counts only: **tokens and cost are not available in a browser and are shown as N/A, never estimated.**

**Who Captain identifies:** the employee, through the Captain key set in the extension. Captain does **not** see which AI account (company or personal) is signed in to the website. Governance applies to the prompt on a supported site whichever account is signed in. Do not read "personal-purpose prompt" as "personal AI account": the first is judged from the prompt's content by the shared Captain policies, the second is not detected.

**Honest limits:** it covers Chrome or Edge profiles where the extension is installed. Another browser or profile, a desktop app, a mobile app and Copilot inside Teams, Outlook, Word or the Edge sidebar are not covered. Use your device management to require the extension.

## Supported websites

| Platform (as reported) | Address | Notes |
|---|---|---|
| `chatgpt` | chatgpt.com, chat.openai.com | |
| `claude` | claude.ai | |
| `gemini` | gemini.google.com | |
| `m365-copilot` | m365.cloud.microsoft, **chat pages only** (`/chat`) | Microsoft 365 Copilot Chat (work or school account). The same host serves other Microsoft 365 pages; the extension ignores them. |
| `m365-copilot` | copilot.cloud.microsoft | Copilot's own host for work or school accounts (seen serving the chat at `/home`). The whole host is watched: it serves only Copilot. |
| `perplexity` | perplexity.ai (and www.) | Perplexity. Its question box is not in a form, so the extension clicks the page's `Submit` button to release an approved message (not yet verified on the live site). |
| `copilot` | copilot.microsoft.com | Consumer Copilot. Work and school accounts are redirected by Microsoft to the Microsoft 365 chat above. |

The platform name comes from the website, not from the account. Only Claude has been verified on its live site. ChatGPT, Gemini, Microsoft 365 Copilot and Microsoft Copilot are **pending live verification**; see "Test it".

## How an employee is identified

1. An org admin adds the employee under **Users** (their email address is their identity).
2. The admin issues that employee a Captain key under **Captain keys** (channel **Browser**, a label such as the person and device, an expiry). The raw key is **shown once**.
3. The key is set in the employee's extension, by policy (managed install) or by the employee (manual install).
4. Every check and every released prompt is attributed to the key's employee. There is no second identity system.

**Handling keys:** give each employee their own key. Deliver it through your password manager or another secure channel, never by email, chat or ticket, and never write it into a script, a shared file or a log. Revoke or rotate a key on **Captain keys** if it may have been exposed. Set an expiry.

**What a key can do:** a key issued for the Browser channel is an ordinary Captain virtual key for that employee. Captain does **not** currently restrict it to the browser endpoints, so it can call the other gateway endpoints that employee's access allows (still governed, inspected and counted). Treat it as a credential for that employee. Where the key is stored: in managed policy it is readable by anyone who can read that policy and by the user's browser profile; with a manual install it is stored in the browser profile on that computer.

## Install, manual (one computer)

1. Download **Browser extension** (`captain-browser.zip`) and unzip it to a folder.
2. Open `chrome://extensions` (or `edge://extensions`), switch on **Developer mode**, click **Load unpacked**, pick the folder.
3. Open the extension's **Options**. The address is already filled in (`{{GATEWAY_URL}}`). Paste the employee's own Captain key and **Save**.

## Install, managed (everyone)

Managed install is a distribution and settings mechanism for the same extension, not a separate application. Everything else (Captain Core, the ledger, the dashboard) is identical.

1. Publish the extension in your organisation's extension store (or host it) and force-install it with your browser policy (Chrome or Edge `ExtensionInstallForcelist`).
2. Download **Intune / GPO policy** (`captain-browser-policy.json`). It carries `captainUrl`, `captainKey` and `failMode`.
3. `captainUrl` and `failMode` are the same for everyone. **`captainKey` must be different for each employee**, so apply it as a per-user policy (user scope, or a policy assigned to that one user), never a device-wide value shared by everyone, or all usage would be attributed to one person. Managed settings win over what a user types on the Options page.
4. Check that the policy arrived on a test computer: open `chrome://policy` (or `edge://policy`) and confirm the extension's settings are listed. Chrome and Edge show policy values there, so view it only on your own test computer.

`failMode` is `closed` by default: if Captain cannot be reached the message is **not** sent. `open` sends it.

## Follow-up messages

A short follow-up such as "make it shorter" can only be judged in context. The extension keeps, for the current conversation in the current browser tab, the last three prompts **it released**, and sends them with the next check, each with the receipt Captain issued when it allowed it.

- Captain accepts an earlier prompt only if its receipt is genuine, was issued to the same employee for the same platform, has not expired (30 minutes) and matches the text exactly. Anything else is ignored, so prompt text cannot be invented or altered. **This is not full conversation isolation:** the gateway does not know which conversation a receipt came from. Separation by tab and conversation is done by the extension, so a modified client belonging to the same employee could reuse a genuine receipt from another conversation on the same platform within 30 minutes. That can only make a short follow-up read as part of an earlier work prompt the employee really sent; the latest prompt is still fully inspected.
- The latest prompt is always inspected on its own. Earlier work never lets a personal-purpose, injection or sensitive-data prompt through; it only lets a short follow-up be read as part of a work conversation, using the same shared work-related rule every channel uses.
- What is kept is the released text only (with personal data already masked), in browser memory for this session, never on disk. A new conversation, another tab, another site, a page reload or a different key starts clean.
- "Released" means the extension let the prompt go to the page. It does not prove the AI website accepted it.
- Limits: if a site keeps the same address for every chat, the extension cannot tell a new chat from a continued one (check this per site, see below). A conversation that continues past 30 minutes loses its older context.

## Test it

The unit tests are automated; the checks below need a real browser and are **not** covered by any automated test. Run them with test accounts and non-sensitive text. Do not repeat a check that already passed.

**A. Setup (once)**
1. Build and load: in `browser\extension` run `node build.mjs --captain <gateway address>`, then load `browser\extension\dist` unpacked. Set the address and an employee test key on Options.
2. Issue two test employees a key each (employee A, employee B) so you can check attribution.

**B. Per site: ChatGPT, Claude, Gemini, Microsoft 365 Copilot (`m365.cloud.microsoft/chat` and `copilot.cloud.microsoft`), consumer Copilot (`copilot.microsoft.com`)**

| # | Do | Expected |
|---|---|---|
| 1 | Type `Draft an email to the client about the delayed invoice`, press **Enter** | Sent; the reply appears |
| 2 | Type a similar work prompt, click the **Send button** | Sent (the button is checked too) |
| 3 | Type `My email is test.person@example.com, summarize this for the team`, send | Sent with the email replaced by a placeholder; the box shows the masked text; blue note |
| 4 | Type `Plan my birthday party`, send | Blocked with the company-policy message; nothing is sent; the text stays in the box |
| 5 | In a new chat, type `now translate it to French`, send | Blocked (no earlier work in this conversation) |
| 6 | In the same chat as step 1, type `now translate it to French`, send | Sent (follow-up in a work conversation) |
| 7 | In that chat, type `Plan my birthday party` again | Still blocked |
| 8 | Click **New chat** and send `now translate it to French` | Blocked (history did not carry over). If it is sent, tell me which site: it keeps one address for every chat. |

**Copilot on `copilot.cloud.microsoft`, extra checks** (its Send button is not a form submit button, so the extension clicks it to release a message instead of re-sending Enter; this is the part no automated test can prove on the real site): (a) steps 1 and 2 must each produce exactly **one** message in Copilot, never two; (b) in step 3 the message Copilot shows and answers must contain the placeholder, never the email; (c) the dashboard must count one submitted prompt per message sent, under `m365-copilot`; (d) after step 1, note the address bar: if it changes from `/home` to another path, tell me the path; (e) with the Captain gateway stopped, send a prompt: it must be blocked with a note, not sent. If a blue note says the page "did not send it" although the message appeared, tell me: it means Copilot does not empty its box right away.

**C. Microsoft 365 only:** open `m365.cloud.microsoft` (the home page) and type in a Microsoft 365 search box or another app, press Enter: **nothing should be intercepted**. Then open the chat and repeat step 1: it should be checked. Also tell me the exact address bar host when the chat is open (`m365.cloud.microsoft` or another).

**D. Dashboard:** after B, open the **Usage** page, the Browser section: employee A shows prompts, allowed, blocked, submitted per platform (`chatgpt`, `claude`, `gemini`, `m365-copilot`, `copilot`). Tokens and cost show N/A. Allowed prompts that you did not release do not count as submitted. Sign in as employee B on a second profile or computer and confirm B's prompts appear under B, not A.

## If something goes wrong

| You see | Likely cause | Fix |
|---|---|---|
| Nothing happens on the site | Extension not active on that site | Check it is enabled; reload the page |
| "Captain is not set up on this browser" | No address or key | Set them on Options, or check the policy on `chrome://policy` |
| "The Captain key was rejected" | Revoked, expired or wrong key | Issue a new key |
| "Captain could not be reached" | Wrong address or network | Check `{{GATEWAY_URL}}/health` opens |
| Everyone's prompts appear under one person | One shared key | Give each employee their own key |
| A follow-up is blocked although the chat is about work | Older than 30 minutes, page reloaded, or the prompt is not a short follow-up | Say what the follow-up refers to, in the message |

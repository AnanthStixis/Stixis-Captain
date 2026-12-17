// Content script, injected only on the watched AI sites. Thin DOM glue: it catches the
// moment a message is submitted (Enter in a textbox, or a form submit), asks the background
// worker whether Captain allows it, then releases, masks or blocks it. It never holds the
// Captain key and never stores message text.
//
// NOT VERIFIED against any live AI website. Sites change their pages; the generic detector
// below (Enter in an editable box / form submit) may need a per-site adjustment, and
// releasing the held message by re-dispatching Enter may not work on every site.
(() => {
  const SITE = location.hostname.toLowerCase();
  const Page = globalThis.CaptainPage; // page.js, loaded before this file
  const SCOPE = globalThis.__CAPTAIN_SCOPE__ || {}; // scope.js, written by build.mjs
  // Hosts that serve more than the AI chat are limited to the listed paths (see page.js).
  const inScope = () => Page.inScope(SCOPE, SITE, location.pathname);
  // The site's Send button, when sites.json names one (a Send button that is not a form submit
  // button, as on Copilot). Without a hint everything below behaves as it always has.
  const SEND = Page.sendFor(SITE, globalThis.__CAPTAIN_SEND__ || {});
  const sendButtonOf = (node) => {
    if (!SEND || !(node instanceof Element)) return null;
    try {
      return node.closest(SEND);
    } catch {
      return null; // a selector the browser rejects: never a reason to let a message through (see releaseViaButton)
    }
  };
  const tracker = Page.newTracker(location.pathname, crypto.randomUUID());
  setInterval(() => tracker.observe(location.pathname, Date.now()), 500);
  let releasing = false;
  let busy = false;

  function editableOf(node) {
    if (!(node instanceof Element)) return null;
    return node.closest(Page.EDITABLE);
  }
  const textOf = (el) => ("value" in el ? el.value : el.innerText || "");
  // Same rule as sameText() in core.js (content scripts here are classic scripts, no imports).
  const norm = (t) => String(t ?? "").replace(/[\u200B-\u200D\u2060\uFEFF]/g, "").replace(/\s+/g, " ").trim();
  const sameText = (a, b) => norm(a) === norm(b);
  const wait = (ms) => new Promise((r) => setTimeout(r, ms));
  const SELECTION_SETTLE_MS = 250; // measured live on Perplexity: an edit 250 ms after selecting replaces the text

  // Put `text` in the box and CHECK that the box now holds it. Returns the method that
  // worked, or null. The editor on sites like ChatGPT can ignore a programmatic edit, so
  // trusting the edit blindly would send the original, unmasked text.
  async function setText(el, text) {
    if ("value" in el) {
      const proto = el instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
      Object.getOwnPropertyDescriptor(proto, "value").set.call(el, text); // framework-safe setter
      el.dispatchEvent(new Event("input", { bubbles: true }));
      return sameText(textOf(el), text) ? "value" : null;
    }
    const selectAllInside = () => {
      el.focus();
      const range = document.createRange();
      range.selectNodeContents(el); // only THIS box, never the rest of the page
      const sel = window.getSelection();
      sel.removeAllRanges();
      sel.addRange(range);
    };
    // Replace what the box holds, checking after each try. Some editors (seen on Perplexity) keep
    // their own record of the selection and only learn of a new one a moment later: an edit made
    // in the same instant is ignored. So the first try is immediate (as it always was); if the box
    // is still wrong, select again and let the editor catch up before editing.
    selectAllInside();
    document.execCommand("insertText", false, text);
    await wait(60); // editors re-render after the edit; read the box back only once they have
    if (sameText(textOf(el), text)) return "insertText";
    selectAllInside();
    await wait(SELECTION_SETTLE_MS);
    document.execCommand("insertText", false, text);
    await wait(60);
    if (sameText(textOf(el), text)) return "insertText-settled";
    try {
      selectAllInside();
      await wait(SELECTION_SETTLE_MS);
      const data = new DataTransfer();
      data.setData("text/plain", text);
      el.dispatchEvent(new ClipboardEvent("paste", { clipboardData: data, bubbles: true, cancelable: true }));
      await wait(60);
    } catch {
      return null; // a page that rejects the fallback must still get the "could not mask" answer
    }
    return sameText(textOf(el), text) ? "paste" : null;
  }

  function banner(message, kind) {
    if (!message) return;
    const old = document.getElementById("captain-banner");
    if (old) old.remove();
    const b = document.createElement("div");
    b.id = "captain-banner";
    b.setAttribute("role", "alert");
    b.textContent = `Captain: ${message}`; // textContent only: never markup from a response
    Object.assign(b.style, {
      position: "fixed", top: "50%", left: "50%", transform: "translate(-50%, -50%)",
      zIndex: "2147483647", width: "min(420px, 90vw)", boxSizing: "border-box",
      padding: "18px 24px", borderRadius: "12px", font: "600 17px/1.4 system-ui, sans-serif",
      textAlign: "center",
      color: "#fff", background: kind === "block" ? "#b42318" : "#1d4ed8",
      boxShadow: "0 12px 48px rgba(0,0,0,.45)",
    });
    document.documentElement.appendChild(b);
    setTimeout(() => b.remove(), 9000);
  }

  function release(el) {
    releasing = true;
    el.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", code: "Enter", keyCode: 13, which: 13, bubbles: true, cancelable: true }));
    setTimeout(() => { releasing = false; }, 0);
  }

  // Release an approved message by clicking the site's Send button, then CHECK that the page took
  // it (the box empties or is replaced). A synthetic Enter is not trusted to work on every
  // site, so on a site with a Send hint nothing depends on it. Returns "sent", "unavailable"
  // (no usable button: nothing was sent) or "unconfirmed" (clicked, but the box still holds it).
  async function releaseViaButton(el, clicked) {
    const btn = clicked && clicked.isConnected ? clicked : Page.sendNear(el, SEND);
    if (!btn) return "unavailable";
    for (let i = 0; i < 10 && (btn.disabled || btn.getAttribute("aria-disabled") === "true"); i++) await wait(100);
    if (btn.disabled || btn.getAttribute("aria-disabled") === "true") return "unavailable";
    const before = textOf(el);
    // Note the release NOW, at the click: a single-page app may open the conversation's own
    // address at once, and the address check must see it as the same conversation. (Noting it
    // only after the page confirmed the send let that check run first and call it a new chat.)
    tracker.released(location.pathname, Date.now());
    releasing = true;
    try {
      btn.click();
    } finally {
      setTimeout(() => { releasing = false; }, 0);
    }
    for (let i = 0; i < 20; i++) {
      await wait(100);
      if (!el.isConnected || !sameText(textOf(el), before)) return "sent";
    }
    return "unconfirmed";
  }

  async function guard(el, text, clicked) {
    if (busy) return;
    busy = true;
    try {
      const answer = await chrome.runtime.sendMessage({
        type: "check", site: SITE, text, convo: tracker.token(location.pathname, Date.now()),
      });
      if (!answer || answer.action === "block") {
        banner((answer && answer.message) || "Blocked.", "block");
        return;
      }
      if (answer.action === "send_masked") {
        const how = await setText(el, answer.text);
        if (!how) {
          // The box still holds the original text: sending it would leak what Captain masked.
          banner("Personal data could not be masked in the message box, so it was not sent. Remove it and send again.", "block");
          return;
        }
        console.info("[Captain] masked via", how);
        banner(answer.message, "info");
      }
      if (SEND) {
        const how = await releaseViaButton(el, clicked);
        if (how === "unavailable") {
          banner("Captain approved this message, but this page's Send button could not be used, so it was not sent. Press Send again, or tell IT if this keeps happening.", "block");
          return;
        }
        if (how === "unconfirmed") {
          // Not counted as submitted: Captain only counts what the page took.
          banner("Captain approved this message, but the page did not send it. If it is still in the box, press Send again.", "info");
          return;
        }
      } else {
        release(el);
      }
      tracker.released(location.pathname, Date.now());
      if (answer.receipt) {
        // Message released: let Captain count it as submitted. Never delays or blocks the user.
        chrome.runtime.sendMessage({ type: "usage", receipt: answer.receipt }).catch(() => {});
      }
    } catch {
      banner("Captain could not be reached, so this message was not sent.", "block");
    } finally {
      busy = false;
    }
  }

  document.addEventListener(
    "keydown",
    (e) => {
      if (releasing || e.key !== "Enter" || e.shiftKey || e.isComposing) return;
      if (!e.isTrusted) return; // only a real keystroke starts a check
      if (!inScope()) return;
      const el = editableOf(e.target);
      if (!el) return;
      const text = textOf(el).trim();
      if (!text) return;
      e.preventDefault();
      e.stopImmediatePropagation();
      guard(el, text);
    },
    true,
  );

  // Clicking Send is a send attempt as well as pressing Enter. ChatGPT's Send is a submit
  // button inside the message form; without this a mouse click would skip the check. A site
  // whose Send button is not a submit button names it in sites.json ("send").
  document.addEventListener(
    "click",
    (e) => {
      if (releasing || !e.isTrusted || !(e.target instanceof Element) || !inScope()) return;
      const send = sendButtonOf(e.target);
      if (send) {
        const box = Page.composerNear(send);
        if (!box) {
          // A configured Send button but no message box to read: never let it through unchecked.
          e.preventDefault();
          e.stopImmediatePropagation();
          banner("Captain could not read the message box on this page, so nothing was sent.", "block");
          return;
        }
        const typed = textOf(box).trim();
        if (!typed) return; // nothing to send: the page handles the click as it always did
        e.preventDefault();
        e.stopImmediatePropagation();
        guard(box, typed, send);
        return;
      }
      const btn = e.target.closest('button[type="submit"]');
      if (!btn || !btn.form) return;
      const el = editableOf(btn.form.querySelector('textarea, [contenteditable="true"], [role="textbox"]'));
      const text = el ? textOf(el).trim() : "";
      if (!el || !text) return;
      e.preventDefault();
      e.stopImmediatePropagation();
      guard(el, text);
    },
    true,
  );

  document.addEventListener(
    "submit",
    (e) => {
      if (releasing || !(e.target instanceof HTMLFormElement) || !inScope()) return;
      const el = editableOf(e.target.querySelector("textarea, [contenteditable], input[type=text]"));
      const text = el ? textOf(el).trim() : "";
      if (!el || !text) return;
      e.preventDefault();
      e.stopImmediatePropagation();
      guard(el, text);
    },
    true,
  );
})();


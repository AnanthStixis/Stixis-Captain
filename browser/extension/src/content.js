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
  const tracker = Page.newTracker(location.pathname, crypto.randomUUID());
  setInterval(() => tracker.observe(location.pathname, Date.now()), 500);
  let releasing = false;
  let busy = false;

  function editableOf(node) {
    if (!(node instanceof Element)) return null;
    return node.closest('textarea, input[type="text"], input:not([type]), [contenteditable=""], [contenteditable="true"], [role="textbox"]');
  }
  const textOf = (el) => ("value" in el ? el.value : el.innerText || "");
  // Same rule as sameText() in core.js (content scripts here are classic scripts, no imports).
  const norm = (t) => String(t ?? "").replace(/\s+/g, " ").trim();
  const sameText = (a, b) => norm(a) === norm(b);
  const wait = (ms) => new Promise((r) => setTimeout(r, ms));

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
    selectAllInside();
    document.execCommand("insertText", false, text);
    await wait(60); // editors re-render after the edit; read the box back only once they have
    if (sameText(textOf(el), text)) return "insertText";
    try {
      selectAllInside();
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

  async function guard(el, text) {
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
      release(el);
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
  // button inside the message form; without this a mouse click would skip the check.
  document.addEventListener(
    "click",
    (e) => {
      if (releasing || !e.isTrusted || !(e.target instanceof Element) || !inScope()) return;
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


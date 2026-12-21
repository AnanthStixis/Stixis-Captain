// Page-level tests: the REAL content.js and page.js run inside jsdom against small stand-in
// pages. They prove how the extension reacts to a page's shape (Enter, Send click, hold, mask,
// block, duplicates, drift). They do NOT prove that a real site (Copilot, ChatGPT...) has that
// shape or accepts what the extension does: that needs the live checks in docs/guides/browser.md.
import assert from "node:assert/strict";
import { afterEach, test } from "node:test";

import { readFileSync } from "node:fs";
import { JSDOM } from "jsdom";

const read = (f) => readFileSync(new URL(`../src/${f}`, import.meta.url), "utf8");
const PAGE = read("page.js");
const CONTENT = read("content.js");
const SITES = JSON.parse(readFileSync(new URL("../sites.json", import.meta.url), "utf8")).sites;

const TRUST_LINE = "if (!e.isTrusted) return; // only a real keystroke starts a check";
const CLICK_LINE = "if (releasing || !e.isTrusted || !(e.target instanceof Element) || !inScope()) return;";
assert.ok(CONTENT.includes(TRUST_LINE) && CONTENT.includes(CLICK_LINE), "content.js changed: update TRUST_LINE / CLICK_LINE in this test");
// jsdom marks every scripted key press and click as untrusted, and the script (rightly) ignores
// those. With trusted:true they stand in for a person's real ones; the loop guard is then the
// `releasing` flag alone (in a real browser a scripted click is untrusted as well).
const asPerson = (src) => src.replace(TRUST_LINE, "/* test */").replace(CLICK_LINE, "if (releasing || !(e.target instanceof Element) || !inScope()) return;");

const wait = (ms) => new Promise((r) => setTimeout(r, ms));
// Every mounted page is closed after its test, pass or fail: an open jsdom window keeps its
// timers (the script polls the address) and would keep Node alive.
const mounted = [];
afterEach(() => { while (mounted.length) mounted.pop().close(); });
const ORIGINAL = "Summarise the quarterly report for ada@example.com";
const MASKED = "Summarise the quarterly report for <EMAIL_1>";

// jsdom has no editing commands. This stands in for the browser's: the text lands in the box
// the script selected. `ignore` models an editor that refuses programmatic edits.
function editing(w, ignore, tail = "", settleMs = 0) {
  // `settleMs`: models an editor that only learns of a new selection that long after it was set
  // (seen on Perplexity). An edit made sooner is ignored; the box is left as it was.
  let selectedAt = 0;
  const addRange = w.Selection.prototype.addRange;
  w.Selection.prototype.addRange = function (r) { selectedAt = Date.now(); return addRange.call(this, r); };
  w.document.execCommand = (cmd, _ui, text) => {
    if (cmd !== "insertText" || ignore) return false;
    if (settleMs && Date.now() - selectedAt < settleMs) return true; // swallowed, nothing inserted
    const sel = w.getSelection();
    const node = sel.rangeCount ? sel.getRangeAt(0).commonAncestorContainer : null;
    const el = node && (node.nodeType === 1 ? node : node.parentElement);
    if (!el) return false;
    el.textContent = text + tail; // `tail`: invisible characters some editors leave after the text
    return true;
  };
}

/** Mount a page. `kind`: "copilot" (span textbox + type=button Send, no form: as seen live),
 * "form" (textarea in a form with a submit button: ChatGPT's shape), "editable" (contenteditable
 * box + form submit). Returns what the page "sent" and what the extension asked Captain. */
function mount({ kind, host, path = "/", send = {}, trusted = true, answer, ignoreEdits = false, pageSends = true, tail = "", settleMs = 0, afterSend = null }) {
  const html = {
    copilot: `<main><div id="composer"><span id="box" role="textbox" contenteditable="true"></span><button type="button" aria-label="Attach">+</button><button type="button" id="send" aria-label="Send">go</button></div></main>`,
    form: `<form id="f"><textarea id="box"></textarea><button type="submit" id="send">Send</button></form>`,
    editable: `<form id="f"><div id="box" contenteditable="true"></div><button type="submit" id="send">Send</button></form>`,
    // as seen live on perplexity.ai: a div textbox, no form, a "Search" button and a "Submit" button
    perplexity: `<main><div id="composer"><div id="box" role="textbox" contenteditable="true"></div><button type="button" aria-label="Search">s</button><button type="button" id="send" aria-label="Submit">go</button></div></main>`,
  }[kind];
  const dom = new JSDOM(`<!doctype html><body>${html}</body>`, { url: `https://${host}${path}`, runScripts: "outside-only", pretendToBeVisual: true });
  const w = dom.window;
  mounted.push(w);
  const doc = w.document;
  Object.defineProperty(w.HTMLElement.prototype, "innerText", { get() { return this.textContent; }, configurable: true }); // jsdom has no innerText
  w.crypto.randomUUID = () => "page-1";
  editing(w, ignoreEdits, tail, settleMs);
  const calls = [];
  w.chrome = {
    runtime: {
      sendMessage: async (m) => {
        calls.push(m);
        if (m.type === "check") return typeof answer === "function" ? answer(m) : answer;
        return { ok: true };
      },
    },
  };
  w.__CAPTAIN_SEND__ = send;
  w.eval(PAGE);
  w.eval(trusted ? asPerson(CONTENT) : CONTENT);

  // The site's own handlers: what a real chat page does with Enter or a Send click.
  const box = doc.getElementById("box");
  const sendBtn = doc.getElementById("send");
  const page = { sent: [], via: [] };
  const take = (via) => {
    if (!pageSends) { page.via.push(via + "(ignored)"); return; }
    const text = "value" in box ? box.value : box.textContent;
    if (!text.trim()) return;
    page.sent.push(text);
    page.via.push(via);
    if (afterSend) {
      // A single-page app that opens the conversation's own address the moment the message is
      // sent, and only empties its box a little later (as Copilot and Perplexity do).
      w.history.pushState({}, "", afterSend.path);
      setTimeout(() => { if ("value" in box) box.value = ""; else box.textContent = ""; }, afterSend.emptyMs);
      return;
    }
    if ("value" in box) box.value = ""; else box.textContent = "";
  };
  box.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); take("enter"); } });
  sendBtn.addEventListener("click", (e) => { if (kind === "copilot" || kind === "perplexity") take("click"); else e.preventDefault(); });
  const f = doc.getElementById("f");
  if (f) f.addEventListener("submit", (e) => { e.preventDefault(); take("submit"); });

  const type = (text) => { if ("value" in box) box.value = text; else box.textContent = text + tail; };
  const enter = () => box.dispatchEvent(new w.KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true }));
  const click = () => sendBtn.click();
  const banner = () => { const b = doc.getElementById("captain-banner"); return b ? b.textContent : null; };
  const checks = () => calls.filter((c) => c.type === "check");
  const usage = () => calls.filter((c) => c.type === "usage");
  return { w, doc, box, sendBtn, page, type, enter, click, banner, checks, usage, calls, close: () => w.close() };
}

const ALLOW = { action: "send", message: "", receipt: "r".repeat(30) };
const PERPLEXITY = { host: "www.perplexity.ai", path: "/", send: { "perplexity.ai": "button[aria-label='Submit']" } };
const COPILOT = { host: "copilot.cloud.microsoft", path: "/home", send: { "copilot.cloud.microsoft": "button[aria-label='Send']" } };

// ---------------------------------------------------------------- Copilot-shaped page (hinted)

for (const [name, act] of [["Enter", (p) => p.enter()], ["the Send button", (p) => p.click()]]) {
  test(`copilot page: ${name} is held until Captain answers, then the message is sent once, by the button`, async () => {
    let release;
    const p = mount({ kind: "copilot", ...COPILOT, answer: () => new Promise((r) => { release = r; }) });
    p.type(ORIGINAL);
    act(p);
    await wait(50);
    assert.equal(p.checks().length, 1);
    assert.equal(p.checks()[0].site, "copilot.cloud.microsoft");
    assert.equal(p.checks()[0].text, ORIGINAL);
    assert.deepEqual(p.page.sent, [], "the page must not receive the message while Captain is still checking");
    release(ALLOW);
    await wait(400);
    assert.deepEqual(p.page.sent, [ORIGINAL]);
    assert.deepEqual(p.page.via, ["click"], "an approved message is released by the Send button, never by a synthetic Enter");
    assert.equal(p.usage().length, 1, "counted once, after the page took it");
    p.close();
  });

  test(`copilot page: ${name} is blocked, nothing reaches the page and the text stays in the box`, async () => {
    const p = mount({ kind: "copilot", ...COPILOT, answer: { action: "block", message: "Blocked by policy." } });
    p.type(ORIGINAL);
    act(p);
    await wait(150);
    assert.deepEqual(p.page.sent, []);
    assert.match(p.banner(), /Blocked by policy/);
    assert.equal(p.box.textContent, ORIGINAL);
    assert.equal(p.usage().length, 0);
    p.close();
  });

  test(`copilot page: ${name} with masking sends only the masked text`, async () => {
    const p = mount({ kind: "copilot", ...COPILOT, answer: { action: "send_masked", text: MASKED, message: "Personal data was masked before sending.", receipt: "r".repeat(30) } });
    p.type(ORIGINAL);
    act(p);
    await wait(500);
    assert.deepEqual(p.page.sent, [MASKED]);
    assert.ok(!p.page.sent.join(" ").includes("ada@example.com"), "the original must never reach the page");
    p.close();
  });
}

// Seen live on Copilot: its editor keeps zero-width characters after the text. They are not
// spacing to the eye or to a person, so a box holding the masked text plus them IS masked.
for (const [name, act] of [["Enter", (p) => p.enter()], ["the Send button", (p) => p.click()]]) {
  test(`copilot page: ${name} with masking works when the editor leaves zero-width characters after the text`, async () => {
    const p = mount({ kind: "copilot", ...COPILOT, tail: "\u200B\u200C\u200B\u200C", answer: { action: "send_masked", text: MASKED, message: "Personal data was masked before sending.", receipt: "r".repeat(30) } });
    p.type(ORIGINAL);
    act(p);
    await wait(500);
    assert.equal(p.page.sent.length, 1, `nothing was sent; banner: ${p.banner()}`);
    assert.equal(p.page.sent[0].replace(/[\u200B-\u200D\u2060\uFEFF]/g, ""), MASKED);
    assert.ok(!p.page.sent.join(" ").includes("ada@example.com"), "the original must never reach the page");
    p.close();
  });
}

test("copilot page: if the box cannot be edited the original is NOT sent", async () => {
  const p = mount({ kind: "copilot", ...COPILOT, ignoreEdits: true, answer: { action: "send_masked", text: MASKED, message: "m", receipt: "r".repeat(30) } });
  p.type(ORIGINAL);
  p.enter();
  await wait(1200);
  assert.deepEqual(p.page.sent, []);
  assert.match(p.banner(), /could not be masked/);
  p.close();
});

test("copilot page: Captain unreachable (request fails) means nothing is sent", async () => {
  const p = mount({ kind: "copilot", ...COPILOT, answer: () => { throw new Error("network"); } });
  p.type(ORIGINAL);
  p.enter();
  await wait(150);
  assert.deepEqual(p.page.sent, []);
  assert.match(p.banner(), /could not be reached/);
  p.close();
});

test("copilot page: an answer the extension cannot read means nothing is sent", async () => {
  const p = mount({ kind: "copilot", ...COPILOT, answer: undefined });
  p.type(ORIGINAL);
  p.click();
  await wait(150);
  assert.deepEqual(p.page.sent, []);
  assert.ok(p.banner());
  p.close();
});

test("copilot page: pressing Enter twice, or Enter then Send, sends one message and checks once", async () => {
  const p = mount({ kind: "copilot", ...COPILOT, answer: async () => { await wait(100); return ALLOW; } });
  p.type(ORIGINAL);
  p.enter();
  p.enter();
  p.click();
  await wait(500);
  assert.equal(p.checks().length, 1);
  assert.deepEqual(p.page.sent, [ORIGINAL]);
  p.close();
});

test("copilot page: two prompts in a row are each checked and sent, in one conversation", async () => {
  const p = mount({ kind: "copilot", ...COPILOT, answer: ALLOW });
  p.type("first prompt");
  p.enter();
  await wait(400);
  p.type("second prompt");
  p.click();
  await wait(400);
  assert.deepEqual(p.page.sent, ["first prompt", "second prompt"]);
  assert.equal(p.checks().length, 2);
  assert.equal(p.checks()[0].convo, p.checks()[1].convo, "same conversation token");
  assert.equal(p.usage().length, 2);
  p.close();
});

for (const [name, kind, where, path] of [["copilot", "copilot", COPILOT, "/chat/c1"], ["perplexity", "perplexity", PERPLEXITY, "/search/x"]]) {
  test(`${name} page: the address changing while the page is still taking the message keeps the same conversation`, async () => {
    const p = mount({ kind, ...where, answer: ALLOW, afterSend: { path, emptyMs: 700 } });
    p.type("first prompt");
    p.enter();
    await wait(1600);
    p.type("second prompt");
    p.enter();
    await wait(1600);
    assert.equal(p.checks().length, 2);
    assert.equal(p.checks()[0].convo, p.checks()[1].convo, "a follow-up must keep its conversation, or it loses its context");
    p.close();
  });
}

test("copilot page: a new chat after navigation is a new conversation", async () => {
  const p = mount({ kind: "copilot", ...COPILOT, answer: ALLOW });
  p.type("first");
  p.enter();
  await wait(400);
  p.w.history.pushState({}, "", "/chat/abc"); // the chat opens its own address (continues)
  p.type("second");
  p.enter();
  await wait(400);
  p.w.history.pushState({}, "", "/home"); // New chat
  p.type("third");
  p.enter();
  await wait(400);
  const c = p.checks().map((x) => x.convo);
  assert.equal(c[0], c[1], "the chat's own address right after the first send is the same conversation");
  assert.notEqual(c[1], c[2], "returning to /home starts a new conversation");
  p.close();
});

test("copilot page: if the Send button disappears the message is blocked, not sent another way", async () => {
  const p = mount({ kind: "copilot", ...COPILOT, answer: async () => { p.sendBtn.remove(); return ALLOW; } });
  p.type(ORIGINAL);
  p.enter();
  await wait(300);
  assert.deepEqual(p.page.sent, []);
  assert.deepEqual(p.page.via, []);
  assert.match(p.banner(), /Send button could not be used/);
  assert.equal(p.usage().length, 0);
  p.close();
});

test("copilot page: a Send click the page ignores is reported, not counted", async () => {
  const p = mount({ kind: "copilot", ...COPILOT, answer: ALLOW, pageSends: false });
  p.type(ORIGINAL);
  p.enter();
  await wait(2500);
  assert.deepEqual(p.page.sent, []);
  assert.match(p.banner(), /did not send it/);
  assert.equal(p.usage().length, 0, "Captain counts only what the page took");
  p.close();
});

test("copilot page: clicking Send on an empty box is left to the page", async () => {
  const p = mount({ kind: "copilot", ...COPILOT, answer: ALLOW });
  p.click();
  await wait(100);
  assert.equal(p.checks().length, 0);
  assert.deepEqual(p.page.via, [], "the page's own handler ran and found nothing to send");
  p.close();
});

test("copilot page: a Send button with no message box next to it is blocked, not let through", async () => {
  const p = mount({ kind: "copilot", ...COPILOT, answer: ALLOW });
  p.box.remove();
  p.click();
  await wait(100);
  assert.equal(p.checks().length, 0);
  assert.match(p.banner(), /could not read the message box/);
  p.close();
});

// ---------------------------------------------------------------- Perplexity-shaped page (hinted)

for (const [name, act] of [["Enter", (p) => p.enter()], ["the Submit button", (p) => p.click()]]) {
  test(`perplexity page: ${name} is checked, then the message is sent once, by the Submit button`, async () => {
    const p = mount({ kind: "perplexity", ...PERPLEXITY, answer: ALLOW });
    p.type(ORIGINAL);
    act(p);
    await wait(400);
    assert.equal(p.checks().length, 1);
    assert.equal(p.checks()[0].site, "www.perplexity.ai");
    assert.deepEqual(p.page.sent, [ORIGINAL]);
    assert.deepEqual(p.page.via, ["click"]);
    assert.equal(p.usage().length, 1);
    p.close();
  });

  test(`perplexity page: ${name} with masking sends only the masked text`, async () => {
    const p = mount({ kind: "perplexity", ...PERPLEXITY, tail: "\u200B", answer: { action: "send_masked", text: MASKED, message: "m", receipt: "r".repeat(30) } });
    p.type(ORIGINAL);
    act(p);
    await wait(500);
    assert.equal(p.page.sent.length, 1, `nothing was sent; banner: ${p.banner()}`);
    assert.equal(p.page.sent[0].replace(/[\u200B-\u200D\u2060\uFEFF]/g, ""), MASKED);
    assert.ok(!p.page.sent.join(" ").includes("ada@example.com"));
    p.close();
  });

  test(`perplexity page: ${name} is blocked, nothing reaches the page`, async () => {
    const p = mount({ kind: "perplexity", ...PERPLEXITY, answer: { action: "block", message: "Blocked by policy." } });
    p.type(ORIGINAL);
    act(p);
    await wait(150);
    assert.deepEqual(p.page.sent, []);
    assert.match(p.banner(), /Blocked by policy/);
    p.close();
  });
}

for (const [name, act] of [["Enter", (p) => p.enter()], ["the Submit button", (p) => p.click()]]) {
  test(`perplexity page: ${name} with masking works when the editor ignores an edit made right after selecting`, async () => {
    const p = mount({ kind: "perplexity", ...PERPLEXITY, settleMs: 150, answer: { action: "send_masked", text: MASKED, message: "m", receipt: "r".repeat(30) } });
    p.type(ORIGINAL);
    act(p);
    await wait(1200);
    assert.equal(p.page.sent.length, 1, `nothing was sent; banner: ${p.banner()}`);
    assert.equal(p.page.sent[0], MASKED);
    assert.ok(!p.page.sent.join(" ").includes("ada@example.com"), "the original must never reach the page");
    p.close();
  });
}

test("perplexity page: an editor that ignores every edit still never gets the original sent", async () => {
  const p = mount({ kind: "perplexity", ...PERPLEXITY, settleMs: 100000, answer: { action: "send_masked", text: MASKED, message: "m", receipt: "r".repeat(30) } });
  p.type(ORIGINAL);
  p.enter();
  await wait(1200);
  assert.deepEqual(p.page.sent, []);
  assert.match(p.banner(), /could not be masked/);
  p.close();
});

test("perplexity page: the Search button next to Submit is not treated as Send", async () => {
  const p = mount({ kind: "perplexity", ...PERPLEXITY, answer: ALLOW });
  p.type(ORIGINAL);
  p.doc.querySelector('button[aria-label="Search"]').click();
  await wait(100);
  assert.equal(p.checks().length, 0);
  p.close();
});

test("copilot page: other buttons in the composer are not treated as Send", async () => {
  const p = mount({ kind: "copilot", ...COPILOT, answer: ALLOW });
  p.type(ORIGINAL);
  p.doc.querySelector('button[aria-label="Attach"]').click();
  await wait(100);
  assert.equal(p.checks().length, 0);
  p.close();
});

test("a key press the script made itself never starts a check (only real keystrokes do)", async () => {
  const p = mount({ kind: "copilot", ...COPILOT, answer: ALLOW, trusted: false });
  p.type(ORIGINAL);
  p.enter();
  await wait(100);
  assert.equal(p.checks().length, 0);
  p.close();
});

test("a rejected selector never lets a message through: Enter is held and nothing is sent", async () => {
  const p = mount({ kind: "copilot", host: "copilot.cloud.microsoft", path: "/home", send: { "copilot.cloud.microsoft": "button[[" }, answer: ALLOW });
  p.type(ORIGINAL);
  p.enter();
  await wait(300);
  assert.deepEqual(p.page.sent, []);
  assert.match(p.banner(), /Send button could not be used/);
  p.close();
});

// ------------------------------------------- pages WITHOUT a hint behave exactly as before

for (const kind of ["form", "editable"]) {
  test(`unchanged (${kind} page, no hint): Enter is checked, then released by Enter; counted at once`, async () => {
    const p = mount({ kind, host: "chatgpt.com", answer: ALLOW });
    p.type(ORIGINAL);
    p.enter();
    await wait(150);
    assert.equal(p.checks().length, 1);
    assert.deepEqual(p.page.via, ["enter"]);
    assert.deepEqual(p.page.sent, [ORIGINAL]);
    assert.equal(p.usage().length, 1);
    p.close();
  });

  test(`unchanged (${kind} page, no hint): a submit-button click is checked and released`, async () => {
    const p = mount({ kind, host: "chatgpt.com", answer: ALLOW });
    p.type(ORIGINAL);
    p.click();
    await wait(150);
    assert.equal(p.checks().length, 1);
    assert.deepEqual(p.page.sent, [ORIGINAL]);
    p.close();
  });

  test(`unchanged (${kind} page, no hint): blocked stays blocked`, async () => {
    const p = mount({ kind, host: "gemini.google.com", answer: { action: "block", message: "no" } });
    p.type(ORIGINAL);
    p.enter();
    await wait(100);
    assert.deepEqual(p.page.sent, []);
    p.close();
  });
}

test("unchanged: a site with no hint is not given the Send-button behaviour even if another site has one", async () => {
  const p = mount({ kind: "copilot", host: "claude.ai", send: { "copilot.cloud.microsoft": "button[aria-label='Send']" }, answer: ALLOW });
  p.type(ORIGINAL);
  p.click(); // not a submit button, no hint for this site: the page handles it, as before
  await wait(100);
  assert.equal(p.checks().length, 0);
  p.close();
});

// ------------------------------------------------------------------------- configuration

test("every Send hint in sites.json is a selector the browser accepts, and only Copilot and Perplexity have one so far", () => {
  const w = new JSDOM("<body></body>").window;
  const hinted = Object.entries(SITES).filter(([, v]) => v.send !== undefined);
  assert.deepEqual(hinted.map(([k]) => k), ["copilot.cloud.microsoft", "perplexity.ai"]);
  for (const [, v] of hinted) assert.doesNotThrow(() => w.document.querySelector(v.send));
  w.close();
});

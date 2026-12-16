// Service worker: holds the Captain key and talks to the gateway. The content script never
// sees the key. Messages: { type: "check", site, text } -> { action, text?, message }.
import {
  buildRequest, buildUsageRequest, commitEntry, historyItems, interpret, keyId, onUnreachable, openHistory, tooLong,
} from "./core.js";

// Follow-up context lives in session storage: memory only, cleared when the browser closes,
// never synced, and not readable by the page. One record per tab.
const histKey = (tabId) => `h:${tabId}`;
const pendKey = (tabId) => `p:${tabId}`;
async function sessionGet(key) {
  try {
    return (await chrome.storage.session.get(key))[key];
  } catch {
    return undefined; // no history is always the safe answer
  }
}
async function sessionSet(obj) {
  try {
    await chrome.storage.session.set(obj);
  } catch {
    /* no history */
  }
}
chrome.tabs.onRemoved.addListener((tabId) => {
  chrome.storage.session.remove([histKey(tabId), pendKey(tabId)]).catch(() => {});
});

async function config() {
  // Managed (IT-deployed) settings win over what the user typed on the options page.
  // A package downloaded from the Captain dashboard carries preset.json with that install's
  // address (never a key), used when neither IT nor the user has set one.
  const [managed, local, preset] = await Promise.all([
    chrome.storage.managed.get(["captainUrl", "captainKey", "failMode"]).catch(() => ({})),
    chrome.storage.local.get(["captainUrl", "captainKey", "failMode"]),
    fetch(chrome.runtime.getURL("preset.json"))
      .then((r) => (r.ok ? r.json() : {}))
      .catch(() => ({})),
  ]);
  return {
    captainUrl: managed.captainUrl || local.captainUrl || preset.captainUrl,
    captainKey: managed.captainKey || local.captainKey,
    failMode: managed.failMode || local.failMode || "closed",
    preset,
  };
}

async function check(site, text, token, tabId) {
  const cfg = await config();
  if (tooLong(text)) return { action: "block", message: "This message is too long to check." };
  let req;
  const ctx = { host: site, token: String(token || ""), kid: await keyId(cfg.captainKey) };
  let history = [];
  if (tabId !== undefined && token) {
    history = historyItems(openHistory(await sessionGet(histKey(tabId)), ctx, Date.now()));
  }
  try {
    req = buildRequest(cfg.captainUrl, cfg.captainKey, site, text, cfg.preset, history);
  } catch (e) {
    return { action: "block", message: `Captain is not set up on this browser: ${e.message}` };
  }
  let res;
  try {
    res = await fetch(req.url, req.init);
  } catch {
    return onUnreachable(cfg.failMode);
  }
  if (res.status === 401) return { action: "block", message: "The Captain key was rejected. Ask IT for a new one." };
  if (res.status >= 500) return onUnreachable(cfg.failMode);
  if (!res.ok) return { action: "block", message: `Captain answered HTTP ${res.status}.` };
  let body;
  try {
    body = await res.json();
  } catch {
    return { action: "block", message: "Captain sent an answer the extension cannot read." };
  }
  const result = interpret(body, text);
  if (tabId !== undefined && token && result.receipt && typeof result.head === "string") {
    // Held until the content script confirms the message was released (see "usage" below).
    await sessionSet({ [pendKey(tabId)]: { receipt: result.receipt, text: result.head, ctx } });
  }
  return result;
}

// The extension released an allowed message: it becomes context for the next follow-up.
// "Released" means the extension let it go to the page; it does not mean the AI site
// accepted it.
async function commitReleased(tabId, receipt) {
  const pending = await sessionGet(pendKey(tabId));
  if (!pending || pending.receipt !== receipt) return;
  const rec = await sessionGet(histKey(tabId));
  await sessionSet({ [histKey(tabId)]: commitEntry(rec, pending.ctx, { receipt, text: pending.text }, Date.now()) });
  chrome.storage.session.remove(pendKey(tabId)).catch(() => {});
}

// Tell Captain an allowed message was released. Best effort: a failure here never blocks or
// delays the user, it only means that one message is not counted as submitted.
async function reportUsage(receipt) {
  const cfg = await config();
  const req = buildUsageRequest(cfg.captainUrl, cfg.captainKey, receipt, cfg.preset);
  const res = await fetch(req.url, req.init);
  return { ok: res.ok };
}

chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  const tabId = sender && sender.tab ? sender.tab.id : undefined;
  if (msg && msg.type === "usage" && typeof msg.receipt === "string") {
    if (tabId !== undefined) commitReleased(tabId, msg.receipt).catch(() => {});
    reportUsage(msg.receipt).then(sendResponse, () => sendResponse({ ok: false }));
    return true; // async response
  }
  if (msg && msg.type === "check" && typeof msg.text === "string" && typeof msg.site === "string") {
    check(msg.site, msg.text, msg.convo, tabId).then(sendResponse, () =>
      sendResponse({ action: "block", message: "The check failed unexpectedly." }),
    );
    return true; // async response
  }
  return false;
});

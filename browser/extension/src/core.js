// Pure logic of the Captain browser extension: no browser APIs, so it is unit-tested in Node.

/** The host of a page URL, lower case, or null. */
export function hostOf(url) {
  try {
    return new URL(url).hostname.toLowerCase();
  } catch {
    return null;
  }
}

/** Is this host one of the watched sites (exact match or a subdomain)? */
export function siteMatches(host, sites) {
  if (!host) return null;
  for (const s of Object.keys(sites)) {
    const k = s.toLowerCase();
    if (host === k || host.endsWith("." + k)) return k;
  }
  return null;
}

/**
 * Decide what to do with a Captain answer.
 * Returns { action: "send" | "send_masked" | "block", text?, message }.
 * Anything unexpected is a block: an answer we cannot read is never treated as "allow".
 */
export function interpret(resp, original) {
  if (!resp || typeof resp !== "object" || typeof resp.allowed !== "boolean") {
    return { action: "block", message: "Captain sent an answer the extension cannot read." };
  }
  if (!resp.allowed) {
    return { action: "block", message: resp.message || "Blocked by Captain policy.", reason: resp.reason_code };
  }
  // The receipt proves this check was allowed; it is handed back after the message is released.
  // released_head is the start of the text that will be released (masked if it was masked):
  // the only thing kept as follow-up context, so an unmasked value is never retained.
  const receipt = typeof resp.receipt === "string" && resp.receipt
    ? { receipt: resp.receipt, ...(typeof resp.released_head === "string" ? { head: resp.released_head } : {}) }
    : {};
  if (resp.masked_text && resp.masked_text !== original) {
    return { action: "send_masked", text: resp.masked_text, message: "Personal data was masked before sending.", ...receipt };
  }
  return { action: "send", message: "", ...receipt };
}

/** What to do when Captain cannot be reached: depends on the deployment's fail mode. */
export function onUnreachable(failMode) {
  return failMode === "open"
    ? { action: "send", message: "", warned: true }
    : { action: "block", message: "Captain could not be reached, so this message was not sent. Try again, or contact IT." };
}

/** Plain http is allowed for this machine, and for the exact address a package was
 * downloaded from when that install is itself plain http (preset.allowPlainHttp: a closed
 * test network). Never for any other address: the key would travel unencrypted. */
export function addressAllowed(url, preset) {
  const base = String(url || "").replace(/\/+$/, "");
  if (base.startsWith("https://")) return true;
  if (/^http:\/\/(127\.0\.0\.1|localhost|\[::1\])(:|\/|$)/.test(base)) return true;
  if (!preset || !preset.allowPlainHttp || !preset.captainUrl || !base.startsWith("http://")) return false;
  try {
    return new URL(base).origin === new URL(preset.captainUrl).origin;
  } catch {
    return false;
  }
}

/** The request the background worker sends to the gateway. */
export function buildRequest(captainUrl, key, site, text, preset, history) {
  const base = String(captainUrl || "").replace(/\/+$/, "");
  if (!addressAllowed(base, preset)) {
    throw new Error("Captain URL must use https (plain http is allowed only for this machine)");
  }
  if (!key) throw new Error("no Captain key configured");
  return {
    url: `${base}/v1/browser/check`,
    init: {
      method: "POST",
      headers: { Authorization: `Bearer ${key}`, "Content-Type": "application/json" },
      body: JSON.stringify(history && history.length ? { site, text, history } : { site, text }),
      redirect: "manual",
    },
  };
}

/** The usage report sent after an allowed message is released. Only the receipt travels:
 * who, which request, which site and how long the text was are inside it, signed by Captain. */
export function buildUsageRequest(captainUrl, key, receipt, preset) {
  const base = String(captainUrl || "").replace(/\/+$/, "");
  if (!addressAllowed(base, preset)) {
    throw new Error("Captain URL must use https (plain http is allowed only for this machine)");
  }
  if (!key) throw new Error("no Captain key configured");
  return {
    url: `${base}/v1/browser/usage`,
    init: {
      method: "POST",
      headers: { Authorization: `Bearer ${key}`, "Content-Type": "application/json" },
      body: JSON.stringify({ receipt }),
      redirect: "manual",
    },
  };
}

/** Texts longer than the gateway accepts are blocked here with a clear reason. */
export const MAX_TEXT = 100000;
export function tooLong(text) {
  return text.length > MAX_TEXT;
}


/** Do two texts say the same thing, ignoring spacing and line breaks? Used to confirm that a
 * message box really holds the masked text before it is released: ChatGPT's editor can
 * silently ignore a programmatic edit, and an unmasked message must never go out. */
export function sameText(a, b) {
  // Spacing AND invisible characters: some editors (seen on Copilot) keep zero-width characters
  // after the text. A person sees none of them, so they must not make masked text "differ".
  const norm = (s) => String(s ?? "").replace(/[\u200B-\u200D\u2060\uFEFF]/g, "").replace(/\s+/g, " ").trim();
  return norm(a) === norm(b);
}

// ---- Follow-up context -----------------------------------------------------------------
// A short follow-up ("make it shorter") can only be judged in the light of the conversation.
// The extension remembers, per browser tab, the few prompts IT released in the current
// conversation and sends them with the next check, each with the receipt Captain issued when
// it allowed it. Captain ignores any entry whose receipt does not match, so this list cannot
// be used to invent a work conversation. What is kept is the released text only (masked if it
// was masked), in memory for this browser session, never on disk or in sync storage.
export const HISTORY_MAX = 3;
export const HISTORY_TTL_MS = 25 * 60 * 1000; // shorter than the receipt's 30 minutes

/** ctx = { host, token, kid }: the site, the conversation token (see page.js) and a short
 * fingerprint of the Captain key in use. A change in any of them starts a clean history. */
export function emptyHistory(ctx) {
  return { host: ctx.host, token: ctx.token, kid: ctx.kid, entries: [] };
}

export function openHistory(rec, ctx, now) {
  if (!rec || rec.host !== ctx.host || rec.token !== ctx.token || rec.kid !== ctx.kid || !Array.isArray(rec.entries)) {
    return emptyHistory(ctx);
  }
  return { ...rec, entries: rec.entries.filter((e) => now - e.at <= HISTORY_TTL_MS) };
}

export function historyItems(rec) {
  return rec.entries.map((e) => ({ receipt: e.receipt, text: e.text }));
}

export function commitEntry(rec, ctx, entry, now) {
  const open = openHistory(rec, ctx, now);
  return { ...open, entries: [...open.entries, { receipt: entry.receipt, text: entry.text, at: now }].slice(-HISTORY_MAX) };
}

/** A short, non-reversible fingerprint of the Captain key (never the key itself). */
export async function keyId(key) {
  const bytes = new TextEncoder().encode(String(key || ""));
  const hash = await crypto.subtle.digest("SHA-256", bytes);
  return [...new Uint8Array(hash)].slice(0, 6).map((b) => b.toString(16).padStart(2, "0")).join("");
}

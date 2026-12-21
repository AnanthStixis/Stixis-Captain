import assert from "node:assert/strict";
import { test } from "node:test";

import { readFileSync } from "node:fs";
import vm from "node:vm";

import { manifestFor, scopeFor, sendSelectorsFor } from "../build.mjs";
import {
  HISTORY_MAX, HISTORY_TTL_MS, MAX_TEXT, buildRequest, buildUsageRequest, commitEntry, historyItems, hostOf,
  interpret, keyId, onUnreachable, openHistory, sameText, siteMatches, tooLong,
} from "../src/core.js";

// page.js is a plain script (the content script cannot import); load it the way a page would.
const page = {};
vm.runInNewContext(readFileSync(new URL("../src/page.js", import.meta.url), "utf8"), { globalThis: page });
const Page = page.CaptainPage;

const SITES = { "chatgpt.com": {}, "claude.ai": {} };

test("sites match by host or subdomain, never by substring", () => {
  assert.equal(siteMatches("chatgpt.com", SITES), "chatgpt.com");
  assert.equal(siteMatches("chat.claude.ai", SITES), "claude.ai");
  assert.equal(siteMatches("evilchatgpt.com", SITES), null);
  assert.equal(siteMatches("chatgpt.com.evil.example", SITES), null);
  assert.equal(siteMatches(null, SITES), null);
  assert.equal(hostOf("https://Claude.AI/chat/1"), "claude.ai");
  assert.equal(hostOf("not a url"), null);
});

test("an allowed answer sends, a masked answer sends the masked text, a block blocks", () => {
  assert.deepEqual(interpret({ allowed: true, masked_text: null }, "hi"), { action: "send", message: "" });
  const masked = interpret({ allowed: true, masked_text: "mail [EMAIL]" }, "mail a@b.com");
  assert.equal(masked.action, "send_masked");
  assert.equal(masked.text, "mail [EMAIL]");
  const blocked = interpret({ allowed: false, message: "A secret was detected", reason_code: "SECRET_DETECTED" }, "x");
  assert.equal(blocked.action, "block");
  assert.match(blocked.message, /secret/);
  assert.equal(blocked.reason, "SECRET_DETECTED");
});

test("an unreadable answer is a block, never an allow", () => {
  for (const bad of [null, undefined, "yes", {}, { allowed: "true" }, { decision: "ALLOW" }]) {
    assert.equal(interpret(bad, "x").action, "block");
  }
});

test("when Captain is unreachable the fail mode decides; closed is the default", () => {
  assert.equal(onUnreachable("closed").action, "block");
  assert.equal(onUnreachable(undefined).action, "block");
  assert.equal(onUnreachable("open").action, "send");
});

test("the request carries the key in the header and the text in the body, only over https", () => {
  const r = buildRequest("https://captain.example.com/", "k1", "chatgpt.com", "hello");
  assert.equal(r.url, "https://captain.example.com/v1/browser/check");
  assert.equal(r.init.headers.Authorization, "Bearer k1");
  assert.deepEqual(JSON.parse(r.init.body), { site: "chatgpt.com", text: "hello" });
  assert.equal(r.init.redirect, "manual");
  assert.throws(() => buildRequest("http://captain.example.com", "k", "a.com", "x"), /https/);
  assert.throws(() => buildRequest("https://captain.example.com", "", "a.com", "x"), /key/);
  assert.doesNotThrow(() => buildRequest("http://127.0.0.1:8000", "k", "a.com", "x"));
});

test("long text is refused before it is sent", () => {
  assert.equal(tooLong("x".repeat(MAX_TEXT)), false);
  assert.equal(tooLong("x".repeat(MAX_TEXT + 1)), true);
});

test("the manifest is limited to the watched sites and the one Captain address", () => {
  const m = manifestFor("https://captain.example.com", ["chatgpt.com", "claude.ai"]);
  assert.equal(m.manifest_version, 3);
  assert.deepEqual(m.host_permissions, ["https://captain.example.com/*"]);
  assert.deepEqual(m.content_scripts[0].matches, [
    "https://chatgpt.com/*", "https://*.chatgpt.com/*", "https://claude.ai/*", "https://*.claude.ai/*",
  ]);
  assert.deepEqual(m.permissions, ["storage"]);
  assert.deepEqual(m.content_scripts[0].js, ["scope.js", "page.js", "content.js"]);
  assert.throws(() => manifestFor("http://captain.example.com", ["a.com"]), /https/);
  assert.throws(() => manifestFor("https://captain.example.com", []), /site/);
  assert.throws(() => manifestFor("https://captain.example.com", ["a.com/../x"]), /bad site/);
});

test("plain http only for the exact test address the package came from", () => {
  const qa = { captainUrl: "http://glixify.10.0.0.16.nip.io", allowPlainHttp: true };
  assert.throws(() => buildRequest("http://glixify.10.0.0.16.nip.io", "k", "a.com", "x"), /https/);
  assert.doesNotThrow(() => buildRequest("http://glixify.10.0.0.16.nip.io/", "k", "a.com", "x", qa));
  assert.throws(() => buildRequest("http://evil.example", "k", "a.com", "x", qa), /https/);
  // a preset without the flag (an https install's package): still refused
  assert.throws(() => buildRequest(qa.captainUrl, "k", "a.com", "x", { captainUrl: qa.captainUrl }), /https/);
});


test("a box counts as masked only when it holds the masked text, ignoring spacing", () => {
  assert.equal(sameText("My email is <EMAIL_1>", "My email is <EMAIL_1>"), true);
  assert.equal(sameText("My email is\n<EMAIL_1>  ", "My email is <EMAIL_1>"), true);
  assert.equal(sameText("My email is a@b.com", "My email is <EMAIL_1>"), false);
  assert.equal(sameText("", "My email is <EMAIL_1>"), false);
  assert.equal(sameText(null, "x"), false);
  assert.equal(sameText("My email is <EMAIL_1>\u200B\u200C\u200B\u200C", "My email is <EMAIL_1>"), true, "zero-width characters an editor leaves are not a difference");
  assert.equal(sameText("My email is a@b.com\u200B", "My email is <EMAIL_1>"), false, "but different text is still different");
});
test("a receipt in the answer is passed on; without one nothing extra is added", () => {
  assert.deepEqual(interpret({ allowed: true, masked_text: null, receipt: "r.s" }, "hi"), { action: "send", message: "", receipt: "r.s" });
  assert.equal(interpret({ allowed: true, masked_text: "m [EMAIL]", receipt: "r.s" }, "m a@b.com").receipt, "r.s");
  assert.equal(interpret({ allowed: true, masked_text: null, receipt: null }, "hi").receipt, undefined);
  assert.equal(interpret({ allowed: false, message: "no", receipt: "r.s" }, "x").receipt, undefined);
});

test("the usage request carries only the receipt, to the usage address, over https", () => {
  const r = buildUsageRequest("https://captain.example.com/", "k1", "abc.def");
  assert.equal(r.url, "https://captain.example.com/v1/browser/usage");
  assert.deepEqual(JSON.parse(r.init.body), { receipt: "abc.def" });
  assert.equal(r.init.headers.Authorization, "Bearer k1");
  assert.throws(() => buildUsageRequest("http://captain.example.com", "k", "r"), /https/);
  assert.throws(() => buildUsageRequest("https://captain.example.com", "", "r"), /key/);
});

const SITES_JSON = JSON.parse(readFileSync(new URL("../sites.json", import.meta.url), "utf8")).sites;

test("all supported hosts are listed; only Microsoft 365 is limited to its chat path", () => {
  for (const h of ["chatgpt.com", "claude.ai", "gemini.google.com", "m365.cloud.microsoft", "copilot.microsoft.com", "copilot.cloud.microsoft", "perplexity.ai"]) {
    assert.ok(SITES_JSON[h], h);
  }
  assert.deepEqual(scopeFor(SITES_JSON, Object.keys(SITES_JSON)), { "m365.cloud.microsoft": ["/chat"] });
  // building for a chosen subset keeps the scope of the sites that stay
  assert.deepEqual(scopeFor(SITES_JSON, ["claude.ai"]), {});
  assert.throws(() => scopeFor({ "a.com": { paths: [] } }, ["a.com"]), /non-empty/);
  assert.throws(() => scopeFor({ "a.com": { paths: ["chat"] } }, ["a.com"]), /bad path/);
  assert.throws(() => scopeFor({ "a.com": { paths: ["/a b"] } }, ["a.com"]), /bad path/);
});

test("the built manifest injects the content script on every Copilot host, Copilot's own included", () => {
  const m = manifestFor("https://captain.example.com", Object.keys(SITES_JSON));
  const matches = m.content_scripts[0].matches;
  for (const h of ["copilot.cloud.microsoft", "copilot.microsoft.com", "m365.cloud.microsoft"]) {
    assert.ok(matches.includes(`https://${h}/*`), h);
  }
  // the page the person actually uses (seen live) is covered, and is not path-limited
  assert.equal(Page.inScope(scopeFor(SITES_JSON, Object.keys(SITES_JSON)), "copilot.cloud.microsoft", "/home"), true);
});

test("a path-scoped host is watched only under its listed paths; other pages are left alone", () => {
  const scope = { "m365.cloud.microsoft": ["/chat"] };
  const ok = (h, p) => Page.inScope(scope, h, p);
  assert.equal(ok("m365.cloud.microsoft", "/chat"), true);
  assert.equal(ok("m365.cloud.microsoft", "/chat/conversation/1"), true);
  assert.equal(ok("m365.cloud.microsoft", "/"), false);
  assert.equal(ok("m365.cloud.microsoft", "/launch/Word"), false);
  assert.equal(ok("m365.cloud.microsoft", "/chatter"), false); // a prefix is not a path match
  assert.equal(ok("www.m365.cloud.microsoft", "/search"), false);
  // a site with no scope entry is watched whole
  assert.equal(ok("claude.ai", "/new"), true);
  assert.equal(ok("copilot.microsoft.com", "/"), true);
});

test("the conversation token stays while one conversation goes on and changes when it does not", () => {
  const t = Page.newTracker("/", "page1");
  const a = t.token("/", 0);
  assert.equal(t.token("/", 1000), a); // nothing moved
  // first message released at the start page, the site then opens the chat's own address
  t.released("/", 2000);
  t.observe("/c/abc", 3000);
  assert.equal(t.token("/c/abc", 600000), a); // same conversation, minutes later
  // the person opens another conversation
  const b = t.token("/c/xyz", 700000);
  assert.notEqual(b, a);
  // the person starts a new chat: back to the start address
  const c = t.token("/", 800000);
  assert.notEqual(c, b);
});

test("moving to an existing conversation without a message just sent is never a continuation", () => {
  const t = Page.newTracker("/", "p");
  const a = t.token("/", 0);
  assert.notEqual(t.token("/c/old", 5000), a); // nothing was released at "/" first
  const u = Page.newTracker("/", "p");
  const x = u.token("/", 0);
  u.released("/", 1000);
  u.observe("/c/new", 60000); // 59 seconds later: too late to be the chat's own address
  assert.notEqual(u.token("/c/new", 60001), x);
});

test("a page reload starts a clean conversation (a new page id)", () => {
  assert.notEqual(Page.newTracker("/c/a", "id1").token("/c/a", 0), Page.newTracker("/c/a", "id2").token("/c/a", 0));
});

test("follow-up history: only released prompts, at most three, same site, conversation and key", () => {
  const ctx = { host: "chatgpt.com", token: "p:0", kid: "k1" };
  let rec = openHistory(undefined, ctx, 0);
  assert.deepEqual(historyItems(rec), []);
  for (let i = 1; i <= 5; i++) rec = commitEntry(rec, ctx, { receipt: `r${i}.s`, text: `prompt ${i}` }, i);
  assert.equal(HISTORY_MAX, 3);
  assert.deepEqual(historyItems(rec).map((e) => e.text), ["prompt 3", "prompt 4", "prompt 5"]);
  // another conversation, another site or another key never sees them
  assert.deepEqual(historyItems(openHistory(rec, { ...ctx, token: "p:1" }, 10)), []);
  assert.deepEqual(historyItems(openHistory(rec, { ...ctx, host: "claude.ai" }, 10)), []);
  assert.deepEqual(historyItems(openHistory(rec, { ...ctx, kid: "k2" }, 10)), []);
  // old entries expire before their receipts do
  assert.deepEqual(historyItems(openHistory(rec, ctx, 5 + HISTORY_TTL_MS + 1)), []);
  assert.equal(historyItems(openHistory(rec, ctx, 3 + HISTORY_TTL_MS)).length, 3); // entry 3 is exactly at the limit
  assert.equal(historyItems(openHistory(rec, ctx, 4 + HISTORY_TTL_MS)).length, 2);
});

test("history entries carry only the receipt and the released text", () => {
  const ctx = { host: "claude.ai", token: "p:0", kid: "k" };
  const rec = commitEntry(undefined, ctx, { receipt: "r.s", text: "mail [EMAIL_1]", extra: "ignored" }, 1);
  assert.deepEqual(historyItems(rec), [{ receipt: "r.s", text: "mail [EMAIL_1]" }]);
});

test("the key fingerprint is short, stable and not the key", async () => {
  const a = await keyId("cpt_secretkey");
  assert.equal(a, await keyId("cpt_secretkey"));
  assert.notEqual(a, await keyId("cpt_other"));
  assert.equal(a.length, 12);
  assert.ok(!a.includes("secret"));
});

test("the check request carries history only when there is some; the answer exposes the released text", () => {
  const plain = buildRequest("https://c.example.com", "k", "claude.ai", "hi", undefined, []);
  assert.deepEqual(JSON.parse(plain.init.body), { site: "claude.ai", text: "hi" });
  const h = [{ receipt: "r.s", text: "earlier" }];
  const withHist = buildRequest("https://c.example.com", "k", "claude.ai", "hi", undefined, h);
  assert.deepEqual(JSON.parse(withHist.init.body), { site: "claude.ai", text: "hi", history: h });
  const a = interpret({ allowed: true, masked_text: "m [EMAIL_1]", receipt: "r.s", released_head: "m [EMAIL_1]" }, "m a@b.com");
  assert.equal(a.head, "m [EMAIL_1]"); // the masked text, never the original
  assert.equal(interpret({ allowed: true, masked_text: null }, "hi").head, undefined);
  assert.equal(interpret({ allowed: false, message: "no", receipt: "r.s", released_head: "x" }, "x").head, undefined);
});

test("a site's Send-button selector reaches the build only when sites.json gives one, and only plain selectors are accepted", () => {
  assert.deepEqual(sendSelectorsFor(SITES_JSON, Object.keys(SITES_JSON)), { "copilot.cloud.microsoft": "button[aria-label='Send']", "perplexity.ai": "button[aria-label='Submit']" });
  assert.deepEqual(sendSelectorsFor(SITES_JSON, ["claude.ai", "chatgpt.com"]), {}); // nothing for sites without one
  assert.deepEqual(sendSelectorsFor({ "a.com": { send: "  #send  " } }, ["a.com"]), { "a.com": "#send" });
  for (const bad of ["", "   ", 5, "button{x}", "a<b", "x".repeat(201), "b; alert(1)"]) {
    assert.throws(() => sendSelectorsFor({ "a.com": { send: bad } }, ["a.com"]), /bad send selector/, String(bad));
  }
});

test("the Send hint is found for the host and its subdomains, never by substring", () => {
  const map = { "copilot.cloud.microsoft": "button[aria-label='Send']" };
  assert.equal(Page.sendFor("copilot.cloud.microsoft", map), "button[aria-label='Send']");
  assert.equal(Page.sendFor("www.copilot.cloud.microsoft", map), "button[aria-label='Send']");
  assert.equal(Page.sendFor("www.perplexity.ai", { "perplexity.ai": "button[aria-label='Submit']" }), "button[aria-label='Submit']");
  assert.equal(Page.sendFor("evilcopilot.cloud.microsoft", map), null);
  assert.equal(Page.sendFor("claude.ai", map), null);
  assert.equal(Page.sendFor("claude.ai", undefined), null);
  assert.equal(Page.sendFor("a.com", { "a.com": ["not", "a", "string"] }), null);
});

test("Copilot's start page /home counts as the start of a chat, so a follow-up keeps its conversation", () => {
  assert.ok(Page.ROOT_PATHS.includes("/home"));
  const t = Page.newTracker("/home", "p");
  const first = t.token("/home", 0);
  t.released("/home", 1000);
  assert.equal(t.token("/chat/abc", 2000), first); // the chat opens its own address right after sending
  assert.notEqual(t.token("/home", 60000), first); // New chat
});

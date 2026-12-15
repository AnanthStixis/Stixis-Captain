// Pure logic for the Captain companion: no VS Code imports, so it is unit-tested directly.
import { createHash } from "node:crypto";

/** An emergency stop (kill switch) that refuses some or all of this key's AI calls. */
export interface Stop {
  scope: string; // org | principal | key | application | project | register | channel | model
  target: string;
  reason: string;
  since: string;
}

export interface GovernanceStatus {
  principal: string;
  register_id: string;
  system: string;
  risk_tier: string;
  autonomy: string;
  project: string;
  application: string;
  environment: string;
  allowed_models: string[];
  stops?: Stop[]; // older gateways do not send these
  mcp_url?: string | null;
}

export interface Budget {
  scope: string;
  period: string;
  limit: number;
  spent: number;
  reserved: number;
  remaining: number;
  percent_used: number | null;
}

export interface Usage {
  budgets: Budget[];
  tightest: { kind: string; remaining: number } | null;
}

/** What the open folder says it belongs to (settings captain.project / application /
 * environment, usually committed in the folder's .vscode/settings.json). */
export interface FolderContext {
  name: string; // shown in the tooltip only, never sent
  project?: string;
  application?: string;
  environment?: string;
}

export type StatusResult =
  | { kind: "no-key" }
  | { kind: "bad-url"; reason: string }
  | { kind: "rejected" }
  | { kind: "refused"; code: string; message: string }
  | { kind: "unreachable" }
  | { kind: "error"; status: number }
  | { kind: "ok"; status: GovernanceStatus };

export interface CallInit {
  method?: "GET" | "POST";
  headers: Record<string, string>;
  body?: string;
  signal: AbortSignal;
}

export type FetchLike = (url: string, init: CallInit) => Promise<{
  ok: boolean;
  status: number;
  json(): Promise<unknown>;
  text(): Promise<string>;
}>;

const LOOPBACK = new Set(["localhost", "127.0.0.1", "[::1]"]);

/** The key is a bearer secret: never send it over plain http to another machine, unless
 * `allowPlainHttp` is on (test networks only, setting captain.allowPlainHttp). */
export function checkGatewayUrl(raw: string, allowPlainHttp = false): { ok: true; base: string } | { ok: false; reason: string } {
  let u: URL;
  try {
    u = new URL(raw);
  } catch {
    return { ok: false, reason: "The gateway URL is not a valid URL." };
  }
  if (u.username || u.password) return { ok: false, reason: "The gateway URL must not contain credentials." };
  if (u.protocol === "https:" || (u.protocol === "http:" && (LOOPBACK.has(u.hostname) || allowPlainHttp))) {
    return { ok: true, base: u.origin + u.pathname.replace(/\/+$/, "") };
  }
  if (u.protocol === "http:")
    return { ok: false, reason: "Use https for the gateway. On a test network you may allow plain http with the setting captain.allowPlainHttp." };
  return { ok: false, reason: "Use https for the gateway (plain http is only allowed for this machine)." };
}

/** True when the key would travel unencrypted to another machine. */
export function plainHttpToAnotherMachine(raw: string): boolean {
  try {
    const u = new URL(raw);
    return u.protocol === "http:" && !LOOPBACK.has(u.hostname);
  } catch {
    return false;
  }
}

function isStatus(v: unknown): v is GovernanceStatus {
  if (typeof v !== "object" || v === null) return false;
  const o = v as Record<string, unknown>;
  return (
    typeof o.principal === "string" &&
    typeof o.register_id === "string" &&
    typeof o.risk_tier === "string" &&
    Array.isArray(o.allowed_models)
  );
}

function isUsage(v: unknown): v is Usage {
  if (typeof v !== "object" || v === null) return false;
  return Array.isArray((v as Record<string, unknown>).budgets);
}

async function call(f: FetchLike, url: string, key: string, timeoutMs: number, body?: unknown) {
  const ctl = new AbortController();
  const timer = setTimeout(() => ctl.abort(), timeoutMs);
  try {
    const headers: Record<string, string> = { Authorization: `Bearer ${key}` };
    if (body === undefined) return await f(url, { headers, signal: ctl.signal });
    headers["Content-Type"] = "application/json";
    return await f(url, { method: "POST", headers, body: JSON.stringify(body), signal: ctl.signal });
  } finally {
    clearTimeout(timer);
  }
}

/** The gateway's refusal in the OpenAI error shape: {"error": {"code", "message"}}. */
async function refusalOf(r: { json(): Promise<unknown> }): Promise<{ code: string; message: string }> {
  try {
    const e = ((await r.json()) as { error?: { code?: unknown; message?: unknown } }).error;
    if (e && typeof e.code === "string" && typeof e.message === "string") return { code: e.code, message: e.message };
  } catch {
    // not JSON: fall through
  }
  return { code: "FORBIDDEN", message: "The gateway refused this key" };
}

export async function fetchStatus(
  f: FetchLike,
  gatewayUrl: string,
  key: string | undefined,
  timeoutMs = 5000,
  allowPlainHttp = false,
): Promise<StatusResult> {
  if (!key) return { kind: "no-key" };
  const chk = checkGatewayUrl(gatewayUrl, allowPlainHttp);
  if (!chk.ok) return { kind: "bad-url", reason: chk.reason };
  try {
    const r = await call(f, `${chk.base}/v1/governance/status`, key, timeoutMs);
    if (r.status === 401) return { kind: "rejected" };
    if (r.status === 403) return { kind: "refused", ...(await refusalOf(r)) };
    if (!r.ok) return { kind: "error", status: r.status };
    const body = await r.json();
    return isStatus(body) ? { kind: "ok", status: body } : { kind: "error", status: r.status };
  } catch {
    return { kind: "unreachable" };
  }
}

/** This key's budgets (GET /v1/usage). Null when they cannot be read: no warning then. */
export async function fetchUsage(
  f: FetchLike,
  gatewayUrl: string,
  key: string,
  timeoutMs = 5000,
  allowPlainHttp = false,
): Promise<Usage | null> {
  const chk = checkGatewayUrl(gatewayUrl, allowPlainHttp);
  if (!chk.ok) return null;
  try {
    const r = await call(f, `${chk.base}/v1/usage`, key, timeoutMs);
    if (!r.ok) return null;
    const body = await r.json();
    return isUsage(body) ? body : null;
  } catch {
    return null;
  }
}

/** The generated Continue configuration (the key is left as a placeholder by the gateway). */
export async function fetchContinueConfig(
  f: FetchLike,
  gatewayUrl: string,
  key: string,
  timeoutMs = 5000,
  allowPlainHttp = false,
): Promise<{ ok: true; yaml: string } | { ok: false; reason: string }> {
  const chk = checkGatewayUrl(gatewayUrl, allowPlainHttp);
  if (!chk.ok) return { ok: false, reason: chk.reason };
  try {
    const r = await call(f, `${chk.base}/v1/ide/continue`, key, timeoutMs);
    if (r.status === 401) return { ok: false, reason: "The gateway rejected the key." };
    if (!r.ok) return { ok: false, reason: `The gateway answered HTTP ${r.status}.` };
    return { ok: true, yaml: await r.text() };
  } catch {
    return { ok: false, reason: "The gateway could not be reached." };
  }
}

// ------------------------------------------------------------------ warnings

export interface Note {
  level: "warn" | "error";
  short: string; // status bar text after "Captain: "
  detail: string; // a tooltip line
}

// Stops on these refuse every call made with the key.
const EVERY_CALL: Record<string, string> = {
  org: "your organisation",
  principal: "you",
  key: "this key",
  application: "the application",
  project: "the project",
  register: "the AI system",
};
// Channels this editor's AI traffic uses, and what stops working when one is stopped.
// Red for the chat itself; yellow for a tool the developer may not use.
const EDITOR_CHANNELS: Record<string, { short: string; what: string; level: Note["level"] }> = {
  API: { short: "AI chat stopped", what: "Copilot's Captain model, Continue and other tools set up with the gateway address", level: "error" },
  IDE: { short: "Claude Code stopped", what: "Claude Code", level: "warn" },
  MCP: { short: "agent tools stopped", what: "Agent tools (MCP)", level: "warn" },
};
const OWN_BUDGET: Record<string, string> = {
  principal: "you",
  key: "this key",
  app: "the application",
  project: "the project",
  model: "the model",
};
const BROADER_BUDGET: Record<string, string> = { org: "your organisation", cost_centre: "your cost centre", team: "your team" };

function sentence(reason: string): string {
  const r = reason.trim();
  return r ? ` (reason given: ${r.replace(/[.\s]+$/, "")})` : "";
}

function usd(micros: number): string {
  return `$${(micros / 1_000_000).toFixed(2)}`;
}

/** Everything worth a warning, most severe first: emergency stops, used-up budgets and a
 * folder that is marked for another project than the key. */
export function assess(s: GovernanceStatus, usage: Usage | null, folder?: FolderContext): Note[] {
  const notes: Note[] = [];
  const allowed = new Set(s.allowed_models);
  const stoppedModels = new Set<string>();
  for (const st of s.stops ?? []) {
    const why = sentence(st.reason);
    const who = EVERY_CALL[st.scope];
    if (who) {
      notes.push({
        level: "error",
        short: "AI calls stopped",
        detail: `An emergency stop is on for ${who} (${st.target})${why}. Every AI call with this key is refused until an administrator switches it off.`,
      });
    } else if (st.scope === "channel" && EDITOR_CHANNELS[st.target]) {
      const ch = EDITOR_CHANNELS[st.target] as { short: string; what: string; level: Note["level"] };
      notes.push({
        level: ch.level,
        short: ch.short,
        detail: `An emergency stop is on for the ${st.target} channel${why}. ${ch.what} cannot use Captain until it is switched off.`,
      });
    } else if (st.scope === "model" && allowed.has(st.target)) {
      stoppedModels.add(st.target);
      notes.push({
        level: "warn",
        short: `model ${st.target} stopped`,
        detail: `An emergency stop is on for the model ${st.target}${why}.`,
      });
    }
  }
  if (allowed.size > 0 && stoppedModels.size === allowed.size) {
    notes.push({ level: "error", short: "AI calls stopped", detail: "Every model this key may use is stopped." });
  }

  for (const b of usage?.budgets ?? []) {
    if (!b.limit) continue;
    const kind = b.scope.split(":", 1)[0] ?? "";
    const owner = OWN_BUDGET[kind] ?? "you";
    const pct = Math.floor(b.percent_used ?? (100 * b.spent) / b.limit);
    if (b.remaining <= 0) {
      notes.push({
        level: "error",
        short: "budget used up",
        detail: `The ${b.period} budget for ${owner} is used up. AI calls are refused until it resets or an administrator raises it.`,
      });
    } else if (pct >= 80) {
      notes.push({
        level: "warn",
        short: `${pct}% of budget used`,
        detail: `${pct}% of the ${b.period} budget for ${owner} is used; ${usd(b.remaining)} is left.`,
      });
    }
  }
  const t = usage?.tightest;
  if (t && t.remaining <= 0 && BROADER_BUDGET[t.kind]) {
    notes.push({
      level: "error",
      short: "budget used up",
      detail: `A budget for ${BROADER_BUDGET[t.kind]} is used up. AI calls are refused until it resets or an administrator raises it.`,
    });
  }

  for (const m of mismatches(s, folder)) notes.push(m.note);
  return notes.sort((a, b) => (a.level === b.level ? 0 : a.level === "error" ? -1 : 1));
}

export type Problem = "plain_http" | "project_mismatch" | "application_mismatch" | "environment_mismatch";

function mismatches(s: GovernanceStatus, folder?: FolderContext): { problem: Problem; note: Note }[] {
  if (!folder) return [];
  const out: { problem: Problem; note: Note }[] = [];
  const check = (want: string | undefined, have: string, what: string, problem: Problem, same: (a: string, b: string) => boolean) => {
    if (!want || same(want, have)) return;
    out.push({
      problem,
      note: {
        level: "warn",
        short: `key is for another ${what}`,
        detail: `This folder is for ${what} "${want}", but your key is for "${have}", so AI use here is counted under "${have}". Set a key for "${want}" with “Captain: Set Key”, or ask your administrator for one.`,
      },
    });
  };
  const exact = (a: string, b: string) => a === b;
  check(folder.project, s.project, "project", "project_mismatch", exact);
  check(folder.application, s.application, "application", "application_mismatch", exact);
  check(folder.environment, s.environment, "environment", "environment_mismatch", (a, b) => a.toUpperCase() === b.toUpperCase());
  return out;
}

/** Setup problems only the editor can see, for the daily report (never the values). */
export function problemsOf(s: GovernanceStatus, folder: FolderContext | undefined, gatewayUrl: string, allowPlainHttp: boolean): Problem[] {
  const out: Problem[] = mismatches(s, folder).map((m) => m.problem);
  if (allowPlainHttp && plainHttpToAnotherMachine(gatewayUrl)) out.unshift("plain_http");
  return out;
}

// ------------------------------------------------------------------ status bar

export interface Display {
  text: string;
  tooltip: string;
  level: "ok" | "warn" | "error";
}

const SCOPE_NOTE =
  "Covers AI calls this key makes through Captain. It does not watch other AI tools on this machine.";

const REFUSED_HELP: Record<string, string> = {
  CONTEXT_UNRESOLVED:
    "Your AI system may have been retired, or its project or application switched off. Every AI call with this key is refused. Ask your Captain administrator.",
};

function folderLine(folder?: FolderContext): string[] {
  if (!folder) return [];
  if (!folder.project && !folder.application && !folder.environment)
    return [`The folder ${folder.name} is not linked to a Captain project (“Captain: Link Folder to Key's Project”).`];
  const parts = [
    folder.project && `project ${folder.project}`,
    folder.application && `application ${folder.application}`,
    folder.environment && folder.environment.toLowerCase(),
  ].filter(Boolean);
  return [`The folder ${folder.name} is for ${parts.join(", ")}.`];
}

/** What the status bar says. It never claims more than what the gateway reported. */
export function describe(r: StatusResult, notes: Note[] = [], folder?: FolderContext): Display {
  switch (r.kind) {
    case "no-key":
      return { text: "Captain: not signed in", tooltip: "Run “Captain: Set Key” to connect this editor.", level: "warn" };
    case "bad-url":
      return { text: "Captain: check gateway URL", tooltip: r.reason, level: "error" };
    case "rejected":
      return { text: "Captain: key rejected", tooltip: "The gateway did not accept this key. Ask for a new one.", level: "error" };
    case "refused": {
      const msg = r.message.replace(/\.?$/, ".");
      return {
        text: "Captain: access refused",
        tooltip: [`${msg[0]?.toUpperCase() ?? ""}${msg.slice(1)}`, REFUSED_HELP[r.code] ?? "Ask your Captain administrator."].join("\n"),
        level: "error",
      };
    }
    case "unreachable":
      return { text: "Captain: gateway unreachable", tooltip: "AI calls through Captain will fail until it is reachable.", level: "error" };
    case "error":
      return { text: "Captain: gateway error", tooltip: `The gateway answered HTTP ${r.status}.`, level: "error" };
    case "ok": {
      const s = r.status;
      const tier = s.risk_tier.replace("TIER_", "Tier ");
      const worst = notes.find((n) => n.level === "error") ?? notes.find((n) => n.level === "warn");
      return {
        text: worst ? `Captain: ${worst.short}` : `Captain: ${s.register_id} · ${tier}`,
        tooltip: [
          ...notes.map((n) => `${n.level === "error" ? "Stopped" : "Warning"}: ${n.detail}`),
          `${s.system} (${s.register_id})`,
          `Signed in as ${s.principal}`,
          `${tier}, autonomy ${s.autonomy}, ${s.environment.toLowerCase()}`,
          `Project ${s.project}, application ${s.application}`,
          ...folderLine(folder),
          `Models: ${s.allowed_models.join(", ") || "none"}`,
          SCOPE_NOTE,
        ].join("\n"),
        level: worst?.level ?? "ok",
      };
    }
  }
}

// ------------------------------------------------------------------ MCP setup

export const MCP_INPUT = "captain-key";

export type McpPlan =
  | {
      ok: true;
      text: string;
      replaced: boolean; // there was a captain entry already
      previous?: string; // its address, when that was a different one
      hadComments: boolean;
      others: string[];
    }
  | { ok: false; reason: string };

/** JSON with comments (as VS Code writes it) to plain JSON: comments and trailing commas
 * outside strings are dropped. `comments` says whether there were any. */
export function stripJsonc(text: string): { text: string; comments: boolean } {
  let out = "";
  let comments = false;
  let i = 0;
  while (i < text.length) {
    const c = text[i] as string;
    if (c === '"') {
      let j = i + 1;
      while (j < text.length && text[j] !== '"') j += text[j] === "\\" ? 2 : 1;
      out += text.slice(i, j + 1);
      i = j + 1;
    } else if (c === "/" && text[i + 1] === "/") {
      comments = true;
      while (i < text.length && text[i] !== "\n") i++;
    } else if (c === "/" && text[i + 1] === "*") {
      comments = true;
      const end = text.indexOf("*/", i + 2);
      i = end < 0 ? text.length : end + 2;
    } else if (c === ",") {
      let j = i + 1;
      while (j < text.length && /\s/.test(text[j] as string)) j++;
      // a trailing comma may also sit before a comment: look past it
      if (text[j] === "/" && (text[j + 1] === "/" || text[j + 1] === "*")) {
        const rest = stripJsonc(text.slice(j));
        const k = rest.text.search(/\S/);
        if (k < 0 || rest.text[k] === "}" || rest.text[k] === "]") {
          i++;
          continue;
        }
      } else if (text[j] === "}" || text[j] === "]") {
        i++;
        continue;
      }
      out += c;
      i++;
    } else {
      out += c;
      i++;
    }
  }
  return { text: out, comments };
}

function isObject(v: unknown): v is Record<string, unknown> {
  return typeof v === "object" && v !== null && !Array.isArray(v);
}

function hostOf(url: string): string | undefined {
  try {
    return new URL(url).host.toLowerCase();
  } catch {
    return undefined;
  }
}

/** Tool servers in this config that do not go through Captain (shown to the developer). */
export function serversOutsideCaptain(servers: Record<string, unknown>, mcpUrl: string): string[] {
  const captain = hostOf(mcpUrl);
  const out: string[] = [];
  for (const [name, def] of Object.entries(servers)) {
    if (name === "captain" || !isObject(def)) continue;
    if (typeof def.url === "string") {
      const host = hostOf(def.url);
      if (host !== captain) out.push(`${name} (${host ?? "unknown address"})`);
    } else if (typeof def.command === "string") {
      out.push(`${name} (runs on this computer)`);
    }
  }
  return out;
}

function isLoopback(url: string): boolean {
  try {
    return LOOPBACK.has(new URL(url).hostname);
  } catch {
    return false;
  }
}

/** Adds (or updates) the `captain` tool server in a folder's .vscode/mcp.json. The key is
 * never written: VS Code asks for it once (`${input:captain-key}`) and keeps it in its
 * secret storage. Every other server and input is kept. */
export function planMcpConfig(existing: string | undefined, mcpUrl: string, gatewayUrl: string, allowPlainHttp = false): McpPlan {
  const chk = checkGatewayUrl(mcpUrl, allowPlainHttp);
  if (!chk.ok) return { ok: false, reason: chk.reason.replace(/gateway/g, "tool server (MCP)") };
  if (isLoopback(chk.base) && !isLoopback(gatewayUrl)) {
    // An install that never set its public MCP address hands out the local default.
    return {
      ok: false,
      reason: `Captain says its agent tools are served at ${chk.base}, on this computer, but its gateway is on another one. Ask your Captain administrator for the tool server address, or set captain.mcpUrl.`,
    };
  }
  let doc: Record<string, unknown> = {};
  let comments = false;
  if (existing !== undefined && existing.trim()) {
    const clean = stripJsonc(existing);
    comments = clean.comments;
    let parsed: unknown;
    try {
      parsed = JSON.parse(clean.text);
    } catch {
      parsed = undefined;
    }
    if (!isObject(parsed)) {
      return { ok: false, reason: "The folder's .vscode/mcp.json could not be read. Fix or remove it, then run this command again." };
    }
    doc = parsed;
  }
  const servers: Record<string, unknown> = isObject(doc.servers) ? { ...doc.servers } : {};
  const replaced = "captain" in servers;
  const old = servers.captain;
  const previous = isObject(old) && typeof old.url === "string" && old.url !== chk.base ? old.url : undefined;
  servers.captain ={ type: "http", url: chk.base, headers: { Authorization: `Bearer \${input:${MCP_INPUT}}` } };
  const inputs = (Array.isArray(doc.inputs) ? doc.inputs : []).filter((i) => !(isObject(i) && i.id === MCP_INPUT));
  inputs.push({ type: "promptString", id: MCP_INPUT, description: "Your Captain key (agent tools)", password: true });
  return {
    ok: true,
    text: `${JSON.stringify({ ...doc, inputs, servers }, null, 2)}\n`,
    replaced,
    ...(previous ? { previous } : {}),
    hadComments: comments,
    others: serversOutsideCaptain(servers, chk.base),
  };
}

// ------------------------------------------------------------------ daily report

export interface IdeReport {
  extension_version: string;
  editor: "vscode" | "vscode-insiders" | "cursor" | "windsurf" | "vscodium" | "other";
  editor_version: string;
  device: string;
  problems: Problem[];
}

export function editorOf(appName: string): IdeReport["editor"] {
  const a = appName.toLowerCase();
  if (a.includes("insiders")) return "vscode-insiders";
  if (a.includes("visual studio code")) return "vscode";
  if (a.includes("cursor")) return "cursor";
  if (a.includes("windsurf")) return "windsurf";
  if (a.includes("vscodium")) return "vscodium";
  return "other";
}

function versionText(v: string, max: number): string {
  return v.replace(/[^0-9A-Za-z.+-]/g, "").slice(0, max) || "unknown";
}

/** What the daily report says. The device is a hash of the editor's own machine id, never
 * the machine's name; no folder, file or setting value is included. */
export function buildReport(extensionVersion: string, appName: string, editorVersion: string, machineId: string, problems: Problem[]): IdeReport {
  return {
    extension_version: versionText(extensionVersion, 20),
    editor: editorOf(appName),
    editor_version: versionText(editorVersion, 40),
    device: createHash("sha256").update(`captain-ide|${machineId}`).digest("hex").slice(0, 32),
    problems: [...new Set(problems)].sort(),
  };
}

export function signature(r: IdeReport): string {
  return createHash("sha256").update(JSON.stringify(r)).digest("hex").slice(0, 32);
}

export function today(now = new Date()): string {
  return now.toISOString().slice(0, 10);
}

/** The reports sent today (their signatures), kept in the editor's own storage. */
export interface ReportLog {
  day: string;
  sent: string[];
}

/** One report a day, and another the same day only when it says something not yet sent
 * today (switching between two folders does not send the same two reports again). */
export function reportDue(log: ReportLog | undefined, r: IdeReport, now = new Date()): boolean {
  return !log || log.day !== today(now) || !log.sent.includes(signature(r));
}

export function logReport(log: ReportLog | undefined, r: IdeReport, now = new Date()): ReportLog {
  const day = today(now);
  const sent = log && log.day === day ? log.sent : [];
  return { day, sent: [...sent, signature(r)].slice(-20) };
}

/** When to try again after a report the gateway did not take: tomorrow (UTC) when it
 * will not take it today, in an hour when it could not be reached. */
export function retryAt(result: "skip" | "retry", now = new Date()): number {
  if (result === "retry") return now.getTime() + 3_600_000;
  return Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate() + 1);
}

/** "sent", "skip" (the gateway will not take it today: older Captain, refused or the
 * daily limit) or "retry" (unreachable or a server error: try again later). */
export async function sendReport(
  f: FetchLike,
  gatewayUrl: string,
  key: string,
  report: IdeReport,
  timeoutMs = 5000,
  allowPlainHttp = false,
): Promise<"sent" | "skip" | "retry"> {
  const chk = checkGatewayUrl(gatewayUrl, allowPlainHttp);
  if (!chk.ok) return "skip";
  try {
    const r = await call(f, `${chk.base}/v1/ide/report`, key, timeoutMs, report);
    if (r.ok) return "sent";
    return r.status >= 500 ? "retry" : "skip";
  } catch {
    return "retry";
  }
}

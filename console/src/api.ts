// Typed client for the Captain Admin API. Two ways to be signed in:
//  - SSO (production): an HttpOnly session cookie set by the server. JavaScript never
//    sees an identity token. State-changing requests carry the session's CSRF token,
//    held in memory only.
//  - Dev token (local only): kept in sessionStorage (cleared when the tab closes).
// Every permission is enforced by the server; the UI only hides what the user cannot do.

const TOKEN_KEY = "captain.admin.token";
let csrfToken: string | null = null;

export function setCsrf(t: string | null): void {
  csrfToken = t;
}

export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string,
  ) {
    super(message);
  }
}

export function getToken(): string | null {
  try {
    return sessionStorage.getItem(TOKEN_KEY);
  } catch {
    return null;
  }
}

export function setToken(t: string | null): void {
  try {
    if (t) sessionStorage.setItem(TOKEN_KEY, t);
    else sessionStorage.removeItem(TOKEN_KEY);
  } catch {
    /* storage unavailable: the user signs in again */
  }
}

function authHeaders(method: string): Record<string, string> {
  const token = getToken();
  if (token) return { Authorization: `Bearer ${token}` };
  return method !== "GET" && csrfToken ? { "X-CSRF-Token": csrfToken } : {};
}

async function request<T>(method: string, path: string, body?: unknown, file?: File): Promise<T> {
  const res = await fetch(`/admin/v1${path}`, {
    method,
    credentials: "same-origin", // sends the session cookie
    headers: {
      ...authHeaders(method),
      ...(file ? { "Content-Type": "application/octet-stream" } : body !== undefined ? { "Content-Type": "application/json" } : {}),
    },
    body: file ?? (body !== undefined ? JSON.stringify(body) : undefined),
  });
  if (!res.ok) {
    let code = "ERROR";
    let message = res.statusText;
    try {
      const j = await res.json();
      const e = j.detail ?? j;
      code = e.error ?? code;
      message = e.message ?? (typeof e.detail === "string" ? e.detail : JSON.stringify(e));
    } catch {
      /* non-JSON error body */
    }
    // 401 = not signed in. A 403 (permission or CSRF) never ends the session.
    if (res.status === 401) {
      setToken(null);
      setCsrf(null);
    }
    throw new ApiError(res.status, code, message);
  }
  return (await res.json()) as T;
}

export const api = {
  get: <T>(p: string) => request<T>("GET", p),
  post: <T>(p: string, b?: unknown) => request<T>("POST", p, b ?? {}),
  put: <T>(p: string, b: unknown) => request<T>("PUT", p, b),
  del: <T>(p: string) => request<T>("DELETE", p),
  /** Send one file as the request body (the name goes in the path). */
  upload: <T>(p: string, f: File) => request<T>("POST", p, undefined, f),
};

/** Authenticated file download (evidence zip, XLSX, CSV). */
/** A file as a blob address a <video> can play (the request carries the sign-in; the tag cannot). */
export async function getBlobUrl(path: string): Promise<string> {
  const res = await fetch(`/admin/v1${path}`, { credentials: "same-origin", headers: authHeaders("GET") });
  if (!res.ok) throw new ApiError(res.status, "ERROR", `could not load (${res.status})`);
  return URL.createObjectURL(await res.blob());
}

/** Plain text (for example a guide in markdown). */
export async function getText(path: string): Promise<string> {
  const res = await fetch(`/admin/v1${path}`, { credentials: "same-origin", headers: authHeaders("GET") });
  if (!res.ok) throw new ApiError(res.status, "ERROR", `could not load (${res.status})`);
  return res.text();
}

export async function download(path: string, fallbackName: string): Promise<void> {
  const res = await fetch(`/admin/v1${path}`, { credentials: "same-origin", headers: authHeaders("GET") });
  if (!res.ok) {
    let message = `download failed (${res.status})`;
    try {
      const j = await res.json();
      message = (j.detail ?? j).message ?? message;
    } catch {
      /* not JSON */
    }
    throw new ApiError(res.status, "DOWNLOAD_FAILED", message);
  }
  const blob = await res.blob();
  const cd = res.headers.get("Content-Disposition") ?? "";
  const name = /filename="([^"]+)"/.exec(cd)?.[1] ?? fallbackName;
  saveFile(blob, name);
}

/** Save something already in the browser as a file. */
export function saveFile(blob: Blob, name: string): void {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  a.click();
  URL.revokeObjectURL(url);
}

// ------------------------------------------------------------------ types
export interface Me {
  id: string;
  roles: string[];
  permissions: string[];
  inspection_exempt_keys?: boolean;
}

export interface SessionInfo extends Me {
  csrf_token: string;
}

export interface AuthConfig {
  sso: boolean;
  dev_token: boolean;
  admin_key?: boolean;
  stixis_console?: boolean;
  email_link?: boolean;
  /** Stixis console: staff sign in with email and password. */
  password?: boolean;
}

export interface Overview {
  period_days: number;
  governed_calls: number;
  /** AI calls as every page counts them: model calls that went through and were settled. Not stopped calls, not browser prompts. */
  ai_calls: number;
  observed_events: number;
  decisions: Record<string, number>;
  refusals_by_reason: Record<string, number>;
  risk_levels: Record<string, number>;
  spend_micros: number;
  estimated_spend_micros: number;
  /** `estimated`: the part of the totals Captain counted itself, not the provider. */
  tokens: { input: number; output: number; estimated?: number };
  // Browser extension usage: recorded prompt counts, apart from spend and tokens above.
  browser: BrowserUsageStats;
  latency_ms: { p50: number | null; p95: number | null };
  spend_by_model: Record<string, number>;
  daily: { day: string; calls: number; ai_calls: number; refused: number; spend_micros: number }[];
  approvals_pending: number;
  answers_flagged?: number;
  alerts_recent: Alert[];
  kill_switches_active: number;
  definitions: Record<string, string>;
}

export interface UsageBreakdown {
  by: string;
  period_days: number;
  total_cost_micros: number;
  /** Stopped calls no row can show because nobody could be named for them (a missing or wrong key). */
  unattributed_refused?: number;
  items: {
    key: string;
    /** What the principal is (USER, APPLICATION, AGENT, SERVICE_ACCOUNT) and its display name. People grouping only. */
    type?: string;
    name?: string;
    calls: number;
    refused: number;
    tokens_in: number;
    tokens_out: number;
    cost_micros: number;
    estimated_cost_micros: number;
    /** Tokens in the row that Captain counted itself, not the provider. */
    estimated_tokens?: number;
    share_pct: number;
  }[];
  // Browser extension usage for the same grouping. Recorded counts, kept beside the governed
  // rows and never added to cost, share or totals. Prompt counts exist for people only.
  browser_items: BrowserBreakdownRow[];
}

// Browser-extension usage, per employee. Every figure is a count Captain recorded. There are
// no token or cost figures: only the AI vendor's own usage report has them.
export interface BrowserUsageStats {
  prompts: number;
  allowed: number;
  blocked: number;
  submitted: number;
  first_used: string | null;
  last_used: string | null;
}

export type BrowserBreakdownRow = Omit<BrowserUsageStats, "prompts" | "allowed" | "blocked"> &
  Partial<Pick<BrowserUsageStats, "prompts" | "allowed" | "blocked">> & { key: string };

// One row per (group, platform). Every figure is a count Captain recorded.
export interface BrowserDetailRow {
  key: string | null; // null = not attributed
  type?: string | null; // what the principal is; people grouping only
  name?: string | null; // its display name
  platform: string;
  module: "browser";
  prompts: number;
  allowed: number;
  blocked: number;
  submitted: number;
}
// Governed usage per key and channel: the same calls as the governed rows, split by the channel
// Core recorded (API, SDK, MCP, IDE, HOOK, DESKTOP). Browser prompts come from BrowserDetail.
export interface UsageChannelRow {
  key: string;
  channel: string;
  calls: number;
  tokens_in: number;
  tokens_out: number;
  cost_micros: number;
}
export interface UsageChannels {
  module: "channels";
  by: string;
  period_days: number;
  items: UsageChannelRow[];
}
export interface BrowserDetail {
  module: "browser_detail";
  period_days: number;
  basis: string;
  truncated: boolean;
  items: BrowserDetailRow[];
}
// Tokens and cost the AI vendor itself reported (Claude Enterprise Analytics API). A figure the
// vendor did not report is null and is shown as N/A, never 0. Kept apart from governed usage.
export interface VendorUsageItem {
  period_start: string | null;
  key: string; // employee (Captain person id) or model
  model: string | null;
  provider: string;
  input_tokens: number | null;
  output_tokens: number | null;
  cache_read_tokens: number | null;
  cache_creation_tokens: number | null;
  total_tokens: number | null;
  cost_micros: number | null;
  tokens_partial: boolean;
  cost_partial: boolean;
  rows: number;
  actor_type?: string | null; // user, service account or API key, as the vendor reports it
}
export interface VendorUsage {
  module: "vendor";
  source: string;
  period_days: number;
  data_refreshed_at: string | null;
  truncated: boolean;
  items: VendorUsageItem[];
}
export type BrowserUsagePlatform = BrowserUsageStats & { platform: string };
export type BrowserUsageDay = BrowserUsageStats & { date: string; platforms: BrowserUsagePlatform[] };
export type BrowserUsageEmployee = BrowserUsageStats & {
  principal_id: string;
  display_name: string;
  platforms: BrowserUsagePlatform[];
  daily: BrowserUsageDay[];
};

export interface BrowserUsage {
  module: "browser";
  period_days: number;
  day_offset_minutes: number;
  basis: string;
  employees: BrowserUsageEmployee[];
}

/** A spending limit and how much of it is used this period (money held for calls still
 * running counts as used). Over 100 means an alert-only limit was passed. */
export interface LimitUse {
  scope: string;
  period: "DAILY" | "MONTHLY";
  hard: boolean;
  limit_micros: number;
  spent_micros: number;
  reserved_micros: number;
  used_pct: number;
}

export interface ConsumptionRow {
  key: string;
  /** Display name of a person or app; null for the other groups. */
  name?: string | null;
  calls: number;
  spent_micros: number;
  estimated_micros: number;
  /** Share of the company budget; null when the company has no budget. */
  pct_of_company: number | null;
  pct_of_spend: number;
  /** Its own limit, when it has one. */
  own: LimitUse | null;
}

/** GET /usage/consumption: budget used in the company budget's current period. */
export interface Consumption {
  period: "DAILY" | "MONTHLY";
  since: string;
  company: LimitUse | null;
  spent_micros: number;
  groups: Record<
    "people" | "teams" | "apps" | "tools" | "models" | "cost_centres",
    { items: ConsumptionRow[]; more: number }
  >;
}

export interface ObservedSource {
  source: string;
  kind: "vendor import" | "hook";
  events: number;
  unmapped_events: number;
  principals: number;
  tokens_in: number;
  tokens_out: number;
  /** Null when no event reported a cost (not available, not zero). */
  cost_micros: number | null;
  /** True when only some events reported a cost, so the figure is a lower bound. */
  cost_partial: boolean;
  first_day: string;
  last_day: string;
}

export interface ObservedActor {
  source: string;
  principal: string;
  mapped: boolean;
  events: number;
  tokens_in: number;
  tokens_out: number;
  cost_micros: number | null;
  cost_partial: boolean;
}

export interface ObservedUsage {
  period_days: number;
  totals: {
    events: number;
    sources: number;
    principals: number;
    unmapped_events: number;
    tokens_in: number;
    tokens_out: number;
    cost_micros: number | null;
    cost_partial: boolean;
  };
  governed_spend_micros: number;
  by_source: ObservedSource[];
  actors: ObservedActor[];
  daily: { day: string; events: number; cost_micros: number | null; cost_partial: boolean }[];
  note: string;
}

export interface EventItem {
  partition: string;
  seq: number;
  event_id: string;
  event_type: string;
  recorded_at: string;
  request_id: string | null;
  channel: string | null;
  coverage: string | null;
  principal_id: string | null;
  register_id: string | null;
  decision: string | null;
  reason_code: string | null;
  policy_version: string | null;
  model: string | null;
  tool: string | null;
  risk_level: string | null;
  risk_score: number | null;
  cost_micros: number | null;
  usage_source: string | null;
  input_tokens: number | null;
  output_tokens: number | null;
  /** How reliable the cost is: CALCULATED, ESTIMATED (see cost_caveats) or UNAVAILABLE. */
  cost_basis?: string | null;
  cost_caveats?: string[];
  /** Null when the provider did not report it. That is not zero. */
  cached_input_tokens?: number | null;
  cache_write_tokens?: number | null;
  reasoning_tokens?: number | null;
  /** Per count: REPORTED, DERIVED, ESTIMATED, UNAVAILABLE or NOT_APPLICABLE. */
  token_basis?: Record<string, string> | null;
  /** Set when the call used tokens but did not finish normally (for example CLIENT_DISCONNECTED). */
  usage_outcome?: string | null;
  latency_ms: number | null;
  details: Record<string, unknown> | null;
  entry_hash: string;
  anchor_id: string | null;
  // Plain-language description (backend captain/api/describe.py)
  headline: string;
  /** Short sentence for the Activity table (no who, no cost: they have their own columns). */
  summary?: string;
  /** On Activity, the request's cost joined onto its row: charged, or returned (not charged). */
  charge?: "charged" | "not_charged";
  outcome: string;
  outcome_tone: string;
  category: string;
  who: string;
  why: string | null;
}

export interface KeyView {
  key_id: string;
  principal_id: string;
  register_id: string;
  project_id: string;
  application_id: string;
  environment: string;
  status: string;
  label: string;
  channel: "API" | "SDK" | null; // what the key was registered for
  // What happens to its content now: "normal" (no registration), "not_checked" (exempt
  // right now) or "checked" (registered, but the release gate or register entry restores checks)
  content_checks: "normal" | "not_checked" | "checked";
  created_at: string;
  expires_at: string | null;
  revoked_at: string | null;
  revoked_reason: string | null;
  last_used_at: string | null;
}

export interface RegisterEntry {
  id: string;
  name: string;
  risk_tier: string;
  autonomy: string;
  owner_id: string;
  cost_centre: string;
  purpose: string;
  allowed_models: string[];
  allowed_tools: string[];
  active: boolean;
  eu_ai_act_high_risk: boolean;
  version: number;
  /** Facts for attribute rules (ADR-011), e.g. { data_classification: "restricted" }. */
  attributes?: Record<string, string>;
}

export interface Budget {
  scope: string;
  period: string;
  limit_micros: number;
  hard: boolean;
  bucket: string;
  effective_limit_micros: number;
  spent_micros: number;
  reserved_micros: number;
  alert_thresholds: number[];
}

export interface KillEntry {
  scope: string;
  target: string;
  reason: string;
  actor_id: string;
  activated_at: string;
}

export interface Ticket {
  ticket_id: string;
  state: string;
  requested_by: string;
  register_id: string;
  action_summary: string;
  policy_version: string;
  assigned_approvers: string[];
  created_at: string;
  expires_at: string;
  escalated_at: string | null;
  approver_id: string | null;
  reason: string | null;
}

export interface Alert {
  id: string;
  kind: string;
  severity: string;
  subject: string;
  details: Record<string, unknown>;
  register_id: string | null;
  created_at: string;
  delivered: boolean;
  attempts: number;
  title: string;
  what_to_do: string;
}

export type CoverageClass = "GOVERNED" | "OBSERVED" | "BYPASS_DETECTED" | "UNOBSERVED";
export interface Coverage {
  period_days: number;
  total_events: number;
  classes: { coverage: CoverageClass; events: number; share_pct: number }[];
  by_channel: ({ channel: string } & Record<CoverageClass, number>)[];
  by_person: ({ principal_id: string } & Record<CoverageClass, number>)[];
  note: string;
}

export interface AgentRow {
  id: string;
  name: string;
  tier: string;
  autonomy: string;
  owner_id: string;
  active: boolean;
  allowed_models: string[];
  allowed_tools: string[];
  calls: number;
  refused: number;
  tools_held: number;
  tools_run: number;
  last_active: string | null;
  eval_scored: number;
  eval_mean: number | null;
  eval_low: number;
  eval_failed: number;
}

export interface AttributeRule {
  id: string;
  effect: "block" | "require_approval";
  message: string;
  description?: string;
  when: { attr: string; any_of?: string[]; none_of?: string[] }[];
  /** The conditions in words, e.g. "principal.department is HR and ...". */
  summary: string;
}
export interface PolicyDocument {
  id: string;
  version: number;
  filename: string;
  size: number;
  uploaded_by: string;
  uploaded_at: string;
}
export interface ContentLogging {
  enabled: boolean;
  default_days: number;
  by_tier: Record<string, number>;
  answers_kept: boolean;
}
export interface PolicyVersion {
  version: number;
  changed_by: string;
  at: string;
  reason: string;
  approval_ref: string | null;
  tiers: Record<string, Record<string, unknown>>;
}
export interface PolicyHistory {
  current: number;
  review_required: boolean;
  versions: PolicyVersion[];
}
export interface PolicyProposal {
  id: string;
  status: "pending" | "published" | "rejected" | "withdrawn";
  reason: string;
  approval_ref: string | null;
  proposed_by: string;
  at: string;
  base_version: number;
  tiers: Record<string, Record<string, unknown>>;
  decided_by: string | null;
  decided_at: string | null;
  decision_note: string;
  published_version: number | null;
  /** The policy changed after it was drafted; it must be drafted again. */
  stale: boolean;
}
export interface PolicyInfo {
  bundle: { name?: string; version?: string } | null;
  /** What applies now: the standard rules with the company's own changes. */
  tiers: Record<string, Record<string, unknown>> | null;
  standard?: Record<string, Record<string, unknown>> | null;
  configurable?: boolean;
  company?: { version: number; changed_by: string; at: string; reason: string } | null;
  tools: Record<string, unknown> | null;
  attribute_rules?: AttributeRule[];
}
export interface SimulationResult {
  decision: string;
  reason_code: string;
  explanation: string;
  policy_ids: string[];
  policy_bundle: string;
  policy_version: string;
  limits: Record<string, unknown>;
  simulated: boolean;
}

export interface RateLimit {
  scope: string;
  requests_per_minute: number | null;
  tokens_per_minute: number | null;
}

// ------------------------------------------------- company, users, setup
export interface UserView {
  id: string;
  email: string;
  name: string;
  team: string | null;
  job_title?: string | null;
  roles: string[];
  active: boolean;
  keys_revoked?: number;
  /** Facts for attribute rules (ADR-011), e.g. { department: "HR" }. */
  attributes?: Record<string, string>;
  /** Stixis staff only. */
  first_name?: string | null;
  last_name?: string | null;
  mobile?: string | null;
  has_password?: boolean;
}

export interface Contact {
  role: string;
  name: string;
  email: string;
}

export interface Organization {
  org_id?: string;
  company_name: string;
  legal_name: string;
  domains: string[];
  country: string;
  industry: string;
  contacts: Contact[];
  adopters: string[];
  checklist: Record<string, boolean>;
  updated_at: string | null;
  updated_by: string | null;
  sso_configured: boolean;
  checklist_items: { key: string; label: string; done: boolean }[];
}

/** Turns a one-time org-admin invite into a console session (cookie + CSRF token). */
export async function redeemInvite(token: string): Promise<SessionInfo> {
  const s = await api.post<SessionInfo>("/auth/invite/redeem", { token });
  setCsrf(s.csrf_token);
  return s;
}

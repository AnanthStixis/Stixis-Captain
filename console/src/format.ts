// Money is stored in micro-units (1 USD = 1,000,000) and shown with enough precision
// that small development amounts are not rounded to zero.
export function money(micros: number | null | undefined): string {
  if (micros == null) return "—";
  const usd = micros / 1_000_000;
  if (usd !== 0 && Math.abs(usd) < 0.01) return `$${usd.toFixed(6)}`;
  return usd.toLocaleString(undefined, { style: "currency", currency: "USD" });
}

export function when(iso: string | null | undefined): string {
  if (!iso) return "—";
  return new Date(iso).toLocaleString();
}

/** "Just now", "2 min ago", "3 h ago", "Yesterday", "Mon", then "Nov 24". */
export function ago(iso: string | null | undefined, now = Date.now()): string {
  if (!iso) return "—";
  const t = new Date(iso).getTime();
  const s = Math.round((now - t) / 1000);
  if (s < 45) return "Just now";
  if (s < 3600) return `${Math.max(1, Math.round(s / 60))} min ago`;
  if (s < 86400) return `${Math.round(s / 3600)} h ago`;
  const d = new Date(t);
  const today = new Date(now);
  const days = Math.round((new Date(today.toDateString()).getTime() - new Date(d.toDateString()).getTime()) / 86400000);
  if (days === 1) return "Yesterday";
  if (days < 7) return d.toLocaleDateString(undefined, { weekday: "short" });
  return d.toLocaleDateString(undefined, { day: "numeric", month: "short", ...(d.getFullYear() !== today.getFullYear() ? { year: "numeric" } : {}) });
}

/** "Dec 3", or "Dec 3, 2025" in another year. */
export function day(iso: string | null | undefined): string {
  if (!iso) return "—";
  const d = new Date(iso);
  return d.toLocaleDateString(undefined, { day: "numeric", month: "short", ...(d.getFullYear() !== new Date().getFullYear() ? { year: "numeric" } : {}) });
}

/** Whole dollars for big figures ("$3,833"), cents below $1,000, more digits below a cent. */
export function moneyShort(micros: number | null | undefined): string {
  if (micros == null) return "—";
  const usd = micros / 1_000_000;
  if (Math.abs(usd) >= 1000) return usd.toLocaleString(undefined, { style: "currency", currency: "USD", maximumFractionDigits: 0 });
  return money(micros);
}

const SOURCE_NAMES: Record<string, string> = {
  anthropic_claude_code: "Claude Code (Anthropic analytics)",
  github_copilot: "GitHub Copilot",
  claude_code_hook: "Claude Code hook",
  claude_inference_hook: "Claude inference hook (Enterprise)",
  claude_compliance: "Claude Compliance API (activity)",
  claude_enterprise: "Claude Enterprise (activity)",
  anthropic_claude_enterprise: "Claude Enterprise (Anthropic analytics)",
};

// Friendly name for an observed-usage source; CSV imports are labelled "csv:<vendor>".
export function sourceLabel(source: string): string {
  if (SOURCE_NAMES[source]) return SOURCE_NAMES[source];
  if (source.startsWith("csv:")) return `${source.slice(4)} (CSV export)`;
  return source;
}

export function pct(part: number, whole: number): number {
  return whole > 0 ? Math.min(100, Math.round((part / whole) * 100)) : 0;
}

/** A percentage as text: "<0.1%" when something was spent but it rounds to nothing,
 * one decimal under 10 ("4.6%"), whole numbers above ("25%", "120%"). */
export function pctText(value: number | null | undefined, spent = 0): string {
  if (value == null) return "—";
  if ((value > 0 && value < 0.1) || (value === 0 && spent > 0)) return "<0.1%";
  return `${value < 10 ? Math.round(value * 10) / 10 : Math.round(value)}%`;
}

/** Colour for how much of a limit is used, as on Budgets: red at the limit, yellow from 80%. */
export function usedColor(usedPct: number): string {
  return usedPct >= 100 ? "red" : usedPct >= 80 ? "yellow" : "teal";
}

/** How a Captain key connects (the key's application, before any "."). */
export const TOOLS = [
  { value: "vscode", label: "VS Code / GitHub Copilot" },
  { value: "claude-code", label: "Claude Code" },
  { value: "browser", label: "Browser extension" },
  { value: "mcp", label: "MCP tools (VS Code, Claude Desktop, Cursor)" },
  { value: "desktop", label: "Desktop agent" },
  { value: "sdk", label: "Python / JS / .NET code (SDK)" },
  { value: "api", label: "Direct API calls" },
  { value: "other", label: "Something else" },
];
export const TOOL_LABEL: Record<string, string> = Object.fromEntries(
  TOOLS.map((t) => [t.value, t.label]),
);

export const DECISION_COLOR: Record<string, string> = {
  ALLOW: "teal",
  ALLOW_WITH_LIMITS: "teal",
  ALLOW_WITH_REDACTION: "blue",
  REQUIRE_APPROVAL: "yellow",
  BLOCK: "red",
  OBSERVE_ONLY: "gray",
};

export const RISK_COLOR: Record<string, string> = {
  LOW: "teal",
  MEDIUM: "yellow",
  HIGH: "orange",
  CRITICAL: "red",
};

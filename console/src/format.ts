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

const SOURCE_NAMES: Record<string, string> = {
  anthropic_claude_code: "Claude Code (Anthropic analytics)",
  github_copilot: "GitHub Copilot",
  claude_code_hook: "Claude Code hook",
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

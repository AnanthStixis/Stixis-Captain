import { MantineProvider } from "@mantine/core";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render } from "@testing-library/react";
import { Component, type ReactElement, type ReactNode } from "react";
import { MemoryRouter } from "react-router-dom";
import { axe } from "vitest-axe";
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";

import { api } from "./api";
import "./App";
import { AgentsPage } from "./pages/Agents";
import { AiKeysPage } from "./pages/AiKeys";
import { AlertsPage } from "./pages/Alerts";
import { ApprovalsPage } from "./pages/Approvals";
import { AuditPage } from "./pages/Audit";
import { BrowserUsagePage } from "./pages/BrowserUsage";
import { BudgetsPage } from "./pages/Budgets";
import { CompaniesPage } from "./pages/Companies";
import { ConnectToolsPage } from "./pages/ConnectTools";
import { CoveragePage } from "./pages/Coverage";
import { EventsPage } from "./pages/Events";
import { KeysPage } from "./pages/Keys";
import { KillSwitchPage } from "./pages/KillSwitch";
import { ObservedPage } from "./pages/Observed";
import { OverviewPage } from "./pages/Overview";
import { PolicyPage } from "./pages/Policy";
import { RegisterPage } from "./pages/Register";
import { RegistryPage } from "./pages/Registry";
import { ReleasesPage } from "./pages/Releases";
import { SetupPage } from "./pages/Setup";
import { StixisDashboardPage } from "./pages/StixisDashboard";
import { UsageBreakdownPage } from "./pages/UsageBreakdown";
import { UsersPage } from "./pages/Users";

beforeAll(() => {
  window.matchMedia = (q: string) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {} }) as unknown as MediaQueryList;
  window.ResizeObserver = class { observe() {} unobserve() {} disconnect() {} };
  window.HTMLElement.prototype.scrollIntoView = () => {};
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

/** A page that crashes on its data must fail the test, not pass it as an empty screen. */
class Catch extends Component<{ children: ReactNode; seen: string[] }, { failed: boolean }> {
  state = { failed: false };
  static getDerivedStateFromError() { return { failed: true }; }
  componentDidCatch(e: Error) { this.props.seen.push(e.message); }
  render() { return this.state.failed ? null : this.props.children; }
}

const ME = { id: "a@abc.example", roles: ["org-admin"], permissions: ["policy:publish", "keys:read", "keys:write", "org:write", "usage:read"], csrf_token: "t" };

const BROWSER = { prompts: 0, allowed: 0, blocked: 0, submitted: 0, first_used: null, last_used: null };
/** What each page asks for, as a brand-new install would answer: nothing yet. */
function answer(path: string): unknown {
  if (path.includes("/me") || path.includes("auth/session")) return ME;
  if (path.startsWith("/overview"))
    return { period_days: 7, governed_calls: 0, ai_calls: 0, observed_events: 0, decisions: {}, refusals_by_reason: {}, risk_levels: {}, spend_micros: 0, estimated_spend_micros: 0, tokens: { input: 0, output: 0 }, browser: BROWSER, latency_ms: { p50: null, p95: null }, spend_by_model: {}, daily: [], approvals_pending: 0, alerts_recent: [], kill_switches_active: 0, definitions: {} };
  if (path.startsWith("/coverage")) return { period_days: 7, total_events: 0, classes: [], by_channel: [], by_person: [], note: "" };
  if (path.startsWith("/observed")) return { period_days: 7, totals: { events: 0, sources: 0, principals: 0, unmapped_events: 0, tokens_in: 0, tokens_out: 0, cost_micros: 0, cost_partial: false }, governed_spend_micros: 0, by_source: [], actors: [], daily: [], note: "" };
  if (path.startsWith("/events")) return { total: 0, items: [] };
  if (path.startsWith("/organization")) return { company_name: "ABC", legal_name: "", domains: [], country: "", industry: "", contacts: [], adopters: [], checklist: {}, updated_at: null, updated_by: null, sso_configured: false, checklist_items: [{ key: "sso", label: "Connect sign-in", done: false }] };
  if (path.startsWith("/readiness")) return { steps: [{ key: "register", title: "Add an AI use", why: "", done: false, missing: [] }], ready: false };
  if (path.startsWith("/releases")) return { channels: [], companies: [], counts: {}, shared_version: null };
  if (path.startsWith("/companies/dashboard")) return { companies: 0, status: { onboarding: 0, active: 0, suspended: 0 }, health: { healthy: 0, problem: 0, not_installed: 0, not_checked: 0 }, pipeline: { added: 0, address_set: 0, bootstrapped: 0, healthy: 0 }, totals: { users: 0, org_admins: 0, active_keys: 0, calls_last_7_days: 0 }, needs_attention: [], top_usage: [], recent_changes: [] };
  if (path.startsWith("/adopters")) return { urls: { gateway: "", mcp: "", core: "", console: "" }, items: [] };
  if (path.startsWith("/ide/extensions")) return { days: 7, items: [], versions: {}, with_problems: 0 };
  if (path.startsWith("/usage/consumption")) return { period: "MONTHLY", since: "", company: null, spent_micros: 0, groups: { people: { items: [], more: 0 }, teams: { items: [], more: 0 }, apps: { items: [], more: 0 }, tools: { items: [], more: 0 }, models: { items: [], more: 0 }, cost_centres: { items: [], more: 0 } } };
  if (path.includes("module=browser_detail")) return { rows: [], note: "" };
  if (path.includes("module=browser")) return { module: "browser", period_days: 7, day_offset_minutes: 0, basis: "", employees: [] };
  if (path.includes("module=")) return { rows: [], items: [], note: "" };
  if (path.startsWith("/usage/breakdown")) return { by: "model", period_days: 7, total_cost_micros: 0, items: [] };
  return [];
}

/** Every page, rendered with empty data (what a new install shows). */
const PAGES: [string, ReactElement][] = [
  ["Agents", <AgentsPage />], ["AI keys", <AiKeysPage />], ["Alerts", <AlertsPage />],
  ["Approvals", <ApprovalsPage />], ["Audit", <AuditPage />], ["Browser usage", <BrowserUsagePage />],
  ["Budgets", <BudgetsPage />], ["Companies", <CompaniesPage />], ["Connect tools", <ConnectToolsPage />],
  ["Coverage", <CoveragePage />], ["Events", <EventsPage />], ["Keys", <KeysPage />],
  ["Kill switch", <KillSwitchPage />], ["Observed", <ObservedPage />], ["Overview", <OverviewPage />],
  ["Policy", <PolicyPage />], ["Register", <RegisterPage />], ["Registry", <RegistryPage />],
  ["Releases", <ReleasesPage />], ["Setup", <SetupPage />], ["Stixis dashboard", <StixisDashboardPage />],
  ["Usage breakdown", <UsageBreakdownPage />], ["Users", <UsersPage />],
];  // fmt: skip

describe("accessibility (automated, empty data)", () => {
  it("the checker itself finds a missing label", async () => {
    const { container } = render(<input />);
    const r = await axe(container);
    expect(r.violations.length).toBeGreaterThan(0);
  });

  it.each(PAGES)("%s", async (_name, page) => {
    vi.spyOn(api, "get").mockImplementation(async (p: string) => answer(p) as never);
    const seen: string[] = [];
    const { container } = render(
      <MantineProvider><QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter><Catch seen={seen}>{page}</Catch></MemoryRouter></QueryClientProvider></MantineProvider>,
    );
    await new Promise((r) => setTimeout(r, 50));
    expect(seen).toEqual([]);
    // jsdom cannot compute colours: contrast is checked by eye or in a real browser.
    const r = await axe(container, { rules: { "color-contrast": { enabled: false } } });
    expect(r.violations.map((v) => `${v.id}: ${v.nodes.length} (${v.help})`)).toEqual([]);
  });
});

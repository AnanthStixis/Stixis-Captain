// @vitest-environment jsdom
import { MantineProvider } from "@mantine/core";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";

import type { BrowserBreakdownRow, BrowserDetail, BrowserDetailRow, UsageBreakdown, VendorUsage, VendorUsageItem } from "../api";
import { money, moneyShort } from "../format";
import { UsageBreakdownPage } from "./UsageBreakdown";

const DASH = "—";

const data = (browser: BrowserBreakdownRow[]): UsageBreakdown => ({
  by: "principal", period_days: 30, total_cost_micros: 63,
  items: [{ key: "dev-app", calls: 1, refused: 0, tokens_in: 1, tokens_out: 4, cost_micros: 63, estimated_cost_micros: 0, share_pct: 100 }],
  browser_items: browser,
});

const detail = (items: Partial<BrowserDetailRow>[]): BrowserDetail => ({
  module: "browser_detail", period_days: 30, basis: "", truncated: false,
  items: items.map((o) => ({
    key: "emp-a", platform: "chatgpt", module: "browser",
    prompts: 3, allowed: 2, blocked: 1, submitted: 2, ...o,
  })),
});

const vendor = (items: Partial<VendorUsageItem>[]): VendorUsage => ({
  module: "vendor", source: "Claude Enterprise Analytics API", period_days: 30,
  data_refreshed_at: "2026-11-04T06:00:00Z", truncated: false,
  items: items.map((o) => ({
    period_start: null, key: "dev-app", model: "claude-opus-5-5", provider: "Claude Enterprise",
    input_tokens: 1500, output_tokens: 500, cache_read_tokens: 4000, cache_creation_tokens: 500,
    total_tokens: 6000, cost_micros: 412_800, tokens_partial: false, cost_partial: false, rows: 1, ...o,
  })),
});

beforeAll(() => {
  window.matchMedia = window.matchMedia || ((q: string) => ({ matches: false, media: q, onchange: null, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {}, dispatchEvent: () => false }));
  window.ResizeObserver = window.ResizeObserver || class { observe() {} unobserve() {} disconnect() {} };
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

function show(body: UsageBreakdown, browser: BrowserDetail = detail([]), vendorBody: VendorUsage = vendor([])) {
  // One answer per endpoint. "Who am I" has no permissions, so the budget panel stays hidden.
  const reply = (url: string) =>
    url.includes("module=browser_detail")
      ? browser
      : url.includes("module=vendor")
        ? vendorBody
        : url.includes("/usage/breakdown")
        ? body
        : url.includes("/users")
          ? []
          : { permissions: [] };
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => ({ ok: true, status: 200, json: async () => reply(String(input)) }) as Response));
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MantineProvider>
        <MemoryRouter>
          <UsageBreakdownPage />
        </MemoryRouter>
      </MantineProvider>
    </QueryClientProvider>,
  );
}

const rowOf = (name: string) => screen.getByText(name).closest("tr") as HTMLElement;
// The text of the stat card that holds this label: walk up until we reach the one that includes its period line.
const cardOf = (label: string, marker = "Last 30 days") => {
  // The label can also appear in a footnote, so try each match and keep the one that sits in a card with the marker.
  for (const start of screen.getAllByText(label) as HTMLElement[]) {
    let el: HTMLElement | null = start;
    while (el && !el.textContent?.includes(marker)) el = el.parentElement;
    if (el && el.textContent!.length < 200) return el.textContent ?? "";
  }
  return "";
};

// The text of a stat card: the first parent of its label that holds more than the label (the value).
const statOf = (label: string) => {
  for (const start of screen.getAllByText(label) as HTMLElement[]) {
    let el: HTMLElement | null = start;
    while (el && el.textContent === label) el = el.parentElement;
    if (el && el.textContent!.length < 120) return el.textContent ?? "";
  }
  return "";
};

describe("Usage by...", () => {
  it("adds no browser columns when there is no browser usage", async () => {
    show(data([]));
    expect(await screen.findByText("dev-app")).toBeTruthy();
    expect(screen.queryByText("Browser prompts")).toBeNull();
    expect(screen.queryByText("Browser tokens in / out (est.)")).toBeNull();
    expect(screen.queryByText("Browser cost (est.)")).toBeNull();
    expect(screen.queryByLabelText("Browser detail for dev-app")).toBeNull();
  });

  it("puts browser activity in the same row as the person's gateway usage", async () => {
    show(data([]), detail([{ key: "dev-app" }]));
    expect(await screen.findByText("Browser prompts")).toBeTruthy();
    const row = within(rowOf("dev-app"));
    expect(row.getByText("1 / 4")).toBeTruthy(); // gateway tokens, unchanged
    expect(row.getByText("3")).toBeTruthy(); // browser prompts
    expect(screen.queryByText("Browser tokens in / out (est.)")).toBeNull(); // no estimated figures
    expect(screen.queryByText("Browser cost (est.)")).toBeNull();
  });

  it("keeps a request with no attribution in its own row", async () => {
    show(data([]), detail([{ key: null }]));
    expect(await screen.findByText("Not attributed")).toBeTruthy();
    // no gateway usage for it: calls, stopped and share are dashes, not zeros; a browser has no
    // tokens or cost, so those two say N/A rather than 0 or an estimate
    expect(within(rowOf("Not attributed")).getAllByText(DASH).length).toBeGreaterThanOrEqual(3);
    expect(within(rowOf("Not attributed")).getAllByText("N/A").length).toBe(2);
  });

  it("still shows a person who has browser usage but no gateway calls", async () => {
    show({ ...data([]), items: [], total_cost_micros: 0 }, detail([{}]));
    expect(await screen.findByText("emp-a")).toBeTruthy();
    expect(screen.queryByText("No AI calls in this period")).toBeNull();
    expect(within(rowOf("emp-a")).getAllByText(DASH).length).toBeGreaterThanOrEqual(3);
    expect(within(rowOf("emp-a")).getAllByText("N/A").length).toBe(2); // tokens and cost: not exposed
  });

  it("expands a row to its platform and model detail", async () => {
    show(data([]), detail([{ key: "dev-app" }]));
    const button = await screen.findByLabelText("Browser detail for dev-app");
    expect(screen.queryByText("chatgpt")).toBeNull();
    fireEvent.click(button);
    expect(await screen.findByText("chatgpt")).toBeTruthy();
    expect(screen.getByText("(1 blocked, 2 submitted)")).toBeTruthy();
    expect(button.getAttribute("aria-expanded")).toBe("true");
  });

  it("keeps the Spend card and the Cost column at the gateway cost", async () => {
    show(data([]), detail([{ key: "dev-app" }]));
    await screen.findByText("Browser prompts");
    expect(cardOf("Spend")).toContain(moneyShort(63)); // gateway only: the browser has no cost
    expect(within(rowOf("dev-app")).getByText(money(63))).toBeTruthy();
  });

  it("keeps the Tokens card at the gateway tokens", async () => {
    show(data([]), detail([{ key: "dev-app" }]));
    await screen.findByText("Browser prompts");
    expect(cardOf("Tokens", "In and out")).toContain("5"); // gateway 1 + 4; the browser has no tokens
    expect(cardOf("Tokens", "In and out")).not.toContain("30");
  });

  it("keeps browser prompts out of the AI calls card", async () => {
    show(data([]), detail([{ key: "dev-app", prompts: 7 }]));
    await screen.findByText("Browser prompts");
    expect(statOf("AI calls")).toBe("AI calls1"); // the one gateway call, not 1 + 7
  });

  it("leaves the Spend card at the gateway cost when there is no browser usage", async () => {
    show(data([]));
    await screen.findByText("dev-app");
    expect(cardOf("Spend")).toContain(moneyShort(63));
  });

  it("downloads the CSV with the browser rows the page shows", async () => {
    show(data([]));
    const link = (await screen.findByText("Download CSV")).closest("a");
    expect(link?.getAttribute("href")).toContain("include=browser");
  });
});


const row = (o: Partial<UsageBreakdown["items"][number]>): UsageBreakdown["items"][number] => ({
  key: "x", calls: 1, refused: 0, tokens_in: 1, tokens_out: 1, cost_micros: 10, estimated_cost_micros: 0, share_pct: 0, ...o,
});
const mixed = (extra: Partial<UsageBreakdown> = {}): UsageBreakdown => ({
  by: "principal", period_days: 30, total_cost_micros: 100, browser_items: [],
  items: [
    row({ key: "ravi@corp.example", type: "USER", name: "Ravi", calls: 2, cost_micros: 40 }),
    row({ key: "crm", type: "APPLICATION", name: "CRM", calls: 3, cost_micros: 60 }),
    row({ key: "quiet@corp.example", type: "USER", name: "Quiet", calls: 0, refused: 4, cost_micros: 0 }),
  ],
  ...extra,
});

describe("Usage by... people, apps and the four cards", () => {
  it("shows a person under their name and an application under Apps, whatever its id looks like", async () => {
    show(mixed());
    expect(await screen.findByText("Ravi")).toBeTruthy();
    expect(screen.queryByText("CRM")).toBeNull(); // an APPLICATION is not a person
    fireEvent.click(screen.getByRole("tab", { name: /Apps/ }));
    expect(await screen.findByText("CRM")).toBeTruthy();
    expect(screen.queryByText("Ravi")).toBeNull();
  });

  it("covers everyone in the cards and does not change them when the tab changes", async () => {
    show(mixed());
    await screen.findByText("Ravi");
    const before = [cardOf("Spend"), statOf("AI calls"), cardOf("Tokens", "In and out")];
    expect(before[0]).toContain(moneyShort(100)); // 40 + 60: the app's spend is in it
    expect(before[1]).toBe("AI calls5"); // 2 + 3
    fireEvent.click(screen.getByRole("tab", { name: /Apps/ }));
    await screen.findByText("CRM");
    expect([cardOf("Spend"), statOf("AI calls"), cardOf("Tokens", "In and out")]).toEqual(before);
  });

  it("counts a person with usage only when they made an AI call, and never an application", async () => {
    show(mixed());
    await screen.findByText("Ravi");
    // Ravi made calls; CRM is an app; Quiet was only stopped, so none of those two is a person with usage
    expect(statOf("People with usage")).toBe("People with usage1");
  });

  it("says how many stopped calls no row can show", async () => {
    show(mixed({ unattributed_refused: 4 }));
    expect(await screen.findByText(/4 stopped calls have no person or app/)).toBeTruthy();
  });

  it("says nothing about unattributed stops when there are none", async () => {
    show(mixed({ unattributed_refused: 0 }));
    await screen.findByText("Ravi");
    expect(screen.queryByText(/have no person or app/)).toBeNull();
  });

  it("states the days the Spend card covers", async () => {
    show(mixed());
    await screen.findByText("Ravi");
    expect(cardOf("Spend")).toContain("Last 30 days");
  });
});

describe("Usage by... provider-reported figures", () => {
  it("shows the vendor's tokens, total and cost under the same columns, never added to gateway figures", async () => {
    show(data([]), detail([]), vendor([{ key: "dev-app" }]));
    expect(await screen.findByText("dev-app")).toBeTruthy();
    expect(within(rowOf("dev-app")).getByText("1 / 4")).toBeTruthy(); // gateway row unchanged
    fireEvent.click(await screen.findByLabelText("Detail for dev-app"));
    const sub = within(screen.getByText(/claude-opus-5-5/).closest("tr") as HTMLElement);
    expect(sub.getByText(/1,500 \/ 500/)).toBeTruthy();
    expect(sub.getByText(/total 6,000/)).toBeTruthy();
    expect(sub.getByText(money(412_800))).toBeTruthy();
    expect(screen.getByText(/never added to the gateway figures/)).toBeTruthy();
    expect(cardOf("Spend")).toContain(moneyShort(63)); // the Spend card is gateway-only
  });

  it("shows N/A, not 0, for a figure the vendor did not report", async () => {
    show(data([]), detail([]), vendor([{ key: "dev-app", input_tokens: null, output_tokens: null, total_tokens: null, cost_micros: null }]));
    fireEvent.click(await screen.findByLabelText("Detail for dev-app"));
    expect(within(screen.getByText(/claude-opus-5-5/).closest("tr") as HTMLElement).getAllByText("N/A").length).toBe(2);
  });

  it("lists a vendor-only person with a pseudonym when they are not mapped to a Captain person", async () => {
    show({ ...data([]), items: [], total_cost_micros: 0 }, detail([]), vendor([{ key: "vendor-unmapped:abc123" }]));
    expect(await screen.findByText("Claude user not mapped (abc123)")).toBeTruthy();
  });

  it("calls an unmapped service account a service account, not a user", async () => {
    show({ ...data([]), items: [], total_cost_micros: 0 }, detail([]), vendor([{ key: "vendor-unmapped:svc1", actor_type: "service_account_actor" }]));
    expect(await screen.findByText("Claude service account not mapped (svc1)")).toBeTruthy();
  });

  it("shows cache-read tokens so in, out and total can be reconciled, and hides it when not reported", async () => {
    show(data([]), detail([]), vendor([{ key: "dev-app", cache_read_tokens: 4000 }]));
    fireEvent.click(await screen.findByLabelText("Detail for dev-app"));
    expect(screen.getByText(/cache read 4,000/)).toBeTruthy();
  });

  it("shows no cache-read figure when the vendor did not report it", async () => {
    show(data([]), detail([]), vendor([{ key: "dev-app", cache_read_tokens: null }]));
    fireEvent.click(await screen.findByLabelText("Detail for dev-app"));
    expect(screen.queryByText(/cache read/)).toBeNull();
  });

  it("adds nothing when the vendor reported nothing", async () => {
    show(data([]));
    expect(await screen.findByText("dev-app")).toBeTruthy();
    expect(screen.queryByText(/reported by/)).toBeNull();
    expect(screen.queryByLabelText("Detail for dev-app")).toBeNull();
  });
});

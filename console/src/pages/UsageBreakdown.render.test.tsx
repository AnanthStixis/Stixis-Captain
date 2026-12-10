// @vitest-environment jsdom
import { MantineProvider } from "@mantine/core";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";

import type { BrowserBreakdownRow, BrowserDetail, BrowserDetailRow, UsageBreakdown } from "../api";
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

beforeAll(() => {
  window.matchMedia = window.matchMedia || ((q: string) => ({ matches: false, media: q, onchange: null, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {}, dispatchEvent: () => false }));
  window.ResizeObserver = window.ResizeObserver || class { observe() {} unobserve() {} disconnect() {} };
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

function show(body: UsageBreakdown, browser: BrowserDetail = detail([])) {
  // One answer per endpoint. "Who am I" has no permissions, so the budget panel stays hidden.
  const reply = (url: string) =>
    url.includes("module=browser_detail")
      ? browser
      : url.includes("/usage/breakdown")
        ? body
        : url.includes("/users")
          ? []
          : { permissions: [] };
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => ({ ok: true, status: 200, json: async () => reply(String(input)) }) as Response));
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MantineProvider>
        <UsageBreakdownPage />
      </MantineProvider>
    </QueryClientProvider>,
  );
}

const rowOf = (name: string) => screen.getByText(name).closest("tr") as HTMLElement;
// The text of the stat card that holds this label: walk up until we reach the one that includes its period line.
const cardOf = (label: string, marker = "Last 30 days") => {
  let el = screen.getByText(label) as HTMLElement | null;
  while (el && !el.textContent?.includes(marker)) el = el.parentElement;
  return el?.textContent ?? "";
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

  it("adds the browser prompts to the AI calls card", async () => {
    show(data([]), detail([{ key: "dev-app", prompts: 7 }]));
    expect(await screen.findByText("8")).toBeTruthy(); // 1 gateway call + 7 browser prompts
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

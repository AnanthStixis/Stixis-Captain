// @vitest-environment jsdom
import { MantineProvider } from "@mantine/core";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";

import type { BrowserUsage, BrowserUsageStats } from "../api";
import { BrowserUsagePage } from "./BrowserUsage";

const base: BrowserUsageStats = {
  prompts: 0, allowed: 0, blocked: 0, submitted: 0,
  first_used: null, last_used: null,
};

const data: BrowserUsage = {
  module: "browser", period_days: 7, day_offset_minutes: 330, basis: "recorded",
  employees: [
    {
      ...base, principal_id: "dev-agent", display_name: "Dev agent", prompts: 9, allowed: 7, blocked: 2,
      submitted: 4,
      last_used: "2026-12-02T10:00:00+00:00",
      platforms: [{ ...base, platform: "chatgpt", prompts: 9, allowed: 7, blocked: 2, submitted: 4 }],
      daily: [
        { ...base, date: "2026-12-01", prompts: 4, allowed: 3, blocked: 1, platforms: [] },
        { ...base, date: "2026-12-02", prompts: 5, allowed: 4, blocked: 1, submitted: 4, platforms: [] },
      ],
    },
  ],
};

beforeAll(() => {
  window.matchMedia = window.matchMedia || ((q: string) => ({ matches: false, media: q, onchange: null, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {}, dispatchEvent: () => false }));
  window.ResizeObserver = window.ResizeObserver || class { observe() {} unobserve() {} disconnect() {} };
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

function show(body: BrowserUsage = data) {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    expect(url).toContain("module=browser");
    expect(url).toMatch(/tz_offset_minutes=-?\d+/);
    return { ok: true, status: 200, json: async () => body } as Response;
  }));
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MantineProvider>
        <BrowserUsagePage />
      </MantineProvider>
    </QueryClientProvider>,
  );
}

describe("Browser usage page", () => {
  it("shows an employee row with recorded counts and no token or cost columns", async () => {
    show();
    expect(await screen.findByText("Dev agent")).toBeTruthy();
    expect(screen.getByRole("columnheader", { name: "Submitted" })).toBeTruthy();
    expect(screen.queryByText("Input tokens")).toBeNull();
    expect(screen.queryByText("Est. API cost")).toBeNull();
  });

  it("opens the by-day and by-platform tables", async () => {
    show();
    await screen.findByText("Dev agent");
    expect(screen.queryByText("2026-12-02")).toBeNull();
    fireEvent.click(screen.getByLabelText("Show days"));
    await waitFor(() => expect(screen.getByText("2026-12-02")).toBeTruthy());
    expect(screen.getByText("2026-12-01")).toBeTruthy();
    expect(screen.getByText("chatgpt")).toBeTruthy();
  });

  it("shows the empty message, and no table, when nobody used the browser", async () => {
    show({ ...data, employees: [] });
    expect(await screen.findByText("No browser usage in this period.")).toBeTruthy();
    expect(screen.queryByText("Dev agent")).toBeNull();
  });
});

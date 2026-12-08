import { describe, expect, it } from "vitest";

import type { BrowserUsageEmployee } from "../api";
import { browserTotals } from "./BrowserUsage";

const emp = (over: Partial<BrowserUsageEmployee>): BrowserUsageEmployee => ({
  principal_id: "p",
  display_name: "P",
  prompts: 0,
  allowed: 0,
  blocked: 0,
  submitted: 0,
  first_used: null,
  last_used: null,
  platforms: [],
  daily: [],
  ...over,
});

describe("browser usage figures", () => {
  it("adds up the recorded counts", () => {
    const t = browserTotals([
      emp({ prompts: 3, blocked: 1, submitted: 2 }),
      emp({ prompts: 2, blocked: 0, submitted: 2 }),
    ]);
    expect(t).toEqual({ employees: 2, prompts: 5, blocked: 1, submitted: 4 });
  });

  it("has no token or cost totals: only vendor reports have those", () => {
    const t = browserTotals([emp({ prompts: 1 })]);
    expect(Object.keys(t).sort()).toEqual(["blocked", "employees", "prompts", "submitted"]);
  });
});

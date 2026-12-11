import { describe, expect, it } from "vitest";
import { costUnavailable } from "./Events";
import type { EventItem } from "../api";

const ev = (o: Partial<EventItem>) => ({ cost_micros: 0, cost_basis: null, ...o }) as EventItem;

describe("Activity cost", () => {
  it("treats an unreported cost as not available, never as $0", () => {
    expect(costUnavailable(ev({ cost_basis: "UNAVAILABLE" }))).toBe(true);
  });
  it("leaves reported and estimated costs alone", () => {
    expect(costUnavailable(ev({ cost_basis: "CALCULATED" }))).toBe(false);
    expect(costUnavailable(ev({ cost_basis: "ESTIMATED" }))).toBe(false);
    expect(costUnavailable(ev({ cost_basis: null }))).toBe(false);
  });
});

import { describe, expect, it } from "vitest";

import { NOT_AVAILABLE, vendorFigure } from "./vendorFigure";

const n = (v: number) => v.toLocaleString("en-US");

describe("vendorFigure", () => {
  it("shows Not Available for a figure the vendor did not report, never 0", () => {
    expect(vendorFigure(null, n)).toBe(NOT_AVAILABLE);
    expect(vendorFigure(null, n, true)).toBe(NOT_AVAILABLE);
  });

  it("treats a missing field like not reported, without crashing", () => {
    expect(vendorFigure(undefined, n)).toBe(NOT_AVAILABLE);
  });

  it("keeps a real zero as 0", () => {
    expect(vendorFigure(0, n)).toBe("0");
  });

  it("formats a reported figure and flags a partial total", () => {
    expect(vendorFigure(6000, n)).toBe("6,000");
    expect(vendorFigure(6000, n, true)).toBe("6,000 (partial)");
  });
});

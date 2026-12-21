import { describe, expect, it } from "vitest";

import { NAV, SHOWN_PATHS } from "../App";

describe("dashboard menu", () => {
  it("lands on the Browser usage page and only lists pages that exist", () => {
    expect(SHOWN_PATHS[0]).toBe("/browser-usage");
    const known = new Set(NAV.map((n) => n.path));
    for (const p of SHOWN_PATHS) expect(known.has(p)).toBe(true);
    expect(new Set(SHOWN_PATHS).size).toBe(SHOWN_PATHS.length);
  });
});

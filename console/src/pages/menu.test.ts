import { describe, expect, it } from "vitest";

import { NAV, SHOWN_PATHS } from "../App";

describe("dashboard menu", () => {
  it("lands on Overview and only lists pages that exist", () => {
    expect(SHOWN_PATHS[0]).toBe("/");
    const known = new Set(NAV.map((n) => n.path));
    for (const p of SHOWN_PATHS) expect(known.has(p)).toBe(true);
    expect(new Set(SHOWN_PATHS).size).toBe(SHOWN_PATHS.length);
  });
});

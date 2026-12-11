import { MantineProvider } from "@mantine/core";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";

import { api } from "../api";
import "../App"; // loaded first, as in the app: App's routes import this page
import { attributesToText, textToAttributes } from "../components/Attributes";
import { PolicyPage } from "./Policy";

const policy = {
  bundle: { name: "captain-tier-policies", version: "0.6.0" },
  tiers: { TIER_3: { secrets: "log" } },
  tools: {},
  attribute_rules: [
    {
      id: "hr-no-restricted-data",
      effect: "block",
      message: "AI systems with restricted data are not open to HR.",
      description: "Agreed with the DPO.",
      when: [
        { attr: "principal.department", any_of: ["HR"] },
        { attr: "register.data_classification", any_of: ["restricted"] },
      ],
      summary: "principal.department is HR and register.data_classification is restricted",
    },
  ],
};

beforeAll(() => {
  window.matchMedia = (query: string) =>
    ({ matches: false, media: query, addEventListener() {}, removeEventListener() {} }) as unknown as MediaQueryList;
  window.ResizeObserver = class {
    observe() {}
    unobserve() {}
    disconnect() {}
  };
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("attributes as text", () => {
  it("reads name = value lines and round-trips", () => {
    expect(textToAttributes(" Department = HR \n\nlocation: DE\nempty = ")).toEqual({
      attributes: { department: "HR", location: "DE" },
      error: null,
    });
    expect(attributesToText({ department: "HR", location: "DE" })).toBe("department = HR\nlocation = DE");
  });

  it("names the line it cannot read", () => {
    expect(textToAttributes("department = HR\nno separator").error).toBe("Line 2: write it as name = value");
    expect(textToAttributes("9lives = x").error).toContain('"9lives" must start with a letter');
  });
});

describe("attribute rules on the policy page", () => {
  it("lists each rule and sends attributes to the simulator", async () => {
    vi.spyOn(api, "get").mockImplementation(async (path: string) => {
      if (path === "/policy") return policy as never;
      return { csrf_token: "t", id: "a@abc.example", roles: ["org-admin"], permissions: [] } as never;
    });
    const post = vi.spyOn(api, "post").mockResolvedValue({
      decision: "BLOCK",
      reason_code: "ATTRIBUTE_RULE_BLOCKED",
      explanation: "AI systems with restricted data are not open to HR.",
      policy_bundle: "captain-tier-policies",
      policy_version: "0.6.0",
      limits: {},
      simulated: true,
    } as never);
    render(
      <MantineProvider>
        <QueryClientProvider client={new QueryClient()}>
          <MemoryRouter>
            <PolicyPage />
          </MemoryRouter>
        </QueryClientProvider>
      </MantineProvider>,
    );
    expect(await screen.findByText("hr-no-restricted-data")).toBeTruthy();
    expect(screen.getByText("principal.department is HR and register.data_classification is restricted")).toBeTruthy();
    expect(screen.getByText("Block")).toBeTruthy();
    const [person, system] = screen.getAllByLabelText("Attributes");
    fireEvent.change(person!, { target: { value: "department = HR" } });
    fireEvent.change(system!, { target: { value: "data_classification = restricted" } });
    fireEvent.click(screen.getByRole("button", { name: "Ask the policy" }));
    await waitFor(() => expect(post).toHaveBeenCalled());
    const body = post.mock.calls[0]![1] as Record<string, unknown>;
    expect(body.person_attributes).toEqual({ department: "HR" });
    expect(body.system_attributes).toEqual({ data_classification: "restricted" });
    expect(await screen.findByText("ATTRIBUTE_RULE_BLOCKED")).toBeTruthy();
  });
});

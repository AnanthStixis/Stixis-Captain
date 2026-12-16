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
  it("lists each rule in plain words and tries a request with the AI use's own facts", async () => {
    vi.spyOn(api, "get").mockImplementation(async (path: string) => {
      if (path === "/policy") return policy as never;
      if (path === "/policy/documents") return [] as never;
      if (path === "/register")
        return [{ id: "AI-1", name: "Helper", risk_tier: "TIER_3", autonomy: "A1", active: true, allowed_models: ["gpt-4o"], allowed_tools: [], eu_ai_act_high_risk: false, attributes: { data_classification: "restricted" } }] as never;
      if (path === "/registry/model") return [{ alias: "gpt-4o" }] as never;
      if (path === "/users") return [{ id: "u1", name: "Asha", active: true, roles: ["viewer"], attributes: { department: "HR" } }] as never;
      return { csrf_token: "t", id: "a@abc.example", roles: ["org-admin"], permissions: ["keys:read"] } as never;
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
    expect(screen.getByText("Refused")).toBeTruthy();
    expect(screen.getByText("Allowed, recorded")).toBeTruthy(); // secrets at Medium risk
    fireEvent.click(await screen.findByRole("button", { name: "Check" }));
    await waitFor(() => expect(post).toHaveBeenCalled());
    const body = post.mock.calls[0]![1] as Record<string, unknown>;
    expect(body).toMatchObject({ tier: "TIER_3", model: "gpt-4o", allowed_models: ["gpt-4o"] });
    expect(body.system_attributes).toEqual({ data_classification: "restricted" });
    expect(await screen.findByText("ATTRIBUTE_RULE_BLOCKED")).toBeTruthy();
  });

  it("shows a draft to a second admin, who can approve it, and offers going back", async () => {
    const draft = { id: "p1", status: "pending", reason: "tighten", approval_ref: null, proposed_by: "ravi@abc.example", at: "2026-12-16T10:00:00Z", base_version: 1, tiers: { TIER_3: { secrets: "block" } }, decided_by: null, decided_at: null, decision_note: "", published_version: null, stale: false };
    vi.spyOn(api, "get").mockImplementation(async (path: string) => {
      if (path === "/policy") return policy as never;
      if (path === "/policy/documents") return [] as never;
      if (path === "/policy/history")
        return { current: 1, review_required: true, versions: [{ version: 1, changed_by: "asha@abc.example", at: "2026-12-15T10:00:00Z", reason: "first", approval_ref: null, tiers: {} }] } as never;
      if (path === "/policy/proposals") return [draft] as never;
      if (path === "/register" || path === "/registry/model" || path === "/users") return [] as never;
      return { csrf_token: "t", id: "asha@abc.example", roles: ["org-admin"], permissions: ["policy:publish"] } as never;
    });
    const post = vi.spyOn(api, "post").mockResolvedValue({} as never);
    render(
      <MantineProvider>
        <QueryClientProvider client={new QueryClient()}>
          <MemoryRouter>
            <PolicyPage />
          </MemoryRouter>
        </QueryClientProvider>
      </MantineProvider>,
    );
    expect(await screen.findByText(/ravi@abc.example drafted a change/)).toBeTruthy();
    expect(screen.getByText("Standard")).toBeTruthy(); // the standard levels can be restored too
    fireEvent.click(await screen.findByRole("button", { name: "Approve and publish" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/policy/proposals/p1/approve", {}));
  });
});

import { MantineProvider } from "@mantine/core";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";

import { api } from "../api";
import { CompaniesPage } from "./Companies";

const company = {
  code: "abc",
  details: { company_name: "ABC Pvt Ltd", legal_name: "", domains: [], country: "", industry: "" },
  status: "active",
  region: "centralindia",
  environment: "pilot",
  org_admin_email: "admin@abc.example",
  org_admin_name: "",
  admin_url: "https://abc.stixis.test",
  created_at: "2026-11-26T00:00:00Z",
  bootstrapped_at: null,
  last_summary: null,
  last_checked: null,
  last_error: null,
  shared: true,
  provisioned: true,
};

beforeAll(() => {
  // What Mantine needs and jsdom lacks.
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

const ADMIN = {
  id: "ops@stixis.example",
  roles: ["platform-admin"],
  permissions: ["companies:read", "companies:write"],
  csrf_token: "t",
};
const VISITOR = { ...ADMIN, roles: ["visitor"], permissions: ["companies:read"] };

function renderPage() {
  render(
    <MantineProvider>
      <QueryClientProvider client={new QueryClient()}>
        <MemoryRouter>
          <CompaniesPage />
        </MemoryRouter>
      </QueryClientProvider>
    </MantineProvider>,
  );
}

async function openDelete(overrides: Partial<typeof company> = {}) {
  let listed = [{ ...company, ...overrides }];
  vi.spyOn(api, "get").mockImplementation(async (path) => (path === "/auth/session" ? ADMIN : path.includes("deleted") ? [] : listed) as never);
  const post = vi.spyOn(api, "post").mockImplementation(async () => {
    listed = [];
    return { status: "deleted" } as never;
  });
  renderPage();
  fireEvent.click(await screen.findByRole("button", { name: "Delete ABC Pvt Ltd" }));
  const input = await screen.findByLabelText("Type ABC Pvt Ltd to confirm");
  const confirm = () => screen.getAllByRole("button", { name: "Delete company", hidden: true }).at(-1) as HTMLButtonElement;
  return { post, input, confirm };
}

describe("deleting a company", () => {
  it("needs the company name typed, then deletes and drops it from the list", async () => {
    const { post, input, confirm } = await openDelete();
    expect(confirm().disabled).toBe(true);
    fireEvent.change(input, { target: { value: "abc pvt ltd" } });
    expect(confirm().disabled).toBe(true);
    fireEvent.change(input, { target: { value: "ABC Pvt Ltd" } });
    expect(confirm().disabled).toBe(false);
    expect(post).not.toHaveBeenCalled();
    fireEvent.click(confirm());
    await waitFor(() => expect(post).toHaveBeenCalledWith("/companies/abc/delete", { confirm_name: "ABC Pvt Ltd" }));
    expect(await screen.findByText("No companies yet")).toBeTruthy();
  });

  it("says the data is kept on a shared Captain", async () => {
    await openDelete();
    expect(screen.getByText(/data and evidence are kept, not destroyed/)).toBeTruthy();
  });

  it("says a dedicated install keeps running", async () => {
    await openDelete({ shared: false });
    expect(screen.getByText(/keeps running until it is removed/)).toBeTruthy();
  });
});

const openDeleted = async () => fireEvent.click(await screen.findByRole("button", { name: /^Deleted companies/ }));

describe("destroying a deleted company's data", () => {
  const gone = { ...company, status: "deleted", deleted_at: "2026-12-01T00:00:00Z" };

  function listDeleted(rows: object[]) {
    vi.spyOn(api, "get").mockImplementation(async (path) => (path === "/auth/session" ? ADMIN : path.includes("deleted") ? rows : []) as never);
  }

  it("needs the name typed again", async () => {
    listDeleted([gone]);
    const post = vi.spyOn(api, "post").mockResolvedValue({} as never);
    renderPage();
    await openDeleted();
    fireEvent.click(await screen.findByRole("button", { name: "Destroy data" }));
    const input = await screen.findByLabelText("Type ABC Pvt Ltd to confirm");
    expect(screen.getByText("It cannot be undone.")).toBeTruthy();
    const confirm = () =>
      screen.getAllByRole("button", { name: "Destroy data", hidden: true }).at(-1) as HTMLButtonElement;
    expect(confirm().disabled).toBe(true);
    fireEvent.change(input, { target: { value: "ABC Pvt Ltd" } });
    expect(post).not.toHaveBeenCalled();
    fireEvent.click(confirm());
    await waitFor(() => expect(post).toHaveBeenCalledWith("/companies/abc/destroy", { confirm_name: "ABC Pvt Ltd" }));
  });

  it("offers nothing for a dedicated install or data already destroyed", async () => {
    listDeleted([
      { ...gone, shared: false },
      { ...gone, code: "xyz", destroyed_at: "2026-12-02T00:00:00Z", archive: "xyz-1.zip" },
    ]);
    renderPage();
    await openDeleted();
    expect(await screen.findByText("Its data is in its own install")).toBeTruthy();
    expect(screen.getByText("xyz-1.zip")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Destroy data" })).toBeNull();
  });
});

describe("restoring a deleted company", () => {
  const gone = { ...company, status: "deleted", deleted_at: "2026-12-01T00:00:00Z" };

  function listDeleted(rows: object[]) {
    vi.spyOn(api, "get").mockImplementation(async (path) => (path === "/auth/session" ? ADMIN : path.includes("deleted") ? rows : []) as never);
  }

  it("restores it with one click", async () => {
    listDeleted([gone]);
    const post = vi.spyOn(api, "post").mockResolvedValue({} as never);
    renderPage();
    await openDeleted();
    fireEvent.click(await screen.findByRole("button", { name: "Restore" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/companies/abc/restore"));
  });

  it("is not offered once data is destroyed or partly destroyed", async () => {
    listDeleted([
      { ...gone, destroy_started: true },
      { ...gone, code: "xyz", destroyed_at: "2026-12-02T00:00:00Z", archive: "xyz-1.zip" },
    ]);
    renderPage();
    await openDeleted();
    expect(await screen.findByRole("button", { name: "Destroy data" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Restore" })).toBeNull();
  });
});

describe("the company list", () => {
  // company n is added on day n, so the highest number is the newest.
  const many = Array.from({ length: 12 }, (_, i) => ({
    ...company,
    code: `c${i + 1}`,
    details: { ...company.details, company_name: `Company ${i + 1}` },
    created_at: `2026-11-${String(i + 1).padStart(2, "0")}T00:00:00Z`,
  }));

  function list(rows: object[], deleted: object[] = []) {
    vi.spyOn(api, "get").mockImplementation(async (path) => (path === "/auth/session" ? ADMIN : path.includes("deleted") ? deleted : rows) as never);
  }

  it("shows the newest first, numbered, ten to a page", async () => {
    list(many);
    renderPage();
    await screen.findByText("Company 12");
    const body = () => screen.getAllByRole("row").slice(1);
    expect(body()).toHaveLength(10);
    expect(body()[0]!.textContent).toMatch(/^1Company 12/);
    fireEvent.click(screen.getByRole("button", { name: "2" }));
    expect(body().map((r) => r.textContent!.match(/^\d+Company \d+/)![0])).toEqual(["11Company 2", "12Company 1"]);
  });

  it("switches a company between active and inactive in its row", async () => {
    list([company]);
    const put = vi.spyOn(api, "put").mockResolvedValue({} as never);
    renderPage();
    fireEvent.click(await screen.findByLabelText("Active: ABC Pvt Ltd"));
    await waitFor(() => expect(put).toHaveBeenCalledWith("/companies/abc", { status: "suspended" }));
  });

  it("views details and the captain URL, with no actions but a status refresh", async () => {
    list([company]);
    const post = vi.spyOn(api, "post").mockResolvedValue({} as never);
    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: "View ABC Pvt Ltd" }));
    const panel = within(await screen.findByRole("dialog"));
    expect(panel.getByRole("link", { name: "https://abc.stixis.test" })).toBeTruthy();
    expect(panel.queryByRole("button", { name: "Delete company" })).toBeNull();
    expect(panel.queryByRole("button", { name: "Generate URL" })).toBeNull();
    fireEvent.click(panel.getByRole("button", { name: "Refresh status" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/companies/abc/refresh"));
  });

  it("edits details, keeping what the form does not show, and generates the URL", async () => {
    const stored = { ...company, details: { ...company.details, legal_name: "ABC Private Limited", country: "IN" } };
    list([stored]);
    const put = vi.spyOn(api, "put").mockResolvedValue({} as never);
    const post = vi.spyOn(api, "post").mockResolvedValue({ invite_url: "https://x.test/i", message: "" } as never);
    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: "Edit ABC Pvt Ltd" }));
    const panel = within(await screen.findByRole("dialog"));
    fireEvent.change(panel.getByLabelText("Email"), { target: { value: "Info@ABC.com" } });
    fireEvent.click(panel.getByRole("button", { name: "Save changes" }));
    await waitFor(() =>
      expect(put).toHaveBeenCalledWith("/companies/abc", {
        details: { company_name: "ABC Pvt Ltd", legal_name: "ABC Private Limited", domains: ["abc.com"], country: "IN", industry: "" },
        org_admin_email: "admin@abc.example",
        org_admin_name: "",
      }),
    );
    fireEvent.click(panel.getByRole("button", { name: "Generate URL" }));
    expect(await panel.findByText("https://x.test/i")).toBeTruthy();
    expect(post).toHaveBeenCalledWith("/companies/abc/bootstrap");
  });

  it("keeps deleted companies closed, with their count and when they were deleted", async () => {
    list([company], [{ ...company, code: "old", status: "deleted", deleted_at: "2026-12-01T00:00:00Z" }]);
    renderPage();
    const header = await screen.findByRole("button", { name: "Deleted companies (1)" });
    expect(header.getAttribute("aria-expanded")).toBe("false");
    expect(screen.queryByRole("button", { name: "Restore" })).toBeNull();
    fireEvent.click(header);
    expect(header.getAttribute("aria-expanded")).toBe("true");
    expect(screen.getByText("Deleted on")).toBeTruthy();
    expect(await screen.findByRole("button", { name: "Restore" })).toBeTruthy();
  });
});

describe("a Visitor", () => {
  it("sees the companies but no way to add, edit, delete or switch one", async () => {
    vi.spyOn(api, "get").mockImplementation(
      async (path) =>
        (path === "/auth/session" ? VISITOR : path.includes("deleted") ? [] : [company]) as never,
    );
    const post = vi.spyOn(api, "post").mockResolvedValue({} as never);
    renderPage();
    expect(await screen.findByRole("button", { name: "View ABC Pvt Ltd" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Add a company" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Edit ABC Pvt Ltd" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Delete ABC Pvt Ltd" })).toBeNull();
    expect((screen.getByRole("switch", { name: "Active: ABC Pvt Ltd" }) as HTMLInputElement).disabled).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: "View ABC Pvt Ltd" }));
    expect(await screen.findByText("Company captain URL")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Refresh status" })).toBeNull();
    expect(post).not.toHaveBeenCalled();
  });
});

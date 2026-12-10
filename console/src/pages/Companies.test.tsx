import { MantineProvider } from "@mantine/core";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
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
  vi.spyOn(api, "get").mockImplementation(async (path) => (path.includes("deleted") ? [] : listed) as never);
  const post = vi.spyOn(api, "post").mockImplementation(async () => {
    listed = [];
    return { status: "deleted" } as never;
  });
  renderPage();
  fireEvent.click(await screen.findByText("ABC Pvt Ltd"));
  fireEvent.click(await screen.findByRole("button", { name: "Delete company" }));
  const input = await screen.findByLabelText("Type ABC Pvt Ltd to confirm");
  // The drawer's button opened the dialog; the dialog's own button is the last one.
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

describe("destroying a deleted company's data", () => {
  const gone = { ...company, status: "deleted", deleted_at: "2026-12-01T00:00:00Z" };

  function listDeleted(rows: object[]) {
    vi.spyOn(api, "get").mockImplementation(async (path) => (path.includes("deleted") ? rows : []) as never);
  }

  it("needs the name typed again", async () => {
    listDeleted([gone]);
    const post = vi.spyOn(api, "post").mockResolvedValue({} as never);
    renderPage();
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
    expect(await screen.findByText("Its data is in its own install")).toBeTruthy();
    expect(screen.getByText("xyz-1.zip")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Destroy data" })).toBeNull();
  });
});

describe("restoring a deleted company", () => {
  const gone = { ...company, status: "deleted", deleted_at: "2026-12-01T00:00:00Z" };

  function listDeleted(rows: object[]) {
    vi.spyOn(api, "get").mockImplementation(async (path) => (path.includes("deleted") ? rows : []) as never);
  }

  it("restores it with one click", async () => {
    listDeleted([gone]);
    const post = vi.spyOn(api, "post").mockResolvedValue({} as never);
    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: "Restore" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/companies/abc/restore"));
  });

  it("is not offered once data is destroyed or partly destroyed", async () => {
    listDeleted([
      { ...gone, destroy_started: true },
      { ...gone, code: "xyz", destroyed_at: "2026-12-02T00:00:00Z", archive: "xyz-1.zip" },
    ]);
    renderPage();
    expect(await screen.findByRole("button", { name: "Destroy data" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Restore" })).toBeNull();
  });
});

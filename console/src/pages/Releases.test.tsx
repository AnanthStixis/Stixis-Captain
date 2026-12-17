import { MantineProvider } from "@mantine/core";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";

import { api } from "../api";
import "../App"; // loaded first, as in the app: App's routes import this page
import { ReleasesPage, upgradeCommand } from "./Releases";

const releases = {
  channels: [
    { name: "stable", version: "0.9.3", notes: "Fixes", updated_at: new Date().toISOString(), updated_by: "ops@stixis.example" },
    { name: "early", version: null, notes: "", updated_at: null, updated_by: null },
  ],
  companies: [
    { code: "abc", name: "ABC Pvt Ltd", status: "active", shared: false, channel: "stable", pinned_version: null, target: "0.9.3", running: "0.9.2", state: "upgrade_due", last_checked: null },
    { code: "xyz", name: "XYZ Ltd", status: "active", shared: false, channel: "early", pinned_version: "0.9.1", target: "0.9.1", running: "0.9.1", state: "up_to_date", last_checked: null },
  ],
  counts: { up_to_date: 1, upgrade_due: 1, not_reported: 0, no_target: 0, shared: 0 },
  shared_version: null,
};

const ADMIN = {
  id: "ops@stixis.example",
  roles: ["platform-admin"],
  permissions: ["companies:read", "companies:write"],
  csrf_token: "t",
};
const VISITOR = { ...ADMIN, roles: ["visitor"], permissions: ["companies:read"] };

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

function page() {
  render(
    <MantineProvider>
      <QueryClientProvider client={new QueryClient()}>
        <MemoryRouter>
          <ReleasesPage />
        </MemoryRouter>
      </QueryClientProvider>
    </MantineProvider>,
  );
}

describe("releases page", () => {
  it("shows which installs need an upgrade and how", async () => {
    vi.spyOn(api, "get").mockImplementation(async (path) => (path === "/auth/session" ? ADMIN : releases) as never);
    page();
    expect(await screen.findByText("ABC Pvt Ltd")).toBeTruthy();
    expect(screen.getByText("Upgrade due")).toBeTruthy();
    expect(screen.getByText("Up to date")).toBeTruthy();
    expect(screen.getByText("Pinned to 0.9.1")).toBeTruthy();
    expect(screen.getByText("1 upgrade due")).toBeTruthy();
    expect(screen.getByText(upgradeCommand("<version>"))).toBeTruthy();
    expect(upgradeCommand("0.9.3")).toContain("--set image.tag=0.9.3");
  });

  it("pins an install to a version and sets a channel's version", async () => {
    vi.spyOn(api, "get").mockImplementation(async (path) => (path === "/auth/session" ? ADMIN : releases) as never);
    const put = vi.spyOn(api, "put").mockResolvedValue({} as never);
    page();
    fireEvent.click(await screen.findByRole("button", { name: "Change the release of ABC Pvt Ltd" }));
    fireEvent.change(await screen.findByLabelText("Pin to version (optional)"), { target: { value: "0.9.2" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(put).toHaveBeenCalledWith("/companies/abc/release", { channel: "stable", pinned_version: "0.9.2" }));

    fireEvent.click(screen.getAllByRole("button", { name: "Set version" })[1]!);
    const version = await screen.findByLabelText("Version");
    fireEvent.change(version, { target: { value: "1.0 beta" } });
    expect(await screen.findByText("Letters, digits, dots, dashes, plus and underscore only")).toBeTruthy();
    fireEvent.change(version, { target: { value: "1.0.0-rc.1" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(put).toHaveBeenCalledWith("/releases/early", { version: "1.0.0-rc.1", notes: "" }));
  });

  it("gives a Visitor the versions but no way to change them", async () => {
    vi.spyOn(api, "get").mockImplementation(async (path) => (path === "/auth/session" ? VISITOR : releases) as never);
    page();
    expect(await screen.findByText("ABC Pvt Ltd")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Set version" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Change the release of ABC Pvt Ltd" })).toBeNull();
  });
});

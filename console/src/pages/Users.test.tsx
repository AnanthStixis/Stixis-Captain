import { MantineProvider } from "@mantine/core";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";

import { api } from "../api";
import "../App"; // loaded first, as in the app: App's routes import this page
import { UsersPage } from "./Users";

const ADMIN = {
  id: "ops@stixis.example",
  roles: ["platform-admin"],
  permissions: ["companies:read", "companies:write", "users:write", "keys:read"],
  csrf_token: "t",
};
const VISITOR = { ...ADMIN, roles: ["visitor"], permissions: ["companies:read", "keys:read"] };
const PASSWORD = "Correct-horse-9battery";

beforeAll(() => {
  window.matchMedia = (query: string) =>
    ({ matches: false, media: query, addEventListener() {}, removeEventListener() {} }) as unknown as MediaQueryList;
  window.ResizeObserver = class {
    observe() {}
    unobserve() {}
    disconnect() {}
  };
  window.HTMLElement.prototype.scrollIntoView = () => {};
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

function serve(me: typeof ADMIN) {
  vi.spyOn(api, "get").mockImplementation(async (path) => {
    if (path === "/auth/config") return { sso: false, dev_token: false, stixis_console: true, password: true } as never;
    if (path === "/auth/session") return me as never;
    return [] as never;
  });
}

function page() {
  render(
    <MantineProvider>
      <QueryClientProvider client={new QueryClient()}>
        <MemoryRouter>
          <UsersPage />
        </MemoryRouter>
      </QueryClientProvider>
    </MantineProvider>,
  );
}

describe("Stixis staff", () => {
  it("asks only for name, email, mobile, password, confirmation and a role", async () => {
    serve(ADMIN);
    page();
    fireEvent.click((await screen.findAllByRole("button", { name: "Add user" }))[0]!);
    const form = within(await screen.findByRole("dialog"));
    for (const label of ["First name", "Last name", "Email", "Mobile", "Password", "Confirm password", "Role"])
      expect(form.getByLabelText(new RegExp(`^${label}`))).toBeTruthy();
    for (const gone of ["Job title", "Team", "Attributes", "Name"])
      expect(form.queryByLabelText(new RegExp(`^${gone}`))).toBeNull();
  });

  it("holds the Add button until the password is strong, confirmed and a role is chosen", async () => {
    serve(ADMIN);
    const post = vi.spyOn(api, "post").mockResolvedValue({} as never);
    page();
    fireEvent.click((await screen.findAllByRole("button", { name: "Add user" }))[0]!);
    const form = within(await screen.findByRole("dialog"));
    const type = (label: RegExp, value: string) => fireEvent.change(form.getByLabelText(label), { target: { value } });
    type(/^First name/, "Ravi");
    type(/^Last name/, "Kumar");
    type(/^Email/, "ravi@stixis.example");
    type(/^Mobile/, "+91 98765 43210");
    type(/^Password/, "ab1");
    expect(await form.findByText("At least 6 characters")).toBeTruthy();
    type(/^Password/, PASSWORD);
    type(/^Confirm password/, PASSWORD + "x");
    expect(await form.findByText("The two passwords are not the same")).toBeTruthy();
    type(/^Confirm password/, PASSWORD);
    const add = form.getByRole("button", { name: "Add staff" }) as HTMLButtonElement;
    expect(add.disabled).toBe(true); // no role yet
    fireEvent.click(form.getByLabelText(/^Role/));
    fireEvent.click(await screen.findByRole("option", { name: "Visitor" }));
    await waitFor(() => expect(add.disabled).toBe(false));
    fireEvent.click(add);
    await waitFor(() =>
      expect(post).toHaveBeenCalledWith("/users", {
        email: "ravi@stixis.example",
        first_name: "Ravi",
        last_name: "Kumar",
        mobile: "+91 98765 43210",
        password: PASSWORD,
        roles: ["visitor"],
      }),
    );
  });

  it("gives a Visitor the list but no way to add anyone", async () => {
    serve(VISITOR);
    page();
    expect(await screen.findByText("Stixis staff")).toBeTruthy();
    expect(screen.queryAllByRole("button", { name: "Add user" })).toHaveLength(0);
  });
});

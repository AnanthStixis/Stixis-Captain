import { MantineProvider } from "@mantine/core";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";

import * as apiModule from "../api";
import { api } from "../api";
import "../App"; // loaded first, as in the app: App's routes import this page
import { ConnectToolsPage } from "./ConnectTools";

const vscode = {
  id: "vscode",
  name: "VS Code (GitHub Copilot)",
  group: "IDE and coding tools",
  governs: "Copilot chat through Captain.",
  channel: "API",
  guide: "vscode",
  calls_last_7_days: 0,
  channel_shared: true,
  downloads: [],
};

const organization = {
  company_name: "ABC",
  legal_name: "",
  domains: [],
  country: "",
  industry: "",
  contacts: [],
  adopters: ["vscode"],
  checklist: {},
  updated_at: null,
  updated_by: null,
  sso_configured: false,
  checklist_items: [],
};

const reports = {
  days: 30,
  items: [
    {
      who: "ravi@abc.example",
      editor: "VS Code",
      editor_version: "1.96.2",
      extension_version: "0.2.0",
      problems: [],
      last_report: new Date().toISOString(),
    },
    {
      who: "meera@abc.example",
      editor: "Cursor",
      editor_version: "1.93.1",
      extension_version: "0.1.0",
      problems: ["The open folder is marked for a different project than the person's key."],
      last_report: new Date().toISOString(),
    },
  ],
  versions: { "0.1.0": 1, "0.2.0": 1 },
  with_problems: 1,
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

function renderPage(editors: unknown, adopter: unknown = vscode) {
  const seen: string[] = [];
  vi.spyOn(api, "get").mockImplementation(async (path: string) => {
    seen.push(path);
    if (path === "/adopters") return { urls: { gateway: "g", mcp: "m", core: "c", console: "x" }, items: [adopter] } as never;
    if (path === "/organization") return organization as never;
    if (path === "/ide/extensions") return editors as never;
    return { csrf_token: "t", id: "priya@abc.example", roles: ["viewer"], permissions: ["register:read"] } as never;
  });
  render(
    <MantineProvider>
      <QueryClientProvider client={new QueryClient()}>
        <MemoryRouter>
          <ConnectToolsPage />
        </MemoryRouter>
      </QueryClientProvider>
    </MantineProvider>,
  );
  return seen;
}

describe("editors with the Captain extension", () => {
  it("summarises versions on the VS Code card and lists each editor", async () => {
    renderPage(reports);
    expect(await screen.findByText("Captain extension on 2 computers: version 0.2.0 on 1, 0.1.0 on 1.")).toBeTruthy();
    expect(screen.getByText("1 needs attention")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Show editors" }));
    expect(await screen.findByText("meera@abc.example")).toBeTruthy();
    expect(screen.getByText("Cursor 1.93.1")).toBeTruthy();
    expect(screen.getByText("(older)")).toBeTruthy();
    expect(screen.getByText("The open folder is marked for a different project than the person's key.")).toBeTruthy();
    expect(screen.getByText("Set up correctly")).toBeTruthy();
  });

  it("says when no editor has reported yet", async () => {
    renderPage({ days: 30, items: [], versions: {}, with_problems: 0 });
    expect(await screen.findByText("No editor has reported the Captain extension in the last 30 days.")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Show editors" })).toBeNull();
  });
});

describe("the install guide", () => {
  it("puts the pasted key and chosen models into the file without sending the key", async () => {
    const chatFile = [{ name: "Stixis Captain", apiKey: "<your Captain key>", models: [{ id: "gpt-4o" }] }];
    const texts = vi.spyOn(apiModule, "getText").mockImplementation(async (path: string) =>
      path.startsWith("/guides/") ? "# Guide" : JSON.stringify(chatFile),
    );
    const saved = vi.spyOn(apiModule, "saveFile").mockImplementation(() => {});
    const withFile = {
      ...vscode,
      downloads: [{ id: "vscode-copilot-model", label: "Copilot model settings", filename: "chatLanguageModels.json", note: "" }],
    };
    renderPage({ days: 30, items: [], versions: {}, with_problems: 0 }, withFile);
    const button = async () => (await screen.findByRole("button", { name: "Download chatLanguageModels.json" })) as HTMLButtonElement;
    expect((await button()).disabled).toBe(true); // no key yet
    expect(screen.getByText("Downloads unlock when you enter your Captain key.")).toBeTruthy();
    fireEvent.change(await screen.findByLabelText("Your Captain key"), { target: { value: "cpt_secret_1" } });
    await screen.findByText("Models to put in the settings file");
    expect((await button()).disabled).toBe(false);
    fireEvent.click(screen.getByRole("button", { name: "Download chatLanguageModels.json" }));
    await waitFor(() => expect(saved).toHaveBeenCalled());
    const [blob, name] = saved.mock.calls[0]!;
    expect(name).toBe("chatLanguageModels.json");
    const written = await new Promise<string>((done) => {
      const r = new FileReader();
      r.onload = () => done(String(r.result));
      r.readAsText(blob);
    });
    expect(JSON.parse(written)[0].apiKey).toBe("cpt_secret_1");
    expect(texts.mock.calls.flat().join(" ")).not.toContain("cpt_secret_1");
  });
});

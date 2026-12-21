import { MantineProvider } from "@mantine/core";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";

import { api } from "../api";
import "../App"; // loaded first, as in the app
import { EnrollPage } from "./Enroll";

beforeAll(() => {
  window.matchMedia =
    window.matchMedia ||
    ((q: string) =>
      ({ matches: false, media: q, addEventListener() {}, removeEventListener() {} }) as unknown as MediaQueryList);
  window.ResizeObserver =
    window.ResizeObserver ||
    class {
      observe() {}
      unobserve() {}
      disconnect() {}
    };
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

function show(url: string) {
  return render(
    <MantineProvider>
      <QueryClientProvider client={new QueryClient()}>
        <MemoryRouter initialEntries={[url]}>
          <EnrollPage />
        </MemoryRouter>
      </QueryClientProvider>
    </MantineProvider>,
  );
}

describe("EnrollPage", () => {
  it("shows who the key will be for and approves only on the person's click", async () => {
    const get = vi
      .spyOn(api, "get")
      .mockResolvedValue({ app: "codex", label: "LAPTOP-1", person: "ravi@abc.example" });
    const post = vi.spyOn(api, "post").mockResolvedValue({});
    show("/enroll?code=abcd-2345");
    await screen.findByText(/ravi@abc.example/);
    expect(get).toHaveBeenCalledWith("/desktop/enroll/preview?code=ABCD-2345");
    expect(post).not.toHaveBeenCalled(); // opening the page approves nothing
    fireEvent.click(screen.getByText(/This is my computer/));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/desktop/enroll/approve", { code: "ABCD-2345" }));
    await screen.findByText(/Your computer is being connected/);
  });

  it("denies with 'Not me' and connects nothing", async () => {
    vi.spyOn(api, "get").mockResolvedValue({ app: "codex", label: "", person: "ravi@abc.example" });
    const post = vi.spyOn(api, "post").mockResolvedValue({});
    show("/enroll?code=ABCD-2345");
    await screen.findByText(/ravi@abc.example/);
    fireEvent.click(screen.getByText("Not me"));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/desktop/enroll/deny", { code: "ABCD-2345" }));
    await screen.findByText(/Nothing was connected/);
  });
});

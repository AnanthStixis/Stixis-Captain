import { afterEach, describe, expect, it, vi } from "vitest";

import { copyText } from "./components/CopyButton";

function setSecure(secure: boolean, writeText?: (t: string) => Promise<void>) {
  Object.defineProperty(window, "isSecureContext", { value: secure, configurable: true });
  Object.defineProperty(navigator, "clipboard", {
    value: writeText ? { writeText } : undefined,
    configurable: true,
  });
}

function stubExec(result: boolean | "throw") {
  const exec = vi.fn((cmd: string) => {
    if (result === "throw") throw new Error("blocked");
    return cmd === "copy" && result;
  });
  Object.defineProperty(document, "execCommand", { value: exec, configurable: true });
  return exec;
}

afterEach(() => vi.restoreAllMocks());

describe("copyText", () => {
  it("uses the clipboard API on https / localhost", async () => {
    const write = vi.fn(async () => {});
    setSecure(true, write);
    const exec = stubExec(true);
    expect(await copyText("cpt_abc")).toBe(true);
    expect(write).toHaveBeenCalledWith("cpt_abc");
    expect(exec).not.toHaveBeenCalled();
  });

  it("falls back to the copy command on plain http (Chrome hides the clipboard API)", async () => {
    setSecure(false);
    const exec = stubExec(true);
    expect(await copyText("http://cts.10.0.0.16.nip.io/invite/x")).toBe(true);
    expect(exec).toHaveBeenCalledWith("copy");
    expect(document.querySelectorAll("textarea").length).toBe(0); // cleaned up
  });

  it("falls back when the clipboard API refuses", async () => {
    setSecure(true, async () => {
      throw new Error("NotAllowedError");
    });
    const exec = stubExec(true);
    expect(await copyText("v")).toBe(true);
    expect(exec).toHaveBeenCalledWith("copy");
  });

  it("shows the value for manual copy when nothing else works", async () => {
    setSecure(false);
    stubExec("throw");
    const prompt = vi.spyOn(window, "prompt").mockReturnValue(null);
    expect(await copyText("secret-value")).toBe(false);
    expect(prompt).toHaveBeenCalledWith(expect.any(String), "secret-value");
  });
});

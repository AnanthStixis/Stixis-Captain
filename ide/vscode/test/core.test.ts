import { describe as suite, expect, it } from "vitest";

import {
  assess,
  buildReport,
  checkGatewayUrl,
  describe,
  editorOf,
  fetchContinueConfig,
  fetchStatus,
  fetchUsage,
  logReport,
  planMcpConfig,
  problemsOf,
  reportDue,
  retryAt,
  sendReport,
  signature,
  stripJsonc,
  type FetchLike,
  type GovernanceStatus,
  type Usage,
} from "../src/core";

const STATUS = {
  principal: "dev-app",
  register_id: "AI-DEV",
  system: "Developer sandbox",
  risk_tier: "TIER_3",
  autonomy: "A2",
  project: "dev-project",
  application: "dev-application",
  environment: "DEVELOPMENT",
  allowed_models: ["claude-sonnet"],
};

function fake(status: number, body: unknown, seen: { url?: string; auth?: string } = {}): FetchLike {
  return async (url, init) => {
    seen.url = url;
    seen.auth = init.headers.Authorization;
    return {
      ok: status >= 200 && status < 300,
      status,
      json: async () => body,
      text: async () => String(body),
    };
  };
}

suite("checkGatewayUrl", () => {
  it("allows https and loopback http only", () => {
    expect(checkGatewayUrl("https://captain.example.com/")).toEqual({ ok: true, base: "https://captain.example.com" });
    expect(checkGatewayUrl("http://127.0.0.1:8000")).toEqual({ ok: true, base: "http://127.0.0.1:8000" });
    expect(checkGatewayUrl("http://localhost:8000/")).toMatchObject({ ok: true });
    for (const bad of ["http://captain.example.com", "ftp://x", "not a url", "https://u:p@captain.example.com"]) {
      expect(checkGatewayUrl(bad).ok).toBe(false);
    }
  });
});

suite("fetchStatus", () => {
  it("sends the key as a bearer header, never in the URL", async () => {
    const seen: { url?: string; auth?: string } = {};
    const r = await fetchStatus(fake(200, STATUS, seen), "http://127.0.0.1:8000", "cpt_secret");
    expect(r.kind).toBe("ok");
    expect(seen.auth).toBe("Bearer cpt_secret");
    expect(seen.url).toBe("http://127.0.0.1:8000/v1/governance/status");
    expect(seen.url).not.toContain("cpt_secret");
  });

  it("reports each failure honestly", async () => {
    expect((await fetchStatus(fake(200, STATUS), "http://127.0.0.1:8000", undefined)).kind).toBe("no-key");
    expect((await fetchStatus(fake(401, {}), "http://127.0.0.1:8000", "k")).kind).toBe("rejected");
    expect(await fetchStatus(fake(503, {}), "http://127.0.0.1:8000", "k")).toEqual({ kind: "error", status: 503 });
    expect((await fetchStatus(fake(200, { nope: 1 }), "http://127.0.0.1:8000", "k")).kind).toBe("error");
    const down: FetchLike = async () => {
      throw new Error("ECONNREFUSED");
    };
    expect((await fetchStatus(down, "http://127.0.0.1:8000", "k")).kind).toBe("unreachable");
  });

  it("does not send the key to an unsafe URL", async () => {
    let called = false;
    const spy: FetchLike = async () => {
      called = true;
      throw new Error("must not be called");
    };
    const r = await fetchStatus(spy, "http://captain.example.com", "k");
    expect(r.kind).toBe("bad-url");
    expect(called).toBe(false);
  });
});

suite("describe", () => {
  it("shows the system and tier, with an honest scope note", () => {
    const d = describe({ kind: "ok", status: STATUS });
    expect(d.text).toBe("Captain: AI-DEV · Tier 3");
    expect(d.level).toBe("ok");
    expect(d.tooltip).toContain("claude-sonnet");
    expect(d.tooltip).toContain("does not watch other AI tools");
  });

  it("flags every non-ok state", () => {
    for (const r of [
      { kind: "no-key" },
      { kind: "rejected" },
      { kind: "unreachable" },
      { kind: "error", status: 500 },
      { kind: "bad-url", reason: "x" },
    ] as const) {
      expect(describe(r).level).not.toBe("ok");
    }
  });
});

suite("fetchContinueConfig", () => {
  it("returns the YAML and maps failures to reasons", async () => {
    expect(await fetchContinueConfig(fake(200, "name: Captain"), "http://127.0.0.1:8000", "k")).toEqual({
      ok: true,
      yaml: "name: Captain",
    });
    expect(await fetchContinueConfig(fake(401, ""), "http://127.0.0.1:8000", "k")).toMatchObject({ ok: false });
    expect(await fetchContinueConfig(fake(200, ""), "http://evil.example", "k")).toMatchObject({ ok: false });
  });
});

suite("plain http on a test network", () => {
  it("refused by default, allowed only when the setting is on", () => {
    expect(checkGatewayUrl("http://abc.10.0.0.16.nip.io").ok).toBe(false);
    expect(checkGatewayUrl("http://abc.10.0.0.16.nip.io", true)).toEqual({ ok: true, base: "http://abc.10.0.0.16.nip.io" });
    expect(checkGatewayUrl("http://user:pw@abc.example", true).ok).toBe(false); // never credentials
    expect(checkGatewayUrl("ftp://abc.example", true).ok).toBe(false);
  });
});

// ------------------------------------------------------------------ 0.2.0

const S: GovernanceStatus = { ...STATUS, stops: [], mcp_url: "https://captain.abc.example/mcp" };
const stop = (scope: string, target: string, reason = "incident 42") => ({ scope, target, reason, since: "2026-12-01T10:00:00Z" });
const budget = (scope: string, limit: number, spent: number) => ({
  scope,
  period: "monthly",
  limit,
  spent,
  reserved: 0,
  remaining: limit - spent,
  percent_used: limit ? (100 * spent) / limit : null,
});

suite("refusals", () => {
  it("a retired system or a switched-off project reads as refused, with the gateway's reason", async () => {
    const body = { error: { message: "AI Register entry missing or retired", type: "captain_governance", code: "CONTEXT_UNRESOLVED" } };
    const r = await fetchStatus(fake(403, body), "http://127.0.0.1:8000", "k");
    expect(r).toEqual({ kind: "refused", code: "CONTEXT_UNRESOLVED", message: "AI Register entry missing or retired" });
    const d = describe(r);
    expect(d.text).toBe("Captain: access refused");
    expect(d.level).toBe("error");
    expect(d.tooltip).toContain("AI Register entry missing or retired.");
    expect(d.tooltip).toContain("retired");
    expect((await fetchStatus(fake(403, "not json"), "http://127.0.0.1:8000", "k")).kind).toBe("refused");
  });
});

suite("assess", () => {
  it("is quiet when nothing stops this key", () => {
    expect(assess(S, { budgets: [budget("principal:dev-app", 100, 10)], tightest: { kind: "org", remaining: 5 } })).toEqual([]);
    expect(describe({ kind: "ok", status: S }, []).text).toBe("Captain: AI-DEV · Tier 3");
  });

  it("an emergency stop on the key's own scope stops every call", () => {
    for (const scope of ["org", "principal", "key", "application", "project", "register"]) {
      const notes = assess({ ...S, stops: [stop(scope, "x")] }, null);
      expect(notes).toHaveLength(1);
      expect(notes[0]).toMatchObject({ level: "error", short: "AI calls stopped" });
      expect(notes[0]?.detail).toContain("reason given: incident 42");
    }
    const d = describe({ kind: "ok", status: { ...S, stops: [stop("principal", "dev-app")] } }, assess({ ...S, stops: [stop("principal", "dev-app")] }, null));
    expect(d.text).toBe("Captain: AI calls stopped");
    expect(d.level).toBe("error");
    expect(d.tooltip.split("\n")[0]).toMatch(/^Stopped: An emergency stop is on for you/);
  });

  it("a stopped channel matters only when this editor uses it", () => {
    expect(assess({ ...S, stops: [stop("channel", "API")] }, null)[0]).toMatchObject({ level: "error", short: "AI chat stopped" });
    // Claude Code and agent tools: yellow, the chat still works
    expect(assess({ ...S, stops: [stop("channel", "IDE")] }, null)[0]).toMatchObject({ level: "warn", short: "Claude Code stopped" });
    expect(assess({ ...S, stops: [stop("channel", "MCP")] }, null)[0]).toMatchObject({ level: "warn", short: "agent tools stopped" });
    expect(assess({ ...S, stops: [stop("channel", "BROWSER")] }, null)).toEqual([]);
  });

  it("a stopped model warns, and stops everything when it was the only one", () => {
    const two = { ...S, allowed_models: ["claude-sonnet", "gpt-4o"] };
    const one = assess({ ...two, stops: [stop("model", "gpt-4o")] }, null);
    expect(one).toEqual([expect.objectContaining({ level: "warn", short: "model gpt-4o stopped" })]);
    const all = assess({ ...S, stops: [stop("model", "claude-sonnet")] }, null);
    expect(all[0]).toMatchObject({ level: "error", short: "AI calls stopped" });
    expect(assess({ ...S, stops: [stop("model", "not-mine")] }, null)).toEqual([]);
  });

  it("warns as a budget runs low and stops when it is used up", () => {
    const low = assess(S, { budgets: [budget("principal:dev-app", 1_000_000, 850_000)], tightest: null });
    expect(low).toEqual([expect.objectContaining({ level: "warn", short: "85% of budget used" })]);
    expect(low[0]?.detail).toContain("$0.15 is left");
    const out = assess(S, { budgets: [budget("project:p", 1_000_000, 1_000_000)], tightest: null });
    expect(out[0]).toMatchObject({ level: "error", short: "budget used up" });
    expect(out[0]?.detail).toContain("monthly budget for the project");
    const org: Usage = { budgets: [], tightest: { kind: "org", remaining: 0 } };
    expect(assess(S, org)[0]?.detail).toContain("A budget for your organisation is used up");
  });

  it("warns when the folder is for another project, application or environment", () => {
    const folder = { name: "payments", project: "payments", application: "dev-application", environment: "development" };
    const notes = assess(S, null, folder);
    expect(notes).toHaveLength(1); // environment is compared without case
    expect(notes[0]).toMatchObject({ level: "warn", short: "key is for another project" });
    expect(notes[0]?.detail).toContain('This folder is for project "payments", but your key is for "dev-project"');
    const app = assess(S, null, { name: "x", application: "billing" });
    expect(app[0]?.short).toBe("key is for another application");
    expect(assess(S, null, { name: "x" })).toEqual([]); // a folder that says nothing
  });

  it("shows the most severe note and lists them all", () => {
    const s = { ...S, stops: [stop("channel", "API")] };
    const notes = assess(s, null, { name: "payments", project: "payments" });
    expect(notes.map((n) => n.level)).toEqual(["error", "warn"]);
    const d = describe({ kind: "ok", status: s }, notes, { name: "payments", project: "payments" });
    expect(d.text).toBe("Captain: AI chat stopped");
    expect(d.tooltip).toContain("Warning: This folder is for project");
    expect(d.tooltip).toContain("The folder payments is for project payments.");
  });
});

suite("fetchUsage", () => {
  it("reads the key's budgets, and gives up quietly", async () => {
    const usage = { budgets: [budget("principal:dev-app", 100, 1)], tightest: null };
    expect(await fetchUsage(fake(200, usage), "http://127.0.0.1:8000", "k")).toEqual(usage);
    expect(await fetchUsage(fake(404, {}), "http://127.0.0.1:8000", "k")).toBeNull();
    expect(await fetchUsage(fake(200, { nope: 1 }), "http://127.0.0.1:8000", "k")).toBeNull();
    expect(await fetchUsage(fake(200, usage), "http://captain.example.com", "k")).toBeNull();
  });
});

suite("MCP setup", () => {
  const URL = "https://captain.abc.example/mcp";
  const GW = "https://captain.abc.example";

  it("adds Captain's tool server without writing the key", () => {
    const plan = planMcpConfig(undefined, URL, GW);
    if (!plan.ok) throw new Error(plan.reason);
    const doc = JSON.parse(plan.text);
    expect(doc.servers.captain).toEqual({ type: "http", url: URL, headers: { Authorization: "Bearer ${input:captain-key}" } });
    expect(doc.inputs).toEqual([{ type: "promptString", id: "captain-key", description: "Your Captain key (agent tools)", password: true }]);
    expect(plan.replaced).toBe(false);
    expect(plan.text).not.toContain("cpt_");
  });

  it("keeps every other server and input, and names those outside Captain", () => {
    const existing = JSON.stringify({
      inputs: [{ type: "promptString", id: "gh", password: true }],
      servers: {
        github: { type: "http", url: "https://api.githubcopilot.com/mcp/" },
        files: { command: "npx", args: ["-y", "server-filesystem"] },
        captain: { type: "http", url: "https://old.example/mcp" },
      },
    });
    const plan = planMcpConfig(existing, URL, GW);
    if (!plan.ok) throw new Error(plan.reason);
    const doc = JSON.parse(plan.text);
    expect(Object.keys(doc.servers).sort()).toEqual(["captain", "files", "github"]);
    expect(doc.inputs.map((i: { id: string }) => i.id)).toEqual(["gh", "captain-key"]);
    expect(plan.replaced).toBe(true);
    expect(plan.previous).toBe("https://old.example/mcp");
    expect(plan.others).toEqual(["github (api.githubcopilot.com)", "files (runs on this computer)"]);
  });

  it("reads files with comments and trailing commas, and says so", () => {
    const jsonc = '{\n  // my servers\n  "servers": { "a": { "url": "https://x.example/mcp", }, },\n  /* inputs */ "inputs": [],\n}';
    const plan = planMcpConfig(jsonc, URL, GW);
    expect(plan).toMatchObject({ ok: true, hadComments: true });
    expect(stripJsonc('{"u": "http://a//b", /* c */ "v": [1,],}')).toEqual({ text: '{"u": "http://a//b",  "v": [1]}', comments: true });
    expect(planMcpConfig("{ not json", URL, GW)).toMatchObject({ ok: false });
    expect(planMcpConfig("[]", URL, GW)).toMatchObject({ ok: false });
  });

  it("refuses an address that would expose the key or point at the wrong computer", () => {
    expect(planMcpConfig(undefined, "http://captain.abc.example/mcp", GW)).toMatchObject({ ok: false });
    expect(planMcpConfig(undefined, "http://captain.abc.example/mcp", "http://captain.abc.example", true)).toMatchObject({ ok: true });
    const local = planMcpConfig(undefined, "http://127.0.0.1:8300/mcp", GW);
    expect(local).toMatchObject({ ok: false });
    if (!local.ok) expect(local.reason).toContain("on this computer");
    expect(planMcpConfig(undefined, "http://127.0.0.1:8300/mcp", "http://127.0.0.1:8000")).toMatchObject({ ok: true });
  });
});

suite("daily report", () => {
  const r = buildReport("0.2.0", "Visual Studio Code", "1.96.2", "machine-abc", ["project_mismatch", "plain_http", "project_mismatch"]);

  it("says only versions, the editor and setup problems", () => {
    expect(r).toMatchObject({ extension_version: "0.2.0", editor: "vscode", editor_version: "1.96.2", problems: ["plain_http", "project_mismatch"] });
    expect(r.device).toMatch(/^[0-9a-f]{32}$/);
    expect(JSON.stringify(r)).not.toContain("machine-abc");
    expect(buildReport("0.2.0", "x", "1.96 <b>", "m", []).editor_version).toBe("1.96b");
    expect(["Visual Studio Code - Insiders", "Cursor", "Windsurf", "VSCodium", "Notepad"].map(editorOf)).toEqual([
      "vscode-insiders",
      "cursor",
      "windsurf",
      "vscodium",
      "other",
    ]);
  });

  it("is sent once a day, again only when it says something new", () => {
    const day1 = new Date("2026-12-10T09:00:00Z");
    expect(reportDue(undefined, r, day1)).toBe(true);
    const log = logReport(undefined, r, day1);
    expect(reportDue(log, r, day1)).toBe(false);
    const fixed = { ...r, problems: [] };
    expect(reportDue(log, fixed, day1)).toBe(true);
    const both = logReport(log, fixed, day1);
    expect(reportDue(both, r, day1)).toBe(false); // switching back to the first folder
    expect(reportDue(both, r, new Date("2026-12-11T00:00:01Z"))).toBe(true);
    expect(signature(r)).not.toBe(signature(fixed));
  });

  it("is posted with the key, and tried again later when not taken", async () => {
    const seen: { url?: string; init?: unknown } = {};
    const post: FetchLike = async (url, init) => {
      seen.url = url;
      seen.init = init;
      return { ok: true, status: 200, json: async () => ({ recorded: true }), text: async () => "" };
    };
    expect(await sendReport(post, "http://127.0.0.1:8000", "cpt_k", r)).toBe("sent");
    expect(seen.url).toBe("http://127.0.0.1:8000/v1/ide/report");
    expect(seen.init).toMatchObject({ method: "POST", headers: { Authorization: "Bearer cpt_k", "Content-Type": "application/json" } });
    expect(JSON.parse((seen.init as { body: string }).body)).toEqual(r);
    expect(await sendReport(fake(404, {}), "http://127.0.0.1:8000", "k", r)).toBe("skip"); // an older Captain
    expect(await sendReport(fake(429, {}), "http://127.0.0.1:8000", "k", r)).toBe("skip");
    expect(await sendReport(fake(503, {}), "http://127.0.0.1:8000", "k", r)).toBe("retry");
    expect(await sendReport(fake(200, {}), "http://captain.example.com", "k", r)).toBe("skip");
    const now = new Date("2026-12-10T22:30:00Z");
    expect(retryAt("retry", now)).toBe(now.getTime() + 3_600_000);
    expect(new Date(retryAt("skip", now)).toISOString()).toBe("2026-12-11T00:00:00.000Z");
  });

  it("flags plain http to another computer and a folder for another project", () => {
    expect(problemsOf(S, undefined, "http://abc.10.0.0.16.nip.io", true)).toEqual(["plain_http"]);
    expect(problemsOf(S, undefined, "http://127.0.0.1:8000", true)).toEqual([]);
    expect(problemsOf(S, { name: "x", project: "other", environment: "QA" }, "https://c.example", false)).toEqual([
      "project_mismatch",
      "environment_mismatch",
    ]);
  });
});

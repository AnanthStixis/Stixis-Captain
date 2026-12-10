// Wiring test with a fake `vscode` module: commands are registered, keys live in secret
// storage, and the status bar follows the gateway. Real VS Code is not started.
import { afterEach, beforeEach, expect, it, vi } from "vitest";

const registered = new Map<string, (...a: unknown[]) => unknown>();
const bar: { text: string; tooltip: string; backgroundColor: unknown; command?: string; show: () => void; dispose: () => void } = {
  text: "",
  tooltip: "",
  backgroundColor: undefined,
  show: () => {},
  dispose: () => {},
};
const store = new Map<string, string>(); // secret storage
const state = new Map<string, unknown>(); // globalState
const files = new Map<string, string>(); // workspace.fs
const shown: string[] = [];
const reports: { key: string; body: Record<string, unknown> }[] = [];
let inputValue: string | undefined;
let answer: string | undefined; // the button a question is answered with
let opened: { language: string; content: string } | undefined;
let userSettings: Record<string, unknown> = {};
let folderSettings: Record<string, string> = {};
let reportStatus = 200;

const folderUri = { path: "/work/payments", toString: () => "file:///work/payments" };
const folder = { name: "payments", index: 0, uri: folderUri };

function said(m: string, items: unknown[]): string | undefined {
  shown.push(m);
  return items.some((i) => typeof i === "string") ? answer : undefined;
}

vi.mock("vscode", () => ({
  StatusBarAlignment: { Left: 1 },
  ConfigurationTarget: { Global: 1, Workspace: 2, WorkspaceFolder: 3 },
  ThemeColor: class {
    constructor(public id: string) {}
  },
  Uri: {
    joinPath: (base: { path: string }, ...parts: string[]) => {
      const path = [base.path, ...parts].join("/");
      return { path, toString: () => `file://${path}` };
    },
  },
  env: { appName: "Visual Studio Code", machineId: "machine-1" },
  version: "1.96.2",
  window: {
    activeTextEditor: undefined,
    createStatusBarItem: () => bar,
    showInputBox: async () => inputValue,
    showInformationMessage: async (m: string, ...items: unknown[]) => said(m, items),
    showWarningMessage: async (m: string, ...items: unknown[]) => said(m, items),
    showErrorMessage: async (m: string, ...items: unknown[]) => said(m, items),
    showTextDocument: async () => {},
    onDidChangeActiveTextEditor: () => ({ dispose: () => {} }),
  },
  commands: {
    registerCommand: (id: string, fn: (...a: unknown[]) => unknown) => {
      registered.set(id, fn);
      return { dispose: () => {} };
    },
  },
  workspace: {
    get workspaceFolders() {
      return [folder];
    },
    getWorkspaceFolder: () => folder,
    getConfiguration: (_section: string, scope?: unknown) => ({
      get: (k: string, d: unknown) => (scope ? folderSettings[k] : userSettings[k]) ?? d,
      update: async (k: string, v: string) => {
        folderSettings[k] = v;
      },
    }),
    onDidChangeConfiguration: () => ({ dispose: () => {} }),
    onDidChangeWorkspaceFolders: () => ({ dispose: () => {} }),
    openTextDocument: async (o: { language: string; content: string }) => {
      opened = o;
      return {};
    },
    fs: {
      readFile: async (u: { path: string }) => {
        const text = files.get(u.path);
        if (text === undefined) throw new Error("ENOENT");
        return new TextEncoder().encode(text);
      },
      writeFile: async (u: { path: string }, b: Uint8Array) => void files.set(u.path, new TextDecoder().decode(b)),
    },
  },
}));

const status = {
  principal: "dev-app",
  register_id: "AI-DEV",
  system: "Developer sandbox",
  risk_tier: "TIER_3",
  autonomy: "A2",
  project: "p",
  application: "a",
  environment: "DEVELOPMENT",
  allowed_models: ["claude-sonnet"],
  stops: [] as { scope: string; target: string; reason: string; since: string }[],
  mcp_url: "http://127.0.0.1:8300/mcp",
};
// The gateway's answer for each key: the default key is for project p, the other for q.
const keys: Record<string, typeof status> = {};
let usage: unknown = { budgets: [], tightest: null };

const flush = () => new Promise((r) => setTimeout(r, 0));
const json = (body: unknown, code = 200) => ({ ok: code < 300, status: code, json: async () => body, text: async () => String(body) });

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["setInterval", "clearInterval"] });
  registered.clear();
  store.clear();
  state.clear();
  files.clear();
  shown.length = 0;
  reports.length = 0;
  opened = undefined;
  answer = undefined;
  inputValue = undefined;
  userSettings = {};
  folderSettings = {};
  reportStatus = 200;
  status.stops = [];
  keys["Bearer cpt_good"] = status;
  keys["Bearer cpt_other"] = { ...status, register_id: "AI-PAY", project: "q", application: "payments" };
  usage = { budgets: [], tightest: null };
  vi.stubGlobal("fetch", async (url: string, init: { headers: Record<string, string>; body?: string }) => {
    const auth = init.headers.Authorization ?? "";
    const s = keys[auth];
    if (!s) return json({}, 401);
    if (url.endsWith("/v1/ide/report")) {
      reports.push({ key: auth, body: JSON.parse(init.body ?? "{}") });
      return json({ recorded: true }, reportStatus);
    }
    if (url.endsWith("/v1/usage")) return json(usage);
    if (url.endsWith("/v1/ide/continue")) return json("name: Captain");
    return json(s);
  });
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

async function activate() {
  const { activate: act } = await import("../src/extension");
  const subs: { dispose(): void }[] = [];
  const ctx = {
    subscriptions: subs,
    secrets: {
      get: async (k: string) => store.get(k),
      store: async (k: string, v: string) => void store.set(k, v),
      delete: async (k: string) => void store.delete(k),
    },
    globalState: {
      get: (k: string, d?: unknown) => (state.has(k) ? state.get(k) : d),
      update: async (k: string, v: unknown) => void state.set(k, v),
    },
    extension: { packageJSON: { version: "0.2.0" } },
  };
  act(ctx as never);
  await flush();
  return subs;
}

async function run(command: string) {
  await registered.get(command)?.();
  await flush();
}

async function setKey(value: string) {
  inputValue = value;
  await run("captain.setKey");
}

it("registers every command and starts out not signed in", async () => {
  await activate();
  expect([...registered.keys()].sort()).toEqual([
    "captain.clearKey",
    "captain.linkFolder",
    "captain.openContinueConfig",
    "captain.refresh",
    "captain.setKey",
    "captain.setUpMcp",
    "captain.showStatus",
  ]);
  expect(bar.text).toContain("not signed in");
});

it("setting a key stores it as a secret, for its project too, and shows the system and tier", async () => {
  await activate();
  await setKey("  cpt_good ");
  expect(store.get("captain.key")).toBe("cpt_good");
  expect(store.get("captain.key:p")).toBe("cpt_good");
  expect(state.get("captain.keyProjects")).toEqual(["p"]);
  expect(bar.text).toContain("AI-DEV · Tier 3");
  expect(bar.backgroundColor).toBeUndefined();
});

it("a rejected key is not saved, and Clear Key removes every key", async () => {
  await activate();
  await setKey("cpt_good");
  await setKey("cpt_bad");
  expect(shown.at(-1)).toContain("was not saved");
  expect(store.get("captain.key")).toBe("cpt_good");
  await setKey("cpt_other");
  await run("captain.clearKey");
  expect([...store.keys()]).toEqual([]);
  expect(bar.text).toContain("not signed in");
});

it("a key kept by 0.1.0 is remembered for its project", async () => {
  store.set("captain.key", "cpt_good");
  await activate();
  expect(store.get("captain.key:p")).toBe("cpt_good");
  expect(state.get("captain.keyProjects")).toEqual(["p"]);
});

it("opens the Continue config for review without writing any file", async () => {
  await activate();
  await run("captain.openContinueConfig");
  expect(shown.at(-1)).toContain("Set Key");
  await setKey("cpt_good");
  await run("captain.openContinueConfig");
  expect(opened).toEqual({ language: "yaml", content: "name: Captain" });
  expect(shown.at(-1)).toContain("PASTE_YOUR_CAPTAIN_KEY_HERE");
});

it("the bar turns red when an emergency stop or a used-up budget refuses calls", async () => {
  await activate();
  await setKey("cpt_good");
  status.stops = [{ scope: "principal", target: "dev-app", reason: "leaked key", since: "2026-12-10T08:00:00Z" }];
  await run("captain.refresh");
  expect(bar.text).toContain("AI calls stopped");
  expect(bar.tooltip).toContain("reason given: leaked key");
  expect(bar.backgroundColor).toEqual({ id: "statusBarItem.errorBackground" });
  status.stops = [];
  usage = { budgets: [{ scope: "principal:dev-app", period: "monthly", limit: 10, spent: 10, reserved: 0, remaining: 0, percent_used: 100 }], tightest: null };
  await run("captain.refresh");
  expect(bar.text).toContain("budget used up");
  usage = { budgets: [], tightest: null };
  await run("captain.refresh");
  expect(bar.backgroundColor).toBeUndefined();
});

it("a folder linked to a project uses the key for that project, and warns without one", async () => {
  await activate();
  await setKey("cpt_good"); // project p
  folderSettings = { project: "q" };
  await run("captain.refresh");
  expect(bar.text).toContain("key is for another project");
  expect(bar.backgroundColor).toEqual({ id: "statusBarItem.warningBackground" });
  await setKey("cpt_other"); // project q, and now the default
  expect(bar.text).toContain("AI-PAY");
  folderSettings = { project: "p" };
  await run("captain.refresh");
  expect(bar.text).toContain("AI-DEV"); // p's own key, not the newer default
  folderSettings = {};
  await run("captain.refresh");
  expect(bar.text).toContain("AI-PAY"); // a folder not linked to a project: the default
});

it("Link Folder writes the key's project, application and environment after asking", async () => {
  await activate();
  await setKey("cpt_good");
  await run("captain.linkFolder");
  expect(shown.at(-1)).toContain("Link the folder payments to project p, application a (development)?");
  expect(folderSettings).toEqual({}); // not answered
  answer = "Link";
  await run("captain.linkFolder");
  expect(folderSettings).toEqual({ project: "p", application: "a", environment: "DEVELOPMENT" });
});

it("sets up agent tools in .vscode/mcp.json without the key, asking before changing a file", async () => {
  await activate();
  await run("captain.setUpMcp");
  expect(shown.at(-1)).toContain("set a key that works first");
  await setKey("cpt_good");
  await run("captain.setUpMcp");
  const path = "/work/payments/.vscode/mcp.json";
  const doc = JSON.parse(files.get(path) ?? "{}");
  expect(doc.servers.captain.url).toBe("http://127.0.0.1:8300/mcp");
  expect(files.get(path)).not.toContain("cpt_good");
  // An existing file: asked first, and left alone when the answer is no.
  files.set(path, JSON.stringify({ servers: { github: { type: "http", url: "https://api.githubcopilot.com/mcp/" } } }));
  await run("captain.setUpMcp");
  expect(shown.at(-1)).toContain("Add Captain's tool server in payments/.vscode/mcp.json?");
  expect(JSON.parse(files.get(path) ?? "{}").servers.captain).toBeUndefined();
  answer = "Add";
  await run("captain.setUpMcp");
  expect(Object.keys(JSON.parse(files.get(path) ?? "{}").servers).sort()).toEqual(["captain", "github"]);
  // A file with comments is never rewritten: the result is shown instead.
  files.set(path, '{ // mine\n "servers": {} }');
  await run("captain.setUpMcp");
  expect(files.get(path)).toBe('{ // mine\n "servers": {} }');
  expect(opened?.language).toBe("jsonc");
});

it("reports the editor's versions once a day, and not when turned off", async () => {
  await activate();
  await setKey("cpt_good");
  await run("captain.refresh");
  await run("captain.refresh");
  expect(reports).toHaveLength(1);
  expect(reports[0]?.body).toMatchObject({ extension_version: "0.2.0", editor: "vscode", editor_version: "1.96.2", problems: [] });
  expect(JSON.stringify(reports[0]?.body)).not.toContain("payments"); // no folder name
  folderSettings = { project: "q" }; // a setup problem is reported the same day
  await run("captain.refresh");
  expect(reports.at(-1)?.body.problems).toEqual(["project_mismatch"]);
  expect(reports.at(-1)?.key).toBe("Bearer cpt_good");
  state.clear();
  userSettings = { reportHealth: false };
  await run("captain.refresh");
  expect(reports).toHaveLength(2);
});

it("an older Captain without editor reports is not asked again today", async () => {
  reportStatus = 404;
  await activate();
  await setKey("cpt_good");
  await run("captain.refresh");
  expect(reports).toHaveLength(1);
  expect(state.get("captain.reportRetryAt")).toBeGreaterThan(Date.now());
  folderSettings = { project: "q" };
  await run("captain.refresh");
  expect(reports).toHaveLength(1);
});

import * as vscode from "vscode";

import {
  assess,
  buildReport,
  describe,
  fetchContinueConfig,
  fetchStatus,
  fetchUsage,
  logReport,
  planMcpConfig,
  problemsOf,
  reportDue,
  retryAt,
  sendReport,
  type FetchLike,
  type FolderContext,
  type GovernanceStatus,
  type Note,
  type ReportLog,
  type StatusResult,
} from "./core";

const KEY = "captain.key"; // the default key (the only one 0.1.0 kept)
const projectKey = (project: string) => `captain.key:${project}`;
const PROJECTS = "captain.keyProjects"; // projects with a key of their own: secret storage cannot list
const REPORTS = "captain.reports"; // ReportLog: the reports sent today
const REPORT_RETRY = "captain.reportRetryAt"; // when to try again after one was not taken
const REFRESH_MS = 60_000;
const TIMEOUT_MS = 5000;

const http: FetchLike = (url, init) => fetch(url, init);

interface Shown {
  r: StatusResult;
  notes: Note[];
  folder?: FolderContext;
}

export function activate(context: vscode.ExtensionContext): void {
  const bar = vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Left, 50);
  bar.command = "captain.showStatus";
  bar.show();
  let seq = 0;
  let shownFolder: string | undefined;
  let reporting = false;

  const cfg = () => vscode.workspace.getConfiguration("captain");
  const gateway = () => cfg().get<string>("gatewayUrl", "http://127.0.0.1:8000");
  // Test networks only: lets the key travel over plain http (off by default).
  const allowHttp = () => cfg().get<boolean>("allowPlainHttp", false);

  /** The folder of the file being edited, or else the first folder open. */
  function activeFolder(): vscode.WorkspaceFolder | undefined {
    const uri = vscode.window.activeTextEditor?.document.uri;
    return (uri && vscode.workspace.getWorkspaceFolder(uri)) || vscode.workspace.workspaceFolders?.[0];
  }

  /** What the folder says it belongs to (usually committed in its .vscode/settings.json). */
  function folderContext(f: vscode.WorkspaceFolder | undefined): FolderContext | undefined {
    if (!f) return undefined;
    const c = vscode.workspace.getConfiguration("captain", f.uri);
    const v = (k: string) => (c.get<string>(k, "") ?? "").trim() || undefined;
    return { name: f.name, project: v("project"), application: v("application"), environment: v("environment") };
  }

  const projects = () => context.globalState.get<string[]>(PROJECTS, []);

  /** The key for the folder's project when this editor has one, otherwise the default. */
  async function keyFor(f: FolderContext | undefined): Promise<string | undefined> {
    if (f?.project && projects().includes(f.project)) {
      const k = await context.secrets.get(projectKey(f.project));
      if (k) return k;
    }
    return context.secrets.get(KEY);
  }

  // Set Key, Clear Key and remember() change the stored keys one at a time.
  let keyOps: Promise<unknown> = Promise.resolve();
  function serial<T>(fn: () => Promise<T>): Promise<T> {
    const next = keyOps.then(fn, fn);
    keyOps = next.catch(() => undefined);
    return next;
  }

  async function storeForProject(key: string, project: string): Promise<void> {
    if ((await context.secrets.get(projectKey(project))) !== key) await context.secrets.store(projectKey(project), key);
    if (!projects().includes(project)) await context.globalState.update(PROJECTS, [...projects(), project]);
  }

  /** Remember which project a working key is for, so the folders of that project keep it
   * after another key becomes the default (0.1.0 kept the default key only). Only while
   * the key is still kept: a check that finishes after Clear Key never puts it back. */
  function remember(key: string, project: string): Promise<void> {
    return serial(async () => {
      const kept = (await context.secrets.get(KEY)) === key || (await context.secrets.get(projectKey(project))) === key;
      if (kept) await storeForProject(key, project);
    });
  }

  async function refresh(): Promise<Shown> {
    const mine = ++seq;
    const wf = activeFolder();
    shownFolder = wf?.uri.toString();
    const folder = folderContext(wf);
    const key = await keyFor(folder);
    const r = await fetchStatus(http, gateway(), key, TIMEOUT_MS, allowHttp());
    const usage = r.kind === "ok" && key ? await fetchUsage(http, gateway(), key, TIMEOUT_MS, allowHttp()) : null;
    const notes = r.kind === "ok" ? assess(r.status, usage, folder) : [];
    if (r.kind === "ok" && key) {
      // Housekeeping: a storage or network failure here never affects the status shown.
      remember(key, r.status.project).catch(() => undefined);
      report(key, r.status, folder).catch(() => undefined);
    }
    if (mine === seq) {
      // Only the newest answer is shown: an older one may finish later.
      const d = describe(r, notes, folder);
      bar.text = `$(shield) ${d.text}`;
      bar.tooltip = d.tooltip;
      bar.backgroundColor =
        d.level === "ok" ? undefined : new vscode.ThemeColor(d.level === "warn" ? "statusBarItem.warningBackground" : "statusBarItem.errorBackground");
    }
    return { r, notes, folder };
  }

  /** The daily report about this editor (ADR-010): versions and setup problems, never a
   * folder name, file, setting value or the key. Turned off with captain.reportHealth. */
  async function report(key: string, s: GovernanceStatus, folder: FolderContext | undefined): Promise<void> {
    if (reporting || !cfg().get<boolean>("reportHealth", true)) return;
    if (Date.now() < context.globalState.get<number>(REPORT_RETRY, 0)) return;
    const pkg = context.extension?.packageJSON as { version?: unknown } | undefined;
    const problems = problemsOf(s, folder, gateway(), allowHttp());
    const r = buildReport(String(pkg?.version ?? "0"), vscode.env.appName, vscode.version, vscode.env.machineId, problems);
    const log = context.globalState.get<ReportLog>(REPORTS);
    if (!reportDue(log, r)) return;
    reporting = true;
    try {
      const result = await sendReport(http, gateway(), key, r, TIMEOUT_MS, allowHttp());
      if (result === "sent") await context.globalState.update(REPORTS, logReport(log, r));
      else await context.globalState.update(REPORT_RETRY, retryAt(result));
    } finally {
      reporting = false;
    }
  }

  context.subscriptions.push(
    bar,
    vscode.commands.registerCommand("captain.setKey", async () => {
      const value = (
        await vscode.window.showInputBox({
          title: "Captain key",
          prompt: "Paste the Captain key issued to you. It is kept in this editor's secret storage.",
          password: true,
          ignoreFocusOut: true,
        })
      )?.trim();
      if (!value) return;
      const r = await fetchStatus(http, gateway(), value, TIMEOUT_MS, allowHttp());
      if (r.kind === "rejected") {
        void vscode.window.showErrorMessage(
          "Captain: the gateway did not accept this key, so it was not saved. Check that you copied all of it, or ask for a new one.",
        );
        return;
      }
      await serial(async () => {
        await context.secrets.store(KEY, value); // the default, for folders not linked to a project
        if (r.kind === "ok") await storeForProject(value, r.status.project);
      });
      if (r.kind === "ok") {
        void vscode.window.showInformationMessage(
          `Captain: key saved for project ${r.status.project}. Folders linked to that project use it, and so does any folder not linked to one.`,
        );
      }
      await refresh();
    }),
    vscode.commands.registerCommand("captain.clearKey", async () => {
      await serial(async () => {
        await context.secrets.delete(KEY);
        for (const p of projects()) await context.secrets.delete(projectKey(p));
        await context.globalState.update(PROJECTS, []);
      });
      await refresh();
      void vscode.window.showInformationMessage("Captain: your keys were removed from this editor.");
    }),
    vscode.commands.registerCommand("captain.refresh", refresh),
    vscode.commands.registerCommand("captain.showStatus", async () => {
      const s = await refresh();
      const d = describe(s.r, s.notes, s.folder);
      const message = `${d.text}\n${d.tooltip}`;
      if (d.level === "ok") void vscode.window.showInformationMessage(message);
      else void vscode.window.showWarningMessage(message);
    }),
    vscode.commands.registerCommand("captain.openContinueConfig", async () => {
      const key = await keyFor(folderContext(activeFolder()));
      if (!key) {
        void vscode.window.showWarningMessage("Run “Captain: Set Key” first.");
        return;
      }
      const r = await fetchContinueConfig(http, gateway(), key, TIMEOUT_MS, allowHttp());
      if (!r.ok) {
        void vscode.window.showErrorMessage(`Captain: ${r.reason}`);
        return;
      }
      // Shown for review, never written over the developer's own Continue settings.
      const doc = await vscode.workspace.openTextDocument({ language: "yaml", content: r.yaml });
      await vscode.window.showTextDocument(doc);
      void vscode.window.showInformationMessage(
        "Review this Continue configuration, replace PASTE_YOUR_CAPTAIN_KEY_HERE with your key, then merge it into your Continue config.",
      );
    }),
    vscode.commands.registerCommand("captain.linkFolder", async () => {
      const wf = activeFolder();
      if (!wf) {
        void vscode.window.showWarningMessage("Captain: open a folder first. A folder is linked to the project of your key.");
        return;
      }
      const { r, folder } = await refresh();
      if (r.kind !== "ok") {
        void vscode.window.showWarningMessage("Captain: set a key that works first (“Captain: Set Key”). The folder is linked to that key's project.");
        return;
      }
      const s = r.status;
      const before = folder?.project && folder.project !== s.project ? `It is now marked for project ${folder.project}. ` : "";
      const pick = await vscode.window.showInformationMessage(
        `Link the folder ${wf.name} to project ${s.project}, application ${s.application} (${s.environment.toLowerCase()})?`,
        {
          modal: true,
          detail: `${before}Captain writes these to the folder's .vscode/settings.json. Commit that file so everyone's editor uses their key for this project here, and warns when it is for another one.`,
        },
        "Link",
      );
      if (pick !== "Link") return;
      const c = vscode.workspace.getConfiguration("captain", wf.uri);
      const target = vscode.ConfigurationTarget.WorkspaceFolder;
      await c.update("project", s.project, target);
      await c.update("application", s.application, target);
      await c.update("environment", s.environment, target);
      await refresh();
    }),
    vscode.commands.registerCommand("captain.setUpMcp", async () => {
      const wf = activeFolder();
      if (!wf) {
        void vscode.window.showWarningMessage("Captain: open a folder first. Agent tools are set up for one folder, in its .vscode/mcp.json.");
        return;
      }
      let mcpUrl = (cfg().get<string>("mcpUrl", "") ?? "").trim();
      if (!mcpUrl) {
        const { r } = await refresh();
        if (r.kind !== "ok") {
          void vscode.window.showWarningMessage(
            "Captain: set a key that works first (“Captain: Set Key”), so Captain can say where its agent tools are served.",
          );
          return;
        }
        mcpUrl = r.status.mcp_url ?? "";
      }
      if (!mcpUrl) {
        void vscode.window.showWarningMessage(
          "Captain: this Captain does not say where its agent tools are served. Set captain.mcpUrl to the address your administrator gives you.",
        );
        return;
      }
      const file = vscode.Uri.joinPath(wf.uri, ".vscode", "mcp.json");
      let existing: string | undefined;
      try {
        existing = new TextDecoder().decode(await vscode.workspace.fs.readFile(file));
      } catch {
        existing = undefined; // no file yet
      }
      const plan = planMcpConfig(existing, mcpUrl, gateway(), allowHttp());
      if (!plan.ok) {
        void vscode.window.showErrorMessage(`Captain: ${plan.reason}`);
        return;
      }
      if (plan.hadComments) {
        // Rewriting the file would lose them: show the result to copy in instead.
        const doc = await vscode.workspace.openTextDocument({ language: "jsonc", content: plan.text });
        await vscode.window.showTextDocument(doc);
        void vscode.window.showInformationMessage(
          "Captain: this folder's .vscode/mcp.json has comments, which rewriting it would lose. Copy the captain server and the captain-key input from this document into it.",
        );
        return;
      }
      if (existing !== undefined) {
        const detail = [
          plan.previous ? `Its captain server now points to ${plan.previous}. This changes it to Captain's address.` : "",
          plan.others.length ? `These tool servers in it do not go through Captain, so their use is not governed: ${plan.others.join(", ")}.` : "",
          "Every other server in the file is kept.",
        ];
        const button = plan.replaced ? "Update" : "Add";
        const pick = await vscode.window.showWarningMessage(
          `${button} Captain's tool server in ${wf.name}/.vscode/mcp.json?`,
          { modal: true, detail: detail.filter(Boolean).join("\n") },
          button,
        );
        if (pick !== button) return;
      }
      await vscode.workspace.fs.writeFile(file, new TextEncoder().encode(plan.text));
      await vscode.window.showTextDocument(file);
      void vscode.window.showInformationMessage(
        "Captain: agent tools are set up for this folder. VS Code asks for your Captain key the first time it starts the server, and keeps it in its secret storage.",
      );
    }),
    vscode.workspace.onDidChangeConfiguration((e) => {
      if (e.affectsConfiguration("captain")) void refresh();
    }),
    vscode.window.onDidChangeActiveTextEditor(() => {
      // Another folder may be for another project: show the status for its key.
      if (activeFolder()?.uri.toString() !== shownFolder) void refresh();
    }),
    vscode.workspace.onDidChangeWorkspaceFolders(() => void refresh()),
  );

  const timer = setInterval(() => void refresh(), REFRESH_MS);
  context.subscriptions.push({ dispose: () => clearInterval(timer) });
  void refresh();
}

export function deactivate(): void {}

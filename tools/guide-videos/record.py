"""Records a real screen video of the Captain console doing each tool's install steps.

The browser is driven through the console exactly as a person would: open Connect your
tools, choose the type and the tool, paste a (made-up) key, pick models, download the files,
scroll to the written steps, open Activity. A cursor and a caption bar are drawn over the
page, and a Windows system voice reads each step. Nothing leaves this machine.

Needs: the console (npm run dev, port 5173) with an Admin API behind it that is signed in as
an org admin and holds NO real keys or company data (use a demo database or a stub), Python
with `playwright` and its Chromium, ffmpeg, and Windows (System.Speech for the voice).

    python tools/guide-videos/record.py            # every tool
    python tools/guide-videos/record.py cursor     # one

The recordings show the console. For VS Code they continue in a clean VS Code of its own (its
own profile, filmed through the debugging port), installing the file that was just downloaded.
For the other tools, what happens inside the person's own app is in the written steps under
the video.
"""

from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
import tempfile
import time
import wave
from pathlib import Path

from playwright.sync_api import Page, sync_playwright

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "docs" / "guides" / "videos"
CONSOLE = os.environ.get("CAPTAIN_CONSOLE_URL", "http://localhost:5173")
DEMO_KEY = "cpt_demo_0000_not_a_real_key"
VOICE = "Microsoft Zira Desktop"
W, H = 1280, 720

OVERLAY = """
(() => {
  const css = document.createElement('style');
  css.textContent = `
   #cp-cur{position:fixed;z-index:2147483647;left:0;top:0;width:26px;height:26px;pointer-events:none;
     transition:transform .05s linear;filter:drop-shadow(0 2px 3px rgba(0,0,0,.45))}
   #cp-cap{position:fixed;z-index:2147483647;left:50%;top:12px;transform:translateX(-50%);max-width:86%;
     background:rgba(20,27,52,.94);color:#fff;font:600 22px/1.35 Segoe UI,system-ui,sans-serif;
     padding:12px 22px;border-radius:12px;pointer-events:none;text-align:center;box-shadow:0 6px 24px rgba(0,0,0,.35)}
   #cp-ring{position:fixed;z-index:2147483646;width:38px;height:38px;margin:-19px 0 0 -19px;border-radius:50%;
     border:3px solid #4c6ef5;pointer-events:none;opacity:0;transition:opacity .25s}`;
  const add = () => {
    document.head.appendChild(css);
    const c = document.createElement('div'); c.id = 'cp-cur';
    // Built node by node: VS Code refuses innerHTML (trusted types).
    const NS = 'http://www.w3.org/2000/svg';
    const svg = document.createElementNS(NS, 'svg'); svg.setAttribute('viewBox', '0 0 24 24');
    svg.setAttribute('width', '26'); svg.setAttribute('height', '26');
    const path = document.createElementNS(NS, 'path');
    path.setAttribute('d', 'M3 2l7 19 2.8-7.6L21 10.6z'); path.setAttribute('fill', '#fff');
    path.setAttribute('stroke', '#111'); path.setAttribute('stroke-width', '1.6'); path.setAttribute('stroke-linejoin', 'round');
    svg.appendChild(path); c.appendChild(svg);
    const cap = document.createElement('div'); cap.id = 'cp-cap'; cap.style.display = 'none';
    const ring = document.createElement('div'); ring.id = 'cp-ring';
    document.body.append(ring, c, cap);
    addEventListener('mousemove', e => { c.style.transform = `translate(${e.clientX}px,${e.clientY}px)`;
      ring.style.left = e.clientX + 'px'; ring.style.top = e.clientY + 'px'; }, true);
    addEventListener('mousedown', () => { ring.style.opacity = 1; setTimeout(() => ring.style.opacity = 0, 350); }, true);
  };
  if (document.body) add(); else addEventListener('DOMContentLoaded', add);
  window.__caption = t => { const e = document.getElementById('cp-cap'); if (!e) return;
    e.textContent = t; e.style.display = t ? 'block' : 'none'; };
})();
"""


def speak(text: str, wav: Path) -> float:
    txt = wav.with_suffix(".txt")
    txt.write_bytes(text.encode())
    ps = (
        "Add-Type -AssemblyName System.Speech; $s = New-Object System.Speech.Synthesis.SpeechSynthesizer;"
        f"$s.SelectVoice('{VOICE}'); $s.SetOutputToWaveFile('{wav}');"
        "$s.Speak([IO.File]::ReadAllText($env:CAPTAIN_SPEECH, [Text.Encoding]::UTF8)); $s.Dispose()"
    )
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], check=True,
                   env={**os.environ, "CAPTAIN_SPEECH": str(txt)})  # fmt: skip
    with wave.open(str(wav)) as w:
        return w.getnframes() / w.getframerate()


class Tape:
    """Runs steps in step with the voice and remembers when each one started."""

    def __init__(self, page: Page, work: Path) -> None:
        self.page, self.work, self.t0 = page, work, time.monotonic()
        self.marks: list[tuple[float, Path]] = []

    def step(self, said: str, action=None, caption: str | None = None) -> None:  # noqa: ANN001
        n = len(self.marks)
        wav = self.work / f"v{n}.wav"
        seconds = speak(said, wav)
        start = time.monotonic()
        self.marks.append((start - self.t0, wav))
        self.page.evaluate("t => window.__caption && window.__caption(t)", caption or said)
        if action:
            action()
        left = start + seconds + 0.6 - time.monotonic()
        if left > 0:
            self.page.wait_for_timeout(int(left * 1000))

    def point(self, locator) -> None:  # noqa: ANN001
        # Centre it first: the sticky header and the caption must not cover it.
        locator.first.evaluate("e => e.scrollIntoView({block: 'center', behavior: 'instant'})")
        self.page.wait_for_timeout(250)
        box = locator.first.bounding_box()
        if box:
            self.page.mouse.move(box["x"] + min(box["width"] / 2, 220), box["y"] + box["height"] / 2, steps=28)

    def click(self, locator) -> None:  # noqa: ANN001
        self.point(locator)
        self.page.wait_for_timeout(250)
        self.page.mouse.down()
        self.page.mouse.up()


def choose(tape: Tape, label: str, option: str) -> None:
    page = tape.page
    tape.click(page.get_by_label(label, exact=True))
    page.wait_for_timeout(350)
    opt = page.get_by_role("option", name=option, exact=False).first
    tape.click(opt)
    page.wait_for_timeout(400)


def finish(tape: Tape, webm: Path, target: Path, offset: float = 0.0) -> Path:
    """The silent screen video plus the voice, each step's words placed where it began."""
    inputs, filters = [], []
    for i, (at, wav) in enumerate(tape.marks):
        inputs += ["-i", str(wav)]
        ms = max(int((at + offset) * 1000), 0)
        filters.append(f"[{i + 1}:a]adelay={ms}|{ms}[a{i}]")
    mix = "".join(f"[a{i}]" for i in range(len(tape.marks))) + f"amix=inputs={len(tape.marks)}:normalize=0[a]"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(webm), *inputs,
                    "-filter_complex", ";".join([*filters, mix]), "-map", "0:v", "-map", "[a]",
                    "-vf", f"scale={W}:{H}:force_original_aspect_ratio=decrease,pad={W}:{H}:(ow-iw)/2:(oh-ih)/2",
                    "-r", "25", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "27", "-preset", "slow",
                    "-c:a", "aac", "-b:a", "80k", "-ar", "44100", "-shortest", str(target)],
                   check=True)  # fmt: skip
    return target


def record(tool: dict, browser, work: Path, downloads: Path) -> Path:
    ctx = browser.new_context(viewport={"width": W, "height": H}, accept_downloads=True,
                              record_video_dir=str(work), record_video_size={"width": W, "height": H})  # fmt: skip
    ctx.add_init_script(OVERLAY)
    page = ctx.new_page()
    tape = Tape(page, work)
    page.goto(CONSOLE + "/")
    page.wait_for_selector("main")
    name, group = tool["name"], tool["group"]

    def open_connect() -> None:
        link = page.get_by_role("link", name="Connect your tools").first
        tape.click(link)
        page.wait_for_selector("text=Type of tool")

    tape.step("Open Connect your tools from the menu.", open_connect)
    tape.step(f"Choose the type of tool. Here it is {group}.", lambda: choose(tape, "Type of tool", group))
    tape.step(f"Then choose the tool: {name}.", lambda: choose(tape, "Tool", name))
    tape.step("This shows what Captain covers for this tool, and whether people already use it.",
              lambda: (tape.point(page.get_by_text("Our company uses this")), page.mouse.wheel(0, 120)))  # fmt: skip

    key = page.get_by_label("Your Captain key")
    if key.count():
        def paste() -> None:
            tape.click(key)
            page.keyboard.type(DEMO_KEY, delay=70)

        tape.step("Paste your Captain key. Your administrator gives it to you. It stays in this browser.", paste)
    models = page.get_by_label("Models to put in the settings file")
    if models.count():
        def pick() -> None:
            tape.click(models.locator("xpath=ancestor::div[contains(@class,'mantine-MultiSelect-input')][1]"))
            page.wait_for_timeout(700)
            page.keyboard.press("Escape")

        tape.step("Choose the models your people may use. These go into the settings file.", pick)
    buttons = page.get_by_role("button", name="Download ")
    if buttons.count():
        def download_all() -> None:
            for i in range(buttons.count()):
                b = buttons.nth(i)
                if not b.is_enabled():
                    continue
                with page.expect_download() as got:
                    tape.click(b)
                got.value.save_as(downloads / got.value.suggested_filename)
                page.wait_for_timeout(500)

        tape.step("Now the downloads are ready. Download each file, with your key and models already inside.", download_all)

    def read_steps() -> None:
        target = page.get_by_role("heading", name="Test it").first
        if target.count():
            target.scroll_into_view_if_needed()
        for _ in range(6):
            page.mouse.wheel(0, 260)
            page.wait_for_timeout(450)

    tape.step("Below are the written steps for your own computer. Follow them, then run the test at the end.", read_steps)

    def to_activity() -> None:
        page.mouse.wheel(0, -20000)
        tape.click(page.get_by_role("link", name="Activity").first)
        page.wait_for_selector("main")

    tape.step("Finally, make one test request, and check that it shows up in Activity.", to_activity)
    page.wait_for_timeout(1200)
    page.evaluate("window.__caption && window.__caption('')")
    ctx.close()  # writes the video

    return finish(tape, next(work.glob("*.webm")), work / "console.mp4")


# ------------------------------------------------------------------ the VS Code side
SETTINGS = {
    "workbench.startupEditor": "none", "telemetry.telemetryLevel": "off", "update.mode": "none",
    "security.workspace.trust.enabled": False, "workbench.tips.enabled": False,
    "chat.disableAIFeatures": True, "extensions.autoUpdate": False, "extensions.ignoreRecommendations": True,
    "window.commandCenter": False, "workbench.layoutControl.enabled": False,
    "workbench.secondarySideBar.defaultVisibility": "hidden", "editor.minimap.enabled": False,
}  # fmt: skip


def record_vscode(p, work: Path, downloads: Path) -> Path:
    """A clean VS Code (its own profile, so the person's own VS Code is never touched) opens
    the folder the files were downloaded to and installs the extension from it. It is driven
    over the Chrome debugging port and filmed with ffmpeg's window capture."""
    code = os.environ.get("CAPTAIN_VSCODE", str(Path.home() / "AppData/Local/Programs/Microsoft VS Code/Code.exe"))
    profile, ext, port = work / "profile", work / "ext", 9333
    (profile / "User").mkdir(parents=True)
    (profile / "User" / "settings.json").write_text(json.dumps(SETTINGS))
    proc = subprocess.Popen([code, str(downloads), f"--user-data-dir={profile}", f"--extensions-dir={ext}",
                             f"--remote-debugging-port={port}", "--disable-workspace-trust", "--new-window",
                             "--disable-gpu"])  # fmt: skip
    try:
        browser = None
        for _ in range(60):
            try:
                browser = p.chromium.connect_over_cdp(f"http://127.0.0.1:{port}")
                break
            except Exception:  # noqa: BLE001 - not listening yet
                time.sleep(1)
        assert browser, "VS Code did not start"
        page = None
        for _ in range(60):
            page = next((pg for c in browser.contexts for pg in c.pages if "workbench" in pg.url), None)
            if page:
                break
            time.sleep(1)
        assert page, "VS Code window not found"
        try:  # a tidy size; if this build refuses, the window keeps its own size
            session = browser.new_browser_cdp_session()
            target = session.send("Target.getTargets")["targetInfos"]
            tid = next(t["targetId"] for t in target if t["type"] == "page" and "workbench" in t["url"])
            win = session.send("Browser.getWindowForTarget", {"targetId": tid})
            session.send("Browser.setWindowBounds", {"windowId": win["windowId"],
                         "bounds": {"windowState": "normal", "left": 40, "top": 40, "width": W, "height": H}})  # fmt: skip
        except Exception as e:  # noqa: BLE001
            print("window size not set:", str(e)[:80])
        page.evaluate(OVERLAY)  # the window is already open: add the cursor and captions now
        # VS Code's own menu and tabs are at the top: keep the caption at the bottom, clear of them.
        page.evaluate("() => { const c = document.getElementById('cp-cap'); c.style.top = 'auto'; c.style.bottom = '48px'; }")
        page.wait_for_selector(".monaco-workbench", timeout=60000)
        page.wait_for_timeout(2500)
        # Frames come from the page itself (the screencast), so nothing else on the desktop
        # can end up in the video, and a GPU-drawn window is not a problem.
        frames: list[tuple[float, bytes]] = []
        cast = browser.contexts[0].new_cdp_session(page)

        def on_frame(f: dict) -> None:
            frames.append((f["metadata"]["timestamp"], base64.b64decode(f["data"])))
            cast.send("Page.screencastFrameAck", {"sessionId": f["sessionId"]})

        cast.on("Page.screencastFrame", on_frame)
        cast.send("Page.startScreencast", {"format": "jpeg", "quality": 85, "maxWidth": W, "maxHeight": H,
                                           "everyNthFrame": 1})  # fmt: skip
        page.wait_for_timeout(600)
        wall0 = time.time()
        tape = Tape(page, work)

        def row(text: str):  # noqa: ANN202
            return page.locator(".explorer-viewlet .monaco-list-row", has_text=text).first

        tape.step("Now open VS Code. Open the folder you downloaded the files into.",
                  lambda: page.wait_for_timeout(1500))  # fmt: skip
        tape.step("You can see the extension file, the model settings, and the agent tools file.",
                  lambda: tape.point(row(".vsix")))  # fmt: skip

        def install() -> None:
            tape.point(row(".vsix"))
            page.mouse.down(button="right")
            page.mouse.up(button="right")
            item = page.get_by_role("menuitem", name="Install Extension VSIX")
            item.wait_for(timeout=10000)
            page.wait_for_timeout(1500)  # long enough to read the menu
            tape.click(item)

        tape.step("Right-click the extension file, and choose Install Extension VSIX.", install)

        def wait_done() -> None:
            page.get_by_text("Completed installing").first.wait_for(timeout=60000)

        tape.step("VS Code installs it. You will see a message when it is done.", wait_done)

        def open_extensions() -> None:
            tape.click(page.get_by_role("tab", name="Extensions"))
            page.wait_for_timeout(1500)

        tape.step("It now shows in the Extensions list as Stixis Captain.", open_extensions)

        def set_key() -> None:
            page.keyboard.press("Control+Shift+P")
            page.wait_for_timeout(500)
            page.keyboard.type("Captain: Set Key", delay=60)
            page.wait_for_timeout(700)
            page.keyboard.press("Enter")
            page.wait_for_timeout(900)
            page.keyboard.type(DEMO_KEY, delay=60)
            page.wait_for_timeout(900)
            page.keyboard.press("Escape")

        tape.step("Press Control Shift P, run Captain Set Key, and paste your key. Press Enter to save it.", set_key)

        def show_models() -> None:
            page.keyboard.press("Control+Shift+E")
            tape.click(row("chatLanguageModels"))
            page.wait_for_timeout(1500)

        tape.step("The model settings file already has your key and models inside.", show_models)

        def last() -> None:
            page.wait_for_timeout(500)

        tape.step("Copy it into your VS Code user folder, restart VS Code, and pick a Captain model in Copilot Chat.", last)
        page.evaluate("window.__caption && window.__caption('')")
        page.wait_for_timeout(800)
        cast.send("Page.stopScreencast")
        return finish(tape, film_from(frames, work), work / "vscode.mp4", offset=wall0 - frames[0][0])
    finally:
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True)


def film_from(frames: list[tuple[float, bytes]], work: Path) -> Path:
    """Screencast frames (they arrive only when the page changes) as a steady video."""
    folder = work / "frames"
    folder.mkdir()
    lines = []
    for i, (ts, data) in enumerate(frames):
        (folder / f"{i:05d}.jpg").write_bytes(data)
        nxt = frames[i + 1][0] if i + 1 < len(frames) else ts + 0.5
        lines.append(f"file 'frames/{i:05d}.jpg'\nduration {max(nxt - ts, 0.01):.3f}\n")
    (work / "frames.txt").write_text("".join(lines) + f"file 'frames/{len(frames) - 1:05d}.jpg'\n")
    out = work / "film.mp4"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(work / "frames.txt"),
                    "-vf", f"scale={W}:{H}:force_original_aspect_ratio=decrease,pad={W}:{H}:(ow-iw)/2:(oh-ih)/2,fps=25",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "20", str(out)], check=True)  # fmt: skip
    return out


def join(parts: list[Path], target: Path) -> None:
    ins = [x for p_ in parts for x in ("-i", str(p_))]
    chain = "".join(f"[{i}:v][{i}:a]" for i in range(len(parts)))
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *ins, "-filter_complex",
                    f"{chain}concat=n={len(parts)}:v=1:a=1[v][a]", "-map", "[v]", "-map", "[a]",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "27", "-preset", "slow",
                    "-c:a", "aac", "-b:a", "80k", "-movflags", "+faststart", str(target)], check=True)  # fmt: skip


def main() -> None:
    wanted = set(sys.argv[1:])
    OUT.mkdir(exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch()
        probe = browser.new_context(viewport={"width": W, "height": H})
        page = probe.new_page()
        page.goto(CONSOLE + "/")
        tools = page.evaluate("fetch('/admin/v1/adopters').then(r => r.json()).then(j => j.items)")
        probe.close()
        for tool in tools:
            if wanted and tool["guide"] not in wanted:
                continue
            with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as t:
                work = Path(t)
                (work / "dl").mkdir()
                parts = [record(tool, browser, work, work / "dl")]
                if tool["guide"] == "vscode":
                    (work / "code").mkdir()
                    parts.append(record_vscode(p, work / "code", work / "dl"))
                join(parts, OUT / f"{tool['guide']}.mp4")
                print(OUT / f"{tool['guide']}.mp4", flush=True)
        browser.close()


if __name__ == "__main__":
    main()

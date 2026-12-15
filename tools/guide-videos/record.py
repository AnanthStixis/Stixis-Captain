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

The recordings show the console only. What happens inside the person's own editor is in the
written steps under the video.
"""

from __future__ import annotations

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
    c.innerHTML = '<svg viewBox="0 0 24 24" width="26" height="26"><path d="M3 2l7 19 2.8-7.6L21 10.6z" fill="#fff" stroke="#111" stroke-width="1.6" stroke-linejoin="round"/></svg>';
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


def record(tool: dict, browser, work: Path) -> Path:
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
                with page.expect_download():
                    tape.click(b)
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

    webm = next(work.glob("*.webm"))
    target = OUT / f"{tool['guide']}.mp4"
    inputs, filters = [], []
    for i, (at, wav) in enumerate(tape.marks):
        inputs += ["-i", str(wav)]
        ms = int(at * 1000)
        filters.append(f"[{i + 1}:a]adelay={ms}|{ms}[a{i}]")
    mix = "".join(f"[a{i}]" for i in range(len(tape.marks))) + f"amix=inputs={len(tape.marks)}:normalize=0[a]"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(webm), *inputs,
                    "-filter_complex", ";".join(filters + [mix]), "-map", "0:v", "-map", "[a]",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "27", "-preset", "slow",
                    "-c:a", "aac", "-b:a", "80k", "-movflags", "+faststart", "-shortest", str(target)],
                   check=True)  # fmt: skip
    return target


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
                print(record(tool, browser, Path(t)), flush=True)
        browser.close()


if __name__ == "__main__":
    main()

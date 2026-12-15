"""Builds a short narrated video for each install guide in docs/guides.

Each video is made from the guide's own text: a title slide, then one slide per section with
its steps, spoken by a Windows system voice. Nothing leaves this machine. Needs Windows
(System.Speech), ffmpeg, and Python 3.

    python tools/guide-videos/make_videos.py            # all guides
    python tools/guide-videos/make_videos.py cursor     # one guide

The videos are illustrations built from the guide text, not recordings of the real apps; they
must be rebuilt when a guide changes (the build script checks the date).
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GUIDES = ROOT / "docs" / "guides"
OUT = GUIDES / "videos"
FONT, BOLD = "segoeui.ttf", "segoeuib.ttf"
W, H = 1280, 720
VOICE = "Microsoft Zira Desktop"
MAX_LINES = 4


def plain(s: str) -> str:
    s = s.replace("{{GATEWAY_URL}}", "your Captain address")
    s = re.sub(r"\{\{[^}]*\}\}", "your value", s)
    s = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", s)
    s = re.sub(r"[`*_]", "", s)
    s = s.replace("<", "").replace(">", "")
    return re.sub(r"\s+", " ", s).strip()


def short(line: str) -> str:
    """The first sentence, cut at a word: a slide is read in seconds."""
    first = re.split(r"(?<=[.!?:])\s", line, maxsplit=1)[0]
    if len(first) > 100:
        first = first[:100].rsplit(" ", 1)[0] + "…"
    return first


def sections(md: str) -> tuple[str, list[tuple[str, list[str]]]]:
    title, out, cur, fence = "", [], None, False
    for raw in md.splitlines():
        if raw.startswith("```"):
            fence = not fence
            continue
        if fence:
            continue  # commands are shown in the guide, not read aloud
        if raw.startswith("# "):
            title = plain(raw[2:])
        elif raw.startswith("## "):
            cur = (plain(raw[3:]), [])
            out.append(cur)
        elif cur is not None and raw.strip() and not raw.lstrip().startswith(("|", "---")):
            line = plain(re.sub(r"^\s*(\d+\.|[-*])\s+", "", raw))
            if line:
                cur[1].append(short(line))
        elif cur is None and raw.strip():
            out.append(("About this guide", [short(plain(raw))]))
            cur = out[-1]
    return title, [(h, ls) for h, ls in out if ls]


def slides(title: str, secs: list[tuple[str, list[str]]]) -> list[tuple[str, list[str], str]]:
    """(heading, lines on screen, words spoken)."""
    result = [(title, ["Install and test guide", "Stixis Captain"], f"{title}. Install and test guide.")]
    for head, lines in secs:
        if head.lower().startswith("if something goes wrong"):
            continue  # a table of fixes: read it in the guide
        for i in range(0, len(lines), MAX_LINES):
            part = lines[i : i + MAX_LINES]
            label = head if i == 0 else f"{head} (continued)"
            result.append((label, part, f"{head}. " + " ".join(part)))
    result.append(("Now try it", ["Follow the steps in the guide,", "then check Activity for the test request."],
                   "Now try it yourself. Follow the steps in the guide, then check Activity for your test request."))  # fmt: skip
    return result


def speak(text: str, wav: Path) -> float:
    ps = (
        "Add-Type -AssemblyName System.Speech; $s = New-Object System.Speech.Synthesis.SpeechSynthesizer;"
        f"$s.SelectVoice('{VOICE}'); $s.Rate = 0; $s.SetOutputToWaveFile('{wav}');"
        "$s.Speak([IO.File]::ReadAllText($env:CAPTAIN_SPEECH, [Text.Encoding]::UTF8)); $s.Dispose()"
    )
    txt = wav.with_suffix(".txt")
    txt.write_text(text, encoding="utf-8")
    import os

    subprocess.run(["powershell", "-NoProfile", "-Command", ps], check=True,
                   env={**os.environ, "CAPTAIN_SPEECH": str(txt)})  # fmt: skip
    with wave.open(str(wav)) as w:
        return w.getnframes() / w.getframerate()


def esc(p: Path) -> str:
    return p.name


def draw(work: Path, n: int, head: str, lines: list[str], total: int) -> Path:
    """One slide as a still image, made by ffmpeg's text drawing."""
    (work / f"h{n}.txt").write_bytes("\n".join(textwrap.wrap(head, 42)).encode())
    body = []
    for i, line in enumerate(lines, 1):
        wrapped = textwrap.wrap(line, 64) or [""]
        body += [(f"{i}.  " if len(lines) > 1 else "") + wrapped[0]] + ["      " + w for w in wrapped[1:]]
    (work / f"b{n}.txt").write_bytes("\n".join(body).encode())
    png = work / f"s{n}.png"
    head_lines = len(textwrap.wrap(head, 42))
    vf = (
        f"drawbox=x=0:y=0:w={W}:h=12:color=0x4C6EF5:t=fill,"
        f"drawtext=fontfile={BOLD}:textfile=h{n}.txt:expansion=none:fontcolor=white:fontsize=54:x=80:y=90:line_spacing=10,"
        f"drawtext=fontfile={FONT}:textfile=b{n}.txt:expansion=none:fontcolor=0xDDE3F5:fontsize=34:x=80:y={110 + head_lines * 66}:line_spacing=18,"
        f"drawtext=fontfile={FONT}:text='Stixis Captain':fontcolor=0x8892B0:fontsize=24:x=80:y={H - 60},"
        f"drawtext=fontfile={FONT}:text='{n} of {total}':fontcolor=0x8892B0:fontsize=24:x={W - 190}:y={H - 60}"
    )
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", f"color=c=0x141B34:s={W}x{H}:d=1",
                    "-vf", vf, "-frames:v", "1", png.name], check=True, cwd=work)  # fmt: skip
    return png


def build(guide: Path) -> Path:
    title, secs = sections(guide.read_text(encoding="utf-8"))
    deck = slides(title, secs)
    with tempfile.TemporaryDirectory() as t:
        work = Path(t)
        for f in (FONT, BOLD):
            shutil.copy(Path("C:/Windows/Fonts") / f, work / f)
        parts = []
        for n, (head, lines, said) in enumerate(deck, 1):
            wav = work / f"a{n}.wav"
            seconds = speak(said, wav) + 0.8
            png = draw(work, n, head, lines, len(deck))
            clip = work / f"c{n}.mp4"
            subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-loop", "1", "-framerate", "2", "-i", png.name,
                            "-i", wav.name, "-t", f"{seconds:.2f}", "-af", "apad", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                            "-tune", "stillimage", "-crf", "30", "-c:a", "aac", "-b:a", "64k", "-shortest", clip.name],
                           check=True, cwd=work)  # fmt: skip
            parts.append(clip.name)
        (work / "list.txt").write_text("".join(f"file '{p}'\n" for p in parts), encoding="utf-8")
        OUT.mkdir(exist_ok=True)
        target = OUT / f"{guide.stem}.mp4"
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", "list.txt",
                        "-c", "copy", "-movflags", "+faststart", str(target)], check=True, cwd=work)  # fmt: skip
    return target


if __name__ == "__main__":
    names = sys.argv[1:] or sorted(
        p.stem for p in GUIDES.glob("*.md") if p.name not in {"README.md", "stixis-super-admin.md", "org-admin-onboarding.md", "attribute-rules.md"}
    )
    for name in names:
        print(build(GUIDES / f"{name}.md"), flush=True)

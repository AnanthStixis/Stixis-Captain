"""Makes the thumbnail (poster) shown before each guide video is played.

Each one is a frame of the video, darkened and blurred, with the tool's name, what the video
covers and a play button on top.

    backend/.venv/Scripts/python.exe tools/guide-videos/posters.py
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))
from captain.api.adopters import CATALOG  # noqa: E402

VIDEOS = ROOT / "docs" / "guides" / "videos"


def seconds(video: Path) -> float:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(video)],
                         capture_output=True, text=True, check=True).stdout  # fmt: skip
    return float(out.strip())


def main() -> None:
    wanted = set(sys.argv[1:])
    for item in CATALOG:
        video = VIDEOS / f"{item.guide}.mp4"
        if not video.is_file() or (wanted and item.guide not in wanted):
            continue
        minutes = max(1, round(seconds(video) / 60))
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as t:
            work = Path(t)
            for f in ("segoeui.ttf", "segoeuib.ttf", "seguisym.ttf"):
                (work / f).write_bytes((Path("C:/Windows/Fonts") / f).read_bytes())
            (work / "name.txt").write_bytes(item.name.encode())
            (work / "sub.txt").write_bytes(f"Install and test guide  ·  about {minutes} min  ·  with voice-over".encode())
            vf = (
                "scale=1280:720,boxblur=14:3,eq=brightness=-0.3:saturation=0.6,"
                "drawbox=x=0:y=0:w=1280:h=720:color=0x141B34@0.78:t=fill,"
                "drawbox=x=0:y=0:w=1280:h=12:color=0x4C6EF5:t=fill,"
                "drawtext=fontfile=segoeuib.ttf:text='STIXIS CAPTAIN':fontcolor=0x9DB0FF:fontsize=26:x=80:y=84,"
                "drawtext=fontfile=segoeuib.ttf:textfile=name.txt:expansion=none:fontcolor=white:fontsize=64:x=80:y=140,"
                "drawtext=fontfile=segoeui.ttf:textfile=sub.txt:expansion=none:fontcolor=0xDDE3F5:fontsize=30:x=80:y=232,"
                "drawtext=fontfile=seguisym.ttf:text='\u25CF':fontcolor=0x4C6EF5:fontsize=260:x=(w-text_w)/2:y=262,"
                "drawtext=fontfile=seguisym.ttf:text='\u25B6':fontcolor=white:fontsize=96:x=(w-text_w)/2+8:y=348"
            )
            subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", "24", "-i", str(video), "-frames:v", "1", "-vf", vf,
                            "-q:v", "3", str(VIDEOS / f"{item.guide}.jpg")], check=True, cwd=work)  # fmt: skip
        print(VIDEOS / f"{item.guide}.jpg")


if __name__ == "__main__":
    main()

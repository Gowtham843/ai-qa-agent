"""Join per-scenario tab recordings from web_results.json into one captioned 1080p MP4.

Demo tooling only (not part of the package). Every caption is taken from the real report:
the scenario name and its deterministic PASS/FAIL status. Requires ffmpeg with libx264.

    python scripts/build_demo_video.py qa_output/web/web_results.json qa_output/demo.mp4
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

WIDTH, HEIGHT, FPS = 1920, 1080, 30
PAGE_WIDTH, PAGE_HEIGHT = 1600, 900  # the tab, framed between the caption bands
HOLD_SECONDS = 1.5  # keep each scenario's last frame on screen so captions can be read
FONT_CANDIDATES = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/TTF/DejaVuSans.ttf",
    "/Library/Fonts/Arial.ttf",
    "/System/Library/Fonts/Supplemental/Arial.ttf",
)
HEADER = "AI QA Agent - real Playwright run (browser tab only)"
MAX_CAPTION = 90
MAX_ERROR = 160


def caption_for(result: dict, number: int, total: int) -> str:
    status = "PASSED" if result.get("status") == "passed" else "FAILED"
    name = " ".join(str(result.get("name", "")).split())
    if len(name) > MAX_CAPTION:
        name = name[: MAX_CAPTION - 3] + "..."
    return f"Scenario {number}/{total}: {name}  -  {status}"


def error_line_for(result: dict) -> str | None:
    """The runner's own error for a failed scenario (already redacted by the executor)."""
    failure = result.get("failure") or {}
    error = " ".join(str(failure.get("error") or "").split())
    error = re.sub(r"https?://[^/\s]+", "", error)  # hosts add nothing on screen
    if result.get("status") == "passed" or not error:
        return None
    step = failure.get("step_index")
    prefix = f"Runner, step {step + 1}: " if isinstance(step, int) else "Runner: "
    text = prefix + error
    return text if len(text) <= MAX_ERROR else text[: MAX_ERROR - 3] + "..."


def segments(report: dict, report_dir: Path) -> list[tuple[Path, str, str | None]]:
    """(video file, caption, runner error or None) per recorded scenario, in run order."""
    results = report.get("results") or []
    recorded = [r for r in results if r.get("video_path")]
    items = []
    for number, result in enumerate(recorded, start=1):
        video = (report_dir / result["video_path"]).resolve()
        if video.is_file():
            items.append(
                (video, caption_for(result, number, len(recorded)), error_line_for(result))
            )
    return items


def segment_command(video: Path, header_file: Path, caption_file: Path, font: str,
                    output: Path, error_file: Path | None = None) -> list[str]:
    text = f"fontfile={font}:fontcolor=white"
    filters = [
        f"scale={PAGE_WIDTH}:{PAGE_HEIGHT}:force_original_aspect_ratio=decrease",
        f"pad={WIDTH}:{HEIGHT}:(ow-iw)/2:(oh-ih)/2:color=0x16181d",
        f"fps={FPS}",
        f"tpad=stop_mode=clone:stop_duration={HOLD_SECONDS}",
        f"drawtext={text}:textfile={header_file}:fontsize=36:x=(w-text_w)/2:y=44-text_h/2+4",
    ]
    if error_file is None:
        filters.append(f"drawtext={text}:textfile={caption_file}:fontsize=38:"
                       "x=(w-text_w)/2:y=h-46-text_h/2")
    else:
        filters += [
            f"drawtext={text}:textfile={caption_file}:fontsize=34:x=(w-text_w)/2:y=h-72-text_h/2",
            (f"drawtext=fontfile={font}:fontcolor=0xff8a80:textfile={error_file}:fontsize=22:"
             "x=(w-text_w)/2:y=h-26-text_h/2"),
        ]
    filters = ",".join(filters)
    return ["ffmpeg", "-y", "-loglevel", "error", "-i", str(video), "-vf", filters,
            "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
            "-pix_fmt", "yuv420p", str(output)]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("report", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args(argv)

    if shutil.which("ffmpeg") is None:
        print("error: ffmpeg is not installed", file=sys.stderr)
        return 2
    font = next((f for f in FONT_CANDIDATES if Path(f).is_file()), None)
    if font is None:
        print("error: no usable font found (install fonts-dejavu-core)", file=sys.stderr)
        return 2
    report = json.loads(args.report.read_text(encoding="utf-8"))
    items = segments(report, args.report.parent)
    if not items:
        print("error: no scenario videos in the report (run with --record-video)",
              file=sys.stderr)
        return 1

    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        header = work / "header.txt"
        header.write_text(HEADER, encoding="utf-8")
        parts = []
        for index, (video, caption, error) in enumerate(items):
            caption_file = work / f"caption{index}.txt"
            caption_file.write_text(caption, encoding="utf-8")
            error_file = None
            if error:
                error_file = work / f"error{index}.txt"
                error_file.write_text(error, encoding="utf-8")
            part = work / f"part{index}.mp4"
            command = segment_command(video, header, caption_file, font, part, error_file)
            subprocess.run(command, check=True)
            parts.append(part)
        listing = work / "parts.txt"
        listing.write_text("".join(f"file '{p}'\n" for p in parts), encoding="utf-8")
        args.output.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0",
                        "-i", str(listing), "-c", "copy", "-movflags", "+faststart",
                        str(args.output)], check=True)
    print(f"Wrote {args.output} ({len(items)} scenarios)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

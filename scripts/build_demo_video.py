"""Join per-scenario tab recordings from web_results.json into one captioned 1080p MP4.

Demo tooling only (not part of the package). Every caption is taken from the real report:
the scenario name and its deterministic PASS/FAIL status. Requires ffmpeg with libx264.

    python scripts/build_demo_video.py qa_output/web/web_results.json qa_output/demo.mp4

An intro card (what the tool is) and an outro card (the real result counts from the report)
are added so the video makes sense without narration; ``--no-cards`` leaves them out.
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
INTRO_SECONDS, OUTRO_SECONDS = 5.5, 7.5
WHITE, GREY, GREEN, AMBER = "white", "0xaab0bd", "0x81c784", "0xffcc80"
POINTER = "github.com/Gowtham843/ai-qa-agent"


def intro_lines(subject: str = "a demo shop") -> list[tuple[str, int, str]]:
    """(text, font size, colour) per line. Static facts about the tool, no run data."""
    return [
        ("AI QA Agent", 104, WHITE),
        ("Tests websites and APIs like a robot user", 54, WHITE),
        ("", 30, WHITE),
        ("Open source.  Real browser.  Tests are plain JSON.", 40, GREY),
        ("PASS or FAIL is decided by the test runner, not by AI.", 40, GREY),
        ("", 30, WHITE),
        (f"Next: a real run against {subject}, recorded from the browser tab.", 32, AMBER),
    ]


def outro_lines(report: dict) -> list[tuple[str, int, str]]:
    """Closing card built from the real counts in the report."""
    results = [r for r in report.get("results") or [] if r.get("video_path")]
    passed = sum(1 for r in results if r.get("status") == "passed")
    failed = [r for r in results if r.get("status") != "passed"]
    lines = [(f"Result of this run: {passed} of {len(results)} scenarios passed", 56,
              GREEN if not failed else WHITE)]
    if failed and any("intentional" in str(r.get("name", "")).lower() for r in failed):
        lines += [
            ("The red scenario was planned: the demo expects HTTP 201 and the API returns 200.",
             36, AMBER),
            ("This is what a real bug looks like: the exact call, the runner's error, a screenshot.",
             36, AMBER),
        ]
    elif failed:
        failure_note = "Each failure comes with the exact API call, the runner's error and a screenshot."
        lines.append((failure_note, 36, AMBER))
    lines += [
        ("", 30, WHITE),
        ("Optional AI only explains failures (your own key). It never changes PASS or FAIL.",
         34, GREY),
        ("", 30, WHITE),
        (POINTER, 46, WHITE),
    ]
    return lines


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


def card_command(lines: list[tuple[Path, int, str, int]], seconds: float, output: Path,
                 font: str) -> list[str]:
    """A solid card with centred text lines: (text file, size, colour, y centre) per line."""
    filters = [
        f"drawtext=fontfile={font}:textfile={path}:fontsize={size}:fontcolor={color}:"
        f"x=(w-text_w)/2:y={y}-text_h/2"
        for path, size, color, y in lines
    ]
    filters.append(f"fade=t=in:st=0:d=0.4,fade=t=out:st={seconds - 0.4}:d=0.4")
    return ["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i",
            f"color=c=0x16181d:s={WIDTH}x{HEIGHT}:r={FPS}:d={seconds}",
            "-vf", ",".join(filters), "-an", "-c:v", "libx264", "-preset", "veryfast",
            "-crf", "20", "-pix_fmt", "yuv420p", str(output)]


def render_card(lines: list[tuple[str, int, str]], seconds: float, work: Path, name: str,
                font: str) -> Path:
    total = sum(int(size * 1.7) for _, size, _ in lines)
    y = (HEIGHT - total) // 2
    placed = []
    for index, (text, size, color) in enumerate(lines):
        step = int(size * 1.7)
        if text:
            path = work / f"{name}{index}.txt"
            path.write_text(text, encoding="utf-8")
            placed.append((path, size, color, y + step // 2))
        y += step
    output = work / f"{name}.mp4"
    subprocess.run(card_command(placed, seconds, output, font), check=True)
    return output


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("report", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--subject", default="a demo shop",
                        help='what was tested, shown on the intro card (default "a demo shop")')
    parser.add_argument("--no-cards", action="store_true",
                        help="omit the intro and outro cards")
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
        if not args.no_cards:
            parts.append(render_card(intro_lines(args.subject), INTRO_SECONDS, work, "intro", font))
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
        if not args.no_cards:
            parts.append(render_card(outro_lines(report), OUTRO_SECONDS, work, "outro", font))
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

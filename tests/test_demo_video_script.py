"""scripts/build_demo_video.py: captions come from the real report; rendering is optional."""

import importlib.util
import json
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "build_demo_video.py"
spec = importlib.util.spec_from_file_location("build_demo_video", SCRIPT)
demo = importlib.util.module_from_spec(spec)
spec.loader.exec_module(demo)

FAILED = {
    "scenario_id": "scenario-02", "name": "Checkout   API", "status": "failed",
    "video_path": "videos/scenario-02.webm",
    "failure": {"step_index": 2, "action": "expect_api_call",
                "error": "no API call matched POST /checkout status 201; calls matching "
                         "method/path: #0 POST http://127.0.0.1:8000/checkout -> 200 in 5 ms"},
}
PASSED = {"scenario_id": "scenario-01", "name": "Home", "status": "passed",
          "video_path": "videos/scenario-01.webm", "failure": None}


def test_captions_use_name_and_deterministic_status():
    assert demo.caption_for(PASSED, 1, 2) == "Scenario 1/2: Home  -  PASSED"
    assert demo.caption_for(FAILED, 2, 2) == "Scenario 2/2: Checkout API  -  FAILED"
    long = dict(PASSED, name="x" * 200)
    assert len(demo.caption_for(long, 1, 1)) < 130


def test_error_line_is_the_runner_error_without_hosts():
    line = demo.error_line_for(FAILED)
    assert line.startswith("Runner, step 3: no API call matched POST /checkout status 201")
    assert "POST /checkout -> 200" in line and "127.0.0.1" not in line
    assert demo.error_line_for(PASSED) is None
    assert len(demo.error_line_for(dict(FAILED, failure={"step_index": 0,
               "error": "e" * 500}))) == demo.MAX_ERROR


def test_segments_skip_missing_videos_and_keep_run_order(tmp_path):
    (tmp_path / "videos").mkdir()
    (tmp_path / "videos" / "scenario-02.webm").write_bytes(b"x")
    report = {"results": [PASSED, FAILED, dict(PASSED, video_path=None)]}
    items = demo.segments(report, tmp_path)
    assert len(items) == 1
    video, caption, error = items[0]
    assert video.name == "scenario-02.webm" and caption.endswith("FAILED") and error


def test_segment_command_uses_text_files_not_inline_text(tmp_path):
    command = demo.segment_command(Path("in.webm"), tmp_path / "h.txt", tmp_path / "c.txt",
                                   "/f.ttf", Path("out.mp4"), tmp_path / "e.txt")
    filters = command[command.index("-vf") + 1]
    assert "textfile=" in filters and "text='" not in filters
    assert "scale=1600:900" in filters and "pad=1920:1080" in filters
    assert "tpad=stop_mode=clone" in filters
    assert command[-1] == "out.mp4" and "libx264" in command


def test_no_videos_in_report_is_an_error(tmp_path):
    report = tmp_path / "web_results.json"
    report.write_text(json.dumps({"results": [dict(PASSED, video_path=None)]}))
    if shutil.which("ffmpeg") is None:
        assert demo.main([str(report), str(tmp_path / "o.mp4")]) == 2
    else:
        assert demo.main([str(report), str(tmp_path / "o.mp4")]) in (1, 2)


def _has_x264() -> bool:
    if shutil.which("ffmpeg") is None:
        return False
    encoders = subprocess.run(["ffmpeg", "-hide_banner", "-encoders"], capture_output=True,
                              text=True, check=False).stdout
    return "libx264" in encoders


@pytest.mark.skipif(not _has_x264(), reason="ffmpeg with libx264 not installed")
def test_renders_a_1080p_mp4_from_real_recordings(tmp_path):
    font = next((f for f in demo.FONT_CANDIDATES if Path(f).is_file()), None)
    if font is None:
        pytest.skip("no font available")
    videos = tmp_path / "videos"
    videos.mkdir()
    for name in ("scenario-01", "scenario-02"):
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                        "color=white:s=960x540:d=1", "-c:v", "libvpx", str(videos / f"{name}.webm")],
                       check=True)
    report = tmp_path / "web_results.json"
    report.write_text(json.dumps({"results": [PASSED, FAILED]}))
    out = tmp_path / "demo.mp4"
    assert demo.main([str(report), str(out)]) == 0
    probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries",
                            "stream=width,height,codec_name", "-of", "csv=p=0", str(out)],
                           capture_output=True, text=True, check=True).stdout.strip()
    assert probe == "h264,1920,1080"


# -- intro / outro cards --------------------------------------------------------------------


def test_intro_card_has_only_static_facts_and_fits_the_frame():
    lines = demo.intro_lines()
    text = " ".join(t for t, _, _ in lines)
    assert "AI QA Agent" in text and "decided by the test runner, not by AI" in text
    assert all(len(t) * size * 0.62 < demo.WIDTH * 0.95 for t, size, _ in lines if t)


def test_outro_counts_come_from_the_report_not_from_constants():
    report = {"results": [PASSED, dict(PASSED, status="passed"),
                          dict(FAILED, name="Intentional failure: expects 201")]}
    text = " ".join(t for t, _, _ in demo.outro_lines(report))
    assert "2 of 3 scenarios passed" in text and "was planned" in text
    assert demo.POINTER in text


def test_outro_does_not_call_a_real_failure_planned():
    report = {"results": [PASSED, dict(FAILED, name="Checkout broke")]}
    text = " ".join(t for t, _, _ in demo.outro_lines(report))
    assert "1 of 2 scenarios passed" in text and "planned" not in text
    assert "exact API call" in text


def test_outro_for_an_all_green_run_makes_no_failure_claims():
    text = " ".join(t for t, _, _ in demo.outro_lines({"results": [PASSED]}))
    assert "1 of 1 scenarios passed" in text and "planned" not in text and "red scenario" not in text


def test_card_command_uses_text_files_and_fades():
    command = demo.card_command([(Path("a.txt"), 50, "white", 400)], 5.5, Path("o.mp4"), "/f.ttf")
    filters = command[command.index("-vf") + 1]
    assert "textfile=a.txt" in filters and "fade=t=in" in filters and "fade=t=out:st=5.1" in filters
    assert "color=c=0x16181d:s=1920x1080" in " ".join(command)


@pytest.mark.skipif(not _has_x264(), reason="ffmpeg with libx264 not installed")
def test_cards_add_intro_and_outro_and_no_cards_removes_them(tmp_path):
    videos = tmp_path / "videos"
    videos.mkdir()
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=white:s=960x540:d=1",
                    "-c:v", "libvpx", str(videos / "scenario-01.webm")], check=True)
    report = tmp_path / "web_results.json"
    report.write_text(json.dumps({"results": [PASSED]}))

    def duration(path):
        return float(subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
             str(path)], capture_output=True, text=True, check=True).stdout)

    with_cards, plain = tmp_path / "cards.mp4", tmp_path / "plain.mp4"
    assert demo.main([str(report), str(with_cards)]) == 0
    assert demo.main([str(report), str(plain), "--no-cards"]) == 0
    extra = duration(with_cards) - duration(plain)
    assert abs(extra - (demo.INTRO_SECONDS + demo.OUTRO_SECONDS)) < 0.5


def test_intro_names_what_was_tested():
    default = " ".join(text for text, _, _ in demo.intro_lines())
    site = " ".join(text for text, _, _ in demo.intro_lines("trulymade.in, a live website"))
    assert "a demo shop" in default and "trulymade.in, a live website" in site
    assert "demo shop" not in site

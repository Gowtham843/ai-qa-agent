import json

import pytest

from ai_qa_agent.web_cli import main

pytestmark = pytest.mark.usefixtures("browser_available")


def test_cli_runs_offline_plan_and_writes_results(live_server, tmp_path, capsys):
    out = tmp_path / "web"
    exit_code = main([
        "--url", f"{live_server}/",
        "--allow-localhost",
        "--expect-title", "Sample Shop",
        "--expect-text", "Keyboard",
        "--selector", "[data-testid=product-list]",
        "--output-dir", str(out),
    ])
    assert exit_code == 0, capsys.readouterr().out
    payload = json.loads((out / "web_results.json").read_text())
    assert payload["scenarios_executed"] == payload["scenarios_passed"] == 4
    assert payload["allowed_origins"] == [live_server]


def test_cli_reports_failure_with_exit_code_1(live_server, tmp_path):
    exit_code = main([
        "--url", f"{live_server}/",
        "--allow-localhost",
        "--selector", "#not-on-page",
        "--action-timeout-ms", "300",
        "--output-dir", str(tmp_path / "web"),
    ])
    assert exit_code == 1
    assert list((tmp_path / "web" / "screenshots").glob("*.png"))


def test_cli_json_report_structure_and_screenshot_references(live_server, tmp_path):
    out = tmp_path / "web"
    exit_code = main([
        "--url", f"{live_server}/",
        "--allow-localhost",
        "--selector", "#not-on-page",
        "--action-timeout-ms", "300",
        "--output-dir", str(out),
    ])
    assert exit_code == 1
    report = json.loads((out / "web_results.json").read_text())

    assert report["schema_version"] == "1.1"
    assert report["report_type"] == "web_qa"
    assert len(report["run_id"]) == 32
    assert report["status"] == "failed"
    assert report["duration_ms"] > 0
    assert report["summary"]["steps_failed"] == 1
    # Day 1 keys are still present with the same meaning.
    assert report["scenarios_planned"] == report["scenarios_executed"] == 3
    assert report["scenarios_passed"] == 2
    assert report["planning_source"] == "offline"

    failed = [s for s in report["results"] if s["status"] == "failed"]
    assert len(failed) == 1
    scenario = failed[0]
    assert scenario["scenario_id"] == "scenario-03"
    failure = scenario["failure"]
    assert failure["action"] == "expect_visible"
    relative = failure["screenshot_path"]
    assert relative.startswith("screenshots/") and relative.endswith(".png")
    assert (out / relative).is_file()
    failed_step = scenario["steps"][failure["step_index"]]
    assert failed_step["screenshot_path"] == relative
    assert scenario["screenshot_path"] == relative
    for passed in (s for s in report["results"] if s["status"] == "passed"):
        assert passed["failure"] is None
        assert all(step["screenshot_path"] is None for step in passed["steps"])


def test_cli_rejects_invalid_url(tmp_path, capsys):
    assert main(["--url", "file:///etc/passwd", "--output-dir", str(tmp_path)]) == 2
    assert "error" in capsys.readouterr().err

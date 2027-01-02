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

    assert report["schema_version"] == "1.3"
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


# -- optional AI failure explanations (--explain-failures) ---------------------------------


class _DigestEchoClient:
    """Fake provider that cites the first evidence ID of the digest it receives."""

    api_key = "test-key-not-real"  # pragma: allowlist secret

    def __init__(self):
        self.calls = 0

    async def chat(self, messages, max_tokens=2500):
        self.calls += 1
        digest = json.loads(messages[1]["content"].split("\n", 1)[1])
        scenario = digest["failed_scenarios"][0]
        first_id = scenario["evidence"][0]["id"]
        return json.dumps({
            "scenarios": [{
                "scenario_id": scenario["scenario_id"],
                "confirmed_facts": [{"statement": "The visibility check failed.",
                                     "evidence": [first_id]}],
                "possible_causes": [],
                "next_steps": [{"suggestion": "Check the selector against the page.",
                                "evidence": [first_id]}],
                "insufficient_evidence": True,
            }],
        })


def _failing_run(live_server, out, *extra):
    return main([
        "--url", f"{live_server}/", "--allow-localhost", "--selector", "#not-on-page",
        "--action-timeout-ms", "300", "--output-dir", str(out), *extra,
    ])


def test_explain_failures_without_key_keeps_results_and_exit_code(
    live_server, tmp_path, monkeypatch, capsys
):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    out = tmp_path / "web"
    assert _failing_run(live_server, out, "--explain-failures") == 1
    report = json.loads((out / "web_results.json").read_text())
    assert report["status"] == "failed" and report["scenarios_passed"] == 2
    explanation = (out / "failure_explanation.md").read_text()
    assert "AI explanation unavailable" in explanation
    assert "OPENROUTER\\_API\\_KEY is not set" in explanation
    assert report["run_id"] in explanation
    assert "AI explanation unavailable" in capsys.readouterr().out


def test_explain_failures_with_provider_writes_markdown_and_leaves_json_unchanged(
    live_server, tmp_path, monkeypatch
):
    from ai_qa_agent import failure_explainer

    client = _DigestEchoClient()
    monkeypatch.setattr(failure_explainer, "_make_client", lambda timeout: client)
    out = tmp_path / "web"
    assert _failing_run(live_server, out, "--explain-failures") == 1
    assert client.calls == 1
    explanation = (out / "failure_explanation.md").read_text()
    assert "The visibility check failed. (evidence: scenario-03/failure = step 2" in explanation
    assert "**Where (runner):** step 2 (expect\\_visible)" in explanation
    assert "Insufficient evidence to suggest a cause." in explanation
    report_text = (out / "web_results.json").read_text()
    assert "explanation" not in report_text and "visibility check failed" not in report_text


def test_explain_failures_provider_error_does_not_break_the_run(
    live_server, tmp_path, monkeypatch
):
    from ai_qa_agent import failure_explainer
    from ai_qa_agent.provider import ProviderError

    class Failing(_DigestEchoClient):
        async def chat(self, messages, max_tokens=2500):
            raise ProviderError("HTTP 500 from provider")

    monkeypatch.setattr(failure_explainer, "_make_client", lambda timeout: Failing())
    out = tmp_path / "web"
    assert _failing_run(live_server, out, "--explain-failures") == 1
    assert "provider error" in (out / "failure_explanation.md").read_text()
    assert json.loads((out / "web_results.json").read_text())["status"] == "failed"


def test_no_explanation_without_the_flag(live_server, tmp_path, monkeypatch):
    from ai_qa_agent import failure_explainer

    def must_not_be_called(timeout):
        raise AssertionError("AI client created without --explain-failures")

    monkeypatch.setattr(failure_explainer, "_make_client", must_not_be_called)
    out = tmp_path / "web"
    assert _failing_run(live_server, out) == 1
    assert not (out / "failure_explanation.md").exists()


def test_explanation_write_error_does_not_change_exit_code(live_server, tmp_path, monkeypatch):
    from ai_qa_agent import failure_explainer

    def broken_write(outcome, output_dir):
        raise OSError("disk full")

    monkeypatch.setattr(failure_explainer, "write_explanation", broken_write)
    out = tmp_path / "web"
    assert _failing_run(live_server, out, "--explain-failures") == 1
    assert (out / "web_results.json").exists()


def test_cli_record_video_puts_relative_video_paths_in_the_report(live_server, tmp_path):
    out = tmp_path / "web"
    exit_code = main([
        "--url", f"{live_server}/", "--allow-localhost", "--output-dir", str(out),
        "--record-video", str(out / "videos"), "--slow-mo-ms", "20",
    ])
    assert exit_code == 0
    report = json.loads((out / "web_results.json").read_text())
    paths = [s["video_path"] for s in report["results"]]
    assert paths == ["videos/scenario-01.webm", "videos/scenario-02.webm"]
    assert all((out / p).is_file() for p in paths)

from datetime import UTC, datetime
from pathlib import Path

from ai_qa_agent.models import (
    ApiRequestOutcome,
    ApiRequestRecord,
    WebAction,
    WebScenarioResult,
    WebStepResult,
    WebStepStatus,
)
from ai_qa_agent.web_report import (
    WEB_REPORT_SCHEMA_VERSION,
    build_web_report,
    relative_path,
    write_web_report,
)


def _api(scenario_id, outcome, status=None, failure=None, blocked=False):
    return ApiRequestRecord(
        scenario_id=scenario_id, sequence=0, method="GET", endpoint="http://h/x",
        resource_type="fetch", outcome=outcome, status=status, duration_ms=5,
        failure=failure, blocked_by_policy=blocked, timestamp="2027-01-01T00:00:00.000Z",
    )


def _results(tmp_path: Path):
    shot = tmp_path / "screenshots" / "02-broken-step2.png"
    passed = WebScenarioResult(
        scenario_id="scenario-01",
        name="works",
        steps=[WebStepResult(index=0, action=WebAction.GOTO, status=WebStepStatus.PASSED)],
        api_requests=[
            _api("scenario-01", ApiRequestOutcome.HTTP_RESPONSE, status=200),
            _api("scenario-01", ApiRequestOutcome.HTTP_RESPONSE, status=500),
        ],
    )
    failed = WebScenarioResult(
        scenario_id="scenario-02",
        name="broken",
        steps=[
            WebStepResult(index=0, action=WebAction.GOTO, status=WebStepStatus.PASSED),
            WebStepResult(index=1, action=WebAction.CLICK, status=WebStepStatus.FAILED,
                          error="element not found", screenshot_path=str(shot)),
            WebStepResult(index=2, action=WebAction.EXPECT_VISIBLE,
                          status=WebStepStatus.NOT_EXECUTED),
        ],
        screenshot_path=str(shot),
        api_requests=[
            _api("scenario-02", ApiRequestOutcome.NETWORK_FAILURE, failure="net::ERR_FAILED"),
            _api("scenario-02", ApiRequestOutcome.NETWORK_FAILURE,
                 failure="net::ERR_BLOCKED_BY_CLIENT", blocked=True),
            _api("scenario-02", ApiRequestOutcome.INCOMPLETE),
        ],
        api_requests_dropped=4,
    )
    return [passed, failed]


def _build(tmp_path, results, **kwargs):
    return build_web_report(
        results,
        planning_source="offline",
        allowed_origins=["http://127.0.0.1:8000"],
        scenarios_planned=len(results),
        duration_ms=1234,
        report_dir=tmp_path,
        **kwargs,
    )


def test_report_structure_and_summary(tmp_path):
    report = _build(tmp_path, _results(tmp_path), run_id="run-1",
                    generated_at=datetime(2027, 1, 1, 12, 0, tzinfo=UTC))
    assert report.schema_version == WEB_REPORT_SCHEMA_VERSION
    assert report.run_id == "run-1"
    assert report.generated_at == "2027-01-01T12:00:00Z"
    assert report.status == "failed"
    assert report.duration_ms == 1234
    assert (report.scenarios_executed, report.scenarios_passed) == (2, 1)
    s = report.summary
    assert (s.steps_total, s.steps_passed, s.steps_failed, s.steps_not_executed) == (4, 2, 1, 1)
    assert s.api_requests_total == 5
    assert s.api_http_error_responses == 1  # the 500, counted as a response
    assert s.api_network_failures == 2
    assert s.api_blocked_by_policy == 1
    assert s.api_incomplete == 1
    assert s.api_requests_dropped == 4


def test_scenario_entries_have_status_failure_and_relative_screenshots(tmp_path):
    report = _build(tmp_path, _results(tmp_path))
    ok, broken = report.results
    assert ok["status"] == "passed" and ok["failure"] is None
    assert ok["scenario_id"] == "scenario-01"
    assert broken["status"] == "failed"
    assert broken["screenshot_path"] == "screenshots/02-broken-step2.png"
    assert broken["steps"][1]["screenshot_path"] == "screenshots/02-broken-step2.png"
    assert broken["failure"] == {
        "step_index": 1,
        "action": "click",
        "error": "element not found",
        "screenshot_path": "screenshots/02-broken-step2.png",
    }
    assert all(r["scenario_id"] == "scenario-02" for r in broken["api_requests"])


def test_all_passed_gives_passed_status_and_random_run_ids(tmp_path):
    passed_only = _results(tmp_path)[:1]
    first = _build(tmp_path, passed_only)
    second = _build(tmp_path, passed_only)
    assert first.status == "passed"
    assert first.run_id != second.run_id and len(first.run_id) == 32


def test_empty_results_are_not_a_pass(tmp_path):
    assert _build(tmp_path, []).status == "failed"


def test_relative_path_outside_base_is_kept(tmp_path):
    outside = tmp_path.parent / "elsewhere.png"
    assert relative_path(str(outside), tmp_path) == str(outside)
    assert relative_path(None, tmp_path) is None


def test_write_report_round_trips(tmp_path):
    report = _build(tmp_path, _results(tmp_path))
    path = write_web_report(report, tmp_path / "out")
    assert path.name == "web_results.json"
    assert path.read_text().startswith("{")

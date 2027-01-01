"""Passive API monitoring against real Chromium and the local test app."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from ai_qa_agent.models import ApiRequestOutcome, WebScenario
from ai_qa_agent.web_executor import WebRunConfig, run_web_scenarios
from ai_qa_agent.web_report import build_web_report

pytestmark = pytest.mark.usefixtures("browser_available")

SECRETS = [
    "secret-token-123",
    "sekrit-bearer-value",
    "supersecret-cookie-value",
    "hunter2",
    "eyJhbGciOiJIUzI1NiJ9",
    "Authorization",
    "Cookie",
]


def _config(live_server, tmp_path, extra_origins=()):
    return WebRunConfig(
        allowed_origins=[live_server, *extra_origins],
        allow_localhost=True,
        action_timeout_ms=5_000,
        screenshot_dir=tmp_path / "shots",
    )


def _api_page_scenario(live_server, closed_port):
    return WebScenario.model_validate({
        "name": "api page",
        "steps": [
            {"action": "goto", "url": f"{live_server}/test/api-page?closed={closed_port}"},
            {"action": "expect_text", "selector": "#done", "text": "API calls finished"},
        ],
    })


@pytest.fixture()
def api_run(live_server, tmp_path, closed_port):
    config = _config(live_server, tmp_path, extra_origins=[f"http://127.0.0.1:{closed_port}"])
    [result] = run_web_scenarios([_api_page_scenario(live_server, closed_port)], config)
    assert result.passed, result.model_dump()
    # Key same-origin records (plus the refused call) by path; the blocked call shares a
    # path with /test/api/ok on another origin, so it is checked separately.
    blocked_origin = live_server.replace("127.0.0.1", "localhost")
    by_path = {}
    for record in result.api_requests:
        if record.endpoint.startswith(blocked_origin):
            continue
        path = record.endpoint.split("://", 1)[1].split("/", 1)[1].split("?")[0]
        assert path not in by_path, f"duplicate path {path}"
        by_path[path] = record
    return result, by_path


def test_successful_api_response_is_captured(api_run, live_server):
    result, by_path = api_run
    record = by_path["test/api/ok"]
    assert record.outcome == ApiRequestOutcome.HTTP_RESPONSE
    assert record.status == 200
    assert record.method == "GET"
    assert record.resource_type == "fetch"
    assert record.scenario_id == result.scenario_id == "scenario-01"
    assert record.endpoint == f"{live_server}/test/api/ok?token=[REDACTED]&page=[REDACTED]"
    assert record.timestamp.endswith("Z")


def test_http_500_is_recorded_as_a_response(api_run):
    _, by_path = api_run
    record = by_path["test/api/error"]
    assert record.outcome == ApiRequestOutcome.HTTP_RESPONSE
    assert record.status == 500
    assert record.failure is None
    assert record.resource_type == "xhr"


def test_request_duration_is_measured(api_run):
    _, by_path = api_run
    slow = by_path["test/api/slow"]
    assert slow.method == "POST"
    assert slow.status == 200
    assert slow.duration_ms >= 400  # the endpoint sleeps 0.4 s
    assert by_path["test/api/ok"].duration_ms < slow.duration_ms


def test_connection_refused_is_a_network_failure(api_run):
    _, by_path = api_run
    record = by_path["refused"]
    assert record.outcome == ApiRequestOutcome.NETWORK_FAILURE
    assert record.status is None
    assert "ERR_CONNECTION_REFUSED" in record.failure
    assert record.blocked_by_policy is False


def test_request_blocked_by_policy_is_flagged_and_still_blocked(api_run, live_server):
    result, _ = api_run
    other = live_server.replace("127.0.0.1", "localhost")
    [blocked] = [r for r in result.api_requests if r.endpoint.startswith(other)]
    assert blocked.outcome == ApiRequestOutcome.NETWORK_FAILURE
    assert blocked.blocked_by_policy is True
    assert any(entry.startswith(f"{other}/test/api/ok") for entry in result.blocked_requests)


def test_secret_path_segment_is_redacted(api_run):
    _, by_path = api_run
    assert "test/api/item/[REDACTED]" in by_path


def test_no_sensitive_values_reach_the_report(api_run, tmp_path):
    result, _ = api_run
    report = build_web_report(
        [result], planning_source="offline", allowed_origins=["x"], scenarios_planned=1,
        duration_ms=1, report_dir=tmp_path,
    )
    text = json.dumps(report.model_dump(mode="json"))
    leaked = [secret for secret in SECRETS if secret in text]
    assert leaked == []
    assert all(not r.endpoint.endswith(".css") for r in result.api_requests)
    assert len(result.api_requests) == 6  # document and other non-API requests excluded


def test_multiple_scenarios_do_not_mix_api_events(live_server, tmp_path):
    scenarios = [
        WebScenario.model_validate({
            "name": f"isolation {name}",
            "steps": [
                {"action": "goto", "url": f"{live_server}/test/isolation/{name}"},
                {"action": "expect_text", "text": f"done {name}"},
            ],
        })
        for name in ("a", "b", "a")
    ]
    results = run_web_scenarios(scenarios, _config(live_server, tmp_path))
    assert [r.scenario_id for r in results] == ["scenario-01", "scenario-02", "scenario-03"]
    for result, name in zip(results, ("a", "b", "a"), strict=True):
        assert result.passed, result.model_dump()
        assert [r.endpoint for r in result.api_requests] == [f"{live_server}/test/api/only-{name}"]
        assert {r.scenario_id for r in result.api_requests} == {result.scenario_id}


def test_monitoring_does_not_change_pass_fail(live_server, tmp_path, closed_port):
    """A page whose API calls return 500 or fail still passes if its steps pass."""
    config = _config(live_server, tmp_path, extra_origins=[f"http://127.0.0.1:{closed_port}"])
    [result] = run_web_scenarios([_api_page_scenario(live_server, closed_port)], config)
    assert result.passed
    assert any(r.status == 500 for r in result.api_requests)
    assert not Path(tmp_path / "shots").exists() or not any((tmp_path / "shots").iterdir())

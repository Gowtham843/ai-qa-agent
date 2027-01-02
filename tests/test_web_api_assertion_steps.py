"""expect_api_call / expect_no_failed_api_calls against real headless Chromium."""

from __future__ import annotations

import json

import pytest

from ai_qa_agent.models import WebScenario, WebStepStatus
from ai_qa_agent.web_cli import main as web_cli_main
from ai_qa_agent.web_executor import WebRunConfig, run_web_scenarios

pytestmark = pytest.mark.usefixtures("browser_available")


def _config(live_server, tmp_path, *extra_origins, action_timeout_ms=1_500):
    return WebRunConfig(
        allowed_origins=[live_server, *extra_origins],
        allow_localhost=True,
        action_timeout_ms=action_timeout_ms,
        screenshot_dir=tmp_path / "shots",
    )


def _scenario(name, *steps):
    return WebScenario.model_validate({"name": name, "steps": list(steps)})


def _run(config, *scenarios):
    return run_web_scenarios(list(scenarios), config)


def _demo(live_server, button, *checks):
    return _scenario(
        f"demo {button}",
        {"action": "goto", "url": f"{live_server}/shop/api-demo"},
        {"action": "click", "selector": f"#{button}"},
        *checks,
    )


# -- expect_api_call ---------------------------------------------------------------------


def test_expected_calls_pass_with_redacted_evidence(live_server, tmp_path):
    results = _run(
        _config(live_server, tmp_path),
        _demo(live_server, "load-product",
              {"action": "expect_api_call", "method": "GET", "path": "/products/*",
               "status": 200, "max_duration_ms": 5000},
              {"action": "expect_text", "selector": "#api-result", "text": "Product: Keyboard"}),
        _demo(live_server, "buy",
              {"action": "expect_api_call", "method": "POST", "path": "/checkout",
               "status_class": "2xx"},
              {"action": "expect_text", "selector": "#api-result", "text": "Order accepted"},
              {"action": "expect_no_failed_api_calls"}),
        _demo(live_server, "buy-out-of-stock",
              {"action": "expect_api_call", "method": "POST", "path": "/checkout",
               "status": 409},
              {"action": "expect_text", "selector": "#api-result", "text": "Order rejected (409)"},
              {"action": "expect_no_failed_api_calls"}),
    )
    assert [r.passed for r in results] == [True, True, True], [r.model_dump() for r in results]
    evidence = results[0].steps[2].evidence
    assert evidence.startswith("matched #0 GET ") and "/products/1 -> 200 in " in evidence
    assert results[1].steps[2].evidence.endswith(("ms",)) and "POST" in results[1].steps[2].evidence
    assert results[2].steps[4].evidence == (
        "1 API calls in this scenario, none failed (status >= 500)"
    )
    # Non-API steps carry no evidence.
    assert results[0].steps[1].evidence is None


def test_wrong_status_fails_and_lists_the_candidate(live_server, tmp_path):
    [result] = _run(
        _config(live_server, tmp_path),
        _demo(live_server, "buy", {"action": "expect_api_call", "path": "/checkout",
                                   "status": 201}),
    )
    step = result.steps[2]
    assert step.status == WebStepStatus.FAILED
    assert "no API call matched any method /checkout status 201" in step.error
    assert "calls matching method/path: #0 POST " in step.error and "-> 200" in step.error
    assert result.screenshot_path is not None


def test_missing_call_times_out(live_server, tmp_path):
    [result] = _run(
        _config(live_server, tmp_path, action_timeout_ms=400),
        _scenario("no call",
                  {"action": "goto", "url": f"{live_server}/shop/api-demo"},
                  {"action": "expect_api_call", "path": "/checkout"}),
    )
    assert "within 400 ms (since last_action); calls in window (last_action): none" in (
        result.steps[1].error
    )


def test_late_call_from_an_earlier_action_is_not_attributed_to_a_later_one(
    live_server, tmp_path
):
    """#slow (0.4 s) is clicked first and finishes after #fast's action has started."""
    timing = f"{live_server}/test/api-timing"
    last_action, scenario_window = _run(
        _config(live_server, tmp_path),
        _scenario("late call, last_action",
                  {"action": "goto", "url": timing},
                  {"action": "click", "selector": "#slow"},
                  {"action": "click", "selector": "#fast"},
                  {"action": "expect_api_call", "path": "/test/api/ok", "status": 200},
                  {"action": "expect_api_call", "path": "/test/api/slow"}),
        _scenario("late call, whole scenario",
                  {"action": "goto", "url": timing},
                  {"action": "click", "selector": "#slow"},
                  {"action": "click", "selector": "#fast"},
                  {"action": "expect_api_call", "path": "/test/api/slow", "since": "scenario",
                   "method": "POST", "status": 200}),
    )
    statuses = [s.status for s in last_action.steps]
    assert statuses[3] == WebStepStatus.PASSED
    assert statuses[4] == WebStepStatus.FAILED
    # The slow call did complete during the wait, but it started before the last action.
    assert "no API call matched any method /test/api/slow" in last_action.steps[4].error
    assert scenario_window.passed, scenario_window.model_dump()
    assert "POST" in scenario_window.steps[3].evidence


def test_network_failure_never_satisfies_an_expected_call(live_server, tmp_path, closed_port):
    [result] = _run(
        _config(live_server, tmp_path, f"http://127.0.0.1:{closed_port}"),
        _scenario("refused",
                  {"action": "goto", "url": f"{live_server}/test/api-page?closed={closed_port}"},
                  {"action": "expect_text", "selector": "#done", "text": "API calls finished"},
                  {"action": "expect_api_call", "path": "/refused", "since": "scenario"}),
    )
    error = result.steps[2].error
    assert "network failure (net::ERR_CONNECTION_REFUSED)" in error


def test_redacted_path_segment_is_matched_with_a_wildcard(live_server, tmp_path):
    [result] = _run(
        _config(live_server, tmp_path),
        _scenario("redacted segment",
                  {"action": "goto", "url": f"{live_server}/test/api-page"},
                  {"action": "expect_text", "selector": "#done", "text": "API calls finished"},
                  {"action": "expect_api_call", "path": "/test/api/item/*", "since": "scenario",
                   "status": 200}),
    )
    assert result.passed, result.model_dump()
    assert "/test/api/item/[REDACTED]" in result.steps[2].evidence
    assert "eyJhbGciOiJIUzI1NiJ9" not in result.model_dump_json()  # pragma: allowlist secret


# -- expect_no_failed_api_calls -------------------------------------------------------------


def test_http_errors_network_failures_and_policy_blocks_are_reported(
    live_server, tmp_path, closed_port
):
    page = f"{live_server}/test/api-page?closed={closed_port}"
    wait = {"action": "expect_text", "selector": "#done", "text": "API calls finished"}
    strict, ignore_blocked = _run(
        _config(live_server, tmp_path, f"http://127.0.0.1:{closed_port}"),
        _scenario("strict", {"action": "goto", "url": page}, wait,
                  {"action": "expect_no_failed_api_calls"}),
        _scenario("ignore blocked", {"action": "goto", "url": page}, wait,
                  {"action": "expect_no_failed_api_calls", "ignore_blocked": True}),
    )
    error = strict.steps[2].error
    assert "3 failed (status >= 500 or no response)" in error
    assert "/test/api/error -> 500" in error
    assert "ERR_CONNECTION_REFUSED" in error
    assert "blocked by policy" in error
    assert "2 failed" in ignore_blocked.steps[2].error
    assert "blocked by policy" not in ignore_blocked.steps[2].error
    # The SSRF guard still blocked the disallowed call; assertions only read the records.
    assert any("(blocked" in entry or "not in the allowed-origin list" in entry
               for entry in strict.blocked_requests)


def test_min_status_threshold(live_server, tmp_path):
    default, strict_4xx = _run(
        _config(live_server, tmp_path),
        _demo(live_server, "buy-out-of-stock",
              {"action": "expect_text", "selector": "#api-result", "text": "409"},
              {"action": "expect_no_failed_api_calls"}),
        _demo(live_server, "buy-out-of-stock",
              {"action": "expect_text", "selector": "#api-result", "text": "409"},
              {"action": "expect_no_failed_api_calls", "min_status": 400}),
    )
    assert default.passed
    assert not strict_4xx.passed
    assert "1 failed (status >= 400 or no response)" in strict_4xx.steps[3].error


def test_in_flight_calls_are_awaited_then_reported(live_server, tmp_path):
    [result] = _run(
        _config(live_server, tmp_path, action_timeout_ms=500),
        _scenario("hanging call",
                  {"action": "goto", "url": f"{live_server}/test/api-timing"},
                  {"action": "click", "selector": "#hang"},
                  {"action": "expect_no_failed_api_calls"}),
    )
    error = result.steps[2].error
    assert "1 still in flight after 500 ms" in error and "/test/api/hang" in error


def test_slow_call_finishing_within_the_timeout_is_awaited_and_passes(live_server, tmp_path):
    [result] = _run(
        _config(live_server, tmp_path, action_timeout_ms=3_000),
        _scenario("settles",
                  {"action": "goto", "url": f"{live_server}/test/api-timing"},
                  {"action": "click", "selector": "#slow"},
                  {"action": "expect_no_failed_api_calls"}),
    )
    assert result.passed, result.model_dump()
    assert result.steps[2].evidence.startswith("1 API calls in this scenario, none failed")


def test_call_started_by_a_timer_shortly_after_the_action_is_still_checked(
    live_server, tmp_path
):
    """The page starts a failing call 200 ms after the click; the quiet window waits for it."""
    [result] = _run(
        _config(live_server, tmp_path, action_timeout_ms=3_000),
        _scenario("delayed failure",
                  {"action": "goto", "url": f"{live_server}/test/api-timing"},
                  {"action": "click", "selector": "#delayed-fail"},
                  {"action": "expect_no_failed_api_calls"}),
    )
    assert not result.passed
    assert "/test/api/error -> 500" in result.steps[2].error


def test_long_endpoints_are_truncated_in_evidence(live_server, tmp_path):
    [result] = _run(
        _config(live_server, tmp_path),
        _scenario("long endpoint",
                  {"action": "goto", "url": f"{live_server}/test/api-timing"},
                  {"action": "click", "selector": "#long"},
                  {"action": "expect_api_call", "path": "/test/api/ok", "status": 200}),
    )
    assert result.passed, result.model_dump()
    evidence = result.steps[2].evidence
    assert len(evidence) <= 500 and evidence.endswith("...")
    assert evidence.startswith("matched #0 GET ")


def test_scenarios_do_not_share_api_calls(live_server, tmp_path):
    first, second = _run(
        _config(live_server, tmp_path, action_timeout_ms=400),
        _demo(live_server, "buy", {"action": "expect_api_call", "path": "/checkout"}),
        _scenario("fresh scenario",
                  {"action": "goto", "url": f"{live_server}/shop/api-demo"},
                  {"action": "expect_api_call", "path": "/checkout", "since": "scenario"}),
    )
    assert first.passed
    assert not second.passed and "calls in window (scenario): none" in second.steps[1].error


# -- report ---------------------------------------------------------------------------------


def test_cli_report_includes_evidence_and_no_sensitive_values(live_server, tmp_path):
    scenarios = tmp_path / "scenarios.json"
    scenarios.write_text(json.dumps([
        {"name": "demo buy", "steps": [
            {"action": "goto", "url": f"{live_server}/shop/api-demo"},
            {"action": "click", "selector": "#buy"},
            {"action": "expect_api_call", "method": "POST", "path": "/checkout",
             "status_class": "2xx"},
            {"action": "expect_no_failed_api_calls"},
        ]},
        {"name": "secrets page", "steps": [
            {"action": "goto", "url": f"{live_server}/test/api-page"},
            {"action": "expect_text", "selector": "#done", "text": "API calls finished"},
            {"action": "expect_api_call", "path": "/test/api/ok", "since": "scenario"},
        ]},
    ]))
    out = tmp_path / "web"
    exit_code = web_cli_main([
        "--url", f"{live_server}/shop/api-demo", "--allow-localhost",
        "--scenarios", str(scenarios), "--output-dir", str(out),
    ])
    assert exit_code == 0
    text = (out / "web_results.json").read_text()
    report = json.loads(text)
    assert report["schema_version"] == "1.3"
    demo = next(s for s in report["results"] if s["name"] == "demo buy")
    assert demo["steps"][2]["evidence"].startswith("matched #0 POST ")
    assert all("evidence" in step for s in report["results"] for step in s["steps"])
    for secret in ("secret-token-123", "sekrit-bearer-value", "supersecret-cookie-value",
                   "hunter2", "Authorization", "Cookie"):
        assert secret not in text

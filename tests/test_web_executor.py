"""Browser tests: real headless Chromium against the sample app on a local port."""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from ai_qa_agent import web_executor
from ai_qa_agent.models import WebScenario, WebStepStatus
from ai_qa_agent.web_executor import WebRunConfig, run_web_scenarios
from ai_qa_agent.web_offline_planner import create_web_offline_plan

pytestmark = pytest.mark.usefixtures("browser_available")

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


def _config(live_server: str, tmp_path: Path, **overrides) -> WebRunConfig:
    values = {
        "allowed_origins": [live_server],
        "allow_localhost": True,
        "navigation_timeout_ms": 5_000,
        "action_timeout_ms": 1_500,
        "scenario_timeout_ms": 20_000,
        "screenshot_dir": tmp_path / "shots",
    }
    values.update(overrides)
    return WebRunConfig(**values)


def _scenario(name: str, *steps: dict) -> WebScenario:
    return WebScenario.model_validate({"name": name, "steps": list(steps)})


def _run_one(scenario: WebScenario, config: WebRunConfig):
    [result] = run_web_scenarios([scenario], config)
    return result


def test_successful_navigation_and_checks(live_server, tmp_path):
    result = _run_one(
        _scenario(
            "home page",
            {"action": "goto", "url": f"{live_server}/"},
            {"action": "expect_status", "status": 200},
            {"action": "expect_text", "selector": "title", "text": "Sample Shop"},
            {"action": "expect_text", "text": "Welcome to the demo store."},
            {"action": "expect_visible", "selector": "[data-testid=product-list]"},
        ),
        _config(live_server, tmp_path),
    )
    assert result.passed, result.model_dump()
    assert [s.status for s in result.steps] == [WebStepStatus.PASSED] * 5
    assert result.final_url == f"{live_server}/"
    assert result.blocked_requests == []
    assert result.screenshot_path is None


def test_checkout_form_flow_with_fill_and_click(live_server, tmp_path):
    result = _run_one(
        _scenario(
            "checkout",
            {"action": "goto", "url": f"{live_server}/shop/products/1"},
            {"action": "fill", "selector": "#quantity", "value": "2"},
            {"action": "click", "selector": "#checkout-button"},
            {"action": "expect_status", "status": 200},
            {"action": "expect_text", "selector": "[data-testid=order-total]", "text": "$99.98"},
        ),
        _config(live_server, tmp_path),
    )
    assert result.passed, result.model_dump()
    assert result.final_url == f"{live_server}/shop/checkout"


def test_status_check_fails_on_unexpected_status(live_server, tmp_path):
    result = _run_one(
        _scenario(
            "missing product",
            {"action": "goto", "url": f"{live_server}/shop/products/999"},
            {"action": "expect_status", "status": 200},
        ),
        _config(live_server, tmp_path),
    )
    assert not result.passed
    assert "expected document status 200, got 404" in result.steps[1].error


def test_missing_element_fails_with_screenshot_and_skips_later_steps(live_server, tmp_path):
    result = _run_one(
        _scenario(
            "missing element",
            {"action": "goto", "url": f"{live_server}/"},
            {"action": "click", "selector": "#does-not-exist"},
            {"action": "expect_visible", "selector": "body"},
        ),
        _config(live_server, tmp_path, action_timeout_ms=500),
    )
    assert not result.passed
    statuses = [s.status for s in result.steps]
    assert statuses == [WebStepStatus.PASSED, WebStepStatus.FAILED, WebStepStatus.NOT_EXECUTED]
    assert "Timeout" in result.steps[1].error or "timeout" in result.steps[1].error
    shot = Path(result.screenshot_path)
    assert shot.is_file() and shot.parent == tmp_path / "shots"
    assert shot.read_bytes().startswith(PNG_MAGIC)
    assert result.steps[1].screenshot_path == str(shot)


def test_missing_text_fails(live_server, tmp_path):
    result = _run_one(
        _scenario(
            "missing text",
            {"action": "goto", "url": f"{live_server}/"},
            {"action": "expect_text", "text": "This text is not on the page"},
        ),
        _config(live_server, tmp_path, action_timeout_ms=500),
    )
    assert not result.passed
    assert result.steps[1].status == WebStepStatus.FAILED


def test_invalid_actions_never_reach_the_browser(live_server, tmp_path):
    bad = {
        "name": "bad action",
        "steps": [
            {"action": "goto", "url": f"{live_server}/"},
            {"action": "evaluate", "selector": "document.cookie"},
        ],
    }
    with pytest.raises(ValidationError):
        run_web_scenarios([bad], _config(live_server, tmp_path))


def test_disallowed_origin_is_blocked_before_any_request(live_server, tmp_path):
    other = live_server.replace("127.0.0.1", "localhost")
    result = _run_one(
        _scenario("other origin", {"action": "goto", "url": f"{other}/"}),
        _config(live_server, tmp_path),
    )
    assert not result.passed
    assert "navigation blocked before request" in result.steps[0].error
    assert "not in the allowed-origin list" in result.steps[0].error


def test_loopback_is_blocked_without_opt_in(live_server, tmp_path):
    result = _run_one(
        _scenario("no localhost", {"action": "goto", "url": f"{live_server}/"}),
        _config(live_server, tmp_path, allow_localhost=False),
    )
    assert not result.passed
    assert "loopback" in result.steps[0].error


@pytest.mark.parametrize("path", ["/test/redirect-other-origin", "/test/redirect-chain"])
def test_redirect_to_disallowed_origin_is_blocked(live_server, tmp_path, path):
    result = _run_one(
        _scenario("redirect", {"action": "goto", "url": f"{live_server}{path}"}),
        _config(live_server, tmp_path),
    )
    assert not result.passed
    assert "ERR_BLOCKED_BY_CLIENT" in result.steps[0].error
    other = live_server.replace("127.0.0.1", "localhost")
    assert any(entry.startswith(f"{other}/") and "redirect blocked" in entry
               for entry in result.blocked_requests), result.blocked_requests
    assert not (result.final_url or "").startswith(other)


def test_redirect_to_metadata_endpoint_is_blocked(live_server, tmp_path):
    result = _run_one(
        _scenario("metadata", {"action": "goto", "url": f"{live_server}/test/redirect-metadata"}),
        _config(live_server, tmp_path),
    )
    assert not result.passed
    assert any("169.254.169.254" in entry for entry in result.blocked_requests)


def test_same_origin_redirect_is_allowed(live_server, tmp_path):
    result = _run_one(
        _scenario(
            "same origin redirect",
            {"action": "goto", "url": f"{live_server}/test/redirect-same-origin"},
            {"action": "expect_status", "status": 200},
            {"action": "expect_text", "selector": "h1", "text": "Keyboard"},
        ),
        _config(live_server, tmp_path),
    )
    assert result.passed, result.model_dump()
    assert result.final_url == f"{live_server}/shop/products/1"


def test_navigation_timeout(live_server, tmp_path):
    result = _run_one(
        _scenario("slow", {"action": "goto", "url": f"{live_server}/test/slow"}),
        _config(live_server, tmp_path, navigation_timeout_ms=700),
    )
    assert not result.passed
    assert "Timeout 700ms exceeded" in result.steps[0].error


def test_scenario_timeout_caps_total_time(live_server, tmp_path):
    result = _run_one(
        _scenario(
            "scenario budget",
            {"action": "goto", "url": f"{live_server}/test/slow"},
            {"action": "expect_visible", "selector": "body"},
        ),
        _config(live_server, tmp_path, navigation_timeout_ms=10_000, scenario_timeout_ms=1_000),
    )
    assert not result.passed
    assert "scenario timeout of 1000 ms exceeded" in result.steps[0].error
    assert result.steps[1].status == WebStepStatus.NOT_EXECUTED
    assert result.steps[0].duration_ms < 2_500


def test_console_errors_are_recorded(live_server, tmp_path):
    result = _run_one(
        _scenario("console", {"action": "goto", "url": f"{live_server}/test/console-error"}),
        _config(live_server, tmp_path),
    )
    assert result.passed  # console errors are evidence, not failures
    assert "demo console error" in result.console_errors


def test_scenarios_are_isolated_and_all_run(live_server, tmp_path):
    scenarios = [
        _scenario("fails", {"action": "goto", "url": f"{live_server}/"},
                  {"action": "click", "selector": "#nope"}),
        _scenario("passes", {"action": "goto", "url": f"{live_server}/"}),
    ]
    results = run_web_scenarios(scenarios, _config(live_server, tmp_path, action_timeout_ms=300))
    assert [r.passed for r in results] == [False, True]


def test_browser_is_closed_after_unexpected_error(live_server, tmp_path, monkeypatch):
    launched = []
    real_launch = web_executor._launch_browser

    def tracking_launch(playwright, config):
        browser = real_launch(playwright, config)
        launched.append(browser)
        return browser

    def broken_step(*args, **kwargs):
        raise RuntimeError("executor bug")

    monkeypatch.setattr(web_executor, "_launch_browser", tracking_launch)
    monkeypatch.setattr(web_executor, "_execute_step", broken_step)

    with pytest.raises(RuntimeError, match="executor bug"):
        run_web_scenarios(
            [_scenario("boom", {"action": "goto", "url": f"{live_server}/"})],
            _config(live_server, tmp_path),
        )
    [browser] = launched
    assert not browser.is_connected()


def test_offline_plan_passes_against_demo_app(live_server, tmp_path):
    plan = create_web_offline_plan(
        f"{live_server}/",
        expected_title="Sample Shop",
        expected_texts=["Welcome to the demo store.", "Keyboard"],
        important_selectors=["[data-testid=product-list]", "[data-testid=home-link]"],
    )
    results = run_web_scenarios(plan, _config(live_server, tmp_path))
    assert len(results) == 4
    assert all(r.passed for r in results), [r.model_dump() for r in results if not r.passed]
    assert not (tmp_path / "shots").exists() or not any((tmp_path / "shots").iterdir())


# -- scroll (real browser; the test page's own script reports the scroll position) ---------


def test_scroll_in_all_directions(live_server, tmp_path):
    status = "#status"
    result = _run_one(
        _scenario(
            "scroll page",
            {"action": "goto", "url": f"{live_server}/test/scroll"},
            {"action": "expect_text", "selector": status, "text": "v=top h=left"},
            {"action": "scroll", "direction": "down", "amount": 800},
            {"action": "expect_text", "selector": status, "text": "v=down"},
            {"action": "scroll", "direction": "up", "amount": 5000},
            {"action": "expect_text", "selector": status, "text": "v=top"},
            {"action": "scroll", "direction": "right", "amount": 800},
            {"action": "expect_text", "selector": status, "text": "h=right"},
            {"action": "scroll", "direction": "left", "amount": 5000},
            {"action": "expect_text", "selector": status, "text": "h=left"},
        ),
        _config(live_server, tmp_path),
    )
    assert result.passed, result.model_dump()


def test_scroll_inside_an_element(live_server, tmp_path):
    result = _run_one(
        _scenario(
            "scroll element",
            {"action": "goto", "url": f"{live_server}/test/scroll"},
            {"action": "scroll", "direction": "down", "amount": 300, "selector": "#box"},
            {"action": "expect_text", "selector": "#box-status", "text": "box=down"},
            {"action": "expect_text", "selector": "#status", "text": "v=top"},
        ),
        _config(live_server, tmp_path),
    )
    assert result.passed, result.model_dump()


def test_scroll_on_missing_element_fails_with_screenshot(live_server, tmp_path):
    result = _run_one(
        _scenario(
            "scroll missing",
            {"action": "goto", "url": f"{live_server}/test/scroll"},
            {"action": "scroll", "direction": "down", "amount": 100, "selector": "#nope"},
        ),
        _config(live_server, tmp_path, action_timeout_ms=400),
    )
    assert not result.passed
    assert result.steps[1].status == WebStepStatus.FAILED
    assert Path(result.screenshot_path).is_file()


def test_blocked_urls_and_errors_are_redacted(live_server, tmp_path):
    other = live_server.replace("127.0.0.1", "localhost")
    result = _run_one(
        _scenario(
            "redacted errors",
            {
                "action": "goto",
                "url": f"{live_server}/test/redirect-other-origin?token=SECRET-IN-URL",
            },
        ),
        _config(live_server, tmp_path),
    )
    assert not result.passed
    error = result.steps[0].error
    assert "ERR_BLOCKED_BY_CLIENT" in error
    assert "token=[REDACTED]" in error  # Playwright's message quotes the URL; it is redacted
    assert "SECRET-IN-URL" not in result.model_dump_json()
    assert any(entry.startswith(f"{other}/") for entry in result.blocked_requests)


# -- optional tab recording (demo aid) ------------------------------------------------------


def test_video_recording_is_off_by_default(live_server, tmp_path):
    config = _config(live_server, tmp_path)
    assert config.video_dir is None and config.slow_mo_ms == 0
    result = _run_one(
        _scenario("no video", {"action": "goto", "url": f"{live_server}/"}), config
    )
    assert result.video_path is None


def test_each_scenario_records_a_tab_video(live_server, tmp_path):
    videos = tmp_path / "videos"
    results = run_web_scenarios(
        [
            _scenario("first", {"action": "goto", "url": f"{live_server}/"}),
            _scenario("second", {"action": "goto", "url": f"{live_server}/shop/products/1"},
                      {"action": "click", "selector": "#nope"}),
        ],
        _config(live_server, tmp_path, video_dir=videos, slow_mo_ms=50, action_timeout_ms=300),
    )
    assert [Path(r.video_path).name for r in results] == ["scenario-01.webm", "scenario-02.webm"]
    for result in results:
        data = Path(result.video_path).read_bytes()
        assert len(data) > 1000 and data[:4] == b"\x1a\x45\xdf\xa3"  # WebM/Matroska header
    assert sorted(p.name for p in videos.iterdir()) == ["scenario-01.webm", "scenario-02.webm"]
    assert not results[1].passed  # recording does not change results


@pytest.mark.parametrize("slow_mo", [-1, 2001])
def test_slow_mo_is_bounded(live_server, tmp_path, slow_mo):
    with pytest.raises(ValidationError):
        _config(live_server, tmp_path, slow_mo_ms=slow_mo)

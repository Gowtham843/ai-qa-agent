"""Run validated web scenarios in headless Chromium with Playwright.

Only the declarative actions in ``WebAction`` are interpreted. Scenario data is never
evaluated as Python, JavaScript or shell. The page's own JavaScript does run, as in any
browser.

Network guard (best effort, not a security sandbox):

1. ``context.route`` checks every request made in the browser context against
   ``NetworkPolicy`` (allowed origins, no metadata or private addresses).
2. Playwright routes do not see redirect hops, so each page also gets a CDP ``Fetch``
   session that pauses every request, redirect hops included, and checks it the same way.
3. After each step, the page URL is checked again.

API monitoring (``web_network_monitor``) only listens to events and never changes requests.
API assertions (``web_api_assertions``) only read those recorded, redacted records.

Playwright is an optional dependency: install it with ``pip install -e ".[web]"`` and
``python -m playwright install chromium``.
"""

from __future__ import annotations

import contextlib
import re
import secrets
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .models import (
    MAX_WEB_ERROR_LENGTH,
    MAX_WEB_EVIDENCE_LENGTH,
    WEB_PAGE_ACTIONS,
    ApiCallWindow,
    ScrollDirection,
    WebAction,
    WebScenario,
    WebScenarioResult,
    WebStep,
    WebStepResult,
    WebStepStatus,
)
from .web_api_assertions import (
    DEFAULT_MIN_FAILED_STATUS,
    describe_call,
    describe_expectation,
    failed_calls,
    find_matching_call,
    in_flight,
    list_calls,
    started_in_window,
)
from .web_network_monitor import (
    MAX_API_RECORDS_PER_SCENARIO,
    ApiMonitor,
    redact_url,
    redact_urls_in_text,
)
from .web_policy import NetworkPolicy, normalize_origin

MAX_SCENARIOS_PER_RUN = 50
MAX_CONSOLE_ERRORS = 50
MAX_BLOCKED_REQUESTS = 50
MAX_LOG_ENTRY_LENGTH = 300
SCREENSHOT_TIMEOUT_MS = 5_000
# Tab recordings: a small 16:9 viewport recorded at the same size, so page text stays large
# when the demo script scales it up into a 1080p video. (Playwright draws a higher pixel
# density page at CSS size in a corner of the frame, so device_scale_factor is not used.)
VIDEO_SIZE = {"width": 960, "height": 540}
API_POLL_INTERVAL_MS = 50
# expect_no_failed_api_calls waits until no call is in flight and none has started for this
# long, so calls that the last action triggered have time to be reported.
# In a fill step, "{unique}" becomes a token that is unique per scenario and per run
# (e.g. "3fa9c1d2-02"), so test data created on the application does not collide.
UNIQUE_PLACEHOLDER = "{unique}"
API_QUIET_WINDOW_MS = 300
# After each goto/click/fill/scroll, wait until no new API call has started for this long
# (at most ACTION_SETTLE_MAX_MS) so the calls an action triggers start inside its own
# window and are not attributed to the next action.
ACTION_SETTLE_QUIET_MS = 100
ACTION_SETTLE_MAX_MS = 1_000

_NON_EMPTY = re.compile(r"\S")


class WebRunConfig(BaseModel):
    """Limits and network policy for one run. Headless mode is not configurable."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    allowed_origins: list[str] = Field(min_length=1, max_length=20)
    allow_localhost: bool = False
    navigation_timeout_ms: int = Field(default=15_000, ge=500, le=120_000)
    action_timeout_ms: int = Field(default=5_000, ge=100, le=60_000)
    scenario_timeout_ms: int = Field(default=60_000, ge=1_000, le=600_000)
    screenshot_dir: Path | None = Path("qa_output") / "web" / "screenshots"
    chromium_sandbox: bool = False
    # Optional demo aids, off by default. ``video_dir`` records one video per scenario of the
    # browser tab only (Playwright page video); ``slow_mo_ms`` slows every browser operation
    # so recordings are easy to follow.
    video_dir: Path | None = None
    slow_mo_ms: int = Field(default=0, ge=0, le=2_000)

    @field_validator("allowed_origins")
    @classmethod
    def _normalize_origins(cls, origins: list[str]) -> list[str]:
        normalized: list[str] = []
        for origin in origins:
            value = normalize_origin(origin, allow_path=False)
            if value not in normalized:
                normalized.append(value)
        return normalized


class WebExecutorUnavailable(RuntimeError):
    """Playwright or its Chromium build is not installed."""


class _StepFailure(Exception):
    """A step did not meet its expectation (not a bug in the executor)."""


def _load_playwright() -> Any:
    try:
        from playwright import sync_api
    except ImportError as exc:  # pragma: no cover - depends on the environment
        raise WebExecutorUnavailable(
            "Playwright is not installed. Run: pip install -e \".[web]\" "
            "&& python -m playwright install chromium"
        ) from exc
    return sync_api


def _launch_browser(playwright: Any, config: WebRunConfig) -> Any:
    """Launch headless Chromium. Kept separate so tests can observe the browser object."""
    return playwright.chromium.launch(
        headless=True, chromium_sandbox=config.chromium_sandbox, slow_mo=config.slow_mo_ms
    )


def run_web_scenarios(
    scenarios: Sequence[WebScenario | dict[str, Any]],
    config: WebRunConfig,
) -> list[WebScenarioResult]:
    """Run scenarios in order, each in a fresh browser context, and return the evidence."""
    validated = [WebScenario.model_validate(s) for s in scenarios]
    if not validated:
        raise ValueError("at least one scenario is required")
    if len(validated) > MAX_SCENARIOS_PER_RUN:
        raise ValueError(f"at most {MAX_SCENARIOS_PER_RUN} scenarios per run")

    policy = NetworkPolicy(config.allowed_origins, allow_localhost=config.allow_localhost)
    sync_api = _load_playwright()
    if config.screenshot_dir is not None:
        config.screenshot_dir.mkdir(parents=True, exist_ok=True)
    if config.video_dir is not None:
        config.video_dir.mkdir(parents=True, exist_ok=True)

    results: list[WebScenarioResult] = []
    run_token = secrets.token_hex(4)  # makes {unique} test data differ between runs
    with sync_api.sync_playwright() as playwright:
        try:
            browser = _launch_browser(playwright, config)
        except sync_api.Error as exc:
            raise WebExecutorUnavailable(
                f"Could not launch Chromium ({_short_error(exc)}). "
                "Run: python -m playwright install chromium"
            ) from exc
        try:
            for index, scenario in enumerate(validated):
                results.append(
                    _run_scenario(sync_api, browser, scenario, index, config, policy, run_token)
                )
        finally:
            _safe_close(browser)
    return results


def _run_scenario(
    sync_api: Any,
    browser: Any,
    scenario: WebScenario,
    index: int,
    config: WebRunConfig,
    policy: NetworkPolicy,
    run_token: str,
) -> WebScenarioResult:
    started = time.monotonic()
    deadline = started + config.scenario_timeout_ms / 1000
    scenario_id = scenario_id_for(index)
    monitor = ApiMonitor(
        scenario_id, capture_bodies=any(step.json_path is not None for step in scenario.steps)
    )
    api_requests = []
    console_errors: list[str] = []
    blocked: list[str] = []
    state: dict[str, Any] = {
        "status": None,
        "monitor": monitor,
        "action_started_ms": 0.0,
        "unique": f"{run_token}-{index + 1:02d}",
    }
    step_results: list[WebStepResult] = []
    screenshot_path: str | None = None
    final_url: str | None = None
    video_path: str | None = None
    page = None

    context_options: dict[str, Any] = {"accept_downloads": False, "service_workers": "block"}
    if config.video_dir is not None:
        context_options.update(
            viewport=VIDEO_SIZE,
            record_video_dir=str(config.video_dir),
            record_video_size=VIDEO_SIZE,
        )
    context = browser.new_context(**context_options)
    try:
        context.set_default_navigation_timeout(config.navigation_timeout_ms)
        context.set_default_timeout(config.action_timeout_ms)
        monitor.attach(context)
        _install_network_guard(context, policy, blocked)
        context.on(
            "page",
            lambda new_page: _attach_redirect_guard(context, new_page, policy, blocked),
        )

        page = context.new_page()
        _attach_redirect_guard(context, page, policy, blocked)
        page.on("console", lambda msg: _record_console(msg, console_errors))
        page.on("pageerror", lambda err: _append_capped(console_errors, f"pageerror: {err}"))
        page.on("response", lambda response: _record_document_status(page, response, state))

        failed = False
        for step_index, step in enumerate(scenario.steps):
            if failed:
                step_results.append(_not_executed(step_index, step))
                continue
            step_started = time.monotonic()
            remaining_ms = int((deadline - step_started) * 1000)
            error: str | None = None
            evidence: str | None = None
            if step.action in WEB_PAGE_ACTIONS:
                # Window start for ``since: last_action``, taken before the action runs:
                # calls the browser started from this moment on belong to this action.
                state["action_started_ms"] = time.time() * 1000
            if remaining_ms <= 0:
                error = f"scenario timeout of {config.scenario_timeout_ms} ms exceeded"
            else:
                try:
                    evidence = _execute_step(
                        sync_api, page, step, config, policy, state, remaining_ms
                    )
                    if step.action in WEB_PAGE_ACTIONS:
                        _settle_after_action(sync_api, page, monitor, deadline)
                except (_StepFailure, AssertionError, sync_api.Error) as exc:
                    error = _short_error(exc)
                    if time.monotonic() >= deadline:
                        limit = config.scenario_timeout_ms
                        error = f"scenario timeout of {limit} ms exceeded: {error}"
            duration_ms = int((time.monotonic() - step_started) * 1000)
            step_shot: str | None = None
            if error is not None:
                failed = True
                step_shot = _capture_screenshot(page, config, index, scenario, step_index)
                screenshot_path = step_shot
            step_results.append(
                WebStepResult(
                    index=step_index,
                    action=step.action,
                    description=step.description,
                    status=WebStepStatus.FAILED if error else WebStepStatus.PASSED,
                    error=error,
                    duration_ms=duration_ms,
                    screenshot_path=step_shot,
                    evidence=(
                        _truncate(evidence, MAX_WEB_EVIDENCE_LENGTH)
                        if evidence is not None and error is None
                        else None
                    ),
                )
            )
        final_url = redact_urls_in_text(page.url)
    finally:
        # Snapshot before closing: requests still open now are reported as incomplete,
        # rather than as failures caused by our own shutdown.
        api_requests = monitor.records()
        _safe_close(context)
        if config.video_dir is not None and page is not None:
            video_path = _save_video(page, config.video_dir, scenario_id)

    return WebScenarioResult(
        scenario_id=scenario_id,
        name=scenario.name,
        steps=step_results,
        console_errors=console_errors,
        blocked_requests=blocked,
        final_url=final_url,
        screenshot_path=screenshot_path,
        video_path=video_path,
        duration_ms=int((time.monotonic() - started) * 1000),
        api_requests=api_requests,
        api_requests_dropped=monitor.dropped,
    )


def _save_video(page: Any, video_dir: Path, scenario_id: str) -> str | None:
    """Move the finished tab recording to ``<video_dir>/<scenario_id>.webm``."""
    destination = video_dir / f"{scenario_id}.webm"
    try:
        video = page.video
        if video is None:
            return None
        video.save_as(str(destination))
        video.delete()  # remove Playwright's randomly named copy
    except Exception:  # noqa: BLE001 - a missing video must not hide the test results
        return str(destination) if destination.is_file() else None
    return str(destination)


def scenario_id_for(index: int) -> str:
    """Stable, position-based scenario ID used to tie API records to their scenario."""
    return f"scenario-{index + 1:02d}"


def _scroll_delta(direction: ScrollDirection, amount: int) -> tuple[int, int]:
    return {
        ScrollDirection.UP: (0, -amount),
        ScrollDirection.DOWN: (0, amount),
        ScrollDirection.LEFT: (-amount, 0),
        ScrollDirection.RIGHT: (amount, 0),
    }[direction]


def _execute_step(
    sync_api: Any,
    page: Any,
    step: WebStep,
    config: WebRunConfig,
    policy: NetworkPolicy,
    state: dict[str, Any],
    remaining_ms: int,
) -> str | None:
    """Run one step. Returns evidence text for API assertions, else None."""
    action_timeout = max(1, min(config.action_timeout_ms, remaining_ms))
    expect = sync_api.expect
    evidence: str | None = None

    if step.action == WebAction.GOTO:
        assert step.url is not None
        reason = policy.check(step.url)
        if reason is not None:
            raise _StepFailure(f"navigation blocked before request: {reason}")
        state["status"] = None
        page.goto(
            step.url,
            wait_until="load",
            timeout=max(1, min(config.navigation_timeout_ms, remaining_ms)),
        )
    elif step.action == WebAction.CLICK:
        page.locator(step.selector).click(timeout=action_timeout)
    elif step.action == WebAction.FILL:
        value = (step.value or "").replace(UNIQUE_PLACEHOLDER, state["unique"])
        page.locator(step.selector).fill(value, timeout=action_timeout)
    elif step.action == WebAction.EXPECT_TEXT:
        selector = step.selector or "body"
        if selector.strip().lower() == "title":
            # <title> has no rendered text, so check the document title instead.
            expected = (
                re.compile(re.escape(step.text)) if step.text is not None else _NON_EMPTY
            )
            expect(page).to_have_title(expected, timeout=action_timeout)
        else:
            locator = page.locator(selector).first
            if step.text is not None:
                expect(locator).to_contain_text(step.text, timeout=action_timeout)
            else:
                expect(locator).to_have_text(_NON_EMPTY, timeout=action_timeout)
    elif step.action == WebAction.EXPECT_VISIBLE:
        expect(page.locator(step.selector).first).to_be_visible(timeout=action_timeout)
    elif step.action == WebAction.SCROLL:
        assert step.direction is not None and step.amount is not None
        # Native mouse-wheel input: no JavaScript is evaluated. The wheel event goes to the
        # element under the pointer, so point at the target element or the viewport centre.
        if step.selector is not None:
            page.locator(step.selector).hover(timeout=action_timeout)
        else:
            viewport = page.viewport_size or {"width": 1280, "height": 720}
            page.mouse.move(viewport["width"] / 2, viewport["height"] / 2)
        delta_x, delta_y = _scroll_delta(step.direction, step.amount)
        page.mouse.wheel(delta_x, delta_y)
    elif step.action == WebAction.EXPECT_API_CALL:
        evidence = _expect_api_call(page, step, state, action_timeout)
    elif step.action == WebAction.EXPECT_NO_FAILED_API_CALLS:
        evidence = _expect_no_failed_api_calls(page, step, state, action_timeout)
    elif step.action == WebAction.EXPECT_STATUS:
        actual = state["status"]
        if actual is None:
            raise _StepFailure("no document response has been recorded for this page")
        if actual != step.status:
            raise _StepFailure(f"expected document status {step.status}, got {actual}")
    else:  # pragma: no cover - WebStep validation makes this unreachable
        raise _StepFailure(f"unsupported action: {step.action}")

    current = page.url
    if current and current != "about:blank":
        reason = policy.check(current)
        if reason is not None:
            raise _StepFailure(f"page ended on a disallowed URL ({redact_url(current)}): {reason}")
    return evidence


def _settle_after_action(sync_api: Any, page: Any, monitor: ApiMonitor, deadline: float) -> None:
    """Let calls triggered by the action that just ran start before the next window opens."""
    started = time.monotonic()
    settle_deadline = min(deadline, started + ACTION_SETTLE_MAX_MS / 1000)
    with contextlib.suppress(sync_api.Error):
        while True:
            last_start = max(started, monitor.last_request_monotonic or started)
            if (time.monotonic() - last_start) * 1000 >= ACTION_SETTLE_QUIET_MS:
                return
            if not _poll(page, settle_deadline):
                return


def _poll(page: Any, deadline: float) -> bool:
    """Let Playwright deliver events for a short while. False once the deadline has passed."""
    remaining_ms = int((deadline - time.monotonic()) * 1000)
    if remaining_ms <= 0:
        return False
    page.wait_for_timeout(min(API_POLL_INTERVAL_MS, remaining_ms))
    return True


def _expect_api_call(page: Any, step: WebStep, state: dict[str, Any], timeout_ms: int) -> str:
    monitor: ApiMonitor = state["monitor"]
    window = step.since or ApiCallWindow.LAST_ACTION
    since_ms = state["action_started_ms"] if window == ApiCallWindow.LAST_ACTION else None
    deadline = time.monotonic() + timeout_ms / 1000
    while True:
        records = monitor.records()
        match = find_matching_call(records, step, since_ms)
        if match.record is not None:
            note = f"; json {step.json_path} ok" if step.json_path is not None else ""
            return f"matched {describe_call(match.record)}{note}"
        if not _poll(page, deadline):
            break
    window_calls = [r for r in records if started_in_window(r, since_ms)]
    seen = match.candidates or tuple(window_calls)
    label = "matching method/path" if match.candidates else f"in window ({window.value})"
    message = (
        f"no API call matched {describe_expectation(step)} within {timeout_ms} ms "
        f"(since {window.value}); calls {label}: {list_calls(seen)}"
    )
    if match.body_problem:
        message += f"; body check failed on call {match.body_problem}"
    if monitor.dropped:
        message += f"; {monitor.dropped} API calls were not recorded (limit reached)"
    raise _StepFailure(message)


def _expect_no_failed_api_calls(
    page: Any, step: WebStep, state: dict[str, Any], timeout_ms: int
) -> str:
    monitor: ApiMonitor = state["monitor"]
    started = time.monotonic()
    deadline = started + timeout_ms / 1000
    # Settle first: wait until no call is in flight and none has started for a short quiet
    # window (bounded by the timeout). Calls that start after that are not seen, which is
    # why this step belongs at the end of a scenario, after the UI assertions.
    while True:
        records = monitor.records()
        last_start = max(started, monitor.last_request_monotonic or started)
        quiet = (time.monotonic() - last_start) * 1000 >= API_QUIET_WINDOW_MS
        if (quiet and not in_flight(records)) or not _poll(page, deadline):
            break
    min_status = step.min_status or DEFAULT_MIN_FAILED_STATUS
    failed = failed_calls(records, min_status=min_status, ignore_blocked=bool(step.ignore_blocked))
    pending = in_flight(records)
    problems = []
    if failed:
        problems.append(f"{len(failed)} failed (status >= {min_status} or no response): "
                        f"{list_calls(failed)}")
    if pending:
        problems.append(f"{len(pending)} still in flight after {timeout_ms} ms: "
                        f"{list_calls(pending)}")
    if monitor.dropped:
        problems.append(f"{monitor.dropped} calls not recorded (limit "
                        f"{MAX_API_RECORDS_PER_SCENARIO}), so the check cannot be completed")
    if problems:
        raise _StepFailure("API calls failed in this scenario: " + "; ".join(problems))
    return f"{len(records)} API calls in this scenario, none failed (status >= {min_status})"


def _install_network_guard(context: Any, policy: NetworkPolicy, blocked: list[str]) -> None:
    def handle_route(route: Any) -> None:
        url = route.request.url
        reason = policy.check(url)
        if reason is None:
            route.continue_()
        else:
            _append_capped(blocked, f"{redact_url(url)} ({reason})", MAX_BLOCKED_REQUESTS)
            route.abort("blockedbyclient")

    context.route("**/*", handle_route)

    route_web_socket = getattr(context, "route_web_socket", None)
    if route_web_socket is not None:

        def handle_web_socket(ws: Any) -> None:
            http_url = re.sub(r"^ws", "http", ws.url, count=1)
            reason = policy.check(http_url)
            if reason is None:
                ws.connect_to_server()
            else:
                _append_capped(blocked, f"{redact_url(http_url)} ({reason})", MAX_BLOCKED_REQUESTS)
                ws.close()

        route_web_socket(re.compile(r".*"), handle_web_socket)


def _attach_redirect_guard(
    context: Any, page: Any, policy: NetworkPolicy, blocked: list[str]
) -> None:
    """Pause every request in this page at the CDP level, including redirect hops."""
    try:
        session = context.new_cdp_session(page)
    except Exception:  # noqa: BLE001 - page may already be closed; layer 1 still applies
        return

    def on_paused(event: dict[str, Any]) -> None:
        url = event.get("request", {}).get("url", "")
        request_id = event.get("requestId")
        reason = policy.check(url)
        if reason is not None:
            label = "redirect blocked" if event.get("redirectedRequestId") else "blocked"
            _append_capped(
                blocked, f"{redact_url(url)} ({label}: {reason})", MAX_BLOCKED_REQUESTS
            )
        # The target may close mid-request; the request is then gone anyway.
        with contextlib.suppress(Exception):
            if reason is None:
                session.send("Fetch.continueRequest", {"requestId": request_id})
            else:
                session.send(
                    "Fetch.failRequest", {"requestId": request_id, "errorReason": "BlockedByClient"}
                )

    session.on("Fetch.requestPaused", on_paused)
    session.send("Fetch.enable", {"patterns": [{"urlPattern": "*", "requestStage": "Request"}]})


def _record_document_status(page: Any, response: Any, state: dict[str, Any]) -> None:
    with contextlib.suppress(Exception):  # the frame may have been detached
        request = response.request
        if request.is_navigation_request() and response.frame == page.main_frame:
            state["status"] = response.status


def _record_console(message: Any, sink: list[str]) -> None:
    if message.type == "error":
        _append_capped(sink, message.text)


def _append_capped(sink: list[str], entry: str, cap: int = MAX_CONSOLE_ERRORS) -> None:
    if len(sink) < cap:
        sink.append(_truncate(redact_urls_in_text(str(entry))))


def _capture_screenshot(
    page: Any, config: WebRunConfig, scenario_index: int, scenario: WebScenario, step_index: int
) -> str | None:
    if config.screenshot_dir is None:
        return None
    slug = re.sub(r"[^a-z0-9]+", "-", scenario.name.lower()).strip("-")[:40] or "scenario"
    path = config.screenshot_dir / f"{scenario_index + 1:02d}-{slug}-step{step_index + 1}.png"
    try:
        page.screenshot(path=str(path), full_page=True, timeout=SCREENSHOT_TIMEOUT_MS)
    except Exception:  # noqa: BLE001 - a missing screenshot must not hide the real failure
        return None
    return str(path)


def _not_executed(step_index: int, step: WebStep) -> WebStepResult:
    return WebStepResult(
        index=step_index,
        action=step.action,
        description=step.description,
        status=WebStepStatus.NOT_EXECUTED,
    )


def _safe_close(resource: Any) -> None:
    with contextlib.suppress(Exception):  # cleanup must not mask the original error
        resource.close()


def _short_error(exc: BaseException) -> str:
    message = str(exc).split("Call log:", 1)[0].strip() or type(exc).__name__
    message = " ".join(line.strip() for line in message.splitlines() if line.strip())
    return _truncate(redact_urls_in_text(message), MAX_WEB_ERROR_LENGTH)


def _truncate(text: str, limit: int = MAX_LOG_ENTRY_LENGTH) -> str:
    return text if len(text) <= limit else text[: limit - 3] + "..."

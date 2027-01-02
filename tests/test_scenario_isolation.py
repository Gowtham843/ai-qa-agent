"""What scenario isolation does and does not guarantee.

Guaranteed (tested here): every scenario gets its own Playwright browser context, so
cookies (including HttpOnly), localStorage, sessionStorage and the HTTP cache do not carry
over between scenarios, whether an earlier scenario passed, failed or timed out. Every
context is closed when its scenario ends.

NOT guaranteed (also tested, as a documented limitation): state on the application's
backend. Two scenarios talk to the same server, so data one creates is visible to the next.
"""

from __future__ import annotations

import pytest

from ai_qa_agent import web_executor
from ai_qa_agent.models import WebScenario
from ai_qa_agent.web_executor import WebRunConfig, run_web_scenarios

pytestmark = pytest.mark.usefixtures("browser_available")

NOTHING = "cookie=none|local=none|session=none|server=none"


def _config(live_server, tmp_path, **kw):
    return WebRunConfig(allowed_origins=[live_server], allow_localhost=True,
                        action_timeout_ms=kw.pop("action_timeout_ms", 1_500),
                        screenshot_dir=tmp_path / "shots", **kw)


def _scenario(name, *steps):
    return WebScenario.model_validate({"name": name, "steps": list(steps)})


def _write_state(live_server):
    return _scenario("writes state", {"action": "goto", "url": f"{live_server}/test/state/set"},
                     {"action": "expect_text", "selector": "#set", "text": "state written"})


def _read_state(live_server, name="reads state", expected=NOTHING):
    return _scenario(name, {"action": "goto", "url": f"{live_server}/test/state/read"},
                     {"action": "expect_text", "selector": "#state", "text": expected})


def test_positive_control_state_is_visible_inside_one_scenario(live_server, tmp_path):
    # Without this, "nothing leaked" could simply mean "nothing was ever written".
    seen = ("cookie=visible=cookie-from-scenario|local=local-from-scenario"
            "|session=session-from-scenario|server=server_only,visible")
    scenario = _scenario(
        "write then read",
        {"action": "goto", "url": f"{live_server}/test/state/set"},
        {"action": "goto", "url": f"{live_server}/test/state/read"},
        {"action": "expect_text", "selector": "#state", "text": seen},
    )
    (result,) = run_web_scenarios([scenario], _config(live_server, tmp_path))
    assert result.passed, result.steps


def test_cookies_and_web_storage_do_not_leak_to_the_next_scenario(live_server, tmp_path):
    results = run_web_scenarios(
        [_write_state(live_server), _read_state(live_server)], _config(live_server, tmp_path)
    )
    assert [r.passed for r in results] == [True, True], [r.steps for r in results]


def test_state_does_not_leak_after_a_failed_scenario(live_server, tmp_path):
    failing = _scenario(
        "writes state then fails",
        {"action": "goto", "url": f"{live_server}/test/state/set"},
        {"action": "expect_text", "selector": "#set", "text": "this text is not on the page"},
    )
    results = run_web_scenarios(
        [failing, _read_state(live_server)], _config(live_server, tmp_path, action_timeout_ms=300)
    )
    assert [r.passed for r in results] == [False, True]


def test_state_does_not_leak_after_a_scenario_timeout(live_server, tmp_path):
    slow = _scenario(
        "writes state then times out",
        {"action": "goto", "url": f"{live_server}/test/state/set"},
        {"action": "goto", "url": f"{live_server}/test/slow"},
    )
    results = run_web_scenarios(
        [slow, _read_state(live_server)],
        _config(live_server, tmp_path, scenario_timeout_ms=1_000, action_timeout_ms=500),
    )
    assert results[0].passed is False and results[1].passed is True


def test_every_context_is_closed_after_pass_fail_and_timeout(live_server, tmp_path, monkeypatch):
    opened: list[dict] = []
    real_launch = web_executor._launch_browser

    def spying_launch(playwright, config):
        browser = real_launch(playwright, config)
        real_new_context = browser.new_context

        def new_context(*args, **kwargs):
            context = real_new_context(*args, **kwargs)
            record = {"closed": False}
            context.on("close", lambda *_: record.update(closed=True))
            opened.append(record)
            return context

        browser.new_context = new_context
        return browser

    monkeypatch.setattr(web_executor, "_launch_browser", spying_launch)
    passing = _write_state(live_server)
    failing = _scenario("fails", {"action": "goto", "url": f"{live_server}/test/state/set"},
                        {"action": "expect_visible", "selector": "#nope"})
    timing_out = _scenario("times out", {"action": "goto", "url": f"{live_server}/test/slow"})
    results = run_web_scenarios(
        [passing, failing, timing_out],
        _config(live_server, tmp_path, scenario_timeout_ms=1_000, action_timeout_ms=300),
    )
    assert [r.passed for r in results] == [True, False, False]
    assert len(opened) == 3, "each scenario must get its own context"
    assert all(record["closed"] for record in opened)


def test_context_is_closed_even_when_a_step_raises_unexpectedly(live_server, tmp_path, monkeypatch):
    closed: list[bool] = []
    real_launch = web_executor._launch_browser

    def spying_launch(playwright, config):
        browser = real_launch(playwright, config)
        real_new_context = browser.new_context

        def new_context(*args, **kwargs):
            context = real_new_context(*args, **kwargs)
            context.on("close", lambda *_: closed.append(True))
            return context

        browser.new_context = new_context
        return browser

    def boom(*args, **kwargs):
        raise RuntimeError("bug in a step")

    monkeypatch.setattr(web_executor, "_launch_browser", spying_launch)
    monkeypatch.setattr(web_executor, "_execute_step", boom)
    with pytest.raises(RuntimeError, match="bug in a step"):
        run_web_scenarios([_write_state(live_server)], _config(live_server, tmp_path))
    assert closed == [True]


# -- backend state: NOT isolated -----------------------------------------------------------------


def _save_order(live_server, value):
    return _scenario(
        f"save {value[:6]}",
        {"action": "goto", "url": f"{live_server}/test/backend/form"},
        {"action": "fill", "selector": "#name", "value": value},
        {"action": "click", "selector": "#save"},
        {"action": "expect_text", "selector": "#out", "text": "saved"},
    )


def test_backend_data_is_shared_between_scenarios_and_is_not_isolated(live_server, tmp_path):
    marker = "shared-marker-order"
    scenarios = [
        _save_order(live_server, marker),
        _scenario("sees earlier scenario's data",
                  {"action": "goto", "url": f"{live_server}/test/backend/orders"},
                  {"action": "expect_text", "selector": "body", "text": marker}),
    ]
    results = run_web_scenarios(scenarios, _config(live_server, tmp_path))
    # This passing is the limitation: browser-context isolation does not isolate the backend.
    assert [r.passed for r in results] == [True, True]


def test_unique_placeholder_gives_each_scenario_and_run_its_own_data(live_server, tmp_path):
    def orders():
        scenarios = [_save_order(live_server, "order-{unique}"), _save_order(live_server, "order-{unique}")]
        scenarios.append(_scenario("list", {"action": "goto", "url": f"{live_server}/test/backend/orders"}))
        results = run_web_scenarios(scenarios, _config(live_server, tmp_path))
        assert all(r.passed for r in results[:2])
        return results

    import httpx

    orders()
    first = httpx.get(f"{live_server}/test/backend/orders").text.split(",")
    orders()
    second = httpx.get(f"{live_server}/test/backend/orders").text.split(",")
    ours = [item for item in second if item.startswith("order-")]
    assert len(ours) == len(set(ours)) >= 4, "values must be distinct per scenario and per run"
    assert all("{unique}" not in item for item in ours)
    assert set(first) <= set(second)

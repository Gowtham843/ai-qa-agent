import pytest
from pydantic import ValidationError

from ai_qa_agent.models import (
    MAX_WEB_SELECTOR_LENGTH,
    MAX_WEB_STEPS_PER_SCENARIO,
    MAX_WEB_TEXT_LENGTH,
    WebAction,
    WebScenario,
    WebStep,
)

GOTO = {"action": "goto", "url": "https://shop.example.com/"}


def test_valid_steps_for_every_action():
    steps = [
        WebStep.model_validate(GOTO),
        WebStep(action=WebAction.CLICK, selector="#buy"),
        WebStep(action=WebAction.FILL, selector="#qty", value=""),
        WebStep(action=WebAction.EXPECT_TEXT, text="Welcome"),
        WebStep(action=WebAction.EXPECT_TEXT, selector="title"),
        WebStep(action=WebAction.EXPECT_VISIBLE, selector="main"),
        WebStep(action=WebAction.EXPECT_STATUS, status=404),
    ]
    assert {s.action for s in steps} == set(WebAction)


@pytest.mark.parametrize("action", ["evaluate", "eval", "run_js", "shell", "GOTO", ""])
def test_unknown_actions_are_rejected(action):
    with pytest.raises(ValidationError):
        WebStep.model_validate({"action": action, "url": "https://shop.example.com/"})


@pytest.mark.parametrize(
    "data",
    [
        {"action": "goto"},
        {"action": "click"},
        {"action": "fill", "selector": "#q"},
        {"action": "expect_visible"},
        {"action": "expect_status"},
    ],
)
def test_missing_required_fields(data):
    with pytest.raises(ValidationError, match="requires"):
        WebStep.model_validate(data)


@pytest.mark.parametrize(
    "data",
    [
        {"action": "goto", "url": "https://a.example/", "selector": "#x"},
        {"action": "click", "selector": "#x", "value": "y"},
        {"action": "expect_status", "status": 200, "text": "ok"},
    ],
)
def test_fields_not_used_by_the_action_are_rejected(data):
    with pytest.raises(ValidationError, match="does not accept"):
        WebStep.model_validate(data)


def test_unknown_fields_are_rejected():
    with pytest.raises(ValidationError):
        WebStep.model_validate({**GOTO, "script": "alert(1)"})


@pytest.mark.parametrize(
    "url",
    [
        "javascript:alert(1)",
        "file:///etc/passwd",
        "ftp://example.com/",
        "data:text/html,hi",
        "/relative/path",
        "https://user:pass@example.com/",
        "https://exa mple.com/",
        "https://example.com:99999/",
        "https://example.com/\n",
        "https://example.com/" + "a" * 2048,
    ],
)
def test_url_constraints(url):
    with pytest.raises(ValidationError):
        WebStep(action=WebAction.GOTO, url=url)


@pytest.mark.parametrize(
    "selector",
    [
        "",
        "   ",
        "a" * (MAX_WEB_SELECTOR_LENGTH + 1),
        "internal:text=x",
        "internal:role=button",
        "_react=App",
        "#a\x00",
    ],
)
def test_selector_constraints(selector):
    with pytest.raises(ValidationError):
        WebStep(action=WebAction.CLICK, selector=selector)


def test_text_length_limit():
    with pytest.raises(ValidationError):
        WebStep(action=WebAction.EXPECT_TEXT, text="x" * (MAX_WEB_TEXT_LENGTH + 1))
    with pytest.raises(ValidationError):
        WebStep(action=WebAction.FILL, selector="#q", value="x" * (MAX_WEB_TEXT_LENGTH + 1))


def test_status_range():
    with pytest.raises(ValidationError):
        WebStep(action=WebAction.EXPECT_STATUS, status=99)
    with pytest.raises(ValidationError):
        WebStep(action=WebAction.EXPECT_STATUS, status=600)


def test_scenario_step_limits_and_first_step():
    check = {"action": "expect_visible", "selector": "body"}
    WebScenario(name="max steps", steps=[GOTO] + [check] * (MAX_WEB_STEPS_PER_SCENARIO - 1))
    with pytest.raises(ValidationError):
        WebScenario(name="too many", steps=[GOTO] + [check] * MAX_WEB_STEPS_PER_SCENARIO)
    with pytest.raises(ValidationError):
        WebScenario(name="empty", steps=[])
    with pytest.raises(ValidationError, match="first step"):
        WebScenario(name="no goto", steps=[check])
    with pytest.raises(ValidationError):
        WebScenario(name="x", steps=[GOTO])  # name too short

import pytest

from ai_qa_agent.models import MAX_WEB_STEPS_PER_SCENARIO, WebAction
from ai_qa_agent.web_offline_planner import create_web_offline_plan

URL = "http://127.0.0.1:8000/"


def test_minimal_plan_has_load_and_title_scenarios():
    plan = create_web_offline_plan(URL)
    assert [s.name for s in plan] == ["Page loads successfully: /", "Page has a title: /"]
    load, title = plan
    assert [step.action for step in load.steps] == [
        WebAction.GOTO,
        WebAction.EXPECT_STATUS,
        WebAction.EXPECT_VISIBLE,
    ]
    assert load.steps[1].status == 200
    assert title.steps[1].selector == "title" and title.steps[1].text is None


def test_full_plan_is_deterministic_and_deduplicated():
    kwargs = {
        "expected_title": "Sample Shop",
        "expected_texts": ["Welcome", "Keyboard", "Welcome"],
        "important_selectors": ["[data-testid=product-list]", "header a"],
    }
    first = create_web_offline_plan(URL, **kwargs)
    second = create_web_offline_plan(URL, **kwargs)
    assert [s.model_dump() for s in first] == [s.model_dump() for s in second]
    assert [s.name for s in first] == [
        "Page loads successfully: /",
        "Page has a title: /",
        "Expected text is visible: /",
        "Important elements are visible: /",
    ]
    assert first[1].steps[1].text == "Sample Shop"
    assert [step.text for step in first[2].steps[1:]] == ["Welcome", "Keyboard"]
    assert [step.selector for step in first[3].steps[1:]] == [
        "[data-testid=product-list]",
        "header a",
    ]
    assert all(s.steps[0].action == WebAction.GOTO and s.steps[0].url == URL for s in first)


def test_many_expectations_are_split_within_step_limit():
    texts = [f"text {i}" for i in range(30)]
    plan = create_web_offline_plan(URL, expected_texts=texts)
    text_scenarios = [s for s in plan if s.name.startswith("Expected text")]
    assert [s.name for s in text_scenarios] == [
        "Expected text is visible (part 1): /",
        "Expected text is visible (part 2): /",
    ]
    assert all(len(s.steps) <= MAX_WEB_STEPS_PER_SCENARIO for s in text_scenarios)
    assert sum(len(s.steps) - 1 for s in text_scenarios) == 30


@pytest.mark.parametrize(
    "kwargs",
    [
        {"expected_texts": [""]},
        {"important_selectors": ["   "]},
        {"expected_texts": [f"t{i}" for i in range(51)]},
    ],
)
def test_invalid_inputs(kwargs):
    with pytest.raises(ValueError):
        create_web_offline_plan(URL, **kwargs)


def test_rejects_non_http_url():
    with pytest.raises(ValueError):
        create_web_offline_plan("javascript:alert(1)")

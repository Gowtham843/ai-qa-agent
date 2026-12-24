"""Deterministic web scenarios for a target page, without an LLM.

The same inputs always produce the same scenarios, in the same order.
"""

from __future__ import annotations

from collections.abc import Iterable
from urllib.parse import urlsplit

from .models import (
    MAX_WEB_STEPS_PER_SCENARIO,
    WebAction,
    WebScenario,
    WebStep,
    validate_web_url,
)

MAX_EXPECTATIONS = 50


def create_web_offline_plan(
    url: str,
    *,
    expected_title: str | None = None,
    expected_texts: Iterable[str] = (),
    important_selectors: Iterable[str] = (),
    expected_status: int = 200,
) -> list[WebScenario]:
    """
    Build basic checks for one page:

    1. The page loads with the expected status and renders a body.
    2. The page has a title (``expected_title`` if given, otherwise any non-empty title).
    3. Each expected text is visible (only if texts are given).
    4. Each important element is visible (only if selectors are given).
    """
    validate_web_url(url)
    texts = _dedupe(expected_texts, "expected_texts")
    selectors = _dedupe(important_selectors, "important_selectors")
    label = _page_label(url)
    goto = WebStep(action=WebAction.GOTO, url=url, description=f"Open {label}")

    scenarios = [
        WebScenario(
            name=_name("Page loads successfully", label),
            description="The page responds with the expected status and renders a body.",
            steps=[
                goto,
                WebStep(action=WebAction.EXPECT_STATUS, status=expected_status),
                WebStep(action=WebAction.EXPECT_VISIBLE, selector="body"),
            ],
        ),
        WebScenario(
            name=_name("Page has a title", label),
            description="The document title is present"
            + (f" and contains {expected_title!r}." if expected_title else " and not empty."),
            steps=[
                goto,
                WebStep(action=WebAction.EXPECT_TEXT, selector="title", text=expected_title),
            ],
        ),
    ]

    text_steps = [WebStep(action=WebAction.EXPECT_TEXT, selector="body", text=t) for t in texts]
    scenarios += _chunked("Expected text is visible", label, goto, text_steps)

    element_steps = [WebStep(action=WebAction.EXPECT_VISIBLE, selector=s) for s in selectors]
    scenarios += _chunked("Important elements are visible", label, goto, element_steps)
    return scenarios


def _chunked(
    title: str, label: str, goto: WebStep, checks: list[WebStep]
) -> list[WebScenario]:
    per_scenario = MAX_WEB_STEPS_PER_SCENARIO - 1
    chunks = [checks[i : i + per_scenario] for i in range(0, len(checks), per_scenario)]
    scenarios = []
    for number, chunk in enumerate(chunks, start=1):
        suffix = f" (part {number})" if len(chunks) > 1 else ""
        scenarios.append(WebScenario(name=_name(title + suffix, label), steps=[goto, *chunk]))
    return scenarios


def _dedupe(values: Iterable[str], field: str) -> list[str]:
    result: list[str] = []
    for value in values:
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{field} entries must be non-empty strings")
        if value not in result:
            result.append(value)
    if len(result) > MAX_EXPECTATIONS:
        raise ValueError(f"{field} accepts at most {MAX_EXPECTATIONS} entries")
    return result


def _page_label(url: str) -> str:
    parts = urlsplit(url)
    return (parts.path or "/") + (f"?{parts.query}" if parts.query else "")


def _name(title: str, label: str) -> str:
    name = f"{title}: {label}"
    return name if len(name) <= 120 else name[:117] + "..."

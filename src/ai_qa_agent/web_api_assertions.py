"""Evaluate declarative API assertions against passively recorded API calls.

Pure functions over ``ApiRequestRecord`` objects (no browser code), so every rule is
unit-testable. The executor handles waiting.

What counts as an API call: a request whose Playwright resource type is ``fetch`` or
``xhr`` (see ``web_network_monitor.API_RESOURCE_TYPES``). Page navigations (including
HTML form submissions), scripts, images, stylesheets, fonts, media, beacons
(``navigator.sendBeacon``), EventSource streams and WebSockets are not API calls here.

Attribution is by *start time*, not causality. The executor records the wall-clock time
just before each goto/click/fill/scroll starts. ``since: last_action`` only considers calls
that the browser started at or after that moment, using Chromium's own request start time
(available for every call that received an HTTP response). A call started by an earlier
action therefore never counts for a later action, even if it finishes later or its event
reaches us late. Event arrival order is not used for this: it can lag behind the browser.
A call started inside the window by something else (for example a polling timer) does
count; the window cannot see intent. Calls without a browser start time (network
failures) fall back to the time their event arrived; they never satisfy
``expect_api_call``, so this only affects which failures are listed in messages.

Status, method, path and timing are HTTP-level facts. An HTTP 2xx is not proof that the
business operation succeeded, so ``expect_api_call`` can also check one JSON field of the
response body (``json_path`` with ``json_equals`` or ``json_exists``). The body is captured
only for scenarios that use such a check, is limited to 64 KiB, stays in memory, and is never
written to a report. Failure messages never contain the actual field value, only what was
expected and what kind of problem was found.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from .models import ApiRequestOutcome, ApiRequestRecord, ApiStatusClass, WebStep

MAX_LISTED_CALLS = 5
DEFAULT_MIN_FAILED_STATUS = 500


def record_path(record: ApiRequestRecord) -> str:
    """The (already redacted) path of a recorded call, without the query string."""
    try:
        return urlsplit(record.endpoint).path or "/"
    except ValueError:
        return ""


def path_matches(pattern: str, path: str) -> bool:
    """
    Match segment by segment: same number of segments, and each pattern segment matches
    the path segment, where ``*`` stands for any run of characters (possibly empty).
    Redacted segments appear as ``[REDACTED]`` and can be matched with ``*``.
    """
    pattern_segments = pattern.split("/")
    path_segments = path.split("/")
    if len(pattern_segments) != len(path_segments):
        return False
    return all(
        _segment_matches(p, s) for p, s in zip(pattern_segments, path_segments, strict=True)
    )


def _segment_matches(pattern: str, text: str) -> bool:
    """Classic greedy wildcard match with single-star backtracking: O(len * len) worst case."""
    p = t = 0
    star = -1
    resume = 0
    while t < len(text):
        if p < len(pattern) and pattern[p] == "*":
            star, resume = p, t
            p += 1
        elif p < len(pattern) and pattern[p] == text[t]:
            p += 1
            t += 1
        elif star != -1:
            p = star + 1
            resume += 1
            t = resume
        else:
            return False
    while p < len(pattern) and pattern[p] == "*":
        p += 1
    return p == len(pattern)


def status_in_class(status: int | None, status_class: ApiStatusClass) -> bool:
    return status is not None and status // 100 == int(status_class.value[0])


def describe_call(record: ApiRequestRecord) -> str:
    """One redacted line for evidence and failure messages."""
    if record.outcome == ApiRequestOutcome.HTTP_RESPONSE:
        result = f"-> {record.status}"
    elif record.outcome == ApiRequestOutcome.NETWORK_FAILURE:
        result = f"-> {'blocked by policy' if record.blocked_by_policy else 'network failure'}"
        if record.failure:
            result += f" ({record.failure})"
    else:
        result = "-> still in flight"
    duration = f" in {record.duration_ms} ms" if record.duration_ms is not None else ""
    return f"#{record.sequence} {record.method} {record.endpoint} {result}{duration}"


@dataclass(frozen=True)
class CallMatch:
    record: ApiRequestRecord | None
    candidates: tuple[ApiRequestRecord, ...]  # finished calls with matching method and path
    # Set when a call matched everything except the JSON body check (last such call).
    body_problem: str | None = None


def started_in_window(record: ApiRequestRecord, since_ms: float | None) -> bool:
    """True if the call started at/after ``since_ms`` (None means the whole scenario)."""
    if since_ms is None:
        return True
    return record.started_at_ms is not None and record.started_at_ms >= since_ms


def find_matching_call(
    records: Iterable[ApiRequestRecord], step: WebStep, since_ms: float | None
) -> CallMatch:
    """First finished call started at/after ``since_ms`` that satisfies every field of ``step``."""
    assert step.path is not None
    candidates = []
    body_problem: str | None = None
    for record in sorted(records, key=lambda r: r.sequence):
        if record.outcome == ApiRequestOutcome.INCOMPLETE:
            continue
        if not started_in_window(record, since_ms):
            continue
        if step.method is not None and record.method.upper() != step.method.value:
            continue
        if not path_matches(step.path, record_path(record)):
            continue
        candidates.append(record)
        if not _satisfies(record, step):
            continue
        problem = check_body(record, step)
        if problem is None:
            return CallMatch(record=record, candidates=tuple(candidates))
        body_problem = f"#{record.sequence}: {problem}"
    return CallMatch(record=None, candidates=tuple(candidates), body_problem=body_problem)


def _satisfies(record: ApiRequestRecord, step: WebStep) -> bool:
    if record.outcome != ApiRequestOutcome.HTTP_RESPONSE:
        return False  # a network failure never satisfies an expected call
    if step.status is not None and record.status != step.status:
        return False
    if step.status_class is not None and not status_in_class(record.status, step.status_class):
        return False
    return step.max_duration_ms is None or (
        record.duration_ms is not None and record.duration_ms <= step.max_duration_ms
    )


_MISSING = object()


def _walk_json(data: Any, path: str) -> Any:
    """Follow ``a.b.0.c``: dict keys, and non-negative list indexes. ``_MISSING`` if absent."""
    current = data
    for segment in path.split("."):
        if isinstance(current, dict):
            if segment not in current:
                return _MISSING
            current = current[segment]
        elif isinstance(current, list) and segment.isdigit() and int(segment) < len(current):
            current = current[int(segment)]
        else:
            return _MISSING
    return current


def _json_equal(actual: Any, expected: bool | float | str) -> bool:
    if isinstance(expected, bool) or isinstance(actual, bool):
        return isinstance(expected, bool) and isinstance(actual, bool) and actual == expected
    if isinstance(expected, int | float):
        return isinstance(actual, int | float) and actual == expected
    return isinstance(actual, str) and actual == expected


def _json_type(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int | float):
        return "number"
    if isinstance(value, str):
        return "string"
    return "array" if isinstance(value, list) else "object"


def check_body(record: ApiRequestRecord, step: WebStep) -> str | None:
    """None if the step has no body check or it holds; otherwise a short reason (no values)."""
    if step.json_path is None:
        return None
    if record.body_text is None:
        return f"response body not available ({record.body_note or 'not captured'})"
    try:
        data = json.loads(record.body_text)
    except (ValueError, RecursionError):
        return "response body is not valid JSON"
    actual = _walk_json(data, step.json_path)
    if step.json_exists is not None:
        present = actual is not _MISSING
        if present == step.json_exists:
            return None
        return (
            f"field '{step.json_path}' is missing"
            if step.json_exists
            else f"field '{step.json_path}' exists but was expected to be absent"
        )
    if actual is _MISSING:
        return f"field '{step.json_path}' is missing"
    assert step.json_equals is not None
    if _json_equal(actual, step.json_equals):
        return None
    return f"field '{step.json_path}' (a {_json_type(actual)}) does not equal the expected value"


def describe_expectation(step: WebStep) -> str:
    parts = [step.method.value if step.method else "any method", step.path or ""]
    if step.status is not None:
        parts.append(f"status {step.status}")
    if step.status_class is not None:
        parts.append(f"status {step.status_class.value}")
    if step.max_duration_ms is not None:
        parts.append(f"within {step.max_duration_ms} ms")
    if step.json_path is not None:
        if step.json_exists is not None:
            parts.append(f"json {step.json_path} {'exists' if step.json_exists else 'absent'}")
        else:
            parts.append(f"json {step.json_path} == {json.dumps(step.json_equals)}")
    return " ".join(parts)


def failed_calls(
    records: Iterable[ApiRequestRecord],
    *,
    min_status: int = DEFAULT_MIN_FAILED_STATUS,
    ignore_blocked: bool = False,
) -> list[ApiRequestRecord]:
    """Finished calls that failed: status >= ``min_status``, or no usable response."""
    failed = []
    for record in sorted(records, key=lambda r: r.sequence):
        if record.outcome == ApiRequestOutcome.HTTP_RESPONSE:
            if record.status is not None and record.status >= min_status:
                failed.append(record)
        elif record.outcome == ApiRequestOutcome.NETWORK_FAILURE and not (
            ignore_blocked and record.blocked_by_policy
        ):
            failed.append(record)
    return failed


def in_flight(records: Iterable[ApiRequestRecord]) -> list[ApiRequestRecord]:
    return [r for r in records if r.outcome == ApiRequestOutcome.INCOMPLETE]


def list_calls(records: Sequence[ApiRequestRecord]) -> str:
    shown = [describe_call(r) for r in records[:MAX_LISTED_CALLS]]
    if len(records) > MAX_LISTED_CALLS:
        shown.append(f"... and {len(records) - MAX_LISTED_CALLS} more")
    return "; ".join(shown) if shown else "none"

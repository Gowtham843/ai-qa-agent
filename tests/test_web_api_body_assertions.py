"""JSON response-body assertions: models, pure matching, bounded capture, real Chromium."""

from __future__ import annotations

import json

import pytest
from pydantic import ValidationError

from ai_qa_agent.models import (
    ApiRequestOutcome,
    ApiRequestRecord,
    WebScenario,
    WebStep,
    WebStepStatus,
)
from ai_qa_agent.web_api_assertions import check_body, describe_expectation, find_matching_call
from ai_qa_agent.web_executor import WebRunConfig, run_web_scenarios
from ai_qa_agent.web_network_monitor import MAX_BODY_BYTES, ApiMonitor


def _step(**fields):
    return WebStep.model_validate({"action": "expect_api_call", "path": "/x", **fields})


def _record(body=None, note=None, **fields):
    data = {
        "scenario_id": "scenario-01", "sequence": 0, "method": "GET",
        "endpoint": "http://h/x", "resource_type": "fetch",
        "outcome": ApiRequestOutcome.HTTP_RESPONSE, "status": 200, "duration_ms": 5,
        "timestamp": "2026-01-01T00:00:00.000Z", "body_text": body, "body_note": note,
    }
    data.update(fields)
    return ApiRequestRecord(**data)


BODY = json.dumps({
    "status": "accepted", "count": 3, "price": 49.5, "paid": True, "note": None,
    "items": [{"id": 7}], "token": "SECRET-BODY-VALUE-123",  # pragma: allowlist secret
})


# -- step validation -------------------------------------------------------------------------


@pytest.mark.parametrize("fields", [
    {"json_path": "a.b", "json_equals": "x"},
    {"json_path": "items.0.id", "json_equals": 7},
    {"json_path": "price", "json_equals": 49.5},
    {"json_path": "paid", "json_equals": True},
    {"json_path": "a", "json_exists": False},
])
def test_valid_body_checks(fields):
    assert _step(**fields).json_path == fields["json_path"]


@pytest.mark.parametrize("fields", [
    {"json_path": "a"},  # no comparison
    {"json_equals": 1},  # no path
    {"json_exists": True},  # no path
    {"json_path": "a", "json_equals": 1, "json_exists": True},  # two comparisons
    {"json_path": "a b", "json_exists": True},
    {"json_path": "a[0]", "json_exists": True},
    {"json_path": "$.a", "json_exists": True},
    {"json_path": "a..b", "json_exists": True},
    {"json_path": "a", "json_exists": "yes"},  # strict bool
    {"json_path": "a", "json_equals": "x" * 201},
    {"json_path": "a", "json_equals": ["list"]},
    {"json_path": "a", "json_equals": "bad\x00text"},
])
def test_invalid_body_checks_are_rejected(fields):
    with pytest.raises(ValidationError):
        _step(**fields)


def test_body_fields_only_allowed_on_expect_api_call():
    with pytest.raises(ValidationError):
        WebStep.model_validate(
            {"action": "expect_text", "text": "x", "json_path": "a", "json_exists": True}
        )


# -- pure matching ---------------------------------------------------------------------------


@pytest.mark.parametrize(("fields", "ok"), [
    ({"json_path": "status", "json_equals": "accepted"}, True),
    ({"json_path": "status", "json_equals": "rejected"}, False),
    ({"json_path": "count", "json_equals": 3}, True),
    ({"json_path": "count", "json_equals": 3.0}, True),
    ({"json_path": "count", "json_equals": "3"}, False),  # no type coercion
    ({"json_path": "paid", "json_equals": True}, True),
    ({"json_path": "paid", "json_equals": 1}, False),  # bool is not a number
    ({"json_path": "count", "json_equals": True}, False),
    ({"json_path": "price", "json_equals": 49.5}, True),
    ({"json_path": "items.0.id", "json_equals": 7}, True),
    ({"json_path": "items.1.id", "json_equals": 7}, False),  # index out of range
    ({"json_path": "items.id", "json_exists": True}, False),  # list needs an index
    ({"json_path": "note", "json_exists": True}, True),  # present, value null
    ({"json_path": "missing", "json_exists": True}, False),
    ({"json_path": "missing", "json_exists": False}, True),
    ({"json_path": "status", "json_exists": False}, False),
    ({"json_path": "status.inner", "json_exists": True}, False),  # descending into a string
])
def test_check_body_rules(fields, ok):
    problem = check_body(_record(BODY), _step(**fields))
    assert (problem is None) is ok


def test_no_body_check_means_body_is_ignored():
    assert check_body(_record(None, "not captured"), _step()) is None


@pytest.mark.parametrize(("body", "note", "expected"), [
    ("not json", None, "not valid JSON"),
    ("", None, "not valid JSON"),
    (None, "response larger than 65536 bytes", "larger than"),
    (None, None, "not captured"),
    ("[" * 100000, None, "not valid JSON"),  # deeply nested: no crash
])
def test_invalid_or_missing_bodies_are_reported_not_raised(body, note, expected):
    problem = check_body(_record(body, note), _step(json_path="a", json_exists=True))
    assert problem is not None and expected in problem


def test_messages_never_contain_the_actual_value():
    problem = check_body(_record(BODY), _step(json_path="token", json_equals="other"))
    assert problem is not None and "SECRET-BODY-VALUE" not in problem
    assert "token" in problem and "string" in problem


def test_matching_call_requires_the_body_check_and_explains_the_near_miss():
    step = _step(json_path="status", json_equals="rejected")
    match = find_matching_call([_record(BODY)], step, None)
    assert match.record is None
    assert match.body_problem and "does not equal" in match.body_problem
    later = _record(json.dumps({"status": "rejected"}), sequence=1)
    assert find_matching_call([_record(BODY), later], step, None).record is later


def test_describe_expectation_shows_expected_value_only():
    text = describe_expectation(_step(json_path="status", json_equals="accepted"))
    assert 'json status == "accepted"' in text


# -- bounded capture in the monitor --------------------------------------------------------


class _Resp:
    def __init__(self, data):
        self._data = data

    def body(self):
        if isinstance(self._data, Exception):
            raise self._data
        return self._data


class _Req:
    resource_type = "fetch"
    method = "GET"
    failure = None

    def __init__(self, data, size=None, has_response=True):
        self.timing = {"startTime": 0}
        self.url = "http://h/x?token=abc"
        self._resp = _Resp(data) if has_response else None
        self._size = size if size is not None else (len(data) if isinstance(data, bytes) else -1)

    def sizes(self):
        return {"responseBodySize": self._size}

    def response(self):
        return self._resp


def _finish(request, capture=True):
    monitor = ApiMonitor("scenario-01", capture_bodies=capture)
    monitor.on_request(request)
    monitor.on_request_finished(request)
    return monitor.records()[0]


def test_body_is_captured_only_when_requested():
    assert _finish(_Req(b'{"a":1}'), capture=False).body_text is None
    assert _finish(_Req(b'{"a":1}')).body_text == '{"a":1}'


def test_oversized_body_is_not_read():
    record = _finish(_Req(b"x", size=MAX_BODY_BYTES + 1))
    assert record.body_text is None and "larger than" in (record.body_note or "")


def test_oversized_decoded_body_is_dropped():
    record = _finish(_Req(b"x" * (MAX_BODY_BYTES + 1), size=10))
    assert record.body_text is None and "larger than" in (record.body_note or "")


def test_unreadable_bodies_are_noted_not_raised():
    assert "not UTF-8" in _finish(_Req(b"\xff\xfe\xfa")).body_note
    assert "not available" in _finish(_Req(RuntimeError("gone"), size=5)).body_note
    assert "no response" in _finish(_Req(b"", has_response=False)).body_note


def test_bodies_never_reach_serialised_records():
    dumped = _finish(_Req(b'{"token":"SECRET-BODY-VALUE-123"}')).model_dump_json()
    assert "SECRET-BODY-VALUE" not in dumped and "body_text" not in dumped


# -- real Chromium ------------------------------------------------------------------------


def _scenario(name, *steps):
    return WebScenario.model_validate({"name": name, "steps": list(steps)})


def _go(live_server, button):
    return [
        {"action": "goto", "url": f"{live_server}/test/body-page"},
        {"action": "click", "selector": f"#{button}"},
    ]


def _run(live_server, tmp_path, *scenarios):
    config = WebRunConfig(
        allowed_origins=[live_server], allow_localhost=True, action_timeout_ms=1_500,
        screenshot_dir=tmp_path / "shots",
    )
    return run_web_scenarios(list(scenarios), config)


@pytest.mark.usefixtures("browser_available")
def test_body_assertions_in_a_real_browser(live_server, tmp_path):
    def check(label, button, **fields):
        return _scenario(label, *_go(live_server, button), {
            "action": "expect_api_call", "method": "GET" if button != "post" else "POST",
            "path": "/test/api/*", **fields,
        })

    results = _run(
        live_server, tmp_path,
        check("equals string", "json", json_path="status", json_equals="accepted"),
        check("equals number in list", "json", json_path="items.0.id", json_equals=7),
        check("exists", "json", json_path="count", json_exists=True),
        check("absent", "json", json_path="nope", json_exists=False),
        check("post body", "post", json_path="paid", json_equals=True),
        check("wrong value", "json", json_path="status", json_equals="rejected"),
        check("missing field", "json", json_path="nope", json_exists=True),
        check("not json", "text", json_path="a", json_exists=True),
        check("too big", "big", json_path="status", json_equals="accepted"),
    )
    assert [r.passed for r in results] == [True] * 5 + [False] * 4
    messages = [r.steps[-1].error for r in results[5:]]
    assert "does not equal" in messages[0]
    assert "is missing" in messages[1]
    assert "not valid JSON" in messages[2]
    assert "larger than" in messages[3]
    report = json.dumps([r.model_dump(mode="json") for r in results])
    assert "SECRET-BODY-VALUE" not in report
    assert all(r.steps[-1].status == WebStepStatus.FAILED for r in results[5:])


@pytest.mark.usefixtures("browser_available")
def test_real_sample_api_checkout_body(live_server, tmp_path):
    results = _run(live_server, tmp_path, _scenario(
        "sample shop body",
        {"action": "goto", "url": f"{live_server}/shop/api-demo"},
        {"action": "click", "selector": "#buy"},
        {"action": "expect_api_call", "method": "POST", "path": "/checkout", "status": 200,
         "json_path": "status", "json_equals": "accepted"},
        {"action": "expect_api_call", "path": "/checkout", "json_path": "total",
         "json_exists": True},
    ))
    assert results[0].passed, results[0].steps


@pytest.mark.usefixtures("browser_available")
def test_shipped_body_assertion_example_passes_against_the_sample_shop(live_server, tmp_path):
    from pathlib import Path

    raw = (Path(__file__).parent.parent / "examples" / "sample_shop_api_body_assertions.json")
    scenarios = json.loads(raw.read_text().replace("http://127.0.0.1:8000", live_server))
    results = _run(live_server, tmp_path, *[WebScenario.model_validate(s) for s in scenarios])
    assert [r.passed for r in results] == [True, True], [r.steps for r in results]

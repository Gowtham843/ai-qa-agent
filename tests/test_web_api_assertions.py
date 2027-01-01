"""Unit tests for API assertion matching (no browser)."""

import pytest

from ai_qa_agent.models import ApiRequestOutcome, ApiRequestRecord, WebStep
from ai_qa_agent.web_api_assertions import (
    describe_call,
    failed_calls,
    find_matching_call,
    in_flight,
    list_calls,
    path_matches,
)

BASE = "http://127.0.0.1:8000"


def rec(seq, method="GET", path="/api/items", status=200, duration=10,
        outcome=ApiRequestOutcome.HTTP_RESPONSE, failure=None, blocked=False, start=None):
    return ApiRequestRecord(
        scenario_id="scenario-01", sequence=seq, method=method, endpoint=BASE + path,
        resource_type="fetch", outcome=outcome,
        status=status if outcome == ApiRequestOutcome.HTTP_RESPONSE else None,
        duration_ms=None if outcome == ApiRequestOutcome.INCOMPLETE else duration,
        failure=failure, blocked_by_policy=blocked, timestamp="2027-01-01T00:00:00.000Z",
        started_at_ms=1000.0 + seq if start is None else start,
    )


def step(**fields):
    return WebStep.model_validate({"action": "expect_api_call", **fields})


@pytest.mark.parametrize(
    ("pattern", "path", "expected"),
    [
        ("/checkout", "/checkout", True),
        ("/checkout", "/checkout/", False),
        ("/products/*", "/products/1", True),
        ("/products/*", "/products/1/reviews", False),  # * never crosses '/'
        ("/products/*/reviews", "/products/42/reviews", True),
        ("/api/v*/items", "/api/v2/items", True),
        ("/api/*", "/api/", True),  # * may be empty
        ("/reset/*", "/reset/[REDACTED]", True),  # redacted segments match *
        ("/reset/[REDACTED]", "/reset/[REDACTED]", True),
        ("/a*b*c", "/aXXbYYc", True),
        ("/a*b*c", "/aXXbYY", False),
        ("/Checkout", "/checkout", False),  # case-sensitive, like URLs
        ("/*", "/", True),
    ],
)
def test_path_matches(pattern, path, expected):
    assert path_matches(pattern, path) is expected


def test_wildcard_matching_stays_fast_on_hostile_input():
    import time

    pattern = "/" + "*a" * 10
    path = "/" + "a" * 2000 + "b"
    started = time.perf_counter()
    assert path_matches(pattern, path) is False
    assert time.perf_counter() - started < 1.0


def test_first_satisfying_call_is_returned():
    records = [rec(0, path="/other"), rec(1, status=404), rec(2, status=200), rec(3)]
    match = find_matching_call(records, step(path="/api/items", status=200), since_ms=None)
    assert match.record.sequence == 2
    assert [r.sequence for r in match.candidates] == [1, 2]


@pytest.mark.parametrize(
    ("fields", "record", "ok"),
    [
        ({"method": "POST"}, rec(0, method="POST"), True),
        ({"method": "POST"}, rec(0, method="GET"), False),
        ({"status_class": "2xx"}, rec(0, status=201), True),
        ({"status_class": "2xx"}, rec(0, status=302), False),
        ({"status_class": "5xx"}, rec(0, status=503), True),
        ({"status": 409}, rec(0, status=409), True),
        ({"max_duration_ms": 50}, rec(0, duration=50), True),
        ({"max_duration_ms": 50}, rec(0, duration=51), False),
        ({}, rec(0, outcome=ApiRequestOutcome.NETWORK_FAILURE, failure="net::ERR_FAILED"), False),
        ({}, rec(0, outcome=ApiRequestOutcome.INCOMPLETE), False),
        ({}, rec(0, status=500), True),  # no status given: any HTTP response matches
    ],
)
def test_each_field_is_enforced(fields, record, ok):
    match = find_matching_call([record], step(path="/api/items", **fields), since_ms=None)
    assert (match.record is not None) is ok


def test_window_uses_browser_start_time_not_event_order():
    # The action started at t=5000. The slow call started at 4999 (earlier action) but its
    # event arrived late, so it got the *higher* sequence number. It must not count.
    from_this_action = rec(0, path="/fast", start=5001.0)
    late_from_earlier_action = rec(1, path="/slow", duration=900, start=4999.0)
    records = [from_this_action, late_from_earlier_action]
    assert find_matching_call(records, step(path="/slow"), since_ms=5000.0).record is None
    assert find_matching_call(records, step(path="/fast"), since_ms=5000.0).record is not None
    assert find_matching_call(records, step(path="/slow"), since_ms=None).record is not None


def test_window_boundary_is_inclusive_and_unknown_start_is_excluded():
    at_boundary = rec(0, start=5000.0)
    unknown = rec(1).model_copy(update={"started_at_ms": None})
    assert find_matching_call([at_boundary], step(path="/api/items"), 5000.0).record
    assert find_matching_call([unknown], step(path="/api/items"), 5000.0).record is None
    assert find_matching_call([unknown], step(path="/api/items"), None).record is not None


def test_start_time_is_not_in_reports():
    assert "started_at_ms" not in rec(0).model_dump()
    assert "started_at_ms" not in rec(0).model_dump_json()


def test_failed_calls_separates_http_errors_network_failures_and_policy_blocks():
    records = [
        rec(0, status=200),
        rec(1, status=404),
        rec(2, status=500),
        rec(3, outcome=ApiRequestOutcome.NETWORK_FAILURE, failure="net::ERR_CONNECTION_REFUSED"),
        rec(4, outcome=ApiRequestOutcome.NETWORK_FAILURE,
            failure="net::ERR_BLOCKED_BY_CLIENT", blocked=True),
        rec(5, outcome=ApiRequestOutcome.INCOMPLETE),
    ]
    assert [r.sequence for r in failed_calls(records)] == [2, 3, 4]
    assert [r.sequence for r in failed_calls(records, min_status=400)] == [1, 2, 3, 4]
    assert [r.sequence for r in failed_calls(records, ignore_blocked=True)] == [2, 3]
    assert [r.sequence for r in in_flight(records)] == [5]


def test_descriptions_are_single_line_and_use_the_redacted_endpoint():
    ok = rec(3, method="POST", path="/checkout?token=[REDACTED]", status=201, duration=85)
    assert describe_call(ok) == f"#3 POST {BASE}/checkout?token=[REDACTED] -> 201 in 85 ms"
    blocked = rec(4, outcome=ApiRequestOutcome.NETWORK_FAILURE,
                  failure="net::ERR_BLOCKED_BY_CLIENT", blocked=True)
    assert "blocked by policy" in describe_call(blocked)
    pending = rec(5, outcome=ApiRequestOutcome.INCOMPLETE)
    assert describe_call(pending).endswith("-> still in flight")
    many = [rec(i) for i in range(8)]
    assert list_calls(many).endswith("... and 3 more")
    assert list_calls([]) == "none"

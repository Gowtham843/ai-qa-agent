"""Unit tests for the passive API monitor, using fake Playwright objects and a fake clock."""

import json

import pytest

from ai_qa_agent.models import ApiRequestOutcome
from ai_qa_agent.web_network_monitor import REDACTED, ApiMonitor, redact_url


class FakeRequest:
    def __init__(self, url, method="GET", resource_type="fetch", failure=None):
        self.url = url
        self.method = method
        self.resource_type = resource_type
        self.failure = failure


class FakeResponse:
    def __init__(self, request, status):
        self.request = request
        self.status = status


class FakeClock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


def _monitor(**kwargs):
    clock = FakeClock()
    monitor = ApiMonitor(
        "scenario-01", monotonic=clock, wall_clock=lambda: 1_767_225_600.0, **kwargs
    )
    return monitor, clock


# Synthetic, unsigned test token (its "signature" part is base64 for "signature123").
JWT = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.c2lnbmF0dXJlMTIz"  # pragma: allowlist secret


# -- redaction ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://api.example.com/v1/items", "https://api.example.com/v1/items"),
        (
            "https://api.example.com/v1/items?token=abc&page=2",
            f"https://api.example.com/v1/items?token={REDACTED}&page={REDACTED}",
        ),
        ("https://api.example.com/a#access_token=xyz", "https://api.example.com/a"),
        ("http://127.0.0.1:8000/x?e=user%40mail.com", f"http://127.0.0.1:8000/x?e={REDACTED}"),
        ("https://user:pw@api.example.com/x", "https://api.example.com/x"),  # pragma: allowlist secret
        ("https://api.example.com", "https://api.example.com/"),
        (
            "https://api.example.com/reset/" + JWT,
            f"https://api.example.com/reset/{REDACTED}",
        ),
        (
            "https://api.example.com/files/8f14e45fceea167a5a36dedd4bea2543/download",
            f"https://api.example.com/files/{REDACTED}/download",
        ),
        (
            "https://api.example.com/users/12345/orders",
            "https://api.example.com/users/12345/orders",
        ),
        ("data:text/plain,secret", REDACTED),
        ("https://api.example.com:badport/", REDACTED),
    ],
)
def test_redact_url(url, expected):
    assert redact_url(url) == expected


# -- classification -------------------------------------------------------------------------


def test_successful_response_is_recorded_with_status_and_duration():
    monitor, clock = _monitor()
    request = FakeRequest("http://127.0.0.1:8000/api/ok?token=secret", method="POST")
    monitor.on_request(request)
    clock.now += 0.25
    monitor.on_response(FakeResponse(request, 200))
    monitor.on_request_finished(request)

    [record] = monitor.records()
    assert record.outcome == ApiRequestOutcome.HTTP_RESPONSE
    assert record.status == 200
    assert record.duration_ms == 250
    assert record.method == "POST"
    assert record.scenario_id == "scenario-01"
    assert record.endpoint == f"http://127.0.0.1:8000/api/ok?token={REDACTED}"
    assert record.failure is None
    assert record.timestamp == "2026-01-01T00:00:00.000Z"


def test_http_500_is_a_response_not_a_network_failure():
    monitor, _ = _monitor()
    request = FakeRequest("http://127.0.0.1:8000/api/error", resource_type="xhr")
    monitor.on_request(request)
    monitor.on_response(FakeResponse(request, 500))
    monitor.on_request_finished(request)

    [record] = monitor.records()
    assert record.outcome == ApiRequestOutcome.HTTP_RESPONSE
    assert record.status == 500
    assert record.failure is None
    assert record.resource_type == "xhr"


def test_network_failure_has_no_status_and_keeps_error_text():
    monitor, clock = _monitor()
    request = FakeRequest("http://127.0.0.1:9/x", failure="net::ERR_CONNECTION_REFUSED")
    monitor.on_request(request)
    clock.now += 0.01
    monitor.on_request_failed(request)

    [record] = monitor.records()
    assert record.outcome == ApiRequestOutcome.NETWORK_FAILURE
    assert record.status is None
    assert record.failure == "net::ERR_CONNECTION_REFUSED"
    assert record.duration_ms == 10
    assert record.blocked_by_policy is False


def test_policy_block_is_flagged():
    monitor, _ = _monitor()
    request = FakeRequest("http://localhost:8000/x", failure="net::ERR_BLOCKED_BY_CLIENT")
    monitor.on_request(request)
    monitor.on_request_failed(request)
    assert monitor.records()[0].blocked_by_policy is True


def test_pending_request_is_reported_as_incomplete():
    monitor, _ = _monitor()
    monitor.on_request(FakeRequest("http://127.0.0.1:8000/hangs"))
    [record] = monitor.records()
    assert record.outcome == ApiRequestOutcome.INCOMPLETE
    assert record.duration_ms is None and record.status is None


@pytest.mark.parametrize("resource_type", ["document", "image", "script", "stylesheet", "font"])
def test_non_api_requests_are_ignored(resource_type):
    monitor, _ = _monitor()
    request = FakeRequest("http://127.0.0.1:8000/x", resource_type=resource_type)
    monitor.on_request(request)
    monitor.on_request_finished(request)
    assert monitor.records() == []


def test_records_are_capped_and_counted():
    monitor, _ = _monitor(max_records=2)
    requests = [FakeRequest(f"http://127.0.0.1:8000/{i}") for i in range(5)]
    for request in requests:
        monitor.on_request(request)
        monitor.on_request_finished(request)
    assert len(monitor.records()) == 2
    assert monitor.dropped == 3


def test_records_keep_request_order():
    monitor, _ = _monitor()
    first, second = FakeRequest("http://127.0.0.1:8000/1"), FakeRequest("http://127.0.0.1:8000/2")
    monitor.on_request(first)
    monitor.on_request(second)
    monitor.on_request_finished(second)
    monitor.on_request_finished(first)
    assert [r.endpoint.rsplit("/", 1)[1] for r in monitor.records()] == ["1", "2"]


def test_broken_event_objects_never_raise():
    monitor, _ = _monitor()
    monitor.on_request(object())
    monitor.on_response(object())
    monitor.on_request_finished(object())
    monitor.on_request_failed(object())
    assert monitor.records() == []


def test_events_for_unknown_requests_are_ignored():
    monitor, _ = _monitor()
    stray = FakeRequest("http://127.0.0.1:8000/x")
    monitor.on_response(FakeResponse(stray, 200))
    monitor.on_request_finished(stray)
    monitor.on_request_failed(stray)
    assert monitor.records() == []


def test_long_failure_text_is_truncated():
    monitor, _ = _monitor()
    request = FakeRequest("http://127.0.0.1:8000/x", failure="x" * 1000)
    monitor.on_request(request)
    monitor.on_request_failed(request)
    assert len(monitor.records()[0].failure) == 300


def test_record_contains_no_secret_values():
    monitor, _ = _monitor()
    request = FakeRequest("https://api.example.com/v1?api_key=SECRET1&session=SECRET2#SECRET3")
    monitor.on_request(request)
    monitor.on_request_finished(request)
    dumped = json.dumps([r.model_dump(mode="json") for r in monitor.records()])
    assert "SECRET" not in dumped


def test_redact_urls_in_free_text():
    from ai_qa_agent.web_network_monitor import redact_urls_in_text

    text = (
        "Page.goto: net::ERR_BLOCKED_BY_CLIENT at https://api.example.com/x?token=SECRET1 "
        "(see http://127.0.0.1:8000/a#SECRET2)"
    )
    redacted = redact_urls_in_text(text)
    assert "SECRET" not in redacted
    assert "https://api.example.com/x?token=[REDACTED]" in redacted
    assert redact_urls_in_text("about:blank") == "about:blank"
    assert redact_urls_in_text("no urls here") == "no urls here"


def test_browser_start_time_is_used_for_attribution_and_kept_out_of_reports():
    monitor, _ = _monitor()
    request = FakeRequest("http://127.0.0.1:8000/api/ok")
    request.timing = {"startTime": 1_767_225_599_500.25}  # browser clock, epoch ms
    monitor.on_request(request)
    monitor.on_response(FakeResponse(request, 200))
    monitor.on_request_finished(request)
    [record] = monitor.records()
    assert record.started_at_ms == 1_767_225_599_500.25
    assert record.timestamp == "2025-12-31T23:59:59.500Z"
    assert "started_at_ms" not in record.model_dump()


@pytest.mark.parametrize("timing", [None, {"startTime": 0}, {"startTime": -1}, {}])
def test_missing_browser_start_time_falls_back_to_event_arrival(timing):
    monitor, _ = _monitor()
    request = FakeRequest("http://127.0.0.1:8000/x", failure="net::ERR_FAILED")
    if timing is not None:
        request.timing = timing
    monitor.on_request(request)
    monitor.on_request_failed(request)
    assert monitor.records()[0].started_at_ms == 1_767_225_600_000.0


def test_last_request_time_is_tracked_even_when_records_are_dropped():
    monitor, clock = _monitor(max_records=0)
    clock.now = 42.0
    monitor.on_request(FakeRequest("http://127.0.0.1:8000/x"))
    assert monitor.dropped == 1
    assert monitor.last_request_monotonic == 42.0

"""Passive monitoring of fetch/XHR requests made by the page under test.

The monitor only listens to Playwright events. It never intercepts, changes or delays a
request, so it cannot weaken the network guard in ``web_executor`` or affect a run.

What is recorded per request: scenario ID, method, redacted endpoint, resource type,
outcome, HTTP status (when a response arrived), duration, failure text and a timestamp.

What is never recorded: request or response headers (so no Authorization or Cookie
values), request bodies, and query-parameter values. Response bodies are read only when the
scenario contains a JSON body assertion (``capture_bodies=True``): at most ``MAX_BODY_BYTES``
per call, held in memory for the assertion, and never serialised into a report. Redaction happens when a record is created,
so secrets are never held in memory by the monitor, let alone written to a report.

An ``http_response`` outcome only means the server answered. A 200 says nothing about
whether the business operation succeeded, and a 500 is a response, not a network failure.
"""

from __future__ import annotations

import contextlib
import re
import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any
from urllib.parse import parse_qsl, quote, urlsplit

from .models import MAX_WEB_URL_LENGTH, ApiRequestOutcome, ApiRequestRecord

API_RESOURCE_TYPES = frozenset({"fetch", "xhr"})
MAX_API_RECORDS_PER_SCENARIO = 200
MAX_FAILURE_LENGTH = 300
MAX_BODY_BYTES = 64 * 1024
REDACTED = "[REDACTED]"
BLOCKED_BY_CLIENT = "net::ERR_BLOCKED_BY_CLIENT"

# Path segments that look like credentials: JWTs, or long opaque tokens.
_JWT_SEGMENT = re.compile(r"^[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}$")
_TOKEN_SEGMENT = re.compile(r"^[A-Za-z0-9_\-~.%+=]{24,}$")


def redact_url(url: str) -> str:
    """
    Return the URL with every query value replaced, the fragment removed, credentials
    dropped, and secret-looking path segments replaced. Parameter names are kept.
    """
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
        port = parts.port
    except ValueError:
        return REDACTED
    if parts.scheme not in ("http", "https") or not host:
        return REDACTED
    if ":" in host:
        host = f"[{host}]"
    netloc = host if port is None else f"{host}:{port}"

    segments = [
        REDACTED if _looks_secret(segment) else segment for segment in parts.path.split("/")
    ]
    path = "/".join(segments) or "/"

    query = ""
    if parts.query:
        names = [name for name, _ in parse_qsl(parts.query, keep_blank_values=True)]
        query = "?" + "&".join(f"{quote(name, safe='')}={REDACTED}" for name in names)

    redacted = f"{parts.scheme}://{netloc}{path}{query}"
    if len(redacted) > MAX_WEB_URL_LENGTH:
        redacted = redacted[: MAX_WEB_URL_LENGTH - 3] + "..."
    return redacted


_URL_IN_TEXT = re.compile(r"https?://[^\s\"'<>()]+")


def redact_urls_in_text(text: str) -> str:
    """Apply ``redact_url`` to every http(s) URL inside free text (errors, console logs)."""
    return _URL_IN_TEXT.sub(lambda match: redact_url(match.group(0)), text)


def _looks_secret(segment: str) -> bool:
    return bool(_JWT_SEGMENT.match(segment) or _TOKEN_SEGMENT.match(segment))


def _utc_iso(epoch_seconds: float) -> str:
    return (
        datetime.fromtimestamp(epoch_seconds, tz=UTC)
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z")
    )


class _Pending:
    __slots__ = (
        "arrived_ms",
        "endpoint",
        "method",
        "resource_type",
        "sequence",
        "started",
        "status",
        "timestamp",
    )

    def __init__(self, sequence: int, method: str, endpoint: str, resource_type: str,
                 started: float, timestamp: str, arrived_ms: float) -> None:
        self.arrived_ms = arrived_ms
        self.sequence = sequence
        self.method = method
        self.endpoint = endpoint
        self.resource_type = resource_type
        self.started = started
        self.timestamp = timestamp
        self.status: int | None = None


class ApiMonitor:
    """Collects API request records for one scenario (one browser context)."""

    def __init__(
        self,
        scenario_id: str,
        *,
        max_records: int = MAX_API_RECORDS_PER_SCENARIO,
        monotonic: Callable[[], float] = time.monotonic,
        wall_clock: Callable[[], float] = time.time,
        capture_bodies: bool = False,
    ) -> None:
        self.scenario_id = scenario_id
        self._capture_bodies = capture_bodies
        # sequence -> (text or None, note or None); in memory only
        self._bodies: dict[int, tuple[str | None, str | None]] = {}
        self._max_records = max_records
        self._monotonic = monotonic
        self._wall_clock = wall_clock
        # Keyed by the Playwright Request object (identity hash; also keeps it alive).
        self._pending: dict[Any, _Pending] = {}
        self._records: list[ApiRequestRecord] = []
        self._sequence = 0
        self.dropped = 0
        self.last_request_monotonic: float | None = None
        self._browser_start_ms: dict[int, float] = {}

    # -- wiring ---------------------------------------------------------------------

    def attach(self, context: Any) -> None:
        """Listen to a Playwright browser context. Covers every page in it."""
        context.on("request", self.on_request)
        context.on("response", self.on_response)
        context.on("requestfinished", self.on_request_finished)
        context.on("requestfailed", self.on_request_failed)

    # -- event handlers (never raise) -------------------------------------------------

    def on_request(self, request: Any) -> None:
        with contextlib.suppress(Exception):
            resource_type = request.resource_type
            if resource_type not in API_RESOURCE_TYPES:
                return
            self.last_request_monotonic = self._monotonic()
            if len(self._records) + len(self._pending) >= self._max_records:
                self.dropped += 1
                return
            arrived_ms = self._wall_clock() * 1000
            self._pending[request] = _Pending(
                arrived_ms=arrived_ms,
                sequence=self._sequence,
                method=str(request.method)[:16],
                endpoint=redact_url(request.url),
                resource_type=resource_type,
                started=self._monotonic(),
                timestamp=_utc_iso(arrived_ms / 1000),
            )
            self._sequence += 1

    def on_response(self, response: Any) -> None:
        with contextlib.suppress(Exception):
            pending = self._pending.get(response.request)
            if pending is not None:
                pending.status = int(response.status)

    def on_request_finished(self, request: Any) -> None:
        with contextlib.suppress(Exception):
            pending = self._pending.pop(request, None)
            if pending is None:
                return
            self._remember_browser_start(pending, request)
            if self._capture_bodies:
                self._bodies[pending.sequence] = self._read_body(request)
            self._finish(pending, ApiRequestOutcome.HTTP_RESPONSE, failure=None)

    def _remember_browser_start(self, pending: _Pending, request: Any) -> None:
        """Chromium reports when it started the request (epoch ms); 0/-1 if unknown."""
        with contextlib.suppress(Exception):
            start = float(request.timing["startTime"])
            if start > 0:
                self._browser_start_ms[pending.sequence] = start

    @staticmethod
    def _read_body(request: Any) -> tuple[str | None, str | None]:
        """Bounded, best-effort read of the response body as UTF-8 text."""
        try:
            size = request.sizes().get("responseBodySize", -1)
            if isinstance(size, int) and size > MAX_BODY_BYTES:
                return None, f"response larger than {MAX_BODY_BYTES} bytes"
            response = request.response()
            if response is None:
                return None, "no response object"
            data = response.body()
            if len(data) > MAX_BODY_BYTES:
                return None, f"response larger than {MAX_BODY_BYTES} bytes"
            return data.decode("utf-8"), None
        except UnicodeDecodeError:
            return None, "response is not UTF-8 text"
        except Exception:  # noqa: BLE001 - body gone after navigation, browser closing, ...
            return None, "response body was not available"

    def on_request_failed(self, request: Any) -> None:
        with contextlib.suppress(Exception):
            pending = self._pending.pop(request, None)
            if pending is None:
                return
            failure = request.failure or "request failed"
            self._finish(pending, ApiRequestOutcome.NETWORK_FAILURE, failure=str(failure))

    # -- results ------------------------------------------------------------------------

    def records(self) -> list[ApiRequestRecord]:
        """Finished records plus still-pending ones (as ``incomplete``), in request order."""
        incomplete = [
            self._record(p, ApiRequestOutcome.INCOMPLETE, failure=None, duration_ms=None)
            for p in self._pending.values()
        ]
        return sorted(self._records + incomplete, key=lambda record: record.sequence)

    def _finish(self, pending: _Pending, outcome: ApiRequestOutcome, failure: str | None) -> None:
        duration_ms = max(0, int((self._monotonic() - pending.started) * 1000))
        self._records.append(self._record(pending, outcome, failure, duration_ms))

    def _record(
        self,
        pending: _Pending,
        outcome: ApiRequestOutcome,
        failure: str | None,
        duration_ms: int | None,
    ) -> ApiRequestRecord:
        if failure is not None and len(failure) > MAX_FAILURE_LENGTH:
            failure = failure[: MAX_FAILURE_LENGTH - 3] + "..."
        started_at_ms = self._browser_start_ms.get(pending.sequence, pending.arrived_ms)
        body_text, body_note = self._bodies.get(pending.sequence, (None, None))
        return ApiRequestRecord(
            scenario_id=self.scenario_id,
            sequence=pending.sequence,
            method=pending.method,
            endpoint=pending.endpoint,
            resource_type=pending.resource_type,
            outcome=outcome,
            status=pending.status,
            duration_ms=duration_ms,
            failure=failure,
            blocked_by_policy=failure is not None and BLOCKED_BY_CLIENT in failure,
            timestamp=_utc_iso(started_at_ms / 1000),
            started_at_ms=started_at_ms,
            body_text=body_text,
            body_note=body_note,
        )

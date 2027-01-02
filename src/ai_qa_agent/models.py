import re
from enum import StrEnum
from typing import ClassVar
from urllib.parse import urlsplit

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictFloat,
    StrictInt,
    StrictStr,
    computed_field,
    field_validator,
    model_validator,
)


class ScenarioType(StrEnum):
    POSITIVE = "positive"
    NEGATIVE = "negative"
    BOUNDARY = "boundary"
    REGRESSION = "regression"


class TestScenario(BaseModel):
    # Named "Test..." for the domain, not a pytest test class; tell pytest not to collect it.
    __test__: ClassVar[bool] = False

    title: str = Field(min_length=3, max_length=160)
    scenario_type: ScenarioType
    rationale: str = Field(min_length=3)
    preconditions: list[str] = Field(default_factory=list)
    steps: list[str] = Field(min_length=1)
    expected_result: str = Field(min_length=3)


class ScenarioPlan(BaseModel):
    summary: str
    scenarios: list[TestScenario] = Field(min_length=1)


class TestExecutionResult(BaseModel):
    # Named "Test..." for the domain, not a pytest test class; tell pytest not to collect it.
    __test__: ClassVar[bool] = False

    command: list[str]
    exit_code: int | None
    stdout: str
    stderr: str
    timed_out: bool = False

    @property
    def passed(self) -> bool:
        return self.exit_code == 0 and not self.timed_out


class SuiteTestSummary(BaseModel):
    """
    Counts from an actual trusted test command run.

    ``total = passed + failed + errors + skipped``. ``executed`` counts tests that ran
    (passed, failed or errored); skipped tests did not run and are counted separately.
    ``failed`` is test failures only; ``errors`` are pytest errors (for example in
    fixtures or collection). ``not_executed`` equals ``skipped`` and is kept for
    compatibility with earlier reports.
    """

    executed: int = Field(ge=0)
    passed: int = Field(ge=0)
    failed: int = Field(ge=0)
    not_executed: int = Field(ge=0)
    errors: int = Field(default=0, ge=0)
    skipped: int = Field(default=0, ge=0)
    total: int = Field(default=0, ge=0)
    suite_ran: bool = False
    timed_out: bool = False
    note: str | None = None


class QAReport(BaseModel):
    title: str
    summary: str
    plan: ScenarioPlan | None = None
    planning_source: str | None = None
    scenario_count_planned: int = Field(default=0, ge=0)
    scenario_count_executed: int = Field(default=0, ge=0)
    scenario_count_not_executed: int = Field(default=0, ge=0)
    suite_summary: SuiteTestSummary | None = None
    execution: TestExecutionResult | None = None
    limitations: list[str] = Field(default_factory=list)


class QAPipelineResult(BaseModel):
    bounded_diff: str
    changed_paths: list[str]
    planning_source: str
    plan: ScenarioPlan
    execution: TestExecutionResult
    suite_summary: SuiteTestSummary
    report: QAReport


# ---------------------------------------------------------------------------
# Web QA models (Day 1). Scenarios are data interpreted by web_executor; they
# never contain code. Every field is bounded so untrusted input stays small.
# ---------------------------------------------------------------------------

MAX_WEB_URL_LENGTH = 2048
MAX_WEB_SELECTOR_LENGTH = 300
MAX_WEB_TEXT_LENGTH = 500
MAX_WEB_STEPS_PER_SCENARIO = 25
MAX_WEB_ERROR_LENGTH = 1000
MAX_SCROLL_AMOUNT_PX = 5000
MAX_API_PATH_PATTERN_LENGTH = 300
MAX_API_PATH_WILDCARDS = 10
MAX_API_DURATION_MS = 120_000
MAX_JSON_PATH_LENGTH = 200
MAX_JSON_EXPECTED_LENGTH = 200
# Dot-separated object keys or list indexes: order.items.0.id (no brackets, wildcards or quoting)
JSON_PATH_PATTERN = re.compile(r"[A-Za-z0-9_-]+(\.[A-Za-z0-9_-]+)*")
MAX_WEB_EVIDENCE_LENGTH = 500

_FORBIDDEN_SELECTOR_PREFIXES = ("internal:", "javascript:", "_react=", "_vue=")


class WebAction(StrEnum):
    GOTO = "goto"
    CLICK = "click"
    FILL = "fill"
    EXPECT_TEXT = "expect_text"
    EXPECT_VISIBLE = "expect_visible"
    EXPECT_STATUS = "expect_status"
    SCROLL = "scroll"
    EXPECT_API_CALL = "expect_api_call"
    EXPECT_NO_FAILED_API_CALLS = "expect_no_failed_api_calls"


# Steps that act on the page. ``expect_api_call`` with ``since: last_action`` only
# considers API calls that started after the most recent of these steps began.
WEB_PAGE_ACTIONS = frozenset({"goto", "click", "fill", "scroll"})


class ApiMethod(StrEnum):
    GET = "GET"
    POST = "POST"
    PUT = "PUT"
    PATCH = "PATCH"
    DELETE = "DELETE"
    HEAD = "HEAD"
    OPTIONS = "OPTIONS"


class ApiCallWindow(StrEnum):
    LAST_ACTION = "last_action"  # calls that started after the latest goto/click/fill/scroll began
    SCENARIO = "scenario"  # every call since the scenario started


class ApiStatusClass(StrEnum):
    INFORMATIONAL = "1xx"
    SUCCESS = "2xx"
    REDIRECT = "3xx"
    CLIENT_ERROR = "4xx"
    SERVER_ERROR = "5xx"


class ScrollDirection(StrEnum):
    UP = "up"
    DOWN = "down"
    LEFT = "left"
    RIGHT = "right"


_WEB_STEP_FIELDS = (
    "url",
    "selector",
    "value",
    "text",
    "status",
    "direction",
    "amount",
    "method",
    "path",
    "status_class",
    "max_duration_ms",
    "since",
    "min_status",
    "ignore_blocked",
    "json_path",
    "json_equals",
    "json_exists",
)

# action -> (required fields, allowed fields)
_WEB_ACTION_FIELDS: dict[WebAction, tuple[frozenset[str], frozenset[str]]] = {
    WebAction.GOTO: (frozenset({"url"}), frozenset({"url"})),
    WebAction.CLICK: (frozenset({"selector"}), frozenset({"selector"})),
    WebAction.FILL: (frozenset({"selector", "value"}), frozenset({"selector", "value"})),
    WebAction.EXPECT_TEXT: (frozenset(), frozenset({"selector", "text"})),
    WebAction.EXPECT_VISIBLE: (frozenset({"selector"}), frozenset({"selector"})),
    WebAction.EXPECT_STATUS: (frozenset({"status"}), frozenset({"status"})),
    WebAction.SCROLL: (
        frozenset({"direction", "amount"}),
        frozenset({"direction", "amount", "selector"}),
    ),
    WebAction.EXPECT_API_CALL: (
        frozenset({"path"}),
        frozenset(
            {
                "path", "method", "status", "status_class", "max_duration_ms", "since",
                "json_path", "json_equals", "json_exists",
            }
        ),
    ),
    WebAction.EXPECT_NO_FAILED_API_CALLS: (
        frozenset(),
        frozenset({"min_status", "ignore_blocked"}),
    ),
}


def validate_api_path_pattern(pattern: str) -> str:
    """
    A path pattern matched against the *redacted* request path, one segment at a time.
    ``*`` matches any characters within a single segment (never ``/``). No regex.
    """
    if not pattern.startswith("/"):
        raise ValueError("path must start with '/'")
    if _has_control_chars(pattern) or any(ch.isspace() for ch in pattern):
        raise ValueError("path must not contain whitespace or control characters")
    if "?" in pattern or "#" in pattern:
        raise ValueError("path must not contain a query or fragment (query values are redacted)")
    if "**" in pattern:
        raise ValueError("'**' is not supported; '*' matches within one path segment")
    if pattern.count("*") > MAX_API_PATH_WILDCARDS:
        raise ValueError(f"path may contain at most {MAX_API_PATH_WILDCARDS} '*' wildcards")
    return pattern


def _has_control_chars(value: str) -> bool:
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in value)


def validate_web_url(url: str) -> str:
    """Accept only absolute http(s) URLs without credentials or control characters."""
    if _has_control_chars(url) or any(ch.isspace() for ch in url):
        raise ValueError("URL must not contain whitespace or control characters")
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https"):
        raise ValueError("URL scheme must be http or https")
    if not parts.hostname:
        raise ValueError("URL must include a host")
    if parts.username is not None or parts.password is not None:
        raise ValueError("URL must not contain credentials")
    try:
        parts.port  # noqa: B018 - raises ValueError for an invalid port
    except ValueError as exc:
        raise ValueError(f"URL has an invalid port: {exc}") from exc
    return url


class WebStep(BaseModel):
    """One declarative browser step. Fields not used by the action are rejected."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    action: WebAction
    url: str | None = Field(default=None, min_length=1, max_length=MAX_WEB_URL_LENGTH)
    selector: str | None = Field(default=None, min_length=1, max_length=MAX_WEB_SELECTOR_LENGTH)
    value: str | None = Field(default=None, max_length=MAX_WEB_TEXT_LENGTH)
    text: str | None = Field(default=None, min_length=1, max_length=MAX_WEB_TEXT_LENGTH)
    status: int | None = Field(default=None, ge=100, le=599)
    direction: ScrollDirection | None = None
    # Pixels. Strict so that booleans and numeric strings are rejected, not coerced.
    amount: int | None = Field(default=None, ge=1, le=MAX_SCROLL_AMOUNT_PX, strict=True)
    # expect_api_call
    method: ApiMethod | None = None
    path: str | None = Field(default=None, min_length=1, max_length=MAX_API_PATH_PATTERN_LENGTH)
    status_class: ApiStatusClass | None = None
    max_duration_ms: int | None = Field(
        default=None, ge=1, le=MAX_API_DURATION_MS, strict=True
    )
    since: ApiCallWindow | None = None
    # expect_no_failed_api_calls
    min_status: int | None = Field(default=None, ge=400, le=599, strict=True)
    ignore_blocked: bool | None = Field(default=None, strict=True)
    description: str | None = Field(default=None, max_length=200)
    # expect_api_call, optional JSON response-body check (one field, one comparison)
    json_path: str | None = Field(default=None, min_length=1, max_length=MAX_JSON_PATH_LENGTH)
    json_equals: StrictBool | StrictInt | StrictFloat | StrictStr | None = None
    json_exists: bool | None = Field(default=None, strict=True)

    @field_validator("url")
    @classmethod
    def _check_url(cls, value: str | None) -> str | None:
        return None if value is None else validate_web_url(value)

    @field_validator("path")
    @classmethod
    def _check_path(cls, value: str | None) -> str | None:
        return None if value is None else validate_api_path_pattern(value)

    @field_validator("json_path")
    @classmethod
    def _check_json_path(cls, value: str | None) -> str | None:
        if value is not None and not JSON_PATH_PATTERN.fullmatch(value):
            raise ValueError(
                "json_path must be dot-separated names or list indexes, e.g. order.items.0.id"
            )
        return value

    @field_validator("json_equals")
    @classmethod
    def _check_json_equals(cls, value: object) -> object:
        if isinstance(value, str) and (
            len(value) > MAX_JSON_EXPECTED_LENGTH or _has_control_chars(value)
        ):
            raise ValueError(
                f"json_equals text must be at most {MAX_JSON_EXPECTED_LENGTH} characters "
                "without control characters"
            )
        return value

    @field_validator("selector")
    @classmethod
    def _check_selector(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if not value.strip():
            raise ValueError("selector must not be blank")
        if _has_control_chars(value):
            raise ValueError("selector must not contain control characters")
        if value.strip().lower().startswith(_FORBIDDEN_SELECTOR_PREFIXES):
            raise ValueError("selector engine is not allowed")
        return value

    @field_validator("text", "value")
    @classmethod
    def _check_text(cls, value: str | None) -> str | None:
        if value is not None and _has_control_chars(value.replace("\n", "").replace("\t", "")):
            raise ValueError("text must not contain control characters")
        return value

    @model_validator(mode="after")
    def _check_fields_for_action(self) -> "WebStep":
        required, allowed = _WEB_ACTION_FIELDS[self.action]
        present = {name for name in _WEB_STEP_FIELDS if getattr(self, name) is not None}
        missing = required - present
        if missing:
            raise ValueError(f"action '{self.action}' requires: {', '.join(sorted(missing))}")
        unexpected = present - allowed
        if unexpected:
            raise ValueError(
                f"action '{self.action}' does not accept: {', '.join(sorted(unexpected))}"
            )
        if self.status is not None and self.status_class is not None:
            raise ValueError("use either status or status_class, not both")
        if self.action == WebAction.EXPECT_API_CALL:
            checks = [self.json_equals is not None, self.json_exists is not None]
            if self.json_path is None and any(checks):
                raise ValueError("json_equals / json_exists need json_path")
            if self.json_path is not None and sum(checks) != 1:
                raise ValueError("json_path needs exactly one of json_equals or json_exists")
        return self


class WebScenario(BaseModel):
    """An ordered list of steps. The first step must navigate to a known URL."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str = Field(min_length=3, max_length=120)
    description: str | None = Field(default=None, max_length=500)
    steps: list[WebStep] = Field(min_length=1, max_length=MAX_WEB_STEPS_PER_SCENARIO)

    @model_validator(mode="after")
    def _first_step_navigates(self) -> "WebScenario":
        if self.steps[0].action != WebAction.GOTO:
            raise ValueError("the first step of a scenario must be 'goto'")
        return self


class WebStepStatus(StrEnum):
    PASSED = "passed"
    FAILED = "failed"
    NOT_EXECUTED = "not_executed"


class ApiRequestOutcome(StrEnum):
    HTTP_RESPONSE = "http_response"  # a response arrived, whatever its status (500 included)
    NETWORK_FAILURE = "network_failure"  # no usable response: refused, aborted, blocked...
    INCOMPLETE = "incomplete"  # still pending when the scenario ended


class ApiRequestRecord(BaseModel):
    """One fetch/XHR request seen passively. Never holds headers, cookies or bodies."""

    model_config = ConfigDict(extra="forbid")

    scenario_id: str
    sequence: int = Field(ge=0)
    method: str = Field(max_length=16)
    endpoint: str = Field(max_length=MAX_WEB_URL_LENGTH)  # redacted URL
    resource_type: str = Field(max_length=16)
    outcome: ApiRequestOutcome
    status: int | None = Field(default=None, ge=0, le=999)
    duration_ms: int | None = Field(default=None, ge=0)
    failure: str | None = Field(default=None, max_length=300)
    blocked_by_policy: bool = False
    timestamp: str  # request start, ISO 8601 UTC
    # Precise start time in epoch milliseconds, used to attribute calls to actions. From the
    # browser's own request timing when available (every call that got an HTTP response),
    # otherwise the time the request event reached us. Internal: excluded from reports.
    started_at_ms: float | None = Field(default=None, exclude=True)
    # Bounded response body, held in memory only while the scenario runs, and only when the
    # scenario contains a JSON body assertion. Never serialised, so never in a report.
    body_text: str | None = Field(default=None, exclude=True, repr=False)
    body_note: str | None = Field(default=None, exclude=True)  # why there is no body_text


class WebStepResult(BaseModel):
    index: int = Field(ge=0)
    action: WebAction
    description: str | None = None
    status: WebStepStatus
    error: str | None = Field(default=None, max_length=MAX_WEB_ERROR_LENGTH)
    duration_ms: int = Field(default=0, ge=0)
    screenshot_path: str | None = None
    # What satisfied an API assertion, e.g. "#3 POST http://h/checkout -> 201 in 85 ms".
    # Built only from redacted request metadata.
    evidence: str | None = Field(default=None, max_length=MAX_WEB_EVIDENCE_LENGTH)


class WebScenarioResult(BaseModel):
    scenario_id: str = ""
    name: str
    steps: list[WebStepResult]
    console_errors: list[str] = Field(default_factory=list)
    blocked_requests: list[str] = Field(default_factory=list)
    final_url: str | None = None
    screenshot_path: str | None = None
    video_path: str | None = None  # only with --record-video
    duration_ms: int = Field(default=0, ge=0)
    error: str | None = Field(default=None, max_length=MAX_WEB_ERROR_LENGTH)
    api_requests: list[ApiRequestRecord] = Field(default_factory=list)
    api_requests_dropped: int = Field(default=0, ge=0)

    @property
    def passed(self) -> bool:
        return (
            self.error is None
            and bool(self.steps)
            and all(step.status == WebStepStatus.PASSED for step in self.steps)
        )

    @computed_field  # type: ignore[prop-decorator]
    @property
    def status(self) -> str:
        return "passed" if self.passed else "failed"

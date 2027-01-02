"""Build and write the web QA JSON report (``web_results.json``).

This extends the Day 1 payload instead of replacing it: the original top-level keys
(``planning_source``, ``allowed_origins``, ``scenarios_planned``, ``scenarios_executed``,
``scenarios_passed``, ``results``) keep their meaning, and new keys are added around them.
Bump ``WEB_REPORT_SCHEMA_VERSION`` on any change a consumer would need to know about.

No LLM or API key is involved: every value comes from executed steps and observed events.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from .models import ApiRequestOutcome, WebScenarioResult, WebStepStatus

# 1.1: Day 2 (run ID, status, summary, API records). 1.2: optional ``evidence`` on steps.
# 1.3: optional scenario ``video_path`` (only with --record-video).
WEB_REPORT_SCHEMA_VERSION = "1.3"
REPORT_FILENAME = "web_results.json"


class WebReportSummary(BaseModel):
    scenarios_failed: int = Field(ge=0)
    steps_total: int = Field(ge=0)
    steps_passed: int = Field(ge=0)
    steps_failed: int = Field(ge=0)
    steps_not_executed: int = Field(ge=0)
    api_requests_total: int = Field(ge=0)
    api_http_error_responses: int = Field(ge=0)  # status >= 400: responses, not failures
    api_network_failures: int = Field(ge=0)
    api_blocked_by_policy: int = Field(ge=0)
    api_incomplete: int = Field(ge=0)
    api_requests_dropped: int = Field(ge=0)


class WebRunReport(BaseModel):
    schema_version: str = WEB_REPORT_SCHEMA_VERSION
    report_type: str = "web_qa"
    run_id: str
    generated_at: str
    status: str  # "passed" only if every executed scenario passed
    duration_ms: int = Field(ge=0)
    planning_source: str
    allowed_origins: list[str]
    scenarios_planned: int = Field(ge=0)
    scenarios_executed: int = Field(ge=0)
    scenarios_passed: int = Field(ge=0)
    summary: WebReportSummary
    results: list[dict[str, Any]]


def build_web_report(
    results: Sequence[WebScenarioResult],
    *,
    planning_source: str,
    allowed_origins: Sequence[str],
    scenarios_planned: int,
    duration_ms: int,
    report_dir: Path,
    run_id: str | None = None,
    generated_at: datetime | None = None,
) -> WebRunReport:
    """Assemble the report. Screenshot paths become relative to ``report_dir`` when inside it."""
    generated = generated_at or datetime.now(UTC)
    passed = sum(result.passed for result in results)
    steps = [step for result in results for step in result.steps]
    api = [record for result in results for record in result.api_requests]

    summary = WebReportSummary(
        scenarios_failed=len(results) - passed,
        steps_total=len(steps),
        steps_passed=sum(s.status == WebStepStatus.PASSED for s in steps),
        steps_failed=sum(s.status == WebStepStatus.FAILED for s in steps),
        steps_not_executed=sum(s.status == WebStepStatus.NOT_EXECUTED for s in steps),
        api_requests_total=len(api),
        api_http_error_responses=sum(
            r.outcome == ApiRequestOutcome.HTTP_RESPONSE and (r.status or 0) >= 400 for r in api
        ),
        api_network_failures=sum(r.outcome == ApiRequestOutcome.NETWORK_FAILURE for r in api),
        api_blocked_by_policy=sum(r.blocked_by_policy for r in api),
        api_incomplete=sum(r.outcome == ApiRequestOutcome.INCOMPLETE for r in api),
        api_requests_dropped=sum(result.api_requests_dropped for result in results),
    )
    all_passed = bool(results) and passed == len(results)
    return WebRunReport(
        run_id=run_id or uuid.uuid4().hex,
        generated_at=generated.isoformat(timespec="seconds").replace("+00:00", "Z"),
        status="passed" if all_passed else "failed",
        duration_ms=max(0, duration_ms),
        planning_source=planning_source,
        allowed_origins=list(allowed_origins),
        scenarios_planned=scenarios_planned,
        scenarios_executed=len(results),
        scenarios_passed=passed,
        summary=summary,
        results=[_scenario_entry(result, report_dir) for result in results],
    )


def write_web_report(report: WebRunReport, report_dir: Path) -> Path:
    report_dir.mkdir(parents=True, exist_ok=True)
    path = report_dir / REPORT_FILENAME
    path.write_text(json.dumps(report.model_dump(mode="json"), indent=2), encoding="utf-8")
    return path


def _scenario_entry(result: WebScenarioResult, report_dir: Path) -> dict[str, Any]:
    entry = result.model_dump(mode="json")
    entry["screenshot_path"] = relative_path(result.screenshot_path, report_dir)
    entry["video_path"] = relative_path(result.video_path, report_dir)
    for step in entry["steps"]:
        step["screenshot_path"] = relative_path(step["screenshot_path"], report_dir)
    entry["failure"] = _failure(entry)
    return entry


def _failure(entry: dict[str, Any]) -> dict[str, Any] | None:
    """The first failed step (or scenario-level error), or None for a passed scenario."""
    for step in entry["steps"]:
        if step["status"] == WebStepStatus.FAILED:
            return {
                "step_index": step["index"],
                "action": step["action"],
                "error": step["error"],
                "screenshot_path": step["screenshot_path"],
            }
    if entry.get("error"):
        return {"step_index": None, "action": None, "error": entry["error"],
                "screenshot_path": entry["screenshot_path"]}
    return None


def relative_path(path: str | None, base: Path) -> str | None:
    """Return ``path`` relative to ``base`` (POSIX form) if it lies inside it, else unchanged."""
    if path is None:
        return None
    try:
        return Path(path).resolve().relative_to(base.resolve()).as_posix()
    except ValueError:
        return path

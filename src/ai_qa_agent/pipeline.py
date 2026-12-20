"""End-to-end QA pipeline coordinating diff analysis, planning, execution, and reporting."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from .diff_analyzer import changed_paths, summarize_diff
from .executor import run_tests
from .models import QAPipelineResult, QAReport
from .offline_planner import create_offline_plan
from .pytest_summary import summarize_test_execution
from .reporter import render_report

TRUSTED_TEST_COMMAND: list[str] = [sys.executable, "-m", "pytest", "-q"]
DEFAULT_TEST_TIMEOUT_SECONDS = 120


def run_qa(
    diff: str,
    *,
    acceptance_criteria: str = "",
    output_dir: Path | None = None,
    report_path: Path | None = None,
    json_path: Path | None = None,
    test_timeout_seconds: int = DEFAULT_TEST_TIMEOUT_SECONDS,
    run_tests_fn=run_tests,
) -> QAPipelineResult:
    """
    Run the Phase 1 pipeline: analyze diff, offline plan, trusted tests, report.

    Uses only the repository trusted test command. Optional overrides exist for unit tests.
    """
    if test_timeout_seconds < 1:
        raise ValueError("test_timeout_seconds must be positive")

    bounded_diff = summarize_diff(diff or "")
    paths = changed_paths(bounded_diff)
    plan = create_offline_plan(bounded_diff, acceptance_criteria=acceptance_criteria)
    planning_source = "offline"

    execution = run_tests_fn(
        TRUSTED_TEST_COMMAND,
        timeout_seconds=test_timeout_seconds,
    )
    suite_summary = summarize_test_execution(execution)

    scenario_planned = len(plan.scenarios)
    scenario_executed = 0
    scenario_not_executed = scenario_planned

    title = "AI QA Agent — Phase 1 report"
    report_summary = (
        f"Planning source: **{planning_source}** (no LLM). "
        f"Trusted suite {'timed out' if execution.timed_out else 'finished'} "
        f"with exit code {execution.exit_code!s}."
    )
    limitations = [
        "Scenario plan items are not executed individually in Phase 1.",
        "Only the repository trusted pytest command was run.",
        "The executor is not a security sandbox.",
    ]

    report = QAReport(
        title=title,
        summary=report_summary,
        plan=plan,
        planning_source=planning_source,
        scenario_count_planned=scenario_planned,
        scenario_count_executed=scenario_executed,
        scenario_count_not_executed=scenario_not_executed,
        suite_summary=suite_summary,
        execution=execution,
        limitations=limitations,
    )

    result = QAPipelineResult(
        bounded_diff=bounded_diff,
        changed_paths=paths,
        planning_source=planning_source,
        plan=plan,
        execution=execution,
        suite_summary=suite_summary,
        report=report,
    )

    if output_dir is not None:
        output_dir.mkdir(parents=True, exist_ok=True)
        report_path = report_path or output_dir / "qa_report.md"
        json_path = json_path or output_dir / "qa_result.json"

    if report_path is not None:
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(render_report(report), encoding="utf-8")

    if json_path is not None:
        json_path.parent.mkdir(parents=True, exist_ok=True)
        payload = result.model_dump(mode="json")
        json_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    return result
from pathlib import Path

import pytest

from ai_qa_agent.models import TestExecutionResult
from ai_qa_agent.pipeline import run_qa
from ai_qa_agent.reporter import render_report


def _success_result(stdout: str = "12 passed in 0.05s") -> TestExecutionResult:
    return TestExecutionResult(
        command=["python", "-m", "pytest", "-q"],
        exit_code=0,
        stdout=stdout,
        stderr="",
    )


def _failure_result() -> TestExecutionResult:
    return TestExecutionResult(
        command=["python", "-m", "pytest", "-q"],
        exit_code=1,
        stdout="1 failed, 5 passed in 0.05s",
        stderr="",
    )


def _timeout_result() -> TestExecutionResult:
    return TestExecutionResult(
        command=["python", "-m", "pytest", "-q"],
        exit_code=None,
        stdout="",
        stderr="",
        timed_out=True,
    )


def test_pipeline_successful_execution(tmp_path: Path):
    result = run_qa(
        "+++ b/app.py\n",
        output_dir=tmp_path,
        run_tests_fn=lambda command, timeout_seconds=120: _success_result(),
    )
    assert result.planning_source == "offline"
    assert result.execution.passed
    assert result.suite_summary.passed == 12
    assert result.report.scenario_count_not_executed == len(result.plan.scenarios)
    assert (tmp_path / "qa_report.md").is_file()
    assert (tmp_path / "qa_result.json").is_file()
    rendered = render_report(result.report)
    assert "**Tests passed:** 12" in rendered


def test_pipeline_failed_execution():
    result = run_qa(
        "+++ b/app.py\n",
        run_tests_fn=lambda command, timeout_seconds=120: _failure_result(),
    )
    assert not result.execution.passed
    assert result.suite_summary.failed == 1
    assert result.suite_summary.passed == 5
    rendered = render_report(result.report)
    assert "**Tests failed:** 1" in rendered
    assert "**Status:** FAILED" in rendered


def test_pipeline_timed_out_execution():
    result = run_qa(
        "+++ b/app.py\n",
        run_tests_fn=lambda command, timeout_seconds=120: _timeout_result(),
    )
    assert result.execution.timed_out
    assert not result.execution.passed
    assert result.suite_summary.timed_out
    assert result.suite_summary.executed == 0


def test_pipeline_empty_diff_offline():
    result = run_qa("", run_tests_fn=lambda command, timeout_seconds=120: _success_result("1 passed"))
    assert result.planning_source == "offline"
    assert "Offline plan" in result.plan.summary
    assert result.changed_paths == []


def test_pipeline_does_not_require_openrouter_key(monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    result = run_qa("+++ b/x.py\n", run_tests_fn=lambda c, timeout_seconds=120: _success_result())
    assert result.planning_source == "offline"


def test_report_matches_executor_evidence():
    execution = _failure_result()
    result = run_qa("+++ b/a.py\n", run_tests_fn=lambda c, timeout_seconds=120: execution)
    assert result.report.execution is execution
    assert result.report.suite_summary.failed == 1
    assert result.report.suite_summary.passed == 5


def test_pipeline_rejects_invalid_timeout():
    with pytest.raises(ValueError):
        run_qa("diff", test_timeout_seconds=0, run_tests_fn=lambda c, timeout_seconds=120: _success_result())

def test_pipeline_reports_skipped_tests_in_json_and_markdown(tmp_path: Path):
    import json

    run_qa(
        "+++ b/app.py\n",
        output_dir=tmp_path,
        run_tests_fn=lambda command, timeout_seconds=120: _success_result(
            "171 passed, 35 skipped in 1.3s"
        ),
    )
    suite = json.loads((tmp_path / "qa_result.json").read_text())["suite_summary"]
    assert (suite["total"], suite["passed"], suite["skipped"], suite["executed"]) == (
        206, 171, 35, 171,
    )
    report = (tmp_path / "qa_report.md").read_text()
    assert "**Total tests:** 206" in report
    assert "**Tests skipped (not executed):** 35" in report

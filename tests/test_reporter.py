from ai_qa_agent.models import QAReport, TestExecutionResult
from ai_qa_agent.reporter import render_report


def test_report_uses_actual_runner_exit_code():
    execution = TestExecutionResult(command=["pytest"], exit_code=1,
                                    stdout="1 failed", stderr="")
    rendered = render_report(QAReport(title="QA", summary="Finished", execution=execution))
    assert "**Status:** FAILED" in rendered


def test_report_marks_missing_execution_as_not_executed():
    rendered = render_report(QAReport(title="QA", summary="Plan only"))
    assert "Not executed" in rendered


def test_report_separates_passed_failed_errors_and_skipped():
    from ai_qa_agent.pytest_summary import summarize_test_execution

    execution = TestExecutionResult(
        command=["pytest"], exit_code=1,
        stdout="2 failed, 10 passed, 4 skipped, 1 error in 0.5s", stderr="",
    )
    report = QAReport(
        title="QA", summary="Finished", execution=execution,
        suite_summary=summarize_test_execution(execution),
    )
    rendered = render_report(report)
    assert "**Total tests:** 17" in rendered
    assert "**Tests passed:** 10" in rendered
    assert "**Tests failed:** 2" in rendered
    assert "**Tests with errors:** 1" in rendered
    assert "**Tests skipped (not executed):** 4" in rendered
    assert "**Tests executed:** 13 (passed + failed + errors)" in rendered

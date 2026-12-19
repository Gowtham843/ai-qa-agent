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

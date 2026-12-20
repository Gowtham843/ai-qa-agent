from ai_qa_agent.models import TestExecutionResult
from ai_qa_agent.pytest_summary import summarize_test_execution


def test_parses_pytest_pass_line():
    result = TestExecutionResult(
        command=["pytest"],
        exit_code=0,
        stdout="....\n12 passed in 0.12s",
        stderr="",
    )
    summary = summarize_test_execution(result)
    assert summary.executed == 12
    assert summary.passed == 12
    assert summary.failed == 0


def test_parses_pytest_fail_line():
    result = TestExecutionResult(
        command=["pytest"],
        exit_code=1,
        stdout="= short test summary =\n1 failed, 11 passed in 0.12s",
        stderr="",
    )
    summary = summarize_test_execution(result)
    assert summary.executed == 12
    assert summary.failed == 1
    assert summary.passed == 11
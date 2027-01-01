import pytest

from ai_qa_agent.models import TestExecutionResult
from ai_qa_agent.pytest_summary import summarize_test_execution


def _run(stdout: str, exit_code: int | None = 0, timed_out: bool = False):
    return summarize_test_execution(
        TestExecutionResult(
            command=["pytest"], exit_code=exit_code, stdout=stdout, stderr="",
            timed_out=timed_out,
        )
    )


def _counts(summary):
    return (
        summary.total, summary.passed, summary.failed, summary.errors, summary.skipped,
        summary.executed, summary.not_executed,
    )


def test_parses_pytest_pass_line():
    summary = _run("....\n12 passed in 0.12s")
    assert _counts(summary) == (12, 12, 0, 0, 0, 12, 0)


def test_parses_pytest_fail_line():
    summary = _run("= short test summary =\n1 failed, 11 passed in 0.12s", exit_code=1)
    assert _counts(summary) == (12, 11, 1, 0, 0, 12, 0)


def test_skipped_tests_count_in_total_but_not_as_executed():
    summary = _run("SKIPPED [1] tests/x.py:3: no browser\n171 passed, 35 skipped in 1.3s")
    assert summary.total == 206
    assert summary.passed == 171
    assert summary.skipped == 35
    assert summary.executed == 171
    assert summary.not_executed == 35  # kept for compatibility: equals skipped


def test_errors_are_separate_from_failures():
    summary = _run("2 failed, 1 passed, 1 skipped, 3 errors in 0.4s", exit_code=1)
    assert _counts(summary) == (7, 1, 2, 3, 1, 6, 1)


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("1 error in 0.1s", (1, 0, 0, 1, 0, 1, 0)),
        ("=== 3 passed, 2 skipped, 1 warning in 0.2s ===", (5, 3, 0, 0, 2, 3, 2)),
        ("4 passed, 1 xfailed, 1 xpassed in 0.2s", (4, 4, 0, 0, 0, 4, 0)),
        ("3 skipped in 0.01s", (3, 0, 0, 0, 3, 0, 3)),
        ("5 passed, 2 deselected in 0.1s", (5, 5, 0, 0, 0, 5, 0)),
    ],
)
def test_summary_line_variants(line, expected):
    assert _counts(_run(line)) == expected


def test_total_is_always_the_sum_of_the_parts():
    summary = _run("7 failed, 8 passed, 9 skipped, 2 errors in 1s", exit_code=1)
    assert summary.total == summary.passed + summary.failed + summary.errors + summary.skipped
    assert summary.executed == summary.total - summary.skipped


def test_timeout_reports_no_counts():
    summary = _run("", exit_code=None, timed_out=True)
    assert summary.timed_out
    assert _counts(summary) == (0, 0, 0, 0, 0, 0, 0)


@pytest.mark.parametrize(("exit_code", "passed", "failed"), [(0, 1, 0), (2, 0, 1)])
def test_unparsed_output_falls_back_to_exit_code(exit_code, passed, failed):
    summary = _run("no summary here", exit_code=exit_code)
    assert (summary.total, summary.passed, summary.failed, summary.skipped) == (
        1, passed, failed, 0,
    )
    assert "not parsed" in summary.note

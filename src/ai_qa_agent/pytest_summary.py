"""Parse pytest console output for evidence-based pass/fail counts."""

import re

from .models import SuiteTestSummary, TestExecutionResult

_PASSED = re.compile(r"(\d+)\s+passed")
_FAILED = re.compile(r"(\d+)\s+failed")
_ERROR = re.compile(r"(\d+)\s+error", re.IGNORECASE)


def summarize_test_execution(result: TestExecutionResult) -> SuiteTestSummary:
    """Derive suite counts from runner output. Never invents passes on failure or timeout."""
    if result.timed_out:
        return SuiteTestSummary(
            executed=0,
            passed=0,
            failed=0,
            not_executed=0,
            suite_ran=True,
            timed_out=True,
        )

    parsed_passed, parsed_failed, parsed_errors = _parse_pytest_stdout(result.stdout)
    if parsed_passed is not None or parsed_failed is not None or parsed_errors is not None:
        passed = parsed_passed or 0
        failed = (parsed_failed or 0) + (parsed_errors or 0)
        executed = passed + failed
        return SuiteTestSummary(
            executed=executed,
            passed=passed,
            failed=failed,
            not_executed=0,
            suite_ran=True,
            timed_out=False,
        )

    if result.exit_code is None:
        return SuiteTestSummary(
            executed=0,
            passed=0,
            failed=0,
            not_executed=0,
            suite_ran=True,
            timed_out=False,
        )

    if result.exit_code == 0:
        return SuiteTestSummary(
            executed=1,
            passed=1,
            failed=0,
            not_executed=0,
            suite_ran=True,
            timed_out=False,
            note="Pytest summary not parsed; treated as one successful run (exit code 0).",
        )

    return SuiteTestSummary(
        executed=1,
        passed=0,
        failed=1,
        not_executed=0,
        suite_ran=True,
        timed_out=False,
        note="Pytest summary not parsed; treated as one failed run (non-zero exit code).",
    )


def _parse_pytest_stdout(stdout: str) -> tuple[int | None, int | None, int | None]:
    if not stdout.strip():
        return None, None, None
    tail = stdout.strip().splitlines()[-1]
    passed = _int_match(_PASSED, tail)
    failed = _int_match(_FAILED, tail)
    errors = _int_match(_ERROR, tail)
    if passed is None and failed is None and errors is None:
        return None, None, None
    return passed, failed, errors


def _int_match(pattern: re.Pattern[str], text: str) -> int | None:
    match = pattern.search(text)
    return int(match.group(1)) if match else None
"""Parse pytest console output for evidence-based test counts."""

import re

from .models import SuiteTestSummary, TestExecutionResult

# Matched against pytest's final summary line, e.g. "1 failed, 11 passed, 3 skipped in 0.5s".
# "xfailed"/"xpassed" do not match these patterns (the letter x sits between the number
# and the word), so expected failures are not miscounted as failures or passes.
_COUNT_PATTERNS = {
    "passed": re.compile(r"(\d+)\s+passed"),
    "failed": re.compile(r"(\d+)\s+failed"),
    "errors": re.compile(r"(\d+)\s+errors?\b", re.IGNORECASE),
    "skipped": re.compile(r"(\d+)\s+skipped"),
}


def summarize_test_execution(result: TestExecutionResult) -> SuiteTestSummary:
    """Derive suite counts from runner output. Never invents passes on failure or timeout."""
    if result.timed_out:
        return _summary(timed_out=True)

    counts = _parse_pytest_stdout(result.stdout)
    if counts is not None:
        return _summary(**counts)

    if result.exit_code is None:
        return _summary()

    if result.exit_code == 0:
        return _summary(
            passed=1,
            note="Pytest summary not parsed; treated as one successful run (exit code 0).",
        )

    return _summary(
        failed=1,
        note="Pytest summary not parsed; treated as one failed run (non-zero exit code).",
    )


def _summary(
    *,
    passed: int = 0,
    failed: int = 0,
    errors: int = 0,
    skipped: int = 0,
    timed_out: bool = False,
    note: str | None = None,
) -> SuiteTestSummary:
    executed = passed + failed + errors
    return SuiteTestSummary(
        executed=executed,
        passed=passed,
        failed=failed,
        errors=errors,
        skipped=skipped,
        not_executed=skipped,
        total=executed + skipped,
        suite_ran=True,
        timed_out=timed_out,
        note=note,
    )


def _parse_pytest_stdout(stdout: str) -> dict[str, int] | None:
    if not stdout.strip():
        return None
    tail = stdout.strip().splitlines()[-1]
    counts = {name: _int_match(pattern, tail) for name, pattern in _COUNT_PATTERNS.items()}
    if all(value is None for value in counts.values()):
        return None
    return {name: value or 0 for name, value in counts.items()}


def _int_match(pattern: re.Pattern[str], text: str) -> int | None:
    match = pattern.search(text)
    return int(match.group(1)) if match else None

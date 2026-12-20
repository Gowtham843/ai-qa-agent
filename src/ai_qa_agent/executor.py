import subprocess

from .models import TestExecutionResult


def run_tests(command: list[str], timeout_seconds: int = 120) -> TestExecutionResult:
    """Run a configured command. This is not a sandbox for untrusted code."""
    if not command or any(not isinstance(part, str) or not part for part in command):
        raise ValueError("command must be a non-empty list of non-empty strings")
    if timeout_seconds < 1:
        raise ValueError("timeout_seconds must be positive")
    try:
        completed = subprocess.run(command, capture_output=True, text=True,
                                   timeout=timeout_seconds, check=False)
        return TestExecutionResult(command=command, exit_code=completed.returncode,
                                   stdout=completed.stdout, stderr=completed.stderr)
    except subprocess.TimeoutExpired as exc:
        stdout = exc.stdout.decode(errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        stderr = exc.stderr.decode(errors="replace") if isinstance(exc.stderr, bytes) else (exc.stderr or "")
        return TestExecutionResult(command=command, exit_code=None, stdout=stdout,
                                   stderr=stderr, timed_out=True)

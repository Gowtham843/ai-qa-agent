from ai_qa_agent.executor import run_tests


def test_executor_captures_success():
    result = run_tests(["python", "-c", "print('ok')"])
    assert result.passed
    assert result.stdout.strip() == "ok"


def test_executor_captures_failure():
    result = run_tests(["python", "-c", "raise SystemExit(3)"])
    assert result.exit_code == 3
    assert not result.passed


def test_executor_handles_timeout():
    result = run_tests(["python", "-c", "import time; time.sleep(1)"], timeout_seconds=0.1)
    assert result.timed_out
    assert not result.passed

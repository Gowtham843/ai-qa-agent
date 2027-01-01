"""Domain classes named "Test..." must not be collected by pytest."""

import subprocess
import sys

from ai_qa_agent.models import TestExecutionResult, TestScenario

FIXED = """
from ai_qa_agent.models import TestExecutionResult, TestScenario

def test_uses_models():
    assert TestExecutionResult and TestScenario
"""

CONTROL = """
from pydantic import BaseModel

class TestSomething(BaseModel):
    value: int = 1

def test_uses_model():
    assert TestSomething().value == 1
"""


def _collect(tmp_path, source: str) -> subprocess.CompletedProcess:
    test_file = tmp_path / "test_probe.py"
    test_file.write_text(source, encoding="utf-8")
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--rootdir",
         str(tmp_path), "-W", "error::pytest.PytestCollectionWarning", str(test_file)],
        check=False, capture_output=True, text=True, timeout=60, cwd=tmp_path,
    )


def test_domain_models_are_not_collected(tmp_path):
    result = _collect(tmp_path, FIXED)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "1 passed" in result.stdout


def test_control_model_without_opt_out_would_trigger_the_warning(tmp_path):
    result = _collect(tmp_path, CONTROL)
    assert result.returncode != 0
    assert "PytestCollectionWarning" in result.stdout + result.stderr


def test_public_api_is_unchanged():
    assert TestExecutionResult.__test__ is False and TestScenario.__test__ is False
    assert list(TestExecutionResult.model_fields) == [
        "command", "exit_code", "stdout", "stderr", "timed_out",
    ]
    assert "__test__" not in TestScenario.model_fields
    result = TestExecutionResult(command=["x"], exit_code=0, stdout="", stderr="")
    assert result.passed
    assert "__test__" not in result.model_dump()

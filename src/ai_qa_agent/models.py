from enum import StrEnum
from pydantic import BaseModel, Field


class ScenarioType(StrEnum):
    POSITIVE = "positive"
    NEGATIVE = "negative"
    BOUNDARY = "boundary"
    REGRESSION = "regression"


class TestScenario(BaseModel):
    title: str = Field(min_length=3, max_length=160)
    scenario_type: ScenarioType
    rationale: str = Field(min_length=3)
    preconditions: list[str] = Field(default_factory=list)
    steps: list[str] = Field(min_length=1)
    expected_result: str = Field(min_length=3)


class ScenarioPlan(BaseModel):
    summary: str
    scenarios: list[TestScenario] = Field(min_length=1)


class TestExecutionResult(BaseModel):
    command: list[str]
    exit_code: int | None
    stdout: str
    stderr: str
    timed_out: bool = False

    @property
    def passed(self) -> bool:
        return self.exit_code == 0 and not self.timed_out


class QAReport(BaseModel):
    title: str
    summary: str
    execution: TestExecutionResult | None = None
    limitations: list[str] = Field(default_factory=list)

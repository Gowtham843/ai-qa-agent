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


class SuiteTestSummary(BaseModel):
    """Counts from an actual trusted test command run."""

    executed: int = Field(ge=0)
    passed: int = Field(ge=0)
    failed: int = Field(ge=0)
    not_executed: int = Field(ge=0)
    suite_ran: bool = False
    timed_out: bool = False
    note: str | None = None


class QAReport(BaseModel):
    title: str
    summary: str
    plan: ScenarioPlan | None = None
    planning_source: str | None = None
    scenario_count_planned: int = Field(default=0, ge=0)
    scenario_count_executed: int = Field(default=0, ge=0)
    scenario_count_not_executed: int = Field(default=0, ge=0)
    suite_summary: SuiteTestSummary | None = None
    execution: TestExecutionResult | None = None
    limitations: list[str] = Field(default_factory=list)


class QAPipelineResult(BaseModel):
    bounded_diff: str
    changed_paths: list[str]
    planning_source: str
    plan: ScenarioPlan
    execution: TestExecutionResult
    suite_summary: SuiteTestSummary
    report: QAReport

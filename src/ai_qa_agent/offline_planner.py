"""Deterministic test planning without an LLM."""

from .diff_analyzer import changed_paths
from .models import ScenarioPlan, ScenarioType, TestScenario


def create_offline_plan(bounded_diff: str, *, acceptance_criteria: str = "") -> ScenarioPlan:
    """Build a scenario plan from diff metadata only. Does not claim AI was used."""
    paths = changed_paths(bounded_diff)
    ac_note = acceptance_criteria.strip()

    if not bounded_diff.strip():
        summary = (
            "Offline plan: no diff content supplied. "
            "Recommend running the trusted regression suite before merge."
        )
        scenarios = [
            TestScenario(
                title="Full regression suite",
                scenario_type=ScenarioType.REGRESSION,
                rationale="Empty diff provides no change signal; verify existing behavior.",
                preconditions=["Trusted test command is configured for this repository."],
                steps=["Run the repository trusted pytest suite.", "Review failures against baseline."],
                expected_result="Suite completes with exit code reflecting actual pass/fail counts.",
            )
        ]
        return ScenarioPlan(summary=summary, scenarios=scenarios)

    if not paths:
        summary = (
            "Offline plan: diff present but no changed file paths detected. "
            "Recommend targeted and regression checks."
        )
        scenarios = [
            TestScenario(
                title="Verify diff parsing and regression",
                scenario_type=ScenarioType.REGRESSION,
                rationale="Changed paths could not be extracted; still validate project health.",
                steps=["Inspect the raw diff manually.", "Run the trusted pytest suite."],
                expected_result="Maintainers confirm expected files changed; suite reflects real results.",
            )
        ]
    else:
        path_preview = ", ".join(paths[:8])
        if len(paths) > 8:
            path_preview += f", … (+{len(paths) - 8} more)"
        summary = (
            f"Offline plan: {len(paths)} changed path(s) ({path_preview}). "
            "Scenarios are planning notes only until explicitly executed."
        )
        scenarios = []
        for path in paths[:12]:
            scenarios.append(
                TestScenario(
                    title=f"Regression after change to {path}",
                    scenario_type=ScenarioType.REGRESSION,
                    rationale=f"File `{path}` was modified; existing behavior may be affected.",
                    preconditions=[f"Change under review includes `{path}`."],
                    steps=[
                        f"Review the diff hunk(s) for `{path}`.",
                        "Run the trusted repository test suite.",
                        "Add or update automated tests if gaps are found (human review required).",
                    ],
                    expected_result="Suite exit code and logs show whether behavior still holds.",
                )
            )
        if ac_note:
            scenarios.append(
                TestScenario(
                    title="Acceptance criteria checklist",
                    scenario_type=ScenarioType.POSITIVE,
                    rationale="Supplied acceptance criteria should guide manual verification.",
                    preconditions=["Acceptance criteria provided by author."],
                    steps=[
                        "Read acceptance criteria as untrusted text.",
                        "Map each criterion to an existing or future automated test.",
                        "Run the trusted suite; do not mark criteria met without evidence.",
                    ],
                    expected_result="Each criterion is either covered by passing tests or marked not verified.",
                )
            )
        scenarios.append(
            TestScenario(
                title="Negative and boundary smoke",
                scenario_type=ScenarioType.NEGATIVE,
                rationale="Changes near validation or error paths warrant error-handling checks.",
                steps=[
                    "Identify APIs or functions touched by the diff.",
                    "Run trusted tests; extend coverage in a follow-up if missing.",
                ],
                expected_result="Invalid inputs still fail predictably where tests exist.",
            )
        )

    return ScenarioPlan(summary=summary, scenarios=scenarios)
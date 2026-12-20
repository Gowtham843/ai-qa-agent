from ai_qa_agent.offline_planner import create_offline_plan


def test_offline_plan_empty_diff():
    plan = create_offline_plan("")
    assert "Offline plan" in plan.summary
    assert len(plan.scenarios) >= 1


def test_offline_plan_lists_changed_paths():
    diff = "diff --git a/foo.py b/foo.py\n+++ b/foo.py\n@@\n+x"
    plan = create_offline_plan(diff)
    assert any("foo.py" in scenario.title for scenario in plan.scenarios)
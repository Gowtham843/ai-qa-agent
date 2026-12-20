import pytest

from ai_qa_agent.diff_analyzer import changed_paths, summarize_diff


def test_changed_paths_reads_modified_path():
    diff = "diff --git a/a.py b/a.py\n+++ b/a.py\n@@ -1 +1 @@\n-x\n+y"
    assert changed_paths(diff) == ["a.py"]


def test_changed_paths_ignores_deleted_file():
    assert changed_paths("+++ /dev/null") == []


def test_summarize_diff_marks_truncation():
    assert "TRUNCATED" in summarize_diff("abcdef", max_chars=3)


def test_summarize_diff_rejects_invalid_limit():
    with pytest.raises(ValueError):
        summarize_diff("abc", max_chars=0)

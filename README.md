# AI QA Agent

An open-source QA assistant for pull requests. The intended workflow is: inspect a diff, plan test scenarios, execute trusted tests, and publish a report based on real runner evidence.

**Status: Phase 1 pipeline.** A deterministic end-to-end path runs without an OpenRouter API key. PR automation, AI planning in CI, sandboxed generated-test execution, Playwright/Appium demos, and LangGraph orchestration are not implemented yet.

## Phase 1 pipeline

The pipeline connects existing library modules into one command:

1. Accept a unified Git diff (file or stdin).
2. Bound and analyze the diff (`summarize_diff`, `changed_paths`).
3. Build a **deterministic offline** scenario plan (no LLM; planning source is labeled `offline`).
4. Run the **trusted** repository test command: `python -m pytest -q` (not loaded from untrusted YAML).
5. Parse pytest output when possible for pass/fail counts; never mark tests passed without runner evidence.
6. Write `qa_report.md` and `qa_result.json` under the output directory.

Scenario plan entries are **planned only** in Phase 1—they are not executed individually. Pass/fail counts refer to the trusted pytest suite.

The subprocess executor is **not** a security sandbox. Do not run untrusted or generated commands with it. See `docs/SECURITY.md`.

### Run the pipeline

Requires Python 3.11+.

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -e ".[dev]"
```

Run against a diff file:

```bash
python -m ai_qa_agent --diff path/to/changes.patch --output-dir qa_output
```

Or pipe a diff:

```bash
git diff | python -m ai_qa_agent --output-dir qa_output
```

Exit code is `0` when the trusted suite passes, `1` when it fails or times out.

### Not implemented yet

- GitHub PR workflows and comments
- Optional OpenRouter planning wired into `run_qa()`
- Generated test code execution
- Sandboxed execution of untrusted PR code
- Playwright, Appium, LangGraph

## Quick start (development)

```bash
pytest
ruff check src tests sample_shop_api
```

Run the sample API with:

```bash
uvicorn sample_shop_api.app:app --reload
```

## OpenRouter (optional, future phases)

Set `OPENROUTER_API_KEY` and optionally `OPENROUTER_MODEL` for LLM-based planning via `create_plan()` in `planner.py`. Phase 1 does not require these variables. Never commit credentials.

## Principles

- The test runner, not the LLM, is the source of truth for pass/fail.
- A scenario plan is not an executed test.
- Untrusted PR code must never run in a privileged job with secrets.
- Generated code must not be executed before sandboxing and review.
- Start with explicit Python modules; introduce LangGraph when branching, retries, checkpoints, or human approval justify it.

See `docs/ARCHITECTURE.md` and `docs/SECURITY.md`.
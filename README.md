# AI QA Agent

An open-source QA assistant for pull requests. The intended workflow is: inspect a diff, plan test scenarios, execute trusted tests, and publish a report based on real runner evidence.

**Status: Phase 1 pipeline + Web QA engine (Day 1).** A deterministic end-to-end path runs without an OpenRouter API key. An optional Playwright engine runs deterministic, declarative web scenarios in headless Chromium. PR automation, AI planning, sandboxed generated-test execution, mobile testing and LangGraph orchestration are not implemented yet.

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
- AI-planned web scenarios, web results in `qa_report.md`
- Appium/mobile testing, LangGraph

## Web QA engine (Day 1, optional)

Runs declarative web scenarios in headless Chromium and records per-step evidence.
Scenarios are validated data, never code: each step is one of `goto`, `click`, `fill`,
`expect_text`, `expect_visible`, `expect_status`. No scenario field is ever evaluated as
Python, JavaScript or shell.

| Module | Role |
| --- | --- |
| `models.py` | `WebStep`, `WebScenario`, `WebStepResult`, `WebScenarioResult` with field and length limits (25 steps per scenario, absolute http(s) URLs only) |
| `web_offline_planner.py` | Deterministic checks for one page: loads with status 200, has a title, expected texts visible, important elements visible |
| `web_policy.py` | Allowed-origin list plus a block on cloud metadata and private/internal addresses; loopback only with `allow_localhost` |
| `web_executor.py` | Runs scenarios in Playwright with navigation, action and scenario timeouts; screenshots on failure; console errors; blocked requests |
| `web_cli.py` | `python -m ai_qa_agent.web_cli`, writes `web_results.json` and screenshots |

`expect_text` with selector `title` checks the document title. Without `text` it checks
that the element (or title) is not empty. `expect_status` checks the status of the latest
main-frame document response (from `goto` or a form submission).

### Install (optional extra)

Playwright is not needed for Phase 1. To use the web engine:

```bash
pip install -e ".[dev,web]"
python -m playwright install chromium
# Linux only, if Chromium fails to start because system libraries are missing:
python -m playwright install --with-deps chromium
```

Without the extra, browser tests are skipped and everything else works as before.

### Run the demo

Terminal 1, start the sample shop (HTML pages at `/`, `/shop/products/{id}`, checkout form):

```bash
uvicorn sample_shop_api.app:app --host 127.0.0.1 --port 8000
```

Terminal 2, run the offline web plan plus the example checkout scenarios:

```bash
python -m ai_qa_agent.web_cli \
  --url http://127.0.0.1:8000/ \
  --allow-localhost \
  --expect-title "Sample Shop" \
  --expect-text "Welcome to the demo store." \
  --selector "[data-testid=product-list]" \
  --scenarios examples/sample_shop_checkout.json \
  --output-dir qa_output/web
```

Results go to `qa_output/web/web_results.json`; failure screenshots go to
`qa_output/web/screenshots/`. Exit code: `0` all passed, `1` any failed, `2` setup or
input error. To see a failure with a screenshot, add `--selector "#missing"`.

The browser may only contact the origins given with `--allowed-origin` (default: the
origin of `--url`). `--allow-localhost` is required for a local app, because loopback is
blocked by default.

### Web security notes

The web engine is **not** a security sandbox. It blocks requests (including redirect hops)
to origins outside the allow-list, cloud metadata endpoints, and private/internal
addresses, but: DNS is resolved separately by the guard and by Chromium (no full
DNS-rebinding protection); redirects inside web workers are not checked; the tested
site's own JavaScript runs; Chromium's OS sandbox is off by default (Playwright's
default). Only point it at applications you are willing to load in a browser. See
`docs/SECURITY.md`.

## Quick start (development)

```bash
pytest                      # browser tests run only if the [web] extra and Chromium are installed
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
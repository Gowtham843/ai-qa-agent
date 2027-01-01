# AI QA Agent

An open-source QA assistant for code changes and web applications. It inspects a diff,
plans test scenarios, runs trusted tests or declarative browser checks, and writes reports
based only on real runner evidence.

**Status:** early and experimental. Everything below runs locally without an API key.

- **Phase 1 pipeline:** diff → deterministic offline plan → trusted `pytest` run →
  `qa_report.md` + `qa_result.json`.
- **Web QA engine (optional):** declarative scenarios in headless Chromium with a network
  guard, passive API monitoring, failure screenshots and a versioned `web_results.json`.
- **AI planning (optional, library only):** `create_plan()` asks an OpenRouter model for a
  scenario plan using *your own* API key. It is not wired into either CLI yet.

Not implemented: GitHub PR automation, AI-planned web scenarios, execution of generated
test code, a sandbox for untrusted code, mobile testing, LangGraph orchestration.

## Contents

- [Installation](#installation)
- [Basic usage: Phase 1 pipeline](#basic-usage-phase-1-pipeline)
- [Browser QA](#browser-qa-optional)
- [Optional AI configuration](#optional-ai-configuration)
- [Running tests](#running-tests)
- [GitHub Actions (manual)](#github-actions-manual-runs-only)
- [Security limitations](#security-limitations)
- [Project layout](#project-layout)

## Installation

Requirements: Python 3.11 or newer, and Git. No accounts, credentials or personal
configuration are needed.

```bash
git clone https://github.com/Gowtham843/ai-qa-agent.git
cd ai-qa-agent
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
python -m pip install --upgrade pip
pip install -e ".[dev]"            # core + test tools + sample app
```

For browser QA, also install the optional `web` extra and a Chromium build:

```bash
pip install -e ".[dev,web]"
python -m playwright install chromium
# Linux only, if Chromium fails to start because system libraries are missing:
python -m playwright install --with-deps chromium
```

Without the `web` extra everything else works, and browser tests are skipped.

## Basic usage: Phase 1 pipeline

```bash
# Any unified diff works; this uses the repository's own last commit.
git diff HEAD~1 | python -m ai_qa_agent --output-dir qa_output

# Or from a file, with optional acceptance criteria:
python -m ai_qa_agent --diff changes.patch --acceptance-criteria criteria.txt --output-dir qa_output
```

What it does:

1. Bounds the diff (30,000 characters) and lists changed paths.
2. Builds a deterministic offline scenario plan (labelled `offline`; no LLM).
3. Runs the fixed command `python -m pytest -q` **in the current directory**.
4. Reads passed, failed, errors and skipped counts from pytest's output (never a pass
   without evidence). The report's total includes skipped tests, listed separately.
5. Writes `qa_output/qa_report.md` and `qa_output/qa_result.json`.

Exit code `0` means the suite passed; `1` means it failed or timed out. Plan entries are
planning notes only; they are not executed individually.

> Running the pipeline executes the test code of the project in the current directory.
> Only run it on code you trust. It is not a sandbox (see [Security](#security-limitations)).

## Browser QA (optional)

Runs declarative web scenarios in headless Chromium and records evidence for every step.
Scenarios are validated data, never code. Each step is one of `goto`, `click`, `fill`,
`expect_text`, `expect_visible`, `expect_status`, `scroll`; no field is ever evaluated as
Python, JavaScript or shell.

### Run the demo

Terminal 1, start the bundled sample shop (`/`, `/shop/products/{id}`, a checkout form):

```bash
uvicorn sample_shop_api.app:app --host 127.0.0.1 --port 8000
```

Terminal 2, run the built-in offline checks plus the example checkout scenarios:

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

Exit code: `0` all scenarios passed, `1` any failed, `2` setup or input error. To see a
failure with a screenshot, add `--selector "#missing"`.

- The browser may only contact origins given with `--allowed-origin` (repeatable; default:
  the origin of `--url`).
- `--allow-localhost` is required for a local app, because loopback addresses are blocked
  by default. Private-network and cloud-metadata addresses are always blocked.
- Timeouts: `--navigation-timeout-ms`, `--action-timeout-ms`, `--scenario-timeout-ms`.

### Writing scenarios

A scenario file is a JSON list; see `examples/sample_shop_checkout.json`. The first step
must be `goto`, a scenario has at most 25 steps, and URLs must be absolute http(s) without
credentials. Fields an action does not use are rejected.

| Action | Fields | Checks / does |
| --- | --- | --- |
| `goto` | `url` | Navigates (blocked before any request if the origin is not allowed) |
| `click` | `selector` | Clicks the element |
| `fill` | `selector`, `value` | Types into an input |
| `expect_text` | `selector` (default `body`), `text` (optional) | Element contains `text`, or is not empty. Selector `title` checks the document title |
| `expect_visible` | `selector` | Element is visible |
| `expect_status` | `status` | Status of the latest main-frame document response (`goto` or a form submission) |
| `scroll` | `direction`, `amount`, `selector` (optional) | Mouse-wheel scroll, see below |

**Scroll** takes a `direction` (`up`, `down`, `left`, `right`) and an `amount` in pixels
(integer, 1 to 5000). With a `selector`, it scrolls inside that element. It uses
Playwright's native mouse wheel; no JavaScript is evaluated. A wheel event does not wait
for scrolling to finish, so follow it with an assertion, which waits for its condition.

```json
{"action": "scroll", "direction": "down", "amount": 800}
{"action": "scroll", "direction": "right", "amount": 300, "selector": "#product-carousel"}
```

### API monitoring

Every scenario passively records the page's `fetch` and `XMLHttpRequest` calls (documents,
images, scripts and so on are ignored). Example record:

```json
{
  "scenario_id": "scenario-01",
  "sequence": 1,
  "method": "GET",
  "endpoint": "http://127.0.0.1:8000/test/api/ok?token=[REDACTED]&page=[REDACTED]",
  "resource_type": "fetch",
  "outcome": "http_response",
  "status": 200,
  "duration_ms": 60,
  "failure": null,
  "blocked_by_policy": false,
  "timestamp": "2027-01-01T14:32:35.264Z"
}
```

`outcome` is one of:

- `http_response`: the server answered. **A 500 is a response, not a network failure**,
  and a 200 does not mean the business operation succeeded.
- `network_failure`: no usable response (for example `net::ERR_CONNECTION_REFUSED`).
  `blocked_by_policy` is `true` when the network guard blocked it.
- `incomplete`: still pending when the scenario ended.

API records are evidence only and never change pass/fail. At most 200 records are kept
per scenario (extra ones are counted in `api_requests_dropped`). `duration_ms` runs from
Playwright's request event to its finished/failed event, so it includes browser and guard
overhead; it is not server timing.

### Reports and screenshots

`<output-dir>/web_results.json` (schema `1.1`):

```text
schema_version      "1.1"
report_type         "web_qa"
run_id              random hex ID for this run
generated_at        UTC timestamp
status              "passed" only if every scenario passed
duration_ms         wall time of the whole run
planning_source     "offline" or "offline+file"
allowed_origins     origins the browser could contact
scenarios_planned / scenarios_executed / scenarios_passed
summary             step counts and API counts (HTTP error responses, network failures,
                    blocked by policy, incomplete, dropped)
results[]           one entry per scenario:
  scenario_id, name, status, duration_ms, final_url, error
  failure           first failed step: step_index, action, error, screenshot_path (or null)
  steps[]           index, action, status (passed/failed/not_executed), error,
                    duration_ms, screenshot_path
  api_requests[]    records as shown above
  console_errors[], blocked_requests[], screenshot_path, api_requests_dropped
```

Screenshots are saved as `<output-dir>/screenshots/<NN>-<scenario-name>-step<N>.png`, one
per failed scenario, and the report refers to them relative to the report's folder (for
example `screenshots/03-important-elements-are-visible-step2.png`). No AI or API key is
used to build the report. `qa_output/` is in `.gitignore`: reports and screenshots can
contain page content, so review them before sharing.

## Optional AI configuration

AI planning is optional and off by default; nothing in the CLIs calls it. To try the
library function with your own [OpenRouter](https://openrouter.ai/) key:

```bash
# Required. Typing the key at a hidden prompt keeps it out of your shell history.
read -rs OPENROUTER_API_KEY && export OPENROUTER_API_KEY
export OPENROUTER_MODEL="openai/gpt-4o-mini"                # optional, this is the default
export OPENROUTER_BASE_URL="https://openrouter.ai/api/v1"   # optional, this is the default
```

`.env.example` lists the same variables. The project does **not** load `.env` files
automatically; to use one, copy it to `.env` (already gitignored) and load it into your
shell, for example `set -a; source .env; set +a`.

```python
import asyncio

from ai_qa_agent.planner import create_plan
from ai_qa_agent.provider import OpenRouterClient

diff = open("changes.patch", encoding="utf-8").read()
plan = asyncio.run(create_plan(OpenRouterClient(), diff, acceptance_criteria=""))
print(plan.model_dump_json(indent=2))
```

- The diff and acceptance criteria are **sent to a third-party API**. Do not use it on
  code or data you may not share, and expect usage costs on your account.
- The model output is validated against `ScenarioPlan`; invalid output raises `ValueError`,
  and a missing key or unreachable endpoint raises `ProviderError`.
- The plan is never executed and never marks anything as passed.
- Never commit keys. The test suite and CI need no key.

## Running tests

```bash
pytest -rs                             # -rs lists skipped tests and why
ruff check src tests sample_shop_api
```

- Without the `web` extra, browser tests are **skipped**, not passed. `pytest -rs` shows
  them as `SKIPPED ... Playwright not installed`.
- With the extra and Chromium installed, browser tests start the sample app on a random
  local port and drive real headless Chromium.
- `AI_QA_REQUIRE_BROWSER=1 pytest` makes a missing browser a failure instead of a skip
  (the CI browser job uses this).
- No test uses the network beyond `127.0.0.1`, and none needs an API key.

## GitHub Actions (manual runs only)

The workflow in `.github/workflows/ci.yml` runs **only when started manually**
(`workflow_dispatch`). It does not run on pushes or pull requests, including from forks,
and it uses no secrets. Permissions are read-only (`contents: read`).

To run it:

1. Open the repository on GitHub and select the **Actions** tab.
2. Select the **CI** workflow in the left sidebar.
3. Click **Run workflow**, choose the branch, keep or untick **Also run the browser
   tests**, and click the green **Run workflow** button.
4. Open the new run to see the `test` job (unit tests and lint) and the `web` job (all
   tests, with real headless Chromium; fails instead of skipping if no browser is found).

GitHub shows the **Run workflow** button only once the workflow file (with
`workflow_dispatch`) is on the repository's default branch. After that you can run it
against any branch. With the GitHub CLI: `gh workflow run CI --ref <branch>`.

Forks get their own copy of the workflow; Actions are disabled in forks until the fork's
owner enables them, and runs there use the fork's own minutes.

## Security limitations

This project is **not** a security sandbox. In short:

- The Phase 1 pipeline runs the current project's test code with your user's permissions.
- The browser engine loads and runs the target site's own JavaScript. Its network guard
  (origin allow-list, redirect checks, private/metadata address blocking) is best-effort:
  DNS rebinding is not fully prevented, redirects inside web workers are not checked, and
  Chromium's OS sandbox is off by default.
- API monitoring never reads headers or bodies and redacts query values, fragments and
  token-like path segments, but short secrets in paths and text a page writes to the
  console can still appear in reports.
- Optional AI planning sends the diff to a third party.

Details, and how to report a vulnerability, are in [`docs/SECURITY.md`](docs/SECURITY.md).

## Project layout

| Path | Purpose |
| --- | --- |
| `src/ai_qa_agent/pipeline.py`, `__main__.py` | Phase 1 pipeline and CLI |
| `diff_analyzer.py`, `offline_planner.py`, `executor.py`, `pytest_summary.py`, `reporter.py` | Phase 1 steps |
| `planner.py`, `provider.py` | Optional AI planning (OpenRouter client) |
| `models.py` | Pydantic models for all inputs and results |
| `web_policy.py` | Origin allow-list and private/metadata address blocking |
| `web_executor.py` | Runs web scenarios in Playwright |
| `web_network_monitor.py` | Passive fetch/XHR monitoring with redaction |
| `web_offline_planner.py` | Deterministic page checks |
| `web_report.py`, `web_cli.py` | `web_results.json` and the browser CLI |
| `sample_shop_api/` | Deterministic demo app (JSON API + HTML pages) |
| `examples/` | Example scenario file |
| `tests/` | Unit and browser tests |

## Principles

- The test runner, not the LLM, is the source of truth for pass/fail.
- A scenario plan is not an executed test.
- Untrusted PR code must never run in a privileged job with secrets.
- Generated code must not be executed before sandboxing and review.
- Start with explicit Python modules; introduce LangGraph when branching, retries,
  checkpoints or human approval justify it.

See `docs/ARCHITECTURE.md` and `docs/SECURITY.md`. Licensed under the MIT License.

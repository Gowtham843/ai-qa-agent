# AI QA Agent

An open-source QA assistant for pull requests. The intended workflow is: inspect a diff, plan test scenarios, execute trusted tests, and publish a report based on real runner evidence.

**Status: Phase 1 pipeline + Web QA engine (Day 2).** A deterministic end-to-end path runs without an OpenRouter API key. An optional Playwright engine runs deterministic, declarative web scenarios in headless Chromium, passively records the page's API calls, and writes a versioned JSON report. PR automation, AI planning, sandboxed generated-test execution, mobile testing and LangGraph orchestration are not implemented yet.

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

## Web QA engine (optional)

Runs declarative web scenarios in headless Chromium and records per-step evidence.
Scenarios are validated data, never code: each step is one of `goto`, `click`, `fill`,
`expect_text`, `expect_visible`, `expect_status`, `scroll`. No scenario field is ever evaluated as
Python, JavaScript or shell.

| Module | Role |
| --- | --- |
| `models.py` | `WebStep`, `WebScenario`, `WebStepResult`, `WebScenarioResult` with field and length limits (25 steps per scenario, absolute http(s) URLs only) |
| `web_offline_planner.py` | Deterministic checks for one page: loads with status 200, has a title, expected texts visible, important elements visible |
| `web_policy.py` | Allowed-origin list plus a block on cloud metadata and private/internal addresses; loopback only with `allow_localhost` |
| `web_executor.py` | Runs scenarios in Playwright with navigation, action and scenario timeouts; screenshots on failure; console errors; blocked requests |
| `web_network_monitor.py` | Passively records fetch/XHR requests per scenario, with redacted URLs |
| `web_report.py` | Builds the versioned `web_results.json` (schema `1.1`) |
| `web_cli.py` | `python -m ai_qa_agent.web_cli`, writes `web_results.json` and screenshots |

`expect_text` with selector `title` checks the document title. Without `text` it checks
that the element (or title) is not empty. `expect_status` checks the status of the latest
main-frame document response (from `goto` or a form submission).

### Scroll

`scroll` takes a `direction` (`up`, `down`, `left`, `right`) and an `amount` in pixels
(integer, 1 to 5000). An optional `selector` scrolls inside that element instead of the
page. Other fields are rejected. It uses Playwright's native mouse wheel (no JavaScript is
evaluated): the pointer moves to the element, or to the viewport centre, then scrolls.

```json
{"action": "scroll", "direction": "down", "amount": 800}
{"action": "scroll", "direction": "right", "amount": 300, "selector": "#product-carousel"}
```

A wheel event does not wait for the scroll to finish, so follow it with an assertion
(`expect_text`, `expect_visible`), which waits for its condition.

### API monitoring

Every scenario passively records the page's `fetch` and `XMLHttpRequest` calls (other
resource types such as documents, images and scripts are ignored). Example record:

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
  `blocked_by_policy` is `true` when the network guard blocked it
  (`net::ERR_BLOCKED_BY_CLIENT`).
- `incomplete`: still pending when the scenario ended.

API records are evidence only: they never change a scenario's pass/fail. At most 200
records are kept per scenario; extra ones are counted in `api_requests_dropped`.
`duration_ms` runs from Playwright's request event to its finished/failed event, so it
includes browser and guard overhead; it is not server timing.

### JSON report (`web_results.json`)

```text
schema_version      "1.1"
report_type         "web_qa"
run_id              random hex ID for this run
generated_at        UTC timestamp
status              "passed" only if every scenario passed
duration_ms         wall time of the whole run
planning_source     "offline" or "offline+file"        (Day 1 key, unchanged)
allowed_origins     origins the browser could contact   (Day 1 key, unchanged)
scenarios_planned / scenarios_executed / scenarios_passed (Day 1 keys, unchanged)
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

No AI or API key is used to build it. Screenshots are saved as
`<output-dir>/screenshots/<NN>-<scenario-name>-step<N>.png`, one per failed scenario, and
the report refers to them with paths relative to the report's folder (for example
`screenshots/03-important-elements-are-visible-step2.png`). A screenshot outside that
folder keeps its original path.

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

API monitoring data handling:

- Request and response headers are never read, so `Authorization`, `Cookie` and
  `Set-Cookie` values cannot reach the report. Bodies are never read.
- Every query-parameter value is replaced with `[REDACTED]` (names are kept), the URL
  fragment is dropped, and path segments that look like tokens (JWTs, or 24+ characters
  of token-like text) are replaced.
- The same URL redaction is applied to `final_url` and to URLs inside `blocked_requests`,
  step error messages and `console_errors`.
- Limits: a secret in a short path segment (for example `/reset/ab12cd`) is not detected;
  parameter names are kept and could themselves reveal something; console messages are
  stored as the page wrote them (apart from URLs), so a page that logs a token leaks it.
  Treat reports as potentially sensitive and do not
  publish them unreviewed.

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
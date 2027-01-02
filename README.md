# AI QA Agent

An open-source QA assistant for code changes and web applications. It inspects a diff,
plans test scenarios, runs trusted tests or declarative browser checks, and writes reports
based only on real runner evidence.

**Status:** early and experimental. Everything below runs locally without an API key.

- **Phase 1 pipeline:** diff → deterministic offline plan → trusted `pytest` run →
  `qa_report.md` + `qa_result.json`.
- **Web QA engine (optional):** declarative scenarios in headless Chromium with a network
  guard, passive API monitoring, API assertions (status, timing and JSON response-body
  checks), failure screenshots and a versioned `web_results.json`.
- **AI failure explanations (optional):** `--explain-failures` asks an OpenRouter model,
  with *your own* API key, to explain failed scenarios in `failure_explanation.md`. It never
  changes pass/fail or `web_results.json`.
- **AI planning (optional, library only):** `create_plan()` asks an OpenRouter model for a
  scenario plan using *your own* API key. It is not wired into either CLI yet.

Not implemented: GitHub PR automation, AI-planned web scenarios, execution of generated
test code, a sandbox for untrusted code, mobile testing, LangGraph orchestration.

## How it works

```text
scenario JSON ──► validate (Pydantic) ──► network policy (allow-list) ──► for each scenario:
   fresh browser context ─► run steps in headless Chromium ─► passive API monitor records
   fetch/XHR calls ─► on failure: screenshot + evidence ─► close the context
                                  │
                                  ▼
            web_results.json (deterministic: pass/fail, evidence, API records)
                                  │   only with --explain-failures and your own key
                                  ▼
            failure_explanation.md (AI text; cannot change results or the exit code)
```

Scenarios are plain data, never code: the executor supports only the actions listed under
[Writing scenarios](#writing-scenarios), so no generated code is executed. The runner, not
an LLM, decides pass or fail. The exit code of `web_cli` is `0` if every scenario passed,
`1` if any failed, and `2` for usage errors.

## Contents

- [Installation](#installation)
- [Basic usage: Phase 1 pipeline](#basic-usage-phase-1-pipeline)
- [Browser QA](#browser-qa-optional): [scenarios](#writing-scenarios),
  [API assertions](#api-assertions), [response-body assertions](#response-body-assertions),
  [scenario isolation](#scenario-isolation), [reports](#reports-and-screenshots)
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
`expect_text`, `expect_visible`, `expect_status`, `scroll`, `expect_api_call`,
`expect_no_failed_api_calls`; no field is ever evaluated as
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

### Recording a demo video (optional)

`--record-video DIR` records one video per scenario of the **browser tab only** (Playwright
page video: no desktop, terminal or other windows), and `--slow-mo-ms N` (0 to 2000) slows
every browser operation so viewers can follow. Both are off by default and do not change
results. Recordings use a 960x540 viewport; the report gets a `video_path` per scenario
(schema `1.3`).

```bash
python -m ai_qa_agent.web_cli --url http://127.0.0.1:8000/shop/api-demo --allow-localhost \
  --scenarios examples/demo_video.json --output-dir qa_output/web \
  --record-video qa_output/web/videos --slow-mo-ms 500 --action-timeout-ms 2000
python scripts/build_demo_video.py qa_output/web/web_results.json qa_output/demo.mp4
```

`scripts/build_demo_video.py` (needs ffmpeg with libx264) joins the recordings into one
1920x1080 MP4 with captions taken from the report: each scenario's name and real
PASS/FAIL, plus the runner's error line for failed scenarios. `examples/demo_video.json`
includes one scenario that **fails on purpose** (it expects HTTP 201 from checkout, which
returns 200) to show failure evidence, so that run exits with code 1, and one scenario that
uses a JSON response-body check.

The video starts with an intro card (what the tool is) and ends with a card built from the
report's real counts (how many scenarios passed, and a pointer to the repository). Only
when a failed scenario's name contains "intentional" does the card say the failure was
planned. `--subject "..."` names what was tested on the intro card (default: a demo shop), and
`--no-cards` leaves both cards out. The video has no voice-over.

The manual **Demo video** workflow (`.github/workflows/demo-video.yml`) does the same on
GitHub: Actions tab → **Demo video** → **Run workflow**, then download the `demo-video`
artifact (MP4, report and screenshots; kept 7 days).

### Writing scenarios

A scenario file is a JSON list; see `examples/sample_shop_checkout.json`. The first step
must be `goto`, a scenario has at most 25 steps, and URLs must be absolute http(s) without
credentials. Fields an action does not use are rejected.

| Action | Fields | Checks / does |
| --- | --- | --- |
| `goto` | `url` | Navigates (blocked before any request if the origin is not allowed) |
| `click` | `selector` | Clicks the element |
| `fill` | `selector`, `value` | Types into an input. `{unique}` in `value` becomes a per-scenario, per-run token, see [Scenario isolation](#scenario-isolation) |
| `expect_text` | `selector` (default `body`), `text` (optional) | Element contains `text`, or is not empty. Selector `title` checks the document title |
| `expect_visible` | `selector` | Element is visible |
| `expect_status` | `status` | Status of the latest main-frame document response (`goto` or a form submission) |
| `scroll` | `direction`, `amount`, `selector` (optional) | Mouse-wheel scroll, see below |
| `expect_api_call` | `path`; optional `method`, `status` or `status_class`, `max_duration_ms`, `since`, and a body check (`json_path` with `json_equals` or `json_exists`) | A matching API call happened, see [API assertions](#api-assertions) and [response-body assertions](#response-body-assertions) |
| `expect_no_failed_api_calls` | optional `min_status`, `ignore_blocked` | No API call in the scenario failed, see [API assertions](#api-assertions) |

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
images, scripts and so on are ignored). Reports hold metadata only: never headers, request
bodies or response bodies. Example record:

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

### API assertions

API calls are the page's `fetch` and `XMLHttpRequest` requests (Playwright resource types
`fetch` and `xhr`). Page navigations and HTML form submissions, scripts, images,
stylesheets, fonts, media, beacons (`navigator.sendBeacon`), EventSource streams and
WebSockets are not API calls. Assertions read the recorded, redacted call metadata
(method, redacted URL, status, timing) and, only for
[response-body assertions](#response-body-assertions), a bounded copy of the response body.
They never read headers and never change requests.

**`expect_api_call`** waits (up to the action timeout) for a finished call that matches:

| Field | Meaning |
| --- | --- |
| `path` (required) | Path pattern, starting with `/`. `*` matches any characters within one segment (`/products/*` matches `/products/1`, not `/products/1/reviews`). No regex, no query string. Token-like segments are recorded as `[REDACTED]`; match them with `*`. |
| `method` | `GET`, `POST`, `PUT`, `PATCH`, `DELETE`, `HEAD` or `OPTIONS` |
| `status` / `status_class` | Exact status (`409`) or class (`1xx` ... `5xx`); not both. If neither is given, any HTTP response matches. A network failure never matches. |
| `max_duration_ms` | The call must finish within this time (1 to 120000) |
| `since` | `last_action` (default) or `scenario` |

`since: last_action` is defined precisely:

1. Just before each `goto`, `click`, `fill` or `scroll` runs, the executor records the
   current time. That moment opens the window.
2. A call belongs to the window if **the browser started it** at or after that moment
   (Chromium's own request start time). When it finishes, or how late its event reaches
   the executor, does not matter. So a slow call from an earlier action is never counted
   for a later action.
3. After each of those actions the executor waits until no new API call has started for
   100 ms (at most 1 s), so calls an action triggers immediately start inside its own
   window.
4. Calls started later than that (debounced, timer-driven) fall into the window of
   whichever action starts next. To pin such a call to its action, put `expect_api_call`
   directly after the triggering action, before any other `goto`/`click`/`fill`/`scroll`.

**`expect_no_failed_api_calls`** checks every call since the scenario started. A call
fails if it got a status at or above `min_status` (default `500`, allowed `400` to `599`)
or got no usable response (connection refused, aborted, or blocked by the network guard;
set `ignore_blocked: true` to exclude guard blocks). Before judging, it waits until no
call is in flight and none has started for 300 ms, up to the action timeout. It fails if
calls are still in flight at the timeout, or if calls were dropped because the 200-record
limit was reached. **Place it at the end of a scenario** (after the steps that wait for the
page to finish) when checking the whole scenario: calls that start after it runs are not
checked.

**HTTP status is not business success.** A `2xx` only says the server answered without an
HTTP error. Assert the business outcome through the page (for example `expect_text`) or
through the response body (next section), as in `examples/sample_shop_api_assertions.json`:

```json
{"action": "click", "selector": "#buy"},
{"action": "expect_api_call", "method": "POST", "path": "/checkout", "status_class": "2xx"},
{"action": "expect_text", "selector": "#api-result", "text": "Order accepted"},
{"action": "expect_no_failed_api_calls"}
```

Run the API examples (`sample_shop_api_assertions.json`, `sample_shop_api_body_assertions.json`) against the sample shop (started as in [Run the demo](#run-the-demo)):

```bash
python -m ai_qa_agent.web_cli --url http://127.0.0.1:8000/shop/api-demo --allow-localhost \
  --scenarios examples/sample_shop_api_assertions.json --output-dir qa_output/web
```

Passing API assertion steps record `evidence` in the report, built only from redacted
metadata, for example
`matched #0 POST http://127.0.0.1:8000/checkout -> 200 in 12 ms`. Failing steps list the
nearest calls that were seen instead.

### Response-body assertions

`expect_api_call` can also check **one field of a JSON response body**. Add `json_path` and
exactly one of `json_equals` or `json_exists`:

| Field | Meaning |
| --- | --- |
| `json_path` | Dot-separated object keys and list indexes, for example `status` or `items.0.id` (letters, digits, `_`, `-`; no brackets, wildcards or `$`) |
| `json_equals` | Expected string, number or boolean (`"accepted"`, `3`, `49.5`, `true`). Compared by JSON type: `"3"` does not equal `3`, and `true` does not equal `1` (an int matches an equal float). JSON `null`, objects and lists cannot be compared; use `json_exists` |
| `json_exists` | `true`: the field is present (its value may be `null`). `false`: the field must be absent |

```json
{"action": "click", "selector": "#buy"},
{"action": "expect_api_call", "method": "POST", "path": "/checkout", "status": 200,
 "json_path": "status", "json_equals": "accepted"},
{"action": "expect_api_call", "path": "/checkout", "json_path": "total", "json_exists": true}
```

The call must match the path, method, status and timing rules **and** the body check; if an
earlier call matches only the first part, later calls are still considered. How the body is
handled, exactly:

- It is read **only** for scenarios that contain a body check, when the call finishes.
- At most 64 KiB (65536 bytes): a larger response, a non-UTF-8 response, or a body the
  browser no longer has fails the step with a reason ("response larger than ...").
- It is kept in memory for the assertion only and is **never** written to
  `web_results.json`, the screenshots or the AI digest.
- An empty or invalid JSON body, a missing field, a wrong type and a wrong value each fail
  the step with a short message. Messages name the path, the expected value and the JSON
  type found (`field 'status' (a string) does not equal the expected value`), but **never
  the actual value**. Passing steps record `evidence` such as `... ; json status ok`.
- Do not assert on secret fields: the *expected* value you write is part of the scenario
  file and of failure messages.
- Response bodies from third-party origins are only readable for origins the network
  guard allows, like any other request.

### Scenario isolation

What **is** isolated (tested in `tests/test_scenario_isolation.py`): every scenario runs in
its own Playwright browser context, created fresh and closed when the scenario ends,
whether it passed, failed, timed out or hit an unexpected error. Cookies (including
HttpOnly ones), `localStorage`, `sessionStorage` and the browser cache therefore never
carry over from one scenario to the next, including after a failed or timed-out scenario.
Service workers are blocked and downloads are disabled.

What is **not** isolated:

- **Backend state.** All scenarios talk to the same server and database. Data one scenario
  creates (orders, users, cart rows) is visible to later scenarios and to other users, and
  it is **not** cleaned up. A test in the suite demonstrates this leak on purpose. There
  are no setup or teardown hooks, and the tool never deletes data on your application.
- Anything on other origins or in the operating system (the browser is headless and
  launched per run, but shares the machine and network).
- Scenarios run one after another in one browser process; there is no parallel mode.

What helps: `{unique}` inside a `fill` value is replaced by a token that is unique per
scenario and per run (for example `3fa9c1d2-02`), so `"value": "user-{unique}@example.test"`
creates distinct data each time. Use it for names, emails and order references; for real
cleanup, reset the test environment outside this tool (a disposable database, a seed
script, or a test-only reset endpoint), and never point scenarios at production.

### Reports and screenshots

`<output-dir>/web_results.json` (schema `1.3`; `1.2` added the optional step `evidence`, `1.3` the optional scenario
`video_path`):

```text
schema_version      "1.3"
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
                    duration_ms, screenshot_path, evidence (API assertions only)
  api_requests[]    records as shown above
  console_errors[], blocked_requests[], screenshot_path, video_path, api_requests_dropped
```

Screenshots are saved as `<output-dir>/screenshots/<NN>-<scenario-name>-step<N>.png`, one
per failed scenario, and the report refers to them relative to the report's folder (for
example `screenshots/03-important-elements-are-visible-step2.png`). No AI or API key is
used to build the report. `qa_output/` is in `.gitignore`: reports and screenshots can
contain page content, so review them before sharing.

## Optional AI configuration

All AI features are optional and off by default, and need your own
[OpenRouter](https://openrouter.ai/) key. Without a key everything else works unchanged.

```bash
# Required. Typing the key at a hidden prompt keeps it out of your shell history.
read -rs OPENROUTER_API_KEY && export OPENROUTER_API_KEY
export OPENROUTER_MODEL="openai/gpt-4o-mini"                # optional, this is the default
export OPENROUTER_BASE_URL="https://openrouter.ai/api/v1"   # optional, this is the default
```

`.env.example` lists the same variables. The project does **not** load `.env` files
automatically; to use one, copy it to `.env` (already gitignored) and load it into your
shell, for example `set -a; source .env; set +a`.

### Environment variables

| Variable | Used by | Default |
| --- | --- | --- |
| `OPENROUTER_API_KEY` | AI features only. Never written to reports or logs | unset: AI features are skipped |
| `OPENROUTER_MODEL` | AI features | `openai/gpt-4o-mini` |
| `OPENROUTER_BASE_URL` | AI features | `https://openrouter.ai/api/v1` |
| `AI_QA_REQUIRE_BROWSER` | tests: `1` turns a missing Chromium into a failure | unset |

### AI failure explanations

After a browser QA run, an LLM can explain the failures: what happened, where, which UI
step or API was involved, the supporting evidence, possible causes and what to check next.

```bash
# During a run (the explanation is written after web_results.json):
python -m ai_qa_agent.web_cli --url http://127.0.0.1:8000/shop/api-demo --allow-localhost \
  --scenarios examples/sample_shop_api_assertions.json --output-dir qa_output/web \
  --explain-failures

# For an existing report:
python -m ai_qa_agent.failure_explainer --report qa_output/web/web_results.json
```

Output: `failure_explanation.md` next to `web_results.json`. Options: `--explain-timeout`
(web CLI) or `--timeout` (standalone), in seconds, 5 to 120, default 45.

How it stays trustworthy:

- **Pass/fail never depends on AI.** The explanation runs after the deterministic report is
  written; it cannot change `web_results.json` or the exit code. If every scenario passed,
  nothing is sent.
- **Evidence, not invention.** Each fact sent has an evidence ID (for example
  `scenario-03/api0`). The model returns no free text: only facts, *possible causes*
  (confidence `low` or `medium` only) and *suggested next steps*, each citing evidence IDs.
  Output is schema-validated; items citing unknown IDs are removed and counted in the file;
  invalid, uncited or over-confident output is rejected. Where the failure happened, the
  runner's error and the failing API calls are written from the report, not by the model,
  and every cited ID is printed with its actual evidence so each statement can be checked.
- **Failure-safe.** A missing key, provider error, timeout or invalid output writes an
  "explanation unavailable" note. The standalone command exits `1` in that case (`2` for
  an unreadable report); the web CLI's exit code still reflects only the test results.

What is sent (only for failed scenarios, at most 10 scenarios, 10 API calls each and
12,000 characters): the failing step and its error, up to 3 preceding steps, API call
metadata (method, path without host or query, status, outcome, duration, whether the
origin was allowed) and counts. Text is redacted again before sending: URL hosts, queries
and fragments, bearer tokens, JWTs and long token-like strings, `key=value` secrets,
email addresses and numbers of 7+ digits. Console messages are sent as a count only.
Headers, cookies and request/response bodies are never recorded, so they cannot be sent.
Scenario names and step error messages (which can quote selectors and expected text from
your scenarios) are sent after redaction; keep personal data out of scenario files.

### AI planning (library only)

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

### How the OpenRouter integration is tested

`tests/test_openrouter_http_flow.py` runs the real `OpenRouterClient` over real HTTP against
a local stand-in server. It checks the request actually sent (URL, `Authorization: Bearer`
header, JSON body, key never in the body), a successful reply, invalid key (401), server
errors (502, 429), timeouts, non-JSON replies, replies without `choices`, empty content, and
malformed or invented model output. Through the CLI it also checks that an explanation
(good, failing or absent) never changes the results or the exit code. None of this needs a
network or a key, so normal CI runs it.

What this does **not** prove is that the live OpenRouter service accepts the request today.
`tests/test_openrouter_live.py` does that with your own key, and is skipped without one:

```bash
read -rs OPENROUTER_API_KEY && export OPENROUTER_API_KEY   # hidden prompt
python -m pytest tests/test_openrouter_live.py -q          # two tiny requests
```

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
- API monitoring never reads headers and redacts query values, fragments and token-like
  path segments, but short secrets in paths and text a page writes to the console can
  still appear in reports. Response bodies are read only for scenarios with a JSON body
  assertion (at most 64 KiB, in memory, never written to a report).
- Scenario isolation covers the browser only (fresh context per scenario). Application
  backend data is shared between scenarios and is not cleaned up.
- Optional AI planning sends the diff to a third party; optional failure explanations
  send a redacted digest of failed scenarios to a third party.

Details, and how to report a vulnerability, are in [`docs/SECURITY.md`](docs/SECURITY.md).

## Project layout

| Path | Purpose |
| --- | --- |
| `src/ai_qa_agent/pipeline.py`, `__main__.py` | Phase 1 pipeline and CLI |
| `diff_analyzer.py`, `offline_planner.py`, `executor.py`, `pytest_summary.py`, `reporter.py` | Phase 1 steps |
| `planner.py`, `provider.py` | Optional AI planning (OpenRouter client) |
| `failure_explainer.py` | Optional AI explanations of failed runs (`failure_explanation.md`) |
| `models.py` | Pydantic models for all inputs and results |
| `web_policy.py` | Origin allow-list and private/metadata address blocking |
| `web_executor.py` | Runs web scenarios in Playwright |
| `web_network_monitor.py` | Passive fetch/XHR monitoring with redaction |
| `web_api_assertions.py` | Matching rules for `expect_api_call` (incl. JSON body checks) / `expect_no_failed_api_calls` |
| `web_offline_planner.py` | Deterministic page checks |
| `web_report.py`, `web_cli.py` | `web_results.json` and the browser CLI |
| `scripts/build_demo_video.py` | Joins tab recordings into a captioned demo MP4 (tooling) |
| `sample_shop_api/` | Deterministic demo app (JSON API + HTML pages) |
| `examples/` | Example scenario files (checkout flow, API assertions, demo video) |
| `tests/` | Unit and browser tests |

## Principles

- The test runner, not the LLM, is the source of truth for pass/fail.
- A scenario plan is not an executed test.
- Untrusted PR code must never run in a privileged job with secrets.
- Generated code must not be executed before sandboxing and review.
- Start with explicit Python modules; introduce LangGraph when branching, retries,
  checkpoints or human approval justify it.

See `docs/ARCHITECTURE.md` and `docs/SECURITY.md`. Licensed under the MIT License.

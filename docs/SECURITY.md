# Security

This project is experimental and is **not** a security sandbox. Do not run it against code
or websites you do not trust, and do not rely on it to contain hostile code.

## Reporting a vulnerability

Please do not open a public issue for a security problem. Use GitHub's private reporting
instead: the repository's **Security** tab → **Report a vulnerability** (the maintainer must
have "Private vulnerability reporting" enabled under Settings → Code security). Include
steps to reproduce and the affected commit. Only the latest `main` branch is supported.

Never include real credentials, tokens or customer data in reports, issues, pull requests,
test fixtures or example files. Tests use synthetic values only.

## What runs where

| Component | What it executes | Main risk |
| --- | --- | --- |
| Phase 1 pipeline (`python -m ai_qa_agent`) | `python -m pytest -q` in the current directory, as your user | The project's test code runs with your permissions |
| Browser engine (`web_cli`, `web_executor`) | Headless Chromium loading the target site | The site's JavaScript runs; network guard is best-effort |
| Optional AI planning (`planner.py`) | An HTTPS request to OpenRouter with your key | The diff and criteria leave your machine |
| Optional failure explanations (`failure_explainer.py`) | An HTTPS request to OpenRouter with your key | A redacted digest of failed scenarios leaves your machine |

## Phase 1 executor

`executor.py` runs one fixed command (it is not read from configuration or pull-request
content) with a timeout. It is a plain subprocess: no isolation, no resource limits beyond
the timeout, full access to your files and network. Only run it on trusted code.

## Browser engine

`web_executor.py` interprets nine declarative actions only (`goto`, `click`, `fill`,
`expect_text`, `expect_visible`, `expect_status`, `scroll`, `expect_api_call`,
`expect_no_failed_api_calls`) and never evaluates scenario
data as code; `scroll` uses native mouse-wheel input. Browser requests are limited to an
explicit origin allow-list, redirect hops are checked through a CDP `Fetch` session, and
cloud metadata and private/internal addresses are blocked (loopback only with explicit
opt-in). Remaining gaps:

- The guard and Chromium resolve DNS separately, so DNS rebinding is not fully prevented.
- Requests and redirects made by web workers, and the first request of a popup, are covered
  only by Playwright routing (no redirect-hop check).
- The target site's own JavaScript runs in the browser.
- Chromium's OS-level sandbox is off by default (`chromium_sandbox=False`, Playwright's
  default, needed in many containers).
- No CPU or memory limits, and no separate OS user or container.

## Demo recordings

`--record-video` records the browser tab only (page content), off by default. Like
screenshots, recordings show whatever the tested pages display, so treat them as
potentially sensitive and only record applications and data you are willing to publish.
The **Demo video** workflow records only the bundled sample shop and uses no secrets.

## API monitoring and reports

`web_network_monitor.py` only listens to Playwright events; it cannot allow, delay or
change a request, so the network guard is unaffected. It never reads headers
(`Authorization`, `Cookie`, `Set-Cookie`) or request bodies. Response bodies are read only
when a scenario contains a JSON body assertion (see below) and are never stored in reports. Query-parameter values, URL fragments
and token-like path segments are redacted, and the same URL redaction is applied to
`final_url`, blocked-request entries, step errors and console messages.

Residual risks: short secrets in path segments are not detected; parameter names are kept;
text a page writes to the console is stored apart from URLs; screenshots show whatever the
page displayed. Treat `qa_output/` (gitignored) as potentially sensitive.

## API assertions

`expect_api_call` and `expect_no_failed_api_calls` read the monitor's recorded, redacted
metadata (method, redacted URL, status, timing). They do not read headers, do not intercept
or change requests, and do not add network access: a call to an
origin outside the allow-list is still blocked and is reported as a failure. Path patterns
use a simple wildcard matcher (no regular expressions, at most 10 `*`, 300 characters), so
a pattern cannot cause catastrophic backtracking. Step `evidence` is built from the same
redacted metadata.

## Optional AI planning

- Uses `OPENROUTER_API_KEY` from the environment only. Keys must never be committed;
  `.env` is gitignored and is not loaded automatically.
- The diff and acceptance criteria are sent to a third-party API.
- Diffs and criteria are treated as untrusted data in the prompt, and the model output is
  schema-validated. The resulting plan is never executed and never counts as a test result.

## Optional AI failure explanations

- Off by default; runs only with `--explain-failures` (or the standalone command) and the
  user's own `OPENROUTER_API_KEY`. Runs after the deterministic report is written and
  cannot change results, the JSON report or the web CLI's exit code.
- Sends only a digest of failed scenarios: failing step and error, up to 3 preceding
  steps, API call metadata without host or query, and counts. Limits: 10 scenarios,
  10 API calls each, 12,000 characters; output is capped at 1,500 tokens.
- Redaction before sending: URL hosts, queries and fragments; bearer tokens, JWTs and long
  token-like strings; `key=value` secrets; email addresses; numbers of 7+ digits. Console
  messages are reduced to a count. Headers, cookies and bodies are never captured.
- Residual risk: step error messages and scenario names can contain text from your
  scenario files (selectors, expected text) and short identifiers that no pattern
  recognises. Do not put personal or customer data in scenarios you explain with AI.
- The report digest is sent as data, the prompt forbids following instructions inside it,
  and output is schema-validated. The model returns only evidence-cited items (facts,
  possible causes, suggested next steps); items citing unknown evidence are removed and
  any other free text is ignored. Location, runner error and failing API calls come from
  the report itself. A cited ID only proves the model pointed at real evidence, not that
  its sentence is right, so each ID is printed with its evidence for the reader to check.
  Model text is Markdown-escaped, so it cannot add links, images or HTML.
- Provider errors and timeouts are contained; the explanation becomes an "unavailable"
  note.

## GitHub Actions policy

- Both workflows (CI and Demo video) run only on `workflow_dispatch` (started manually by
  someone with write access). It has no `push`, `pull_request` or `pull_request_target` triggers, so code from
  forks never runs in this repository's Actions automatically.
- Token permissions are `contents: read`; `actions/checkout` runs with
  `persist-credentials: false`.
- The workflows reference no secrets; the test suite and the demo need none.
- Third-party actions are pinned to full commit SHAs.

## Before PR automation is enabled

- Never expose provider credentials to forked pull requests.
- Never execute untrusted PR code in a privileged workflow with secrets or write permissions.
- Do not use `pull_request_target` to check out and execute untrusted PR code.
- Use least-privilege GitHub token permissions.
- Execute untrusted code in an ephemeral isolated environment with no secrets, restricted
  network, and CPU, memory, and time limits.
- Keep API keys in GitHub Actions secrets, never in source control or logs.
- Treat diffs, commit messages, issue text, and acceptance criteria as untrusted data.
- Validate model output and enforce size limits.
- Require human review before generated tests are run in any privileged environment.
- Do not permit AI auto-approval or auto-merge.

Do not claim sandboxing until it exists and has been tested.

## JSON response-body assertions

- A body is read only for scenarios that contain `json_path`, when the call finishes, and
  only for calls the network guard already allowed. Size limit: 64 KiB (checked on the wire
  size and again after reading); larger, non-UTF-8 or unavailable bodies fail the step.
- The body lives in memory for the duration of the scenario. It is excluded from every
  serialised model, so it is not in `web_results.json`, the AI digest or logs, and failure
  messages never include the actual field value (only the path, the expected value and the
  JSON type found).
- Residual risks: a response can be small on the wire and large once decompressed (it is
  still dropped after reading if over the limit, but it is read into memory first);
  the expected value you write in a scenario is stored in the scenario file and shown in
  failure messages, so do not put secrets there.

## Scenario isolation

Each scenario gets a new browser context that is closed afterwards (also after failures and
timeouts), so cookies, HttpOnly cookies, `localStorage`, `sessionStorage` and the cache do
not leak between scenarios. This is not a security boundary against the page under test
(see Browser engine), and it says nothing about the application's backend: data created by
one scenario remains visible to the next and is never deleted by this tool. `{unique}` in a
`fill` value only helps avoid collisions; it is not cleanup.

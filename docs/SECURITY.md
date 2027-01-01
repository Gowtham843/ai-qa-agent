# Security

This scaffold is not yet safe for arbitrary generated-code execution.

Before PR automation is enabled:

- Never expose provider credentials to forked pull requests.
- Never execute untrusted PR code in a privileged workflow with secrets or write permissions.
- Do not use pull_request_target to check out and execute untrusted PR code.
- Use least-privilege GitHub token permissions.
- Execute untrusted code in an ephemeral isolated environment with no secrets, restricted network, and CPU, memory, and time limits.
- Keep API keys in GitHub Actions secrets, never source control or logs.
- Treat diffs, commit messages, issue text, and acceptance criteria as untrusted data.
- Validate model output and enforce size limits.
- Require human review before generated tests are run in any privileged environment.
- Do not permit AI auto-approval or auto-merge.

## Web executor (Day 1)

`web_executor.py` interprets six declarative actions only and never evaluates scenario data
as code. It restricts browser requests to an explicit origin allow-list, checks redirect
hops through a CDP `Fetch` session, and blocks cloud metadata and private/internal
addresses (loopback only with explicit opt-in). It is **not** a sandbox:

- The guard and Chromium resolve DNS separately, so DNS rebinding is not fully prevented.
- Requests and redirects made by web workers, and the first request of a popup, are covered
  only by Playwright routing (no redirect-hop check).
- The target site's own JavaScript runs in the browser.
- Chromium's OS-level sandbox is off by default (`chromium_sandbox=False`, Playwright's
  default, needed in many containers).

## API monitoring and reports (Day 2)

`web_network_monitor.py` only listens to Playwright events; it cannot allow, delay or
change a request, so the network guard above is unaffected. It never reads headers
(`Authorization`, `Cookie`, `Set-Cookie`) or bodies. Query-parameter values, URL
fragments and token-like path segments are redacted, and the same URL redaction is
applied to `final_url`, blocked-request entries, step errors and console messages.

Residual risks: short secrets in path segments are not detected; parameter names are
kept; text a page writes to the console is stored apart from URLs. Treat
`web_results.json` and screenshots (which show whatever the page displayed) as
potentially sensitive.

The `scroll` action uses native mouse-wheel input and evaluates no JavaScript.

Do not claim sandboxing until it exists and has been tested.

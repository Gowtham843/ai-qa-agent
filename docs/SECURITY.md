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

Do not claim sandboxing until it exists and has been tested.

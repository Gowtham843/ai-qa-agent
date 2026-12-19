# Architecture

## Initial workflow

1. Receive a PR diff and acceptance criteria.
2. Bound and summarize the diff deterministically.
3. Ask the LLM to propose structured test scenarios.
4. Validate the response with Pydantic.
5. Require human review before any generated test is trusted.
6. Run configured tests and capture exit code/stdout/stderr.
7. Render a report from execution evidence.

## Why no LangGraph yet?

The initial workflow is linear and small. Plain Python makes control flow visible while we learn. LangGraph becomes useful when we need branching, retry policies, persisted state, resumability, or human approval checkpoints. We will introduce it for a concrete requirement, not just to add a framework.

## Non-negotiable invariants

- A scenario plan is not a test result.
- Model output is untrusted and must be schema-validated.
- Missing execution evidence means NOT EXECUTED, never PASSED.
- A subprocess runner is not a security sandbox.
- PR code and diff text are untrusted input.

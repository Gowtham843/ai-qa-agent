# AI QA Agent

An open-source QA assistant for pull requests. The intended workflow is: inspect a diff, plan test scenarios with an LLM, review the plan, execute tests, and publish a report based on real runner evidence.

**Status: initial scaffold.** PR automation, sandboxed generated-test execution, and LangGraph orchestration are not implemented yet.

## Quick start

Requires Python 3.11+.

    python -m venv .venv
    source .venv/bin/activate
    python -m pip install --upgrade pip
    pip install -e ".[dev]"
    pytest

Run the sample API with:

    uvicorn sample_shop_api.app:app --reload

## OpenRouter

Set OPENROUTER_API_KEY and optionally OPENROUTER_MODEL in your environment. Never commit credentials. The provider client is OpenAI-compatible and uses OpenRouter's chat-completions endpoint.

## Principles

- The test runner, not the LLM, is the source of truth for pass/fail.
- A scenario plan is not an executed test.
- Untrusted PR code must never run in a privileged job with secrets.
- Generated code must not be executed before sandboxing and review.
- Start with explicit Python modules; introduce LangGraph when branching, retries, checkpoints, or human approval justify it.

See docs/ARCHITECTURE.md and docs/SECURITY.md.

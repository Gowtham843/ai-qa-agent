"""The real OpenRouterClient over real HTTP, against a local stand-in for OpenRouter.

These tests exercise the actual request/response flow of ``provider.OpenRouterClient`` and
the explainer (HTTP headers, body, status codes, timeouts, malformed replies) without any
network access or API key. They do NOT prove that the live OpenRouter service accepts the
request; ``tests/test_openrouter_live.py`` does that when a key is configured.
"""

from __future__ import annotations

import asyncio
import json
import threading
import time
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, PlainTextResponse
from test_failure_explainer import GOOD_OUTPUT, _report

from ai_qa_agent import failure_explainer as fx
from ai_qa_agent.provider import OpenRouterClient, ProviderError
from ai_qa_agent.web_cli import main as web_cli_main

FAKE_KEY = "sk-or-test-NOT-A-REAL-KEY-0000"  # pragma: allowlist secret (synthetic)


class Provider:
    """Behaviour switch and request log shared with the stand-in server thread."""

    def __init__(self) -> None:
        self.mode = "ok"
        self.content: Any = json.dumps(GOOD_OUTPUT)
        self.requests: list[dict[str, Any]] = []
        self.delay = 0.0


def _build_app(state: Provider) -> FastAPI:
    app = FastAPI()

    @app.post("/api/v1/chat/completions")
    async def completions(request: Request):
        body = await request.json()
        state.requests.append({"headers": dict(request.headers), "body": body})
        if state.delay:
            await asyncio.sleep(state.delay)
        if state.mode == "unauthorized":
            return JSONResponse({"error": {"message": "No auth credentials found",
                                           "code": 401}}, status_code=401)
        if state.mode == "server_error":
            return JSONResponse({"error": {"message": "upstream down"}}, status_code=502)
        if state.mode == "rate_limited":
            return JSONResponse({"error": {"message": "slow down"}}, status_code=429)
        if state.mode == "not_json":
            return PlainTextResponse("<html>gateway</html>")
        if state.mode == "no_choices":
            return JSONResponse({"id": "x"})
        if state.mode == "empty_content":
            return JSONResponse({"choices": [{"message": {"content": "  "}}]})
        if state.mode == "null_content":
            return JSONResponse({"choices": [{"message": {"content": None}}]})
        return JSONResponse({"choices": [{"message": {"content": state.content}}]})

    return app


@pytest.fixture(scope="module")
def provider() -> Iterator[tuple[Provider, str]]:
    import uvicorn

    state = Provider()
    server = uvicorn.Server(uvicorn.Config(_build_app(state), host="127.0.0.1", port=0,
                                           log_level="warning", timeout_graceful_shutdown=1))
    thread = threading.Thread(target=server.run, name="fake-openrouter", daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started:
        assert thread.is_alive() and time.monotonic() < deadline, "stand-in failed to start"
        time.sleep(0.05)
    port = server.servers[0].sockets[0].getsockname()[1]
    try:
        yield state, f"http://127.0.0.1:{port}/api/v1"
    finally:
        server.should_exit = True
        thread.join(timeout=10)


@pytest.fixture()
def fake(provider):
    state, url = provider
    state.mode, state.content, state.delay = "ok", json.dumps(GOOD_OUTPUT), 0.0
    state.requests.clear()
    return state, url


def _client(url, timeout=5.0):
    return OpenRouterClient(api_key=FAKE_KEY, base_url=url, timeout=timeout)


def _explain(client, report=None, timeout=5.0):
    return asyncio.run(fx.explain_report(report or _report(), client, timeout=timeout))


# -- the request that goes over the wire --------------------------------------------------------


def test_request_shape_and_key_handling(fake):
    state, url = fake
    outcome = _explain(_client(url))
    assert outcome.status == "generated"
    (request,) = state.requests
    headers, body = request["headers"], request["body"]
    assert headers["authorization"] == f"Bearer {FAKE_KEY}"
    assert headers["content-type"].startswith("application/json")
    assert body["model"] and body["max_tokens"] > 0 and body["temperature"] <= 0.2
    assert [m["role"] for m in body["messages"]] == ["system", "user"]
    # The key is a header only: never in the body, never in the rendered explanation.
    assert FAKE_KEY not in json.dumps(body)
    assert FAKE_KEY not in outcome.markdown


def test_no_secrets_cookies_or_hosts_in_the_request_body(fake):
    state, url = fake
    _explain(_client(url))
    sent = json.dumps(state.requests[0]["body"])
    for secret in ["secret-token-123", "sekrit-bearer", "alice@example.com",
                   "4111111111111111", "hunter2", "internal.corp.example"]:
        assert secret not in sent


def test_key_and_model_come_from_environment(monkeypatch, fake):
    state, url = fake
    monkeypatch.setenv("OPENROUTER_API_KEY", FAKE_KEY)
    monkeypatch.setenv("OPENROUTER_MODEL", "example/model-x")
    monkeypatch.setenv("OPENROUTER_BASE_URL", url + "/")
    assert asyncio.run(OpenRouterClient(timeout=5).chat([{"role": "user", "content": "hi"}]))
    assert state.requests[0]["body"]["model"] == "example/model-x"
    assert state.requests[0]["headers"]["authorization"] == f"Bearer {FAKE_KEY}"


# -- successful and failing flows -------------------------------------------------------------


def test_successful_end_to_end_explanation(fake):
    _, url = fake
    outcome = _explain(_client(url))
    assert outcome.status == "generated"
    assert "POST /checkout returned 500." in outcome.markdown


@pytest.mark.parametrize(("mode", "needle"), [
    ("unauthorized", "401"),
    ("server_error", "502"),
    ("rate_limited", "429"),
])
def test_http_errors_become_unavailable_notes(fake, mode, needle):
    state, url = fake
    state.mode = mode
    outcome = _explain(_client(url))
    assert outcome.status == "unavailable" and needle in outcome.reason
    assert FAKE_KEY not in outcome.markdown and FAKE_KEY not in outcome.reason
    assert "results in `web_results.json` are complete" in outcome.markdown


def test_invalid_key_error_does_not_leak_the_key_or_request_data(fake):
    state, url = fake
    state.mode = "unauthorized"
    with pytest.raises(ProviderError) as caught:
        asyncio.run(_client(url).chat([{"role": "user", "content": "private prompt"}]))
    assert FAKE_KEY not in str(caught.value) and "private prompt" not in str(caught.value)


def test_provider_timeout_is_reported_not_raised(fake):
    state, url = fake
    state.delay = 2.0
    started = time.monotonic()
    outcome = _explain(_client(url, timeout=0.3))
    assert outcome.status == "unavailable" and "provider error" in outcome.reason
    assert time.monotonic() - started < 1.9


def test_overall_explainer_timeout_applies_even_if_client_is_patient(fake):
    state, url = fake
    state.delay = 2.0
    # explain_report allows ``timeout + 5`` seconds, so -4.7 means a 0.3 s overall limit.
    outcome = asyncio.run(fx.explain_report(_report(), _client(url, timeout=30), timeout=-4.7))
    assert outcome.status == "unavailable" and "timeout" in outcome.reason


@pytest.mark.parametrize("mode", ["not_json", "no_choices", "empty_content", "null_content"])
def test_malformed_provider_replies_become_unavailable_notes(fake, mode):
    state, url = fake
    state.mode = mode
    outcome = _explain(_client(url))
    assert outcome.status == "unavailable" and "provider error" in outcome.reason


@pytest.mark.parametrize("content", [
    "Sure! Everything looks fine, nothing to fix.",  # prose, not JSON
    "{not valid json",
    json.dumps({"scenarios": "oops"}),
    json.dumps([1, 2, 3]),
    json.dumps({"scenarios": [{"scenario_id": "scenario-02", "confirmed_facts": [
        {"statement": "Invented.", "evidence": ["scenario-99/api0"]}]}]}),
])
def test_malformed_model_output_never_becomes_a_fact(fake, content):
    state, url = fake
    state.content = content
    outcome = _explain(_client(url))
    assert "Invented." not in outcome.markdown
    assert "Everything looks fine" not in outcome.markdown
    assert outcome.status in {"unavailable", "generated"}


# -- the AI can never change deterministic results or exit codes -----------------------------


def _cli(live_server, tmp_path, name, *extra):
    out = tmp_path / name
    code = web_cli_main([
        "--url", f"{live_server}/", "--allow-localhost", "--selector", "#not-on-page",
        "--action-timeout-ms", "300", "--output-dir", str(out), *extra,
    ])
    return code, json.loads((out / "web_results.json").read_text()), out


def _stable(report):
    return {
        "status": report["status"],
        "passed": report["scenarios_passed"],
        "steps": [[(s["index"], s["status"], s.get("error")) for s in r["steps"]]
                  for r in report["results"]],
    }


@pytest.mark.usefixtures("browser_available")
@pytest.mark.parametrize("mode", ["ok", "unauthorized", "server_error", "not_json"])
def test_explanation_never_changes_results_or_exit_code(
    monkeypatch, live_server, fake, tmp_path, mode
):
    state, url = fake
    monkeypatch.setenv("OPENROUTER_API_KEY", FAKE_KEY)
    monkeypatch.setenv("OPENROUTER_BASE_URL", url)
    plain_code, plain, _ = _cli(live_server, tmp_path, "plain")
    state.mode = mode
    state.content = json.dumps({"scenarios": [], "everything_passed": True})
    code, explained, out = _cli(live_server, tmp_path, "explained", "--explain-failures")
    assert plain_code == code == 1
    assert _stable(plain) == _stable(explained)
    assert (out / "failure_explanation.md").exists()
    assert FAKE_KEY not in (out / "failure_explanation.md").read_text()
    assert FAKE_KEY not in (out / "web_results.json").read_text()


@pytest.mark.usefixtures("browser_available")
def test_passing_run_sends_nothing_to_the_provider(monkeypatch, live_server, fake, tmp_path):
    state, url = fake
    monkeypatch.setenv("OPENROUTER_API_KEY", FAKE_KEY)
    monkeypatch.setenv("OPENROUTER_BASE_URL", url)
    code = web_cli_main([
        "--url", f"{live_server}/", "--allow-localhost", "--expect-title", "Sample Shop",
        "--output-dir", str(tmp_path / "ok"), "--explain-failures",
    ])
    assert code == 0 and state.requests == []


@pytest.mark.usefixtures("browser_available")
def test_missing_key_means_no_request_and_same_exit_code(monkeypatch, live_server, fake, tmp_path):
    state, url = fake
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.setenv("OPENROUTER_BASE_URL", url)
    code, _, out = _cli(live_server, tmp_path, "nokey", "--explain-failures")
    assert code == 1 and state.requests == []
    assert "unavailable" in (out / "failure_explanation.md").read_text().lower()

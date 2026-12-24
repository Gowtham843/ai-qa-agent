"""Shared fixtures for browser tests: a real sample-app server and a browser check."""

import asyncio
import threading
import time
from collections.abc import Iterator

import pytest
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, RedirectResponse


def _build_test_app():
    """The sample app plus test-only routes (redirects, slow page, console error)."""
    from sample_shop_api.app import app as sample_app

    test_app = FastAPI()

    @test_app.get("/test/redirect-other-origin")
    def redirect_other_origin(request: Request):
        # Same server, different origin: reachable, but not on the allow-list.
        return RedirectResponse(f"http://localhost:{request.url.port}/", status_code=302)

    @test_app.get("/test/redirect-chain")
    def redirect_chain():
        return RedirectResponse("/test/redirect-other-origin", status_code=302)

    @test_app.get("/test/redirect-metadata")
    def redirect_metadata():
        return RedirectResponse("http://169.254.169.254/latest/meta-data/", status_code=302)

    @test_app.get("/test/redirect-same-origin")
    def redirect_same_origin():
        return RedirectResponse("/shop/products/1", status_code=302)

    @test_app.get("/test/slow", response_class=HTMLResponse)
    async def slow_page():
        await asyncio.sleep(3)
        return "<title>Slow</title><p>finally</p>"

    @test_app.get("/test/console-error", response_class=HTMLResponse)
    def console_error_page():
        return "<title>Console</title><p>hi</p><script>console.error('demo console error')</script>"

    test_app.mount("/", sample_app)
    return test_app


@pytest.fixture(scope="session")
def live_server() -> Iterator[str]:
    """Serve the test app with uvicorn on a free port; stop it after the session."""
    import uvicorn

    config = uvicorn.Config(
        _build_test_app(),
        host="127.0.0.1",
        port=0,
        log_level="warning",
        timeout_graceful_shutdown=1,
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, name="live-server", daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started:
        if not thread.is_alive() or time.monotonic() > deadline:
            raise RuntimeError("live server failed to start")
        time.sleep(0.05)
    port = server.servers[0].sockets[0].getsockname()[1]
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        assert not thread.is_alive(), "live server did not stop"


@pytest.fixture(scope="session")
def browser_available() -> None:
    """Skip browser tests unless Playwright and its Chromium are installed."""
    sync_api = pytest.importorskip(
        "playwright.sync_api", reason="install with: pip install -e .[web]"
    )
    try:
        with sync_api.sync_playwright() as playwright:
            playwright.chromium.launch(headless=True).close()
    except sync_api.Error as exc:
        pytest.skip(f"Chromium not available (python -m playwright install chromium): {exc}")

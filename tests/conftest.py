"""Shared fixtures for browser tests: a real sample-app server and a browser check."""

import asyncio
import os
import socket
import threading
import time
from collections.abc import Iterator

import pytest
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse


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

    _add_scroll_routes(test_app)
    _add_api_routes(test_app)
    test_app.mount("/", sample_app)
    return test_app


_SCROLL_PAGE = """<!DOCTYPE html><html><head><title>Scroll</title><style>
body{margin:0;width:4000px;height:4000px}
#status{position:fixed;top:0;left:0;background:#fff}
#box{position:fixed;top:60px;left:0;width:200px;height:100px;overflow:auto}
</style></head><body>
<div id="status">v=top h=left</div>
<div id="box"><div style="height:2000px">box content</div></div>
<div id="box-status" style="position:fixed;top:30px;left:0">box=top</div>
<script>
function update(){document.getElementById('status').textContent=
  'v='+(window.scrollY>0?'down':'top')+' h='+(window.scrollX>0?'right':'left');}
window.addEventListener('scroll',update);
document.getElementById('box').addEventListener('scroll',function(e){
  document.getElementById('box-status').textContent='box='+(e.target.scrollTop>0?'down':'top');});
</script></body></html>"""


def _add_scroll_routes(test_app: FastAPI) -> None:
    @test_app.get("/test/scroll", response_class=HTMLResponse)
    def scroll_page():
        return _SCROLL_PAGE


# The API page runs its own fixed script (part of the app under test, not scenario data).
# The closed port for the connection-refused call comes from the page's query string.
# "done" appears only after every response body has been read (a fetch() promise resolves
# when headers arrive, before the body finishes), so finished calls are really finished.
_API_PAGE = """<!DOCTYPE html><html><head><title>API page</title></head><body>
<p>Loading API data</p><script>
const closed = new URLSearchParams(location.search).get('closed');
const blockedOrigin = location.origin.replace('127.0.0.1', 'localhost');
function xhr(url){return new Promise(function(resolve){const r=new XMLHttpRequest();
  r.open('GET',url);r.onloadend=resolve;r.send();});}
function call(url, options){return fetch(url, options).then(function(r){return r.text();});}
Promise.allSettled([
  call('/test/api/ok?token=secret-token-123&page=2',
       {headers:{'Authorization':'Bearer sekrit-bearer-value'}}),
  xhr('/test/api/error'),
  call('/test/api/slow', {method:'POST', body:'password=hunter2'}),
  call('/test/api/item/eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.c2lnbmF0dXJlMTIz'), // pragma: allowlist secret (synthetic)
  closed ? call('http://127.0.0.1:' + closed + '/refused', {mode:'no-cors'}) : null,
  call(blockedOrigin + '/test/api/ok?token=secret-token-123', {mode:'no-cors'}),
]).then(function(){const p=document.createElement('p');p.id='done';
  p.textContent='API calls finished';document.body.appendChild(p);});
</script></body></html>"""

# Buttons that start API calls with different timing and outcomes (test-only page).
_API_TIMING_PAGE = """<!DOCTYPE html><html><head><title>API timing</title></head><body>
<button id="slow" onclick="fetch('/test/api/slow', {method: 'POST'})">slow</button>
<button id="fast" onclick="fetch('/test/api/ok')">fast</button>
<button id="fail" onclick="fetch('/test/api/error')">fail</button>
<button id="hang" onclick="fetch('/test/api/hang')">hang</button>
<button id="long" onclick="fetch('/test/api/ok?' + 'x'.repeat(700) + '=1')">long</button>
<button id="delayed-fail"
  onclick="setTimeout(function () { fetch('/test/api/error'); }, 200)">delayed fail</button>
</body></html>"""

# Test-only page for JSON body assertions. Each button fetches one body shape and shows
# "done" only after the body was read, so the call has finished when the test checks.
_BODY_PAGE = """<!DOCTYPE html><html><head><title>Body checks</title></head><body>
<button id="json" onclick="go('/test/api/json')">json</button>
<button id="text" onclick="go('/test/api/text')">text</button>
<button id="big" onclick="go('/test/api/big')">big</button>
<button id="post" onclick="go('/test/api/json', {method: 'POST'})">post</button>
<p id="out">idle</p>
<script>
function go(url, opts) {
  fetch(url, opts).then(function (r) { return r.text(); })
    .then(function () { document.getElementById('out').textContent = 'done'; });
}
</script></body></html>"""

# Browser-state pages for isolation tests: one writes state, one reports what it can see.
_STATE_SET_PAGE = """<!DOCTYPE html><html><head><title>Set state</title></head><body>
<script>
document.cookie = 'visible=cookie-from-scenario; path=/';
localStorage.setItem('k', 'local-from-scenario');
sessionStorage.setItem('k', 'session-from-scenario');
</script><p id="set">state written</p></body></html>"""

_STATE_READ_PAGE = """<!DOCTYPE html><html><head><title>Read state</title></head><body>
<p id="state">loading</p>
<script>
const seen = 'cookie=' + (document.cookie || 'none') +
  '|local=' + (localStorage.getItem('k') || 'none') +
  '|session=' + (sessionStorage.getItem('k') || 'none');
fetch('/test/state/server-cookies').then(r => r.text()).then(function (names) {
  document.getElementById('state').textContent = seen + '|server=' + (names || 'none');
});
</script></body></html>"""

_BACKEND_FORM_PAGE = """<!DOCTYPE html><html><head><title>Order form</title></head><body>
<input id="name"><button id="save" onclick="save()">save</button><p id="out">idle</p>
<script>
function save() {
  const v = encodeURIComponent(document.getElementById('name').value);
  fetch('/test/backend/orders/' + v, {method: 'POST'}).then(function (r) { return r.text(); })
    .then(function () { document.getElementById('out').textContent = 'saved'; });
}
</script></body></html>"""

_ISOLATION_PAGE = """<!DOCTYPE html><html><head><title>Isolation {name}</title></head><body>
<script>fetch('/test/api/only-{name}').then(function(r){return r.text();}).then(function(){
const p=document.createElement('p');
p.textContent='done {name}';document.body.appendChild(p);});</script></body></html>"""


def _add_api_routes(test_app: FastAPI) -> None:
    @test_app.get("/test/api-page", response_class=HTMLResponse)
    def api_page():
        response = HTMLResponse(_API_PAGE)
        response.set_cookie("session", "supersecret-cookie-value")
        return response

    @test_app.get("/test/isolation/{name}", response_class=HTMLResponse)
    def isolation_page(name: str):
        return _ISOLATION_PAGE.replace("{name}", name if name in ("a", "b") else "x")

    @test_app.get("/test/state/set", response_class=HTMLResponse)
    def state_set():
        response = HTMLResponse(_STATE_SET_PAGE)
        response.set_cookie("server_only", "http-only-value", httponly=True)
        return response

    @test_app.get("/test/state/read", response_class=HTMLResponse)
    def state_read():
        return _STATE_READ_PAGE

    @test_app.get("/test/state/server-cookies", response_class=PlainTextResponse)
    def state_server_cookies(request: Request):
        return ",".join(sorted(request.cookies))

    # Backend state on purpose: browser-context isolation cannot isolate this.
    backend_orders: list[str] = []

    @test_app.post("/test/backend/orders/{name}")
    def backend_add(name: str):
        backend_orders.append(name)
        return {"stored": len(backend_orders)}

    @test_app.get("/test/backend/form", response_class=HTMLResponse)
    def backend_form():
        return _BACKEND_FORM_PAGE

    @test_app.get("/test/backend/orders", response_class=PlainTextResponse)
    def backend_list():
        return ",".join(backend_orders) or "empty"

    @test_app.get("/test/body-page", response_class=HTMLResponse)
    def body_page():
        return _BODY_PAGE

    @test_app.api_route("/test/api/json", methods=["GET", "POST"])
    def api_json():
        return {
            "status": "accepted",
            "count": 3,
            "price": 49.5,
            "paid": True,
            "note": None,
            "token": "SECRET-BODY-VALUE-123",  # pragma: allowlist secret (synthetic)
            "items": [{"id": 7, "name": "Keyboard"}],
        }

    @test_app.get("/test/api/text", response_class=PlainTextResponse)
    def api_text():
        return "not json at all"

    @test_app.get("/test/api/big")
    def api_big():
        return {"status": "accepted", "padding": "x" * 200_000}

    @test_app.get("/test/api/ok")
    def api_ok():
        return {"ok": True}

    @test_app.get("/test/api/error")
    def api_error():
        return JSONResponse({"error": "boom"}, status_code=500)

    @test_app.post("/test/api/slow")
    async def api_slow():
        await asyncio.sleep(0.4)
        return {"slow": True}

    @test_app.get("/test/api/item/{token}")
    def api_item(token: str):
        return {"item": "ok"}

    @test_app.get("/test/api/only-{name}")
    def api_only(name: str):
        return {"name": name}

    @test_app.get("/test/api-timing", response_class=HTMLResponse)
    def api_timing_page():
        return _API_TIMING_PAGE

    @test_app.get("/test/api/hang")
    async def api_hang():
        await asyncio.sleep(3)
        return {"late": True}


@pytest.fixture()
def closed_port() -> int:
    """A local port with nothing listening (bound, then released)."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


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
    """
    Skip browser tests unless Playwright and its Chromium are installed.

    With AI_QA_REQUIRE_BROWSER=1 (set in CI's browser job) a missing browser is a failure
    instead, so a run cannot look green without Chromium actually running.
    """
    required = os.environ.get("AI_QA_REQUIRE_BROWSER") == "1"
    install_hint = 'pip install -e ".[web]" && python -m playwright install chromium'
    try:
        from playwright import sync_api
    except ImportError:
        if required:
            pytest.fail(f"AI_QA_REQUIRE_BROWSER=1 but Playwright is not installed ({install_hint})")
        pytest.skip(f"Playwright not installed: {install_hint}")
    try:
        with sync_api.sync_playwright() as playwright:
            playwright.chromium.launch(headless=True).close()
    except sync_api.Error as exc:
        if required:
            pytest.fail(f"AI_QA_REQUIRE_BROWSER=1 but Chromium could not start: {exc}")
        pytest.skip(f"Chromium not available ({install_hint}): {exc}")


@pytest.fixture()
def unused_local_url(closed_port) -> str:
    """An http URL on 127.0.0.1 where nothing is listening."""
    return f"http://127.0.0.1:{closed_port}"

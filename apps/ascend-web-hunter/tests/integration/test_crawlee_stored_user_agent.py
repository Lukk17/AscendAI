"""A `5-crawlee_adaptive` read with a stored session sends the stored user agent, in a real Chromium.

A local server answers every request with the User-Agent header it received. Crawlee's fingerprint
generator would replace the header, so the agent the server sees proves the stored one travelled.
Not part of the unit gate: excluded through `--ignore=tests/integration` in
`pyproject.toml`, run alone as `python -m pytest tests/integration -q --no-cov`.
"""

import html
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import ClassVar

import pytest

from src.reader.browser_guard import BrowserFamily
from src.reader.cloudflare.cookie_manager import PRODUCED_BY_NOVNC, cookie_manager
from src.reader.strategies.crawlee_strategy import CrawleeStrategy
from src.validator.url_validator import url_validator

pytestmark = pytest.mark.filterwarnings("ignore:Implicitly cleaning up:ResourceWarning")
"""Crawlee launches persistent browser contexts in temp dirs it never closes
itself; their GC-time cleanup warning is third-party noise."""

_PAGE_PATH = "/account"
_STORED_AGENT = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/148.0.0.0 Safari/537.36 Stored/7"
_SESSION_COOKIE = "session"


class _EchoAgentHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"
    seen: ClassVar[list[tuple[str, str, str]]] = []

    def log_message(self, *args: object) -> None:
        pass

    def do_GET(self) -> None:
        agent = self.headers.get("User-Agent", "")
        type(self).seen.append((self.path, agent, self.headers.get("Cookie", "")))
        body = (
            "<html><head><title>Account</title></head><body><article><p>"
            f"Signed in with <span id='agent'>{html.escape(agent)}</span>. "
            + "The account page lists the orders of the reader. " * 40
            + "</p></article></body></html>"
        ).encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture(scope="module")
def web_server() -> Iterator[str]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _EchoAgentHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://localhost:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


@pytest.fixture(autouse=True)
def allow_localhost(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("src.config.config.settings.ALLOWED_PRIVATE_HOSTS", ("localhost",))
    monkeypatch.setattr("src.config.config.settings.PLAYWRIGHT_HEADLESS", True)


@pytest.fixture(autouse=True)
def memory_sessions(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cookie_manager, "redis_client", None)
    monkeypatch.setattr(cookie_manager, "_memory_store", {})


async def test_a_crawlee_read_with_a_stored_session_sends_the_stored_user_agent(web_server: str) -> None:
    # given
    url = f"{web_server}{_PAGE_PATH}"
    state = {
        "cookies": [
            {
                "name": _SESSION_COOKIE,
                "value": "signed-in",
                "domain": "localhost",
                "path": "/",
                "expires": -1,
                "httpOnly": False,
                "secure": False,
                "sameSite": "Lax",
            }
        ],
        "origins": [],
    }
    await cookie_manager.save_storage_state(
        url,
        state,
        _STORED_AGENT,
        None,
        PRODUCED_BY_NOVNC,
        replaces_login=True,
        browser_family=BrowserFamily.CHROMIUM,
    )
    _EchoAgentHandler.seen.clear()

    # when
    page = await CrawleeStrategy(url_validator).get_html(url)

    # then
    page_requests = [(agent, cookie) for path, agent, cookie in _EchoAgentHandler.seen if path == _PAGE_PATH]
    assert page_requests
    assert {agent for agent, _ in page_requests} == {_STORED_AGENT}
    assert all(f"{_SESSION_COOKIE}=signed-in" in cookie for _, cookie in page_requests)
    assert f'<span id="agent">{html.escape(_STORED_AGENT)}</span>' in page

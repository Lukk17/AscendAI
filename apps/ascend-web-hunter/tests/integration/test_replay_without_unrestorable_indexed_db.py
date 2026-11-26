"""A read replays the stored cookies and localStorage when Playwright cannot restore the stored IndexedDB.

The stored IndexedDB repeats one key of a unique index through a valueEncoded value, which no save or
import rule reads, so Playwright's restore fails it. Each Chromium tier reads a local page that echoes
the Cookie header and writes the stored localStorage value into the page.
Not part of the unit gate: excluded through `--ignore=tests/integration` in
`pyproject.toml`, run alone as `python -m pytest tests/integration -q --no-cov`.
"""

import threading
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest

from src.reader.browser_guard import BrowserFamily
from src.reader.cloudflare.cookie_manager import PRODUCED_BY_NOVNC, cookie_manager
from src.reader.strategies.base_strategy import BaseStrategy
from src.reader.strategies.crawlee_strategy import CrawleeStrategy
from src.reader.strategies.patchright_strategy import PatchrightStrategy
from src.reader.strategies.playwright_strategy import PlaywrightStrategy
from src.validator.url_validator import url_validator

pytestmark = pytest.mark.filterwarnings("ignore:Implicitly cleaning up:ResourceWarning")
"""Crawlee launches persistent browser contexts in temp dirs it never closes
itself; their GC-time cleanup warning is third-party noise."""

_PAGE_PATH = "/account"
_STORED_AGENT = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/148.0.0.0 Safari/537.36 Stored/9"
_SHOW_LOCAL_STORAGE = "document.getElementById('token').textContent = localStorage.getItem('auth_token');"
_SENTENCE = "The account page lists the orders of the reader. "


class _EchoCookieHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def log_message(self, *args: object) -> None:
        return None

    def do_GET(self) -> None:
        cookie = self.headers.get("Cookie", "")
        body = (
            "<html><head><title>Account</title></head><body><article>"
            f"<p id='cookie'>cookie {cookie}</p><p id='token'></p><p>{_SENTENCE * 40}</p></article>"
            f"<script>{_SHOW_LOCAL_STORAGE}</script></body></html>"
        ).encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture(scope="module")
def web_server() -> Iterator[str]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _EchoCookieHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://localhost:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


@pytest.fixture(autouse=True)
def local_site(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("src.config.config.settings.ALLOWED_PRIVATE_HOSTS", ("localhost",))
    monkeypatch.setattr("src.config.config.settings.PLAYWRIGHT_HEADLESS", True)
    monkeypatch.setattr(cookie_manager, "redis_client", None)
    monkeypatch.setattr(cookie_manager, "_memory_store", {})


def _encoded_account(account_id: int, email: str) -> dict[str, Any]:
    return {
        "valueEncoded": {
            "o": [
                {"k": "id", "v": account_id},
                {"k": "email", "v": email},
                {"k": "seen", "v": {"d": "2026-11-26T08:00:00.000Z"}},
            ],
            "id": 1,
        }
    }


def _stored_session(origin: str) -> dict[str, Any]:
    return {
        "cookies": [
            {
                "name": "session",
                "value": "signed-in",
                "domain": "localhost",
                "path": "/",
                "expires": -1,
                "httpOnly": False,
                "secure": False,
                "sameSite": "Lax",
            }
        ],
        "origins": [
            {
                "origin": origin,
                "localStorage": [{"name": "auth_token", "value": "stored-token"}],
                "indexedDB": [
                    {
                        "name": "accounts",
                        "version": 1,
                        "stores": [
                            {
                                "name": "accounts",
                                "autoIncrement": False,
                                "keyPath": "id",
                                "records": [
                                    _encoded_account(1, "reader@example.com"),
                                    _encoded_account(2, "reader@example.com"),
                                ],
                                "indexes": [
                                    {
                                        "name": "by_email",
                                        "keyPath": "email",
                                        "multiEntry": False,
                                        "unique": True,
                                    }
                                ],
                            }
                        ],
                    }
                ],
            }
        ],
    }


@pytest.mark.parametrize(
    "tier",
    [
        pytest.param(
            lambda: PlaywrightStrategy(lambda: _STORED_AGENT, url_validator), id="4-playwright_stealth"
        ),
        pytest.param(lambda: PatchrightStrategy(lambda: _STORED_AGENT, url_validator), id="4a-patchright"),
        pytest.param(lambda: CrawleeStrategy(url_validator), id="5-crawlee_adaptive"),
    ],
)
async def test_a_read_goes_on_with_the_stored_cookies_and_local_storage_when_a_unique_index_breaks(
    web_server: str, tier: Callable[[], BaseStrategy]
) -> None:
    # given
    url = f"{web_server}{_PAGE_PATH}"
    await cookie_manager.save_storage_state(
        url,
        _stored_session(web_server),
        _STORED_AGENT,
        None,
        PRODUCED_BY_NOVNC,
        replaces_login=True,
        browser_family=BrowserFamily.CHROMIUM,
    )

    # when
    page = str(await tier().get_html(url))

    # then
    assert "cookie session=signed-in" in page
    assert "stored-token" in page

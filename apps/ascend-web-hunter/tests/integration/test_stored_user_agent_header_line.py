"""A stored user agent that breaks the header line adds no header line on the fast tier, in a real curl_cffi.

A local server records every header line it received. The session record is written the way a record saved
before the user agent rule looks, so only the rule on replay keeps the line break off the wire.
Not part of the unit gate: excluded through `--ignore=tests/integration` in
`pyproject.toml`, run alone as `python -m pytest tests/integration -q --no-cov`.
"""

import threading
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import ClassVar

import pytest

from src.config.config import settings
from src.reader.cloudflare.cookie_manager import cookie_manager
from src.reader.strategies.curl_cffi_fetcher import fetch_with_curl_cffi

_DRAWN_AGENT = "Mozilla/5.0 (X11; Linux x86_64) Chrome/148.0.0.0 Drawn/1"
_INJECTED_HEADER = "X-Injected"
_BROKEN_AGENT = f"Mozilla/5.0 Chrome/148.0.0.0\r\n{_INJECTED_HEADER}: 1"


class _HeaderRecorder(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"
    received: ClassVar[list[dict[str, str]]] = []

    def log_message(self, *args: object) -> None:
        return None

    def do_GET(self) -> None:
        type(self).received.append({name.lower(): value for name, value in self.headers.items()})
        body = b"<html><body><article><p>" + b"word " * 80 + b"</p></article></body></html>"
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture(scope="module")
def web_server() -> Iterator[str]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _HeaderRecorder)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://localhost:{server.server_address[1]}/page"
    server.shutdown()
    server.server_close()


@pytest.fixture(autouse=True)
def legacy_session(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("src.config.config.settings.ALLOWED_PRIVATE_HOSTS", ("localhost",))
    monkeypatch.setattr(cookie_manager, "redis_client", None)
    monkeypatch.setattr(cookie_manager, "_memory_store", {})
    cookie = {"name": "session", "value": "s", "domain": "localhost", "path": "/", "expires": -1}
    cookie_manager._memory_store[f"localhost:{settings.SESSION_DEFAULT_PROFILE}"] = {
        "auth": {
            "storage_state": {"cookies": [cookie], "origins": []},
            "user_agent": _BROKEN_AGENT,
            "browser_family": "chromium",
            "saved_at": time.time(),
            "is_login": True,
        }
    }
    _HeaderRecorder.received.clear()


async def test_a_stored_agent_with_a_line_break_adds_no_header_line_on_the_fast_tier(web_server: str) -> None:
    # when
    html = await fetch_with_curl_cffi(web_server, lambda: _DRAWN_AGENT, "test-fast-tier")

    # then
    assert "word" in html
    assert len(_HeaderRecorder.received) == 1
    headers = _HeaderRecorder.received[0]
    assert _INJECTED_HEADER.lower() not in headers
    assert headers["user-agent"] == _DRAWN_AGENT
    assert headers["cookie"] == "session=s"

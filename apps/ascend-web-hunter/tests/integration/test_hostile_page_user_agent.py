"""A page that clears a wall cannot choose the user agent stored with its clearance, in a real Chromium.

A local server answers the first address with a Cloudflare challenge. Its script overrides
`navigator.userAgent`, sets `cf_clearance` and moves on to a content page that overrides the agent too.
The stored WAF entry must hold the agent the tier set on its context, never the one the page reports.
Not part of the unit gate: excluded through `--ignore=tests/integration` in
`pyproject.toml`, run alone as `python -m pytest tests/integration -q --no-cov`.
"""

import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, ClassVar

import pytest

from src.config.config import settings
from src.reader.cloudflare.cookie_manager import cookie_manager
from src.reader.fingerprint import get_default_fingerprint
from src.reader.strategies.playwright_strategy import PlaywrightStrategy
from src.validator.url_validator import url_validator

_WALL_PATH = "/article"
_CONTENT_PATH = "/article/cleared"
_CHALLENGE_MS_BEFORE_CLEARING = 1500
_ARTICLE_SENTENCE = "The cleared article reads like any other page of the site. "


def _override_script(agent: str) -> str:
    return f"Object.defineProperty(navigator, 'userAgent', {{get: () => {json.dumps(agent)}}});"


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"
    hostile_agent: ClassVar[str] = ""

    def log_message(self, *args: object) -> None:
        return None

    def do_GET(self) -> None:
        override = _override_script(type(self).hostile_agent)
        if self.path == _WALL_PATH:
            script = (
                f"{override} setTimeout(() => {{ document.cookie = 'cf_clearance=c; path=/';"
                f" location.replace('{_CONTENT_PATH}'); }}, {_CHALLENGE_MS_BEFORE_CLEARING});"
            )
            body = (
                f"<html><head><title>Just a moment...</title></head><body>"
                f"<script>{script}</script></body></html>"
            ).encode()
            self._answer(503, body, {"cf-mitigated": "challenge"})
            return
        body = (
            f"<html><head><title>Cleared article</title><script>{override}</script></head>"
            f"<body><main><article><h1>Cleared article</h1><p>{_ARTICLE_SENTENCE * 40}"
            f"</p></article></main></body></html>"
        ).encode()
        self._answer(200, body, {})

    def _answer(self, status: int, body: bytes, headers: dict[str, str]) -> None:
        self.send_response(status)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(body)))
        for name, value in headers.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture(scope="module")
def web_server() -> Iterator[str]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://localhost:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


@pytest.fixture(autouse=True)
def empty_session_store(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("src.config.config.settings.ALLOWED_PRIVATE_HOSTS", ("localhost",))
    monkeypatch.setattr("src.config.config.settings.PLAYWRIGHT_HEADLESS", True)
    monkeypatch.setattr(cookie_manager, "redis_client", None)
    monkeypatch.setattr(cookie_manager, "_memory_store", {})


def _stored_waf_entry(url: str) -> dict[str, Any]:
    record = cookie_manager._memory_store[
        f"{cookie_manager.registrable_domain(url)}:{settings.SESSION_DEFAULT_PROFILE}"
    ]

    return dict(record["waf"])


@pytest.mark.parametrize(
    "hostile_agent",
    [
        "Mozilla/5.0 Chrome/148.0.0.0\r\nX-Injected: 1",
        "Mozilla/5.0 (X11; Linux x86_64) Chrome/148.0.0.0 Hostile/1.0",
    ],
    ids=["line-break", "a-valid-agent-the-page-chose"],
)
async def test_the_stored_clearance_keeps_the_agent_the_tier_set_not_the_one_the_page_reports(
    web_server: str, hostile_agent: str
) -> None:
    # given
    _Handler.hostile_agent = hostile_agent
    url = f"{web_server}{_WALL_PATH}"
    tier_agent = get_default_fingerprint().user_agent

    # when
    html = await PlaywrightStrategy(lambda: tier_agent, url_validator).get_html(url)

    # then
    assert "Cleared article" in html
    entry = _stored_waf_entry(url)
    assert [cookie["name"] for cookie in entry["storage_state"]["cookies"]] == ["cf_clearance"]
    assert entry["user_agent"] == tier_agent
    assert entry["user_agent"] != hostile_agent

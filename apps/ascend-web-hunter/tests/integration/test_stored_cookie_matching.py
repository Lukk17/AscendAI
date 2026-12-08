"""Stored cookies on the wire: real curl_cffi hops pinned to a local server under named hosts."""

import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import ClassVar

import pytest
from ascend_python_common.uri_guard import FetchTarget
from curl_cffi import requests

from src.fetch.pinned_fetch import make_send_hop
from src.session.stored_cookies import StoredCookie, StoredCookies


class _EchoHandler(BaseHTTPRequestHandler):
    received: ClassVar[list[tuple[str, set[str]]]] = []

    def log_message(self, *args: object) -> None:
        return None

    def do_GET(self) -> None:
        cookie_header = self.headers.get("Cookie") or ""
        names = {part.split("=", 1)[0].strip() for part in cookie_header.split(";") if part.strip()}
        _EchoHandler.received.append((self.headers.get("Host", "").split(":")[0], names))
        self.send_response(200)
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"ok")


@pytest.fixture(scope="module")
def echo_port() -> Iterator[int]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _EchoHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server.server_address[1]
    server.shutdown()
    server.server_close()


@pytest.fixture(autouse=True)
def fresh_log() -> None:
    _EchoHandler.received.clear()


def _target(host: str, path: str, port: int) -> FetchTarget:
    return FetchTarget(url=f"http://{host}:{port}{path}", host=host, port=port, addresses=("127.0.0.1",))


async def _send(cookies: StoredCookies, port: int, *hops: tuple[str, str]) -> list[tuple[str, set[str]]]:
    async with requests.AsyncSession(impersonate="chrome120") as session:
        send_hop = make_send_hop(session, {}, cookies, 5.0, {}, lambda _url: True)
        for host, path in hops:
            await send_hop(_target(host, path, port))

    return list(_EchoHandler.received)


async def test_each_hop_of_one_session_carries_only_the_cookies_its_host_path_and_scheme_match(
    echo_port: int,
) -> None:
    # given
    cookies = StoredCookies(
        (
            StoredCookie("login", "l", "login.example.com", host_only=True),
            StoredCookie("site", "s", "example.com", host_only=False),
            StoredCookie("secure", "x", "example.com", host_only=False, secure=True),
            StoredCookie("files", "f", "example.com", host_only=False, path="/files"),
        )
    )

    # when
    received = await _send(
        cookies, echo_port, ("login.example.com", "/start"), ("files.example.com", "/files/a.pdf")
    )

    # then
    assert received == [
        ("login.example.com", {"login", "site"}),
        ("files.example.com", {"site", "files"}),
    ]


async def test_a_session_of_one_owner_of_a_private_suffix_sends_nothing_to_another_owner(
    echo_port: int,
) -> None:
    # given
    cookies = StoredCookies(
        (
            StoredCookie("user_session", "v", "victim.github.io", host_only=False),
            StoredCookie("host", "h", "victim.github.io", host_only=True),
        )
    )

    # when
    received = await _send(cookies, echo_port, ("victim.github.io", "/"), ("attacker.github.io", "/"))

    # then
    assert received == [("victim.github.io", {"user_session", "host"}), ("attacker.github.io", set())]


async def test_a_host_only_cookie_of_a_dotless_host_is_sent_to_that_host_only(echo_port: int) -> None:
    # given
    cookies = StoredCookies(
        (
            StoredCookie("fake_site", "f", "e2e-fake-site", host_only=True),
            StoredCookie("local", "l", "localhost", host_only=True),
        )
    )

    # when
    received = await _send(cookies, echo_port, ("e2e-fake-site", "/"), ("localhost", "/"))

    # then
    assert received == [("e2e-fake-site", {"fake_site"}), ("localhost", {"local"})]

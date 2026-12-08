"""A pinned hop to a Unicode name reaches the address the guard checked, with the cookies of that name.

libcurl looks up the ASCII name of a Unicode host and ignores a `CURLOPT_RESOLVE` entry under the Unicode
name, so a hop sent to the Unicode name would make its own lookup. The hop goes to the local server
under its pinned address, and an IPv6 address gets its host-only cookie.
Not part of the unit gate: excluded through `--ignore=tests/integration` in
`pyproject.toml`, run alone as `python -m pytest tests/integration -q --no-cov`.
"""

import socket
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from ascend_python_common.uri_guard import FetchTarget
from curl_cffi.requests import AsyncSession

from src.fetch.pinned_fetch import make_send_hop
from src.session.stored_cookies import StoredCookies

_SHORT_TIMEOUT_SECONDS = 5.0


class _EchoHandler(BaseHTTPRequestHandler):
    def log_message(self, *args: object) -> None:
        return None

    def do_GET(self) -> None:
        body = f"host={self.headers.get('Host')} cookie={self.headers.get('Cookie')}".encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class _Ipv6Server(ThreadingHTTPServer):
    address_family = socket.AF_INET6


def _served(server: ThreadingHTTPServer) -> Iterator[int]:
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server.server_address[1]
    server.shutdown()
    server.server_close()


@pytest.fixture
def ipv4_port() -> Iterator[int]:
    yield from _served(ThreadingHTTPServer(("127.0.0.1", 0), _EchoHandler))


@pytest.fixture
def ipv6_port() -> Iterator[int]:
    yield from _served(_Ipv6Server(("::1", 0), _EchoHandler))


def _cookies(domain: str) -> StoredCookies:
    return StoredCookies.from_storage_state(
        {"cookies": [{"name": "sid", "value": "v", "domain": domain, "path": "/"}]}
    )


async def _answer(target: FetchTarget, cookies: StoredCookies) -> str:
    async with AsyncSession() as session:
        send_hop = make_send_hop(session, {}, cookies, _SHORT_TIMEOUT_SECONDS, {}, lambda _url: True)
        hop = await send_hop(target)

    text: str = hop.answer.text

    return text


async def test_a_hop_to_a_unicode_name_reaches_its_pinned_address_with_the_cookie_of_that_name(
    ipv4_port: int,
) -> None:
    # given
    target = FetchTarget(
        url=f"http://é.com:{ipv4_port}/", host="é.com", port=ipv4_port, addresses=("127.0.0.1",)
    )

    # when
    answer = await _answer(target, _cookies("xn--9ca.com"))

    # then
    assert answer == f"host=xn--9ca.com:{ipv4_port} cookie=sid=v"


async def test_a_hop_to_an_ipv6_address_carries_its_host_only_cookie(ipv6_port: int) -> None:
    # given
    target = FetchTarget(url=f"http://[::1]:{ipv6_port}/", host="::1", port=ipv6_port)

    # when
    answer = await _answer(target, _cookies("[::1]"))

    # then
    assert answer == f"host=[::1]:{ipv6_port} cookie=sid=v"

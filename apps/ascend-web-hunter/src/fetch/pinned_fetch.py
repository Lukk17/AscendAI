"""Pinned curl_cffi hop for the guarded redirect loop.

One function opens no session of its own: the caller opens the
``curl_cffi`` session, this module pins each checked hop through
``CURLOPT_RESOLVE`` and hands the loop to the library's
``follow_guarded_redirects``. It writes no redirect loop of its own.
"""

import asyncio
import ipaddress
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager, suppress
from dataclasses import replace
from http.cookiejar import Cookie
from typing import Any, Final
from urllib.parse import urlsplit, urlunsplit

from ascend_python_common.uri_guard import (
    FetchPolicy,
    FetchTarget,
    HopAnswer,
    UnsafeUriError,
    follow_guarded_redirects,
)
from curl_cffi import CurlOpt
from curl_cffi.requests import Cookies

from src.session.site import registrable_site
from src.session.stored_cookies import StoredCookie, StoredCookies

NO_COMPRESSION_HEADERS: Final[dict[str, str]] = {"Accept-Encoding": "identity"}

_HTTPS_SCHEME: Final[str] = "https"
_STREAM_STOP_GRACE_SECONDS: Final[float] = 1.0
_IDNA: Final[str] = "idna"
_ASCII: Final[str] = "ascii"


def _ascii_host(host: str) -> str:
    """*host* as libcurl sends it, a name in ASCII by the IDNA encoding the address lookup of the guard used.

    Raises:
        UnsafeUriError: when *host* has no ASCII form.
    """
    if host.isascii():
        return host
    try:
        return host.encode(_IDNA).decode(_ASCII)
    except UnicodeError as error:
        raise UnsafeUriError("host has no ASCII form") from error


def _ascii_target(target: FetchTarget) -> FetchTarget:
    """*target* addressed by the ASCII name libcurl looks up, so its pinned address entry is the one used."""
    if target.host is None or target.host.isascii():
        return target
    host = _ascii_host(target.host)
    parts = urlsplit(target.url)
    netloc = host if parts.port is None else f"{host}:{parts.port}"

    return replace(target, url=urlunsplit(parts._replace(netloc=netloc)), host=host)


def _resolve_entries(target: FetchTarget) -> list[str]:
    if target.host is None or target.port is None:
        return []
    try:
        ipaddress.ip_address(target.host)
    except ValueError:
        pass
    else:
        return []
    if not target.addresses:
        return []
    rendered = ",".join(f"[{a}]" if ":" in a else a for a in target.addresses)
    return [f"{target.host}:{target.port}:{rendered}"]


async def follow_pinned_redirects(
    first: FetchTarget,
    policy: FetchPolicy,
    send_request: Callable[[FetchTarget], Awaitable[HopAnswer[Any]]],
) -> HopAnswer[Any]:
    """Follow the guarded redirect chain for one already-checked *first* hop."""
    return await follow_guarded_redirects(first, policy, send_request)


async def stop_stream(response: Any) -> None:
    """Abort a streamed curl_cffi transfer and close it without draining the rest of the body."""
    response.quit_now.set()
    with suppress(TimeoutError):
        async with asyncio.timeout(_STREAM_STOP_GRACE_SECONDS):
            await response.aclose()


@asynccontextmanager
async def stopping_hops(
    send_hop: Callable[[FetchTarget], Awaitable[HopAnswer[Any]]],
) -> AsyncIterator[Callable[[FetchTarget], Awaitable[HopAnswer[Any]]]]:
    """Wrap a streamed *send_hop* so each answer is stopped, undrained, before the next hop or on exit."""
    latest: Any = None

    async def stop_latest() -> None:
        nonlocal latest
        response, latest = latest, None
        if response is not None:
            await stop_stream(response)

    async def tracked_hop(target: FetchTarget) -> HopAnswer[Any]:
        nonlocal latest
        await stop_latest()
        answer = await send_hop(target)
        latest = answer.answer
        return answer

    try:
        yield tracked_hop
    finally:
        await stop_latest()


def leave_bodies_undecoded(session: Any) -> None:
    """Stop libcurl inflating response bodies on *session*, so a byte cap counts the bytes on the wire."""
    session.curl_options[CurlOpt.HTTP_CONTENT_DECODING] = 0


def _cookie_site(url: str) -> str:
    host = urlsplit(url).hostname or ""

    return registrable_site(host) or host


def cookies_stay_on_site(first_url: str) -> Callable[[str], bool]:
    """Build the check that a hop is on the site of *first_url*, and on https when it was.

    The site is the registrable domain under the public and the private suffix lists, so
    two owners of one private suffix such as github.io are two sites.
    """
    site = _cookie_site(first_url)
    needs_https = urlsplit(first_url).scheme == _HTTPS_SCHEME

    def is_on_site(hop_url: str) -> bool:
        if needs_https and urlsplit(hop_url).scheme != _HTTPS_SCHEME:
            return False

        return _cookie_site(hop_url) == site

    return is_on_site


def _host_only_cookie(cookie: StoredCookie, host: str) -> Cookie:
    return Cookie(
        version=0,
        name=cookie.name,
        value=cookie.value,
        port=None,
        port_specified=False,
        domain=host,
        domain_specified=False,
        domain_initial_dot=False,
        path=cookie.path,
        path_specified=True,
        secure=cookie.secure,
        expires=None,
        discard=True,
        comment=None,
        comment_url=None,
        rest={},
    )


def curl_cookies(matched: tuple[StoredCookie, ...], host: str) -> Cookies:
    """The curl_cffi jar of *matched* that keeps each cookie's domain, path and secure flag in libcurl.

    A host-only cookie is bound to *host*, the host of the hop it goes with, in the ASCII form libcurl
    compares, and matches no subdomain.
    """
    jar = Cookies()
    curl_host = _ascii_host(host)
    for cookie in matched:
        if cookie.host_only:
            jar.jar.set_cookie(_host_only_cookie(cookie, curl_host))
            continue
        jar.set(cookie.name, cookie.value, domain=f".{cookie.domain}", path=cookie.path, secure=cookie.secure)

    return jar


def make_send_hop(
    session: Any,
    headers: dict[str, str],
    cookies: StoredCookies,
    timeout_seconds: float,
    extra_kwargs: dict[str, Any],
    send_cookies_to: Callable[[str], bool],
) -> Callable[[FetchTarget], Awaitable[HopAnswer[Any]]]:
    """Build the curl_cffi hop that pins each target and sends the stored *cookies* that match it.

    A hop *send_cookies_to* refuses gets no cookie and an emptied session jar. Every other hop gets
    the stored cookies whose domain, path and secure flag match its address (RFC 6265). A hop to a
    Unicode name is sent to its ASCII name, the name its pinned address entry holds, because libcurl
    looks up the ASCII name and ignores an entry under the Unicode one, measured with curl_cffi.

    Raises:
        UnsafeUriError: when the host of a hop has no ASCII form.
    """

    async def send_hop(checked: FetchTarget) -> HopAnswer[Any]:
        target = _ascii_target(checked)
        session.curl_options[CurlOpt.RESOLVE] = _resolve_entries(target)
        hop_kwargs: dict[str, Any] = dict(extra_kwargs)
        matched: tuple[StoredCookie, ...] = ()
        if cookies and not send_cookies_to(target.url):
            session.cookies.clear()
        elif cookies:
            matched = cookies.for_url(target.url)
        hop_cookies = curl_cookies(matched, urlsplit(target.url).hostname or "")
        response = await session.get(
            target.url,
            headers=headers,
            cookies=hop_cookies,
            timeout=timeout_seconds,
            allow_redirects=False,
            **hop_kwargs,
        )
        return HopAnswer(
            status=response.status_code,
            location=response.headers.get("location"),
            answer=response,
        )

    return send_hop

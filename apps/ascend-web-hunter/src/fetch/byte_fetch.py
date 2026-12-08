"""Bounded byte fetch for routed files and downloads.

``stream_to_file`` downloads one URL to a temporary file without ever holding
the whole body in memory. The first URL and every redirect hop pass the same
guard the read tiers face, each hop pinned through ``CURLOPT_RESOLVE`` by
``src.fetch.pinned_fetch.make_send_hop``, and the redirect chain itself is the
library's ``follow_guarded_redirects``. This module writes no redirect loop of
its own. A replayed cookie goes only to hops on the site of the first URL,
never from https to http, and only to a hop its domain, path and secure flag
match.

The body streams in chunks with ``stream=True``: a declared ``Content-Length``
above *max_bytes* is refused before one body byte is read, also when the
server closes before sending a body and curl fails the transfer, and a body
that passes the limit mid-stream is stopped and its partial file deleted.
Every hop goes through the proxy ``proxy_provider`` serves the calling path: CRAWL_PROXY_URL inside a crawl
fetch, PROXY_URL otherwise. libcurl decoding is off, so a compressed body is inflated here and the limit
counts the inflated bytes, and a compressed file that stops before its
content coding ends is a failure. The SHA-256 of the written bytes is computed
while they are written. A caller may check the first bytes and refuse them,
which stops the stream at once. A refusal is answered as a ``FetchRefusal``
that carries the status, the headers and the first body bytes, so the caller
can judge a wall. A written file that the caller does not receive is deleted
on every exit. Each redirect answer is stopped, undrained, before the next hop
is sent.
"""

import asyncio
import hashlib
import logging
import tempfile
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import IO, Any, Final

from ascend_python_common.uri_guard import (
    FetchPolicy,
    FetchTarget,
    HopAnswer,
    UnsafeUriError,
    follow_guarded_redirects,
)
from curl_cffi import requests
from curl_cffi.requests import BrowserTypeLiteral
from curl_cffi.requests.exceptions import RequestException

from src.config.config import settings
from src.fetch.capped_inflate import BodyOverLimitError, declared_content_length, drain_inflated
from src.fetch.pinned_fetch import (
    check_pinned_uri,
    cookies_stay_on_site,
    leave_bodies_undecoded,
    make_send_hop,
    stopping_hops,
)
from src.observability.safe_address import address_without_query
from src.proxy.proxy_provider import proxy_provider
from src.session.stored_cookies import StoredCookies

logger = logging.getLogger(__name__)

FIRST_BYTES_WINDOW: Final[int] = 64 * 1024
BROWSER_IMPERSONATION: Final[BrowserTypeLiteral] = "chrome120"

_SUCCESS_STATUSES = range(200, 300)

FirstBytesCheck = Callable[[bytes], str | None]


class DocumentTooLargeError(Exception):
    """The answer declares or delivers more bytes than the cap allows."""


class RefusalKind(StrEnum):
    UNSAFE_URI = "unsafe_uri"
    ANSWER = "answer"
    FIRST_BYTES = "first_bytes"
    TRANSPORT = "transport"
    DEADLINE = "deadline"


@dataclass(frozen=True)
class FetchedFile:
    path: Path
    size_bytes: int
    sha256: str
    final_url: str
    headers: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class FetchRefusal:
    kind: RefusalKind
    status: int | None = None
    headers: dict[str, str] = field(default_factory=dict)
    body_prefix: bytes = b""
    reason: str | None = None


StreamResult = FetchedFile | FetchRefusal


class _StopStream(Exception):
    """The refused body has given every byte its prefix needs."""


class _Spool:
    def __init__(self, file: IO[bytes], check: FirstBytesCheck | None) -> None:
        self._file = file
        self._pending_check = check
        self._digest = hashlib.sha256()
        self._prefix_cap = settings.CHALLENGE_DETECTION_MAX_BYTES
        self._head = bytearray()
        self._head_cap = max(FIRST_BYTES_WINDOW, self._prefix_cap)
        self.size_bytes = 0
        self.refusal: str | None = None

    @property
    def sha256(self) -> str:
        return self._digest.hexdigest()

    @property
    def prefix(self) -> bytes:
        return bytes(self._head[: self._prefix_cap])

    def write(self, piece: bytes) -> None:
        self._head += piece[: self._head_cap - len(self._head)]
        if self.refusal is not None:
            self._stop_when_prefix_is_full()
            return
        self._file.write(piece)
        self._digest.update(piece)
        self.size_bytes += len(piece)
        if self._pending_check is not None and len(self._head) >= FIRST_BYTES_WINDOW:
            self._run_check(self._pending_check)

    def finish(self) -> None:
        if self._pending_check is not None:
            self._run_check(self._pending_check)

    def _run_check(self, check: FirstBytesCheck) -> None:
        self._pending_check = None
        self.refusal = check(bytes(self._head[:FIRST_BYTES_WINDOW]))
        if self.refusal is not None:
            self._stop_when_prefix_is_full()

    def _stop_when_prefix_is_full(self) -> None:
        if len(self._head) >= self._prefix_cap:
            raise _StopStream


def _hop_extra() -> dict[str, object]:
    extra: dict[str, object] = {"stream": True}
    proxies = proxy_provider.for_curl_cffi()
    if proxies is not None:
        extra["proxies"] = proxies

    return extra


def _discard_spool(path: Path) -> None:
    path.unlink(missing_ok=True)


def _plain_headers(response: Any) -> dict[str, str]:
    return {str(name).lower(): str(value) for name, value in response.headers.items()}


async def stream_to_file(
    url: str,
    max_bytes: int,
    *,
    policy: FetchPolicy,
    headers: dict[str, str] | None = None,
    cookies: StoredCookies | None = None,
    timeout_seconds: float = 30.0,
    first_bytes_check: FirstBytesCheck | None = None,
    directory: Path | None = None,
    deadline_seconds: float | None = None,
    impersonate: BrowserTypeLiteral | None = BROWSER_IMPERSONATION,
) -> StreamResult:
    """Fetch *url* to a temporary file capped at *max_bytes*.

    *impersonate* names the browser whose TLS and headers curl_cffi copies, None for plain libcurl.

    Returns a ``FetchedFile`` when a 2xx body fits the cap and *first_bytes_check* accepts its first
    ``FIRST_BYTES_WINDOW`` bytes, and a ``FetchRefusal`` when the guard refuses a hop, the final answer is not
    2xx, the check refuses, the transport fails or *deadline_seconds* passes. A partial file never survives.

    Raises:
        DocumentTooLargeError: a 2xx answer declares or delivers more than *max_bytes*.
    """
    safe_url = address_without_query(url)
    if deadline_seconds is None:
        return await _stream(
            url,
            safe_url,
            max_bytes,
            policy,
            headers,
            cookies,
            timeout_seconds,
            first_bytes_check,
            directory,
            impersonate,
        )
    try:
        async with asyncio.timeout(deadline_seconds):
            return await _stream(
                url,
                safe_url,
                max_bytes,
                policy,
                headers,
                cookies,
                timeout_seconds,
                first_bytes_check,
                directory,
                impersonate,
            )
    except TimeoutError:
        logger.warning("byte_fetch: %s passed its deadline of %s seconds", safe_url, deadline_seconds)
        return FetchRefusal(RefusalKind.DEADLINE)


async def _stream(
    url: str,
    safe_url: str,
    max_bytes: int,
    policy: FetchPolicy,
    headers: dict[str, str] | None,
    cookies: StoredCookies | None,
    timeout_seconds: float,
    first_bytes_check: FirstBytesCheck | None,
    directory: Path | None,
    impersonate: BrowserTypeLiteral | None,
) -> StreamResult:
    try:
        first = await check_pinned_uri(url, policy)
    except UnsafeUriError:
        logger.warning("byte_fetch: SSRF guard refused %s", safe_url)
        return FetchRefusal(RefusalKind.UNSAFE_URI)

    result: StreamResult | None = None
    delivered = False
    try:
        async with requests.AsyncSession(impersonate=impersonate) as session:
            leave_bodies_undecoded(session)
            pinned_hop = make_send_hop(
                session,
                headers or {},
                cookies or StoredCookies(),
                timeout_seconds,
                _hop_extra(),
                cookies_stay_on_site(url),
            )
            last_url = url

            async def send_hop(target: FetchTarget) -> HopAnswer[Any]:
                nonlocal last_url
                last_url = target.url
                try:
                    return await pinned_hop(target)
                except RequestException as failure:
                    _refuse_declared_oversize(failure.response, max_bytes, safe_url)
                    raise

            async with stopping_hops(send_hop) as tracked_hop:
                final = await follow_guarded_redirects(first, policy, tracked_hop)
                result = await _drain_final(
                    final, last_url, max_bytes, safe_url, first_bytes_check, directory
                )
        delivered = True

        return result
    except DocumentTooLargeError:
        raise
    except UnsafeUriError:
        logger.warning("byte_fetch: SSRF guard refused a redirect hop of %s", safe_url)
        return FetchRefusal(RefusalKind.UNSAFE_URI)
    except Exception as e:
        logger.warning("byte_fetch failed for URL %s: %s", safe_url, type(e).__name__)
        return FetchRefusal(RefusalKind.TRANSPORT)
    finally:
        if isinstance(result, FetchedFile) and not delivered:
            _discard_spool(result.path)


def _refuse_declared_oversize(response: Any, max_bytes: int, safe_url: str) -> None:
    """Raise when a 2xx answer declares a body above the cap."""
    if response is None or response.status_code not in _SUCCESS_STATUSES:
        return
    declared = declared_content_length(response.headers)
    if declared is not None and declared > max_bytes:
        logger.warning("byte_fetch refused %s: declared %d bytes above the cap", safe_url, declared)
        raise DocumentTooLargeError(safe_url)


async def _answer_prefix(response: Any) -> bytes:
    pieces: list[bytes] = []
    with suppress(BodyOverLimitError, RequestException, ValueError):
        await drain_inflated(response, settings.CHALLENGE_DETECTION_MAX_BYTES, pieces.append)
    return b"".join(pieces)


async def _drain_final(
    final: HopAnswer[Any],
    final_url: str,
    max_bytes: int,
    safe_url: str,
    first_bytes_check: FirstBytesCheck | None,
    directory: Path | None,
) -> StreamResult:
    """Write the final hop body to a temp file, honouring the byte cap and the first bytes check."""
    response: Any = final.answer
    if response.status_code not in _SUCCESS_STATUSES:
        logger.warning("byte_fetch refused %s: the answer was HTTP %d", safe_url, response.status_code)
        return FetchRefusal(
            RefusalKind.ANSWER,
            status=response.status_code,
            headers=_plain_headers(response),
            body_prefix=await _answer_prefix(response),
        )
    _refuse_declared_oversize(response, max_bytes, safe_url)
    over = False
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(delete=False, dir=directory) as tmp:
            tmp_path = Path(tmp.name)
            spool = _Spool(tmp, first_bytes_check)
            try:
                await drain_inflated(response, max_bytes, spool.write, require_whole=True)
                spool.finish()
            except _StopStream:
                pass
            except BodyOverLimitError:
                over = spool.refusal is None
                if over:
                    logger.warning("byte_fetch stopped %s: body passed the cap", safe_url)
    except BaseException:
        if tmp_path is not None:
            _discard_spool(tmp_path)
        raise
    if over or spool.refusal is not None:
        _discard_spool(tmp_path)
    if over:
        raise DocumentTooLargeError(safe_url)
    if spool.refusal is not None:
        logger.warning("byte_fetch refused %s: the first bytes were refused as %s", safe_url, spool.refusal)
        return FetchRefusal(
            RefusalKind.FIRST_BYTES,
            status=response.status_code,
            headers=_plain_headers(response),
            body_prefix=spool.prefix,
            reason=spool.refusal,
        )
    return FetchedFile(
        path=tmp_path,
        size_bytes=spool.size_bytes,
        sha256=spool.sha256,
        final_url=final_url,
        headers=_plain_headers(response),
    )

"""Step 5 of a download, ``browser_download``: the file taken through a browser context.

The context is the only one of the service that accepts downloads, every tier context and the
NoVNC context pass ``accept_downloads=False``. It carries the stored session of the target, the
browser guard, and the tunnel listener capped at ``DOWNLOAD_MAX_BYTES`` as its proxy. Chromium
writes the partial file into ``browser_downloads_folder()``. The names in that folder are noted
before the navigation, and a watchdog adds up the files that appeared after it every
``DOWNLOAD_WATCHDOG_INTERVAL_SECONDS``, so a file another writer left there is never counted. It
cancels the download over the byte limit or past the deadline. One browser download runs at a time
in a process.

A main frame that answers a 2xx file of a media type other than HTML without a Content-Disposition
of type attachment, such as a PDF the built-in viewer would show, is turned into a download. A
Chrome DevTools Protocol session of the page pauses every document answer at its headers, and for
such a file it replaces the Content-Disposition with an attachment that names the server's own file
name, cleaned and percent-encoded. A 2xx answer with no media type or an empty one counts as such a
file, because Chromium sniffs its body. Chromium then saves the file like any other download, under
the same watchdog, byte limit and deadline, and the file carries the Content-Disposition the server
sent. An answer with a header that is no valid HTTP field, with Content-Disposition headers that
differ, or that meets any error before it goes on is failed instead. Every other answer goes on
unchanged.
"""

import asyncio
import hashlib
import logging
import re
import uuid
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from playwright.async_api import Browser, BrowserContext, CDPSession, Download, Page
from playwright.async_api import Error as PlaywrightError

from src.config.config import settings
from src.download.errors import DownloadFailedError
from src.download.models import attachment_disposition, server_name
from src.download.temp_files import browser_downloads_folder, download_folder
from src.fetch.byte_fetch import DocumentTooLargeError, FetchedFile
from src.observability.safe_address import address_digest, address_without_query
from src.proxy.proxy_provider import proxy_provider
from src.reader.browser_guard import BrowserFamily, browser_tunnel, guarded_goto, install_browser_guard
from src.reader.cloudflare.cookie_manager import cookie_manager
from src.reader.fingerprint import get_default_fingerprint
from src.reader.strategies.browser_read import raise_if_refused
from src.reader.strategies.main_frame_response import is_file_answer
from src.runtime.browser_pool import browser_pool
from src.session.replay_context import new_replay_context
from src.validator.url_validator import url_validator

logger = logging.getLogger(__name__)

DOWNLOAD_STARTING: Final[str] = "Download is starting"
"""The text of the navigation error Playwright's Chromium raises when a navigation starts a download."""
_HASH_CHUNK_BYTES: Final[int] = 1024 * 1024
_MS_PER_SECOND: Final[int] = 1000
_PART_SUFFIX: Final[str] = ".part"
_LEAST_WAIT_MS: Final[float] = 1.0
_CONTENT_DISPOSITION: Final[str] = "content-disposition"
_CONTENT_TYPE: Final[str] = "content-type"
_ATTACHMENT: Final[str] = "attachment"
_DISPOSITION_PARAMETER_SEPARATOR: Final[str] = ";"
_NO_DOWNLOAD: Final[str] = "the page started no download in the browser"
_NOT_OPENED: Final[str] = "the browser could not open the address"
_NOT_PREPARED: Final[str] = "the browser could not prepare the page for the download"
_FETCH_PAUSED: Final[str] = "Fetch.requestPaused"
_DOCUMENT_ANSWERS: Final[dict[str, list[dict[str, str]]]] = {
    "patterns": [{"urlPattern": "*", "resourceType": "Document", "requestStage": "Response"}]
}
_FAILED_REASON: Final[str] = "Failed"
_UNTYPED_MEDIA_TYPE: Final[str] = "application/octet-stream"
_HEADER_NAME: Final[re.Pattern[str]] = re.compile(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+")
_HEADER_VALUE_CONTROL: Final[re.Pattern[str]] = re.compile(r"[\x00-\x08\x0a-\x1f\x7f]")

_step_lock = asyncio.Lock()


@dataclass(frozen=True)
class _Watched:
    """One browser download: its byte limit, its deadline, how it is logged and the folder's earlier files."""

    max_bytes: int
    deadline: float
    safe_url: str
    url_digest: str
    foreign: frozenset[str]


def _entry_names(folder: Path) -> frozenset[str]:
    if not folder.is_dir():
        return frozenset()
    return frozenset(entry.name for entry in folder.iterdir())


def _file_bytes(entry: Path) -> int:
    try:
        return entry.stat().st_size if entry.is_file() else 0
    except FileNotFoundError:
        return 0


def _own_bytes(folder: Path, foreign: frozenset[str]) -> int:
    """The bytes of the files in *folder* whose names are not in *foreign*."""
    if not folder.is_dir():
        return 0
    return sum(_file_bytes(entry) for entry in folder.iterdir() if entry.name not in foreign)


def _hash_file(path: Path) -> tuple[int, str]:
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as stream:
        while chunk := stream.read(_HASH_CHUNK_BYTES):
            digest.update(chunk)
            size += len(chunk)
    return size, digest.hexdigest()


def _discard(path: Path) -> None:
    path.unlink(missing_ok=True)


def _part_path() -> Path:
    return download_folder() / f"{uuid.uuid4().hex}{_PART_SUFFIX}"


def _seconds_left(deadline: float) -> float:
    return max(deadline - asyncio.get_running_loop().time(), 0.0)


async def _download_context(browser: Browser, url: str, profile: str | None) -> BrowserContext:
    fingerprint = get_default_fingerprint()
    replay = await cookie_manager.get_replay(url, profile, family=BrowserFamily.CHROMIUM)
    options: dict[str, Any] = {
        "user_agent": replay.user_agent or fingerprint.user_agent,
        "viewport": {"width": fingerprint.viewport_width, "height": fingerprint.viewport_height},
        "locale": fingerprint.locale,
        "timezone_id": fingerprint.timezone_id,
        "service_workers": "block",
        "accept_downloads": True,
        "proxy": browser_tunnel.download_proxy(proxy_provider.for_playwright()),
    }

    return await new_replay_context(
        browser.new_context, url, profile, replay.storage_state, family=BrowserFamily.CHROMIUM, **options
    )


def _header_values(entries: list[dict[str, str]], name: str) -> list[str]:
    return [entry["value"] for entry in entries if entry["name"].lower() == name]


def _header_value(entries: list[dict[str, str]], name: str) -> str | None:
    return next(iter(_header_values(entries, name)), None)


def _has_differing_dispositions(entries: list[dict[str, str]]) -> bool:
    return len(set(_header_values(entries, _CONTENT_DISPOSITION))) > 1


def _is_valid_header(entry: dict[str, str]) -> bool:
    return _HEADER_NAME.fullmatch(entry["name"]) is not None and not _HEADER_VALUE_CONTROL.search(
        entry["value"]
    )


def _is_attachment(disposition: str | None) -> bool:
    if disposition is None:
        return False

    return disposition.split(_DISPOSITION_PARAMETER_SEPARATOR, 1)[0].strip().lower() == _ATTACHMENT


def _attachment_headers(entries: list[dict[str, str]], url: str) -> list[dict[str, str]]:
    """*entries* with every Content-Disposition replaced by one attachment naming the server's file name."""
    disposition = _header_value(entries, _CONTENT_DISPOSITION)
    named = {_CONTENT_DISPOSITION: disposition} if disposition else {}
    name = server_name(named, url, settings.DOWNLOAD_FILE_NAME_MAX_LENGTH)
    kept = [entry for entry in entries if entry["name"].lower() != _CONTENT_DISPOSITION]

    return [*kept, {"name": "Content-Disposition", "value": attachment_disposition(name)}]


class _ShownFileRewrite:
    """Turns the 2xx file answer of the main frame the browser would show into a download it saves.

    ``server_headers`` holds the Content-Disposition the server sent with the rewritten answer, none
    when it sent none, and stays None while no answer was rewritten.
    """

    def __init__(self, session: CDPSession, main_frame_id: str) -> None:
        self._session = session
        self._main_frame_id = main_frame_id
        self._answers: set[asyncio.Task[None]] = set()
        self.server_headers: dict[str, str] | None = None

    def on_paused(self, event: dict[str, Any]) -> None:
        answer = asyncio.get_running_loop().create_task(self._answer(event))
        self._answers.add(answer)
        answer.add_done_callback(self._answers.discard)

    async def start(self) -> None:
        self._session.on(_FETCH_PAUSED, self.on_paused)
        await self._session.send("Fetch.enable", _DOCUMENT_ANSWERS)

    async def stop(self) -> None:
        self._session.remove_listener(_FETCH_PAUSED, self.on_paused)
        with suppress(PlaywrightError):
            await self._session.detach()
        for answer in self._answers:
            answer.cancel()
        await asyncio.gather(*self._answers, return_exceptions=True)

    def _is_main_frame_file(self, event: dict[str, Any], entries: list[dict[str, str]]) -> bool:
        status = event.get("responseStatusCode")
        if event.get("frameId") != self._main_frame_id or status is None:
            return False

        return is_file_answer(status, _header_value(entries, _CONTENT_TYPE) or _UNTYPED_MEDIA_TYPE)

    async def _answer(self, event: dict[str, Any]) -> None:
        request_id: str = event["requestId"]
        url: str = event["request"]["url"]
        try:
            await self._go_on(request_id, url, event)
        except Exception as failure:
            logger.warning(
                "download: the answer of %s url_digest=%s could not go on in the browser: %s",
                address_without_query(url),
                address_digest(url),
                type(failure).__name__,
            )
            await self._fail(request_id)

    async def _go_on(self, request_id: str, url: str, event: dict[str, Any]) -> None:
        entries: list[dict[str, str]] = event.get("responseHeaders") or []
        if not self._is_main_frame_file(event, entries):
            await self._continue(request_id)
            return
        if _has_differing_dispositions(entries):
            self._refuse(url, "holds Content-Disposition headers that differ")
            await self._fail(request_id)
            return
        if _is_attachment(_header_value(entries, _CONTENT_DISPOSITION)):
            await self._continue(request_id)
            return
        if not all(_is_valid_header(entry) for entry in entries):
            self._refuse(url, "holds a header that is no HTTP field")
            await self._fail(request_id)
            return
        disposition = _header_value(entries, _CONTENT_DISPOSITION)
        self.server_headers = {_CONTENT_DISPOSITION: disposition} if disposition else {}
        logger.info(
            "download: the main frame of %s url_digest=%s answered a file to show, saved as a download",
            address_without_query(url),
            address_digest(url),
        )
        rewritten = {
            "requestId": request_id,
            "responseCode": event["responseStatusCode"],
            "responseHeaders": _attachment_headers(entries, url),
        }
        await self._session.send("Fetch.continueResponse", rewritten)

    @staticmethod
    def _refuse(url: str, reason: str) -> None:
        logger.warning(
            "download: the file answer of %s url_digest=%s %s, failed",
            address_without_query(url),
            address_digest(url),
            reason,
        )

    async def _continue(self, request_id: str) -> None:
        await self._session.send("Fetch.continueRequest", {"requestId": request_id})

    async def _fail(self, request_id: str) -> None:
        with suppress(PlaywrightError):
            await self._session.send(
                "Fetch.failRequest", {"requestId": request_id, "errorReason": _FAILED_REASON}
            )


async def _open_rewrite(context: BrowserContext, page: Page) -> _ShownFileRewrite:
    session = await context.new_cdp_session(page)
    tree = await session.send("Page.getFrameTree")
    rewrite = _ShownFileRewrite(session, tree["frameTree"]["frame"]["id"])
    await rewrite.start()

    return rewrite


async def _rewrite_shown_files(context: BrowserContext, page: Page, url: str) -> _ShownFileRewrite:
    """The rewrite of the shown files of *page*, its answers paused at their headers from now on.

    Raises:
        DownloadFailedError: when the browser does not open the DevTools session or pause the answers.
    """
    rewrite: _ShownFileRewrite | None = None
    try:
        rewrite = await _open_rewrite(context, page)
    except PlaywrightError as failure:
        logger.warning(
            "download: the page of %s url_digest=%s could not be prepared for the download: %s",
            address_without_query(url),
            address_digest(url),
            type(failure).__name__,
        )
    if rewrite is None:
        raise DownloadFailedError(_NOT_PREPARED)

    return rewrite


async def _opens(page: Page, url: str, wait_ms: float) -> bool:
    """True when the navigation to *url* opened the address or started a download."""
    try:
        await guarded_goto(page, url, wait_until="commit", timeout=wait_ms)
    except PlaywrightError as failure:
        return DOWNLOAD_STARTING in str(failure)

    return True


async def _start(page: Page, url: str, refused: list[str], deadline: float) -> Download:
    """The download the navigation to *url* starts.

    Raises:
        UnsafeUriError: when the guard or the tunnel refused the main frame navigation.
        DownloadFailedError: when the address does not open or no download starts.
    """
    wait_ms = max(min(_seconds_left(deadline), settings.EXTRACT_TIMEOUT) * _MS_PER_SECOND, _LEAST_WAIT_MS)
    with suppress(PlaywrightError):
        async with page.expect_download(timeout=wait_ms) as started:
            opened = await _opens(page, url, wait_ms)
            raise_if_refused(refused)
            if not opened:
                raise DownloadFailedError(_NOT_OPENED)
        return await started.value
    raise DownloadFailedError(_NO_DOWNLOAD)


async def _watch(download: Download, watched: _Watched) -> None:
    folder = browser_downloads_folder()
    loop = asyncio.get_running_loop()
    finished = asyncio.ensure_future(download.failure())
    try:
        while True:
            await asyncio.wait({finished}, timeout=settings.DOWNLOAD_WATCHDOG_INTERVAL_SECONDS)
            if finished.done():
                break
            if _own_bytes(folder, watched.foreign) > watched.max_bytes:
                logger.warning(
                    "download: browser download of %s url_digest=%s passed its byte limit, cancelled",
                    watched.safe_url,
                    watched.url_digest,
                )
                raise DocumentTooLargeError(watched.safe_url)
            if loop.time() >= watched.deadline:
                raise TimeoutError
    finally:
        finished.cancel()
    if finished.result() is not None:
        raise DownloadFailedError("the browser download did not finish")


async def _keep(
    download: Download, max_bytes: int, safe_url: str, server_headers: dict[str, str] | None
) -> FetchedFile:
    target = _part_path()
    try:
        await download.save_as(target)
        size, sha256 = await asyncio.to_thread(_hash_file, target)
    except BaseException:
        _discard(target)
        raise
    if size > max_bytes:
        _discard(target)
        raise DocumentTooLargeError(safe_url)
    if server_headers is None:
        server_headers = {_CONTENT_DISPOSITION: attachment_disposition(download.suggested_filename)}
    return FetchedFile(target, size, sha256, download.url, server_headers)


async def _take(download: Download, watched: _Watched, server_headers: dict[str, str] | None) -> FetchedFile:
    try:
        await _watch(download, watched)
        return await _keep(download, watched.max_bytes, watched.safe_url, server_headers)
    except BaseException:
        with suppress(PlaywrightError):
            await download.cancel()
        raise
    finally:
        with suppress(PlaywrightError):
            await download.delete()


async def fetch_through_browser(
    url: str, profile: str | None, max_bytes: int, deadline: float
) -> FetchedFile:
    """Take the file at *url* through a browser download, capped at *max_bytes* and ended at *deadline*.

    *deadline* is a time of the running event loop.

    Raises:
        UnsafeUriError: when the guard or the tunnel refused the main frame navigation.
        DocumentTooLargeError: when the file passes *max_bytes*.
        TimeoutError: when *deadline* passes.
        DownloadFailedError: when the page is not prepared, the address does not open or no download finishes.
    """
    async with _step_lock:
        browser = await browser_pool.get_browser()
        context = await _download_context(browser, url, profile)
        try:
            refused = await install_browser_guard(context, url_validator, family=BrowserFamily.CHROMIUM)
            page = await context.new_page()
            watched = _Watched(
                max_bytes,
                deadline,
                address_without_query(url),
                address_digest(url),
                _entry_names(browser_downloads_folder()),
            )
            rewrite = await _rewrite_shown_files(context, page, url)
            try:
                download = await _start(page, url, refused, deadline)
                return await _take(download, watched, rewrite.server_headers)
            finally:
                await rewrite.stop()
        finally:
            await context.close()

"""Step 5 of a download, ``browser_download``: the file taken through a browser context.

The context is the only one of the service that accepts downloads, every tier context and the
NoVNC context pass ``accept_downloads=False``. It carries the stored session of the target, the
browser guard, and the tunnel listener capped at ``DOWNLOAD_MAX_BYTES`` as its proxy. Chromium
writes the partial file into ``browser_downloads_folder()``. The names in that folder are noted
before the navigation, and a watchdog adds up the files that appeared after it every
``DOWNLOAD_WATCHDOG_INTERVAL_SECONDS``, so a file another writer left there is never counted. It
cancels the download over the byte limit or past the deadline. One browser download runs at a time
in a process.
"""

import asyncio
import hashlib
import logging
import uuid
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final
from urllib.parse import quote

from playwright.async_api import Browser, BrowserContext, Download, Page
from playwright.async_api import Error as PlaywrightError

from src.config.config import settings
from src.download.errors import DownloadFailedError
from src.download.temp_files import browser_downloads_folder, download_folder
from src.fetch.byte_fetch import DocumentTooLargeError, FetchedFile
from src.observability.safe_address import address_digest, address_without_query
from src.proxy.proxy_provider import proxy_provider
from src.reader.browser_guard import BrowserFamily, browser_tunnel, guarded_goto, install_browser_guard
from src.reader.cloudflare.cookie_manager import cookie_manager
from src.reader.fingerprint import get_default_fingerprint
from src.reader.strategies.browser_read import raise_if_refused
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


async def _start(page: Page, url: str, refused: list[str], deadline: float) -> Download:
    wait_ms = max(min(_seconds_left(deadline), settings.EXTRACT_TIMEOUT) * _MS_PER_SECOND, _LEAST_WAIT_MS)
    try:
        async with page.expect_download(timeout=wait_ms) as started:
            try:
                await guarded_goto(page, url, wait_until="commit", timeout=wait_ms)
            except PlaywrightError as failure:
                raise_if_refused(refused, failure)
                if DOWNLOAD_STARTING not in str(failure):
                    raise DownloadFailedError("the browser could not open the address") from failure
            raise_if_refused(refused)
        return await started.value
    except PlaywrightError as failure:
        raise DownloadFailedError("the page started no download in the browser") from failure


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


async def _keep(download: Download, max_bytes: int, safe_url: str) -> FetchedFile:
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
    disposition = f"attachment; filename*=UTF-8''{quote(download.suggested_filename, safe='')}"
    return FetchedFile(target, size, sha256, download.url, {"content-disposition": disposition})


async def _take(download: Download, watched: _Watched) -> FetchedFile:
    try:
        await _watch(download, watched)
        return await _keep(download, watched.max_bytes, watched.safe_url)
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
        DownloadFailedError: when no download starts or it does not finish.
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
            download = await _start(page, url, refused, deadline)
            return await _take(download, watched)
        finally:
            await context.close()

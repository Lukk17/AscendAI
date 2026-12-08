"""One download, cheapest step first (design D6 of ``add-file-download``).

1. Validate the address, the caller's file name and the monthly budget, before any fetch.
2. Answer ``session_expired`` when a captured login no longer validates.
3. ``direct``: the pinned byte fetch with the stored cookies and user agent, skipped when the tier
   memory names a browser tier for the domain. A Cloudflare challenge met with no stored session is
   fetched once more right away, without browser impersonation and with the service's own user agent.
4. ``browser_session``: on a blocked answer the browser tiers run in ladder order, the human tier
   left out, and the direct fetch is retried once with the session a tier stored. A tier passes only
   when its page passes the read path's judgement: no wall, no login page and text the content
   validator accepts.
5. ``browser_download``: the file taken through a browser download.
6. Human help: a tier that met a captcha or a login hands the target to the ``6-novnc`` tier.

A tier that passed is remembered for the domain only once the download stored its file.

No step reads a page through ``read_page`` or touches the read cache. A tenant other than ``default``
gets no stored session on any step and no human help, because both are kept per site and profile,
not per tenant.
"""

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from http import HTTPStatus
from pathlib import Path
from typing import Final, Protocol, cast
from urllib.parse import urlsplit

from ascend_python_common.uri_guard import UnsafeUriError, check_fetch_uri
from curl_cffi.requests import BrowserTypeLiteral

from src.api.exceptions import (
    ChallengeDetectedException,
    HumanInterventionRequiredException,
    NoVNCFlowBusyException,
)
from src.config.config import settings
from src.config.service_version import SERVICE_DISTRIBUTION, SERVICE_VERSION
from src.download.browser_download import DOWNLOAD_STARTING, fetch_through_browser
from src.download.budget import Allowance, DownloadBudget
from src.download.download_store import FILE_LOCK, DownloadStore, download_store
from src.download.errors import (
    DownloadFailedError,
    DownloadSessionExpiredError,
    DownloadTimeoutError,
    DownloadTooLargeError,
    FileTypeNotAllowedError,
    MalwareDetectedError,
    NotAFileError,
    ScannerUnavailableError,
    StorageUnavailableError,
    TooManyDownloadsError,
    TypeMismatchError,
)
from src.download.models import (
    DownloadMeta,
    DownloadRequest,
    FetchPath,
    ScanRecord,
    check_caller_name,
    final_name,
    server_name,
)
from src.download.scanner import SCAN_MODE_OFF, scan
from src.download.sniffing import (
    HTML_REFUSAL,
    TYPE_REFUSAL,
    ZIP_DIRECTORY_TOO_LARGE_REFUSAL,
    ZIP_ENTRY_INFLATES_TOO_LARGE_REFUSAL,
    ZIP_ENTRY_SIZE_MISMATCH_REFUSAL,
    ZIP_ENTRY_TOO_LARGE_REFUSAL,
    ZIP_INFLATED_TOO_LARGE_REFUSAL,
    ZIP_MAX_INFLATED_BYTES,
    FirstBytesRefusal,
    RefusedTypeError,
    SniffedType,
    sniff_file,
)
from src.download.temp_files import download_folder
from src.fetch.byte_fetch import (
    BROWSER_IMPERSONATION,
    DocumentTooLargeError,
    FetchedFile,
    FetchRefusal,
    RefusalKind,
    stream_to_file,
)
from src.fetch.pinned_fetch import browser_url
from src.observability.metrics import (
    DOWNLOAD_BYTES,
    DOWNLOAD_DURATION_SECONDS,
    DOWNLOADS_IN_FLIGHT,
    DOWNLOADS_TOTAL,
)
from src.observability.safe_address import (
    address_digest,
    address_without_query,
    exception_text_without_queries,
)
from src.reader import tier_memory
from src.reader.browser_guard import BrowserFamily, web_hunter_fetch_policy
from src.reader.cloudflare.challenge_signals import (
    CLOUDFLARE_VENDOR,
    ChallengeVerdict,
    assess,
    challenge_header_vendor,
)
from src.reader.cloudflare.cookie_manager import StoredReplay, cookie_manager
from src.reader.strategies.base_strategy import BaseStrategy
from src.reader.web_reader import NOVNC_STRATEGY_NAME, WebReader
from src.session.stored_cookies import StoredCookies
from src.session.tenant_sessions import stored_sessions_for, stored_sessions_serve

logger = logging.getLogger(__name__)

BLOCKED_STATUSES: Final[frozenset[int]] = frozenset({401, 403, 429, 503})
WALL_NOT_PASSED: Final[str] = "no automated step got past the site's wall"
WALL_NOT_PASSED_WITHOUT_HUMAN_HELP: Final[str] = (
    "no automated step got past the site's wall, and human help serves only the tenant default"
)
USER_AGENT_HEADER: Final[str] = "User-Agent"
NO_FETCH_PATH: Final[str] = "none"
HONEST_USER_AGENT: Final[str] = f"{SERVICE_DISTRIBUTION}/{SERVICE_VERSION}"
CHALLENGE_STATUS: Final[int] = HTTPStatus.FORBIDDEN


class BrowserFetch(Protocol):
    def __call__(
        self, url: str, profile: str | None, max_bytes: int, deadline: float
    ) -> Awaitable[FetchedFile]: ...


class NoVncStrategy(Protocol):
    async def get_html(self, url: str, last_verdict: ChallengeVerdict | None = None) -> str: ...


@dataclass(frozen=True)
class DownloadOutcome:
    meta: DownloadMeta
    deduplicated: bool


@dataclass
class _Progress:
    outcome: str = "refused"
    fetch_path: str = NO_FETCH_PATH
    family: str | None = None
    size_bytes: int | None = None
    deduplicated: bool = False


class _Attempt:
    """The state one download carries through the steps of D6."""

    def __init__(
        self, tenant_id: str, request: DownloadRequest, allowance: Allowance, started: float
    ) -> None:
        self.tenant_id = tenant_id
        self.request = request
        self.url = str(request.url)
        self.safe_url = address_without_query(self.url)
        self.allowance = allowance
        self.deadline = started + settings.DOWNLOAD_TIMEOUT_SECONDS
        self.verdict: ChallengeVerdict | None = None
        self.passed_tier: str | None = None

    def seconds_left(self) -> float:
        return max(self.deadline - asyncio.get_running_loop().time(), 0.0)


def _raise_if_final(refusal: FetchRefusal) -> None:
    """Raise the answer of *refusal* when it ends the download whatever step would come next."""
    if refusal.kind is RefusalKind.UNSAFE_URI:
        raise UnsafeUriError("the address or one of its redirects was refused")
    if refusal.kind is RefusalKind.DEADLINE:
        raise TimeoutError
    if refusal.kind is RefusalKind.FIRST_BYTES and refusal.reason == TYPE_REFUSAL:
        raise FileTypeNotAllowedError


def _require_wall(refusal: FetchRefusal) -> None:
    """Return when *refusal* is a wall a browser may pass, raising the answer of every other refusal."""
    _raise_if_final(refusal)
    if refusal.kind is RefusalKind.TRANSPORT:
        raise DownloadFailedError("the site could not be reached")
    status = refusal.status or 0
    if status in BLOCKED_STATUSES:
        return
    page = refusal.body_prefix.decode("utf-8", errors="replace")
    if assess(status, page, refusal.headers).wall:
        return
    if refusal.kind is RefusalKind.FIRST_BYTES:
        raise NotAFileError
    raise DownloadFailedError(f"the site answered HTTP {status}")


def _is_cloudflare_challenge(refusal: FetchRefusal) -> bool:
    return (
        refusal.status == CHALLENGE_STATUS and challenge_header_vendor(refusal.headers) == CLOUDFLARE_VENDOR
    )


def _replays_a_session(replay: StoredReplay) -> bool:
    return replay.storage_state is not None or replay.user_agent is not None


_ZIP_REFUSALS: Final[dict[str, Callable[[], FileTypeNotAllowedError]]] = {
    ZIP_ENTRY_TOO_LARGE_REFUSAL: lambda: FileTypeNotAllowedError.zip_entry_too_large(
        settings.DOWNLOAD_ZIP_MAX_ENTRY_BYTES
    ),
    ZIP_ENTRY_INFLATES_TOO_LARGE_REFUSAL: lambda: FileTypeNotAllowedError.zip_entry_inflates_too_large(
        settings.DOWNLOAD_ZIP_MAX_ENTRY_BYTES
    ),
    ZIP_ENTRY_SIZE_MISMATCH_REFUSAL: FileTypeNotAllowedError.zip_entry_size_mismatch,
    ZIP_INFLATED_TOO_LARGE_REFUSAL: lambda: FileTypeNotAllowedError.zip_inflated_too_large(
        ZIP_MAX_INFLATED_BYTES
    ),
    ZIP_DIRECTORY_TOO_LARGE_REFUSAL: lambda: FileTypeNotAllowedError.zip_directory_too_large(
        settings.DOWNLOAD_ZIP_MAX_DIRECTORY_BYTES
    ),
}


def _type_refusal(refusal: str) -> FileTypeNotAllowedError:
    zip_refusal = _ZIP_REFUSALS.get(refusal)
    if zip_refusal is None:
        return FileTypeNotAllowedError()

    return zip_refusal()


async def _sniffed(path: Path, expected: str | None) -> SniffedType:
    try:
        sniffed = await asyncio.to_thread(
            sniff_file,
            path,
            settings.DOWNLOAD_ALLOWED_FAMILIES,
            max_zip_entries=settings.DOWNLOAD_ZIP_MAX_ENTRIES,
            max_zip_entry_bytes=settings.DOWNLOAD_ZIP_MAX_ENTRY_BYTES,
            max_zip_directory_bytes=settings.DOWNLOAD_ZIP_MAX_DIRECTORY_BYTES,
            inflate_zip_entries=settings.DOWNLOAD_SCAN_MODE != SCAN_MODE_OFF,
        )
    except RefusedTypeError as refused:
        if refused.refusal == HTML_REFUSAL:
            raise NotAFileError from refused
        raise _type_refusal(refused.refusal) from refused
    if expected is not None and sniffed.family != expected:
        raise TypeMismatchError(expected, sniffed.family)
    return sniffed


def _discard(file: FetchedFile | None) -> None:
    if file is not None:
        file.path.unlink(missing_ok=True)


async def _fetch_direct(
    attempt: _Attempt,
    headers: dict[str, str] | None,
    cookies: StoredCookies | None,
    impersonate: BrowserTypeLiteral | None,
) -> FetchedFile | FetchRefusal:
    return await stream_to_file(
        attempt.url,
        attempt.allowance.max_bytes,
        policy=web_hunter_fetch_policy(),
        headers=headers,
        cookies=cookies,
        timeout_seconds=attempt.seconds_left(),
        first_bytes_check=FirstBytesRefusal(settings.DOWNLOAD_ALLOWED_FAMILIES),
        directory=download_folder(),
        deadline_seconds=attempt.seconds_left(),
        impersonate=impersonate,
    )


async def _honest_retry(attempt: _Attempt) -> FetchedFile | None:
    """The file of one fetch without browser impersonation and with the service's own user agent, or None.

    Raises:
        UnsafeUriError: when the guard refused the address or one of its redirects.
        TimeoutError: when the deadline passed.
        FileTypeNotAllowedError: when the first bytes are of a type the download may not store.
        DocumentTooLargeError: when the answer declares or delivers more than the byte limit.
    """
    logger.info(
        "download: direct fetch of %s url_digest=%s met a Cloudflare challenge, retried once as %s",
        attempt.safe_url,
        address_digest(attempt.url),
        HONEST_USER_AGENT,
    )
    retried = await _fetch_direct(attempt, {USER_AGENT_HEADER: HONEST_USER_AGENT}, None, None)
    if isinstance(retried, FetchedFile):
        return retried
    _raise_if_final(retried)
    logger.info(
        "download: the retry of %s url_digest=%s was refused too, kind=%s status=%s",
        attempt.safe_url,
        address_digest(attempt.url),
        retried.kind,
        retried.status,
    )
    return None


class Downloader:
    def __init__(
        self,
        store: DownloadStore = download_store,
        reader: WebReader | None = None,
        browser_fetch: BrowserFetch = fetch_through_browser,
        budget: DownloadBudget | None = None,
    ) -> None:
        self._store = store
        self._reader = reader
        self._browser_fetch = browser_fetch
        self._budget = budget or DownloadBudget(store, store.clock)
        self._running = 0

    @property
    def reader(self) -> WebReader:
        if self._reader is None:
            self._reader = WebReader()
        return self._reader

    async def download(
        self, tenant_id: str, request: DownloadRequest, request_id: str | None = None
    ) -> DownloadOutcome:
        """Download the file of *request* for *tenant_id*, store it or find it stored, and answer its record.

        Raises:
            DownloadSessionExpiredError: when a captured login for the target no longer validates.
            HumanInterventionRequiredException: when a person must solve a captcha or log in.
            NoVNCFlowBusyException: when every intervention window is taken.
            Exception: the registered refusal of every other outcome (design D13).
        """
        started = time.perf_counter()
        url = str(request.url)
        progress = _Progress()
        try:
            with stored_sessions_for(tenant_id):
                found = await self._download(tenant_id, request, progress)
            progress.outcome = "deduplicated" if found.deduplicated else "stored"
        except (HumanInterventionRequiredException, NoVNCFlowBusyException):
            progress.outcome = "human_intervention"
            raise
        except (DownloadFailedError, DownloadTimeoutError, ScannerUnavailableError, StorageUnavailableError):
            progress.outcome = "failed"
            raise
        finally:
            self._finish(url, tenant_id, request_id, progress, time.perf_counter() - started)
        return found

    def _finish(
        self, url: str, tenant_id: str, request_id: str | None, progress: _Progress, duration: float
    ) -> None:
        DOWNLOADS_TOTAL.labels(outcome=progress.outcome, fetch_path=progress.fetch_path).inc()
        if progress.size_bytes is not None:
            DOWNLOAD_BYTES.observe(progress.size_bytes)
            DOWNLOAD_DURATION_SECONDS.labels(fetch_path=progress.fetch_path).observe(duration)
        logger.info(
            "download finished: address=%s url_digest=%s outcome=%s fetch_path=%s family=%s size=%s "
            "duration=%.3f deduplicated=%s tenant=%s request_id=%s",
            address_without_query(url),
            address_digest(url),
            progress.outcome,
            progress.fetch_path,
            progress.family,
            progress.size_bytes,
            duration,
            progress.deduplicated,
            tenant_id,
            request_id,
        )

    async def _download(
        self, tenant_id: str, request: DownloadRequest, progress: _Progress
    ) -> DownloadOutcome:
        url = browser_url(str(request.url))
        await check_fetch_uri(url, web_hunter_fetch_policy())
        request = request.model_copy(update={"url": url})
        if request.file_name is not None:
            check_caller_name(request.file_name, settings.DOWNLOAD_FILE_NAME_MAX_LENGTH)
        if self._running >= settings.DOWNLOAD_MAX_CONCURRENT:
            raise TooManyDownloadsError(self._running, settings.DOWNLOAD_BUSY_RETRY_AFTER_SECONDS)
        self._running += 1
        DOWNLOADS_IN_FLIGHT.inc()
        try:
            allowance = await self._budget.allowance(tenant_id)
            expired = await self.reader.expired_session_answer(url, request.profile)
            if expired is not None:
                raise DownloadSessionExpiredError(str(expired["profile"]), str(expired["message"]))
            return await self._fetch_and_store(tenant_id, request, allowance, progress)
        finally:
            self._running -= 1
            DOWNLOADS_IN_FLIGHT.dec()

    async def _fetch_and_store(
        self, tenant_id: str, request: DownloadRequest, allowance: Allowance, progress: _Progress
    ) -> DownloadOutcome:
        attempt = _Attempt(tenant_id, request, allowance, asyncio.get_running_loop().time())
        file: FetchedFile | None = None
        try:
            try:
                async with asyncio.timeout(settings.DOWNLOAD_TIMEOUT_SECONDS):
                    file, fetch_path = await self._fetch(attempt)
            except TimeoutError as failure:
                logger.warning(
                    "download: %s url_digest=%s passed DOWNLOAD_TIMEOUT_SECONDS",
                    attempt.safe_url,
                    address_digest(attempt.url),
                )
                raise DownloadTimeoutError(settings.DOWNLOAD_TIMEOUT_SECONDS) from failure
            except DocumentTooLargeError as failure:
                if allowance.budget_bound:
                    raise allowance.exceeded() from failure
                raise DownloadTooLargeError(settings.DOWNLOAD_MAX_BYTES) from failure
            progress.fetch_path = fetch_path
            outcome = await self._store_file(tenant_id, attempt, file, fetch_path, progress)
        finally:
            _discard(file)
        if attempt.passed_tier is not None:
            await tier_memory.record(attempt.url, attempt.passed_tier)

        return outcome

    async def _fetch(self, attempt: _Attempt) -> tuple[FetchedFile, FetchPath]:
        tiers = self.reader.download_tiers(attempt.request.profile)
        human = tiers.pop(NOVNC_STRATEGY_NAME, None)
        remembered = await tier_memory.get(attempt.url)
        if remembered is None or remembered not in tiers:
            direct = await self._direct(attempt)
            if direct is not None:
                return direct, "direct"
            ladder = tiers
        else:
            names = list(tiers)
            ladder = {name: tiers[name] for name in names[names.index(remembered) :]}
        passed, saw_download = await self._browser_session(attempt, ladder)
        if passed:
            retried = await self._direct(attempt)
            if retried is not None:
                return retried, "browser_session"
        if passed or saw_download:
            return await self._browser_download(attempt), "browser_download"
        if attempt.verdict is None:
            raise DownloadFailedError(WALL_NOT_PASSED)
        if not stored_sessions_serve(attempt.tenant_id):
            raise DownloadFailedError(WALL_NOT_PASSED_WITHOUT_HUMAN_HELP)
        if human is not None:
            await cast("NoVncStrategy", human).get_html(attempt.url, attempt.verdict)
        raise DownloadFailedError(WALL_NOT_PASSED)

    async def _direct(self, attempt: _Attempt) -> FetchedFile | None:
        """The file, or None when a wall stopped the fetch."""
        url = attempt.url
        profile = attempt.request.profile
        replay = await cookie_manager.get_replay(url, profile, family=BrowserFamily.CHROMIUM)
        result = await _fetch_direct(
            attempt,
            {USER_AGENT_HEADER: replay.user_agent} if replay.user_agent else None,
            replay.cookies,
            BROWSER_IMPERSONATION,
        )
        if isinstance(result, FetchedFile):
            return result
        _require_wall(result)
        logger.info(
            "download: direct fetch of %s url_digest=%s was blocked, status=%s",
            attempt.safe_url,
            address_digest(url),
            result.status,
        )
        if _is_cloudflare_challenge(result) and not _replays_a_session(replay):
            return await _honest_retry(attempt)
        return None

    async def _browser_session(self, attempt: _Attempt, ladder: dict[str, BaseStrategy]) -> tuple[bool, bool]:
        """Run the browser tiers until one passes.

        Answers whether a tier passed and whether a tier's navigation started a download.
        """
        for name, strategy in ladder.items():
            try:
                html = await strategy.get_html(attempt.url)
                passed = await self.reader.judge_tier_page(html, attempt.url)
            except ChallengeDetectedException as challenge:
                attempt.verdict = challenge.verdict
                continue
            except (UnsafeUriError, HumanInterventionRequiredException, NoVNCFlowBusyException):
                raise
            except Exception as failure:
                if DOWNLOAD_STARTING in str(failure):
                    return False, True
                logger.warning(
                    "download: tier %s could not open %s url_digest=%s: %s",
                    name,
                    attempt.safe_url,
                    address_digest(attempt.url),
                    exception_text_without_queries(failure),
                )
                continue
            if not passed:
                logger.info(
                    "download: tier %s answered no readable page for %s url_digest=%s",
                    name,
                    attempt.safe_url,
                    address_digest(attempt.url),
                )
                continue
            attempt.passed_tier = name
            return True, False
        return False, False

    async def _browser_download(self, attempt: _Attempt) -> FetchedFile:
        return await self._browser_fetch(
            attempt.url, attempt.request.profile, attempt.allowance.max_bytes, attempt.deadline
        )

    async def _store_file(
        self,
        tenant_id: str,
        attempt: _Attempt,
        file: FetchedFile,
        fetch_path: FetchPath,
        progress: _Progress,
    ) -> DownloadOutcome:
        sniffed = await _sniffed(file.path, attempt.request.expected_type)
        progress.family = sniffed.family
        progress.size_bytes = file.size_bytes
        async with self._store.file_lock(tenant_id, file.sha256) as lock:
            existing = await self._store.find(tenant_id, file.sha256)
            if existing is not None:
                progress.deduplicated = True
                rescanned = await self._rescanned(tenant_id, existing, file.path, attempt.safe_url)
                return DownloadOutcome(await self._store.refresh(tenant_id, rescanned), deduplicated=True)
            status = await scan(file.path, attempt.safe_url)
            if not await lock.renewed():
                raise StorageUnavailableError(FILE_LOCK)
            name = attempt.request.file_name or server_name(
                file.headers, file.final_url, settings.DOWNLOAD_FILE_NAME_MAX_LENGTH
            )
            now = self._store.clock()
            meta = DownloadMeta(
                download_id=file.sha256,
                file_name=final_name(name, sniffed, settings.DOWNLOAD_FILE_NAME_MAX_LENGTH),
                family=sniffed.family,
                content_type=sniffed.content_type,
                size_bytes=file.size_bytes,
                sha256=file.sha256,
                source_url=address_without_query(file.final_url),
                source_host=urlsplit(file.final_url).hostname or "",
                first_fetched_at=now,
                last_fetched_at=now,
                fetch_count=1,
                fetch_path=fetch_path,
                scan=ScanRecord(status=status),
            )
            try:
                await self._store.store_new(tenant_id, file.path, meta)
                await self._budget.record(tenant_id, file.size_bytes)
            except StorageUnavailableError:
                await self._store.discard(tenant_id, meta.download_id, lock)
                raise
        return DownloadOutcome(meta, deduplicated=False)

    async def _rescanned(self, tenant_id: str, meta: DownloadMeta, path: Path, safe_url: str) -> DownloadMeta:
        """*meta* with a fresh scan when scanning is on and the stored file was never scanned.

        Raises:
            MalwareDetectedError: when the scan finds a signature, the stored download deleted.
            ScannerUnavailableError: when clamd cannot answer.
        """
        if settings.DOWNLOAD_SCAN_MODE == SCAN_MODE_OFF or meta.scan.status != "skipped":
            return meta
        try:
            status = await scan(path, safe_url)
        except MalwareDetectedError:
            await self._store.delete(tenant_id, meta.download_id)
            raise
        return meta.model_copy(update={"scan": ScanRecord(status=status)})

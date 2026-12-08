import asyncio
import hashlib
import io
import logging
import struct
import threading
import time
import zipfile
from collections.abc import Callable
from datetime import UTC, datetime
from importlib.metadata import version as package_version
from pathlib import Path
from typing import Any
from unittest.mock import ANY, AsyncMock

import pytest
import redis.asyncio as redis
from ascend_python_common.uri_guard import UnsafeUriError
from boto3.exceptions import S3UploadFailedError
from prometheus_client import REGISTRY
from redis.exceptions import RedisError

from src.api.exceptions import (
    ChallengeDetectedException,
    HumanInterventionRequiredException,
    NoVNCFlowBusyException,
)
from src.config.config import settings
from src.download import downloader as downloader_module
from src.download import sniffing
from src.download.budget import budget_key
from src.download.download_store import DownloadStore, file_lock_key
from src.download.downloader import Downloader, _require_wall
from src.download.errors import (
    DownloadBudgetExceededError,
    DownloadFailedError,
    DownloadSessionExpiredError,
    DownloadTimeoutError,
    DownloadTooLargeError,
    FileTypeNotAllowedError,
    InvalidFileNameError,
    MalwareDetectedError,
    NotAFileError,
    ScannerUnavailableError,
    StorageUnavailableError,
    TooManyDownloadsError,
    TypeMismatchError,
)
from src.download.models import DownloadRequest
from src.download.temp_files import download_folder
from src.fetch.byte_fetch import DocumentTooLargeError, FetchedFile, FetchRefusal, RefusalKind
from src.observability.metrics import DOWNLOADS_TOTAL
from src.observability.safe_address import address_digest
from src.reader import tier_memory
from src.reader.browser_guard import BrowserFamily
from src.reader.cloudflare.challenge_signals import ChallengeVerdict
from src.reader.cloudflare.cookie_manager import (
    PRODUCED_BY_CAMOUFOX,
    PRODUCED_BY_IMPORT,
    WindowReplay,
    cookie_manager,
)
from src.reader.web_reader import NOVNC_STRATEGY_NAME, WebReader
from tests.download.conftest import (
    FIXTURE_FILES,
    PUBLIC_ADDRESSES,
    BrokenRedis,
    FakeAnswer,
    FakeClock,
    FakeCurlSession,
    FakeCurlSite,
    FakeResponse,
    MemoryObjectStore,
    cloudflare_challenge,
    folder_is_empty,
)

_START = datetime(2026, 11, 11, 9, 0, 0, tzinfo=UTC)
_BROWSER_IMPERSONATION = "chrome120"
_SERVICE_AGENT = f"ascend-web-hunter/{package_version('ascend-web-hunter')}"
_PDF_URL = "https://files.example.test/files/canary.pdf"
_TENANT = "default"
_PAGES = FIXTURE_FILES.parent / "pages"
_WALL_PAGE = (_PAGES / "turnstile-wall.html").read_bytes()
_LANDING_PAGE = (
    b"<!doctype html><html><head><title>Datasheets</title></head><body><main><article><h1>Datasheets</h1>"
    + b"".join(
        b"<p>Paragraph %d of a long product page with plenty of words. "
        b'<a href="/files/p%d.pdf">Datasheet %d</a></p>' % (number, number, number)
        for number in range(60)
    )
    + b"</article></main></body></html>"
)
_READABLE_PAGE = (
    "<!doctype html><html><head><title>Board datasheets</title></head><body><main><article>"
    "<h1>Board datasheets</h1>"
    "<p>This page collects the datasheets of the controller board, the sensor shield and the power "
    "module. Each document lists the pinout, the absolute maximum ratings and the recommended operating "
    "conditions.</p>"
    "<p>The controller board runs from a single supply between five and twelve volts. Its regulator keeps "
    "the logic rail stable while the motor driver draws peak current during start up.</p>"
    "<p>The sensor shield adds temperature, humidity and pressure readings over a shared bus. Pull up "
    "resistors are fitted on the shield, so the controller needs none of its own.</p>"
    "<p>The power module protects against reversed polarity and short circuits. A resettable fuse limits the "
    "current, and a green light shows that the output is within its range.</p>"
    "<p>Download the files below to read the mechanical drawings, the layout notes and the revision history "
    "of every part described here.</p>"
    "</article></main></body></html>"
)
_LOGIN_PAGE = (
    "<html><head><title>Sign in</title></head><body><form action='/login'>"
    "<label>Email<input name='user'></label><label>Password<input type='password' name='pw'></label>"
    "<button>Sign in</button></form></body></html>"
)
_VERDICT = ChallengeVerdict(
    score=200,
    threshold=100,
    signals=(),
    vendor="cloudflare",
    wall=True,
    has_content=False,
    intervention_type="captcha",
)


class FakeTier:
    def __init__(
        self,
        outcome: BaseException | None = None,
        on_call: Callable[[], object] | None = None,
        page: str = _READABLE_PAGE,
    ) -> None:
        self.outcome = outcome
        self.on_call = on_call
        self.page = page
        self.calls: list[str] = []
        self.verdicts: list[ChallengeVerdict | None] = []

    async def get_html(self, url: str, last_verdict: ChallengeVerdict | None = None) -> str:
        self.calls.append(url)
        self.verdicts.append(last_verdict)
        if self.on_call is not None:
            self.on_call()
        if self.outcome is not None:
            raise self.outcome
        return self.page


def _walled() -> FakeTier:
    return FakeTier(ChallengeDetectedException(_VERDICT))


def _hash(body: bytes) -> str:
    return hashlib.sha256(body).hexdigest()


def _temp_folder_is_empty() -> bool:
    return folder_is_empty(download_folder())


def _content_key(body: bytes) -> str:
    return f"tenant/default/downloads/{_hash(body)}/content"


@pytest.fixture(autouse=True)
def temp_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(settings, "DOWNLOAD_TEMP_DIR", str(tmp_path / "downloads"))
    folder = download_folder()
    folder.mkdir(parents=True)
    return folder


@pytest.fixture
def objects() -> MemoryObjectStore:
    return MemoryObjectStore()


@pytest.fixture
def store(objects: MemoryObjectStore) -> DownloadStore:
    return DownloadStore(
        objects,
        redis.Redis.from_url(settings.REDIS_URL.get_secret_value(), decode_responses=True),
        FakeClock(_START),
    )


@pytest.fixture
def tiers() -> dict[str, FakeTier]:
    return {
        "4-playwright_stealth": FakeTier(),
        "4a-patchright": FakeTier(),
        "4b-camoufox": FakeTier(),
        "5-crawlee_adaptive": FakeTier(),
        NOVNC_STRATEGY_NAME: FakeTier(HumanInterventionRequiredException("http://vnc.example.test/vnc.html")),
    }


@pytest.fixture
def reader(tiers: dict[str, FakeTier], monkeypatch: pytest.MonkeyPatch) -> WebReader:
    web_reader = WebReader()
    monkeypatch.setattr(web_reader, "download_tiers", lambda _profile: dict(tiers))
    return web_reader


@pytest.fixture
def browser_fetch() -> AsyncMock:
    return AsyncMock(side_effect=AssertionError("the browser download step was not expected"))


@pytest.fixture
def downloader(store: DownloadStore, reader: WebReader, browser_fetch: AsyncMock) -> Downloader:
    return Downloader(store, reader, browser_fetch)


def _request(url: str = _PDF_URL, **fields: Any) -> DownloadRequest:
    return DownloadRequest(url=url, **fields)


def _browser_file(temp_dir: Path, name: str = "canary.pdf") -> FetchedFile:
    body = (FIXTURE_FILES / name).read_bytes()
    path = temp_dir / "browser-file.part"
    path.write_bytes(body)
    return FetchedFile(
        path, len(body), _hash(body), _PDF_URL, {"content-disposition": f"attachment; filename={name}"}
    )


async def test_anonymous_file_is_stored_from_the_direct_fetch(
    downloader: Downloader, fake_site: FakeCurlSite, objects: MemoryObjectStore
) -> None:
    # given
    body = fake_site.serve_file(_PDF_URL, "canary.pdf")

    # when
    outcome = await downloader.download(_TENANT, _request())

    # then
    assert (outcome.deduplicated, outcome.meta.fetch_path, outcome.meta.family) == (False, "direct", "pdf")
    assert outcome.meta.download_id == _hash(body)
    assert outcome.meta.file_name == "canary.pdf"
    assert outcome.meta.source_url == _PDF_URL
    assert outcome.meta.source_host == "files.example.test"
    assert outcome.meta.scan.status == "skipped"
    stored = objects.objects[(settings.DOWNLOAD_S3_BUCKET, f"tenant/default/downloads/{_hash(body)}/content")]
    assert stored.body == body
    assert stored.content_type == "application/pdf"
    assert fake_site.sent[0].cookies == {}
    assert _temp_folder_is_empty()


async def test_stored_cookies_and_user_agent_are_replayed_on_the_direct_fetch(
    downloader: Downloader, fake_site: FakeCurlSite
) -> None:
    # given
    fake_site.serve_file(_PDF_URL, "canary.pdf")
    await cookie_manager.save_storage_state(
        _PDF_URL,
        {
            "cookies": [{"name": "cf_clearance", "value": "w1", "domain": ".example.test", "path": "/"}],
            "origins": [],
        },
        "Agent/1.0",
    )

    # when
    outcome = await downloader.download(_TENANT, _request())

    # then
    assert outcome.meta.fetch_path == "direct"
    assert fake_site.sent[0].cookies == {"cf_clearance": "w1"}
    assert fake_site.sent[0].headers["User-Agent"] == "Agent/1.0"


async def test_the_direct_fetch_never_sends_the_agent_of_a_clearance_a_firefox_browser_earned(
    downloader: Downloader, fake_site: FakeCurlSite
) -> None:
    # given
    firefox_agent = "Mozilla/5.0 (X11; Linux x86_64; rv:135.0) Gecko/20100101 Firefox/135.0"
    fake_site.serve_file(_PDF_URL, "canary.pdf")
    await cookie_manager.save_storage_state(
        _PDF_URL,
        {
            "cookies": [{"name": "cf_clearance", "value": "w1", "domain": ".example.test", "path": "/"}],
            "origins": [],
        },
        firefox_agent,
        produced_by=PRODUCED_BY_CAMOUFOX,
        browser_family=BrowserFamily.FIREFOX,
    )

    # when
    outcome = await downloader.download(_TENANT, _request())

    # then
    assert outcome.meta.fetch_path == "direct"
    assert fake_site.sent[0].headers.get("User-Agent") != firefox_agent


async def test_an_imported_session_is_replayed_on_the_direct_fetch(
    downloader: Downloader, fake_site: FakeCurlSite
) -> None:
    # given
    fake_site.serve_file(_PDF_URL, "canary.pdf")
    await cookie_manager.save_storage_state(
        _PDF_URL,
        {
            "cookies": [{"name": "sid", "value": "s1", "domain": "files.example.test", "path": "/"}],
            "origins": [],
        },
        "Agent/2.0",
        produced_by=PRODUCED_BY_IMPORT,
        replaces_login=True,
    )

    # when
    outcome = await downloader.download(_TENANT, _request())

    # then
    assert outcome.meta.fetch_path == "direct"
    assert fake_site.sent[0].cookies == {"sid": "s1"}


async def test_an_expired_login_answers_session_expired_and_sends_no_request(
    downloader: Downloader, fake_site: FakeCurlSite, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given
    fake_site.serve_file(_PDF_URL, "canary.pdf")
    monkeypatch.setattr(
        downloader.reader,
        "expired_session_answer",
        AsyncMock(
            return_value={
                "content": "",
                "status": "session_expired",
                "profile": "work",
                "message": "Stored session lapsed.",
            }
        ),
    )

    # when
    with pytest.raises(DownloadSessionExpiredError) as refused:
        await downloader.download(_TENANT, _request(profile="work"))

    # then
    assert (refused.value.profile, refused.value.message) == ("work", "Stored session lapsed.")
    assert fake_site.sent == []


async def test_a_login_kept_only_in_local_storage_goes_on_past_the_direct_fetch(
    downloader: Downloader,
    fake_site: FakeCurlSite,
    tiers: dict[str, FakeTier],
    browser_fetch: AsyncMock,
    temp_dir: Path,
) -> None:
    # given
    fake_site.serve(_PDF_URL, FakeAnswer(status=401, body=b"login required"))
    await cookie_manager.save_storage_state(
        _PDF_URL,
        {
            "cookies": [],
            "origins": [
                {"origin": "https://files.example.test", "localStorage": [{"name": "token", "value": "t1"}]}
            ],
        },
        "Agent/3.0",
        replaces_login=True,
    )
    browser_fetch.side_effect = None
    browser_fetch.return_value = _browser_file(temp_dir)

    # when
    outcome = await downloader.download(_TENANT, _request())

    # then
    assert outcome.meta.fetch_path == "browser_download"
    assert len(tiers["4-playwright_stealth"].calls) == 1
    assert len(fake_site.sent) == 2
    assert _temp_folder_is_empty()


async def test_a_wall_passed_by_a_browser_tier_is_retried_once_with_its_session(
    downloader: Downloader, fake_site: FakeCurlSite, tiers: dict[str, FakeTier]
) -> None:
    # given
    fake_site.serve(_PDF_URL, FakeAnswer(status=403, headers={"Content-Type": "text/html"}, body=_WALL_PAGE))
    tiers["4-playwright_stealth"] = _walled()
    tiers["4a-patchright"] = FakeTier(on_call=lambda: fake_site.serve_file(_PDF_URL, "canary.pdf"))

    # when
    outcome = await downloader.download(_TENANT, _request())

    # then
    assert outcome.meta.fetch_path == "browser_session"
    assert len(fake_site.sent) == 2
    assert await tier_memory.get(_PDF_URL) == "4a-patchright"
    assert tiers["4b-camoufox"].calls == []


async def test_a_remembered_browser_tier_skips_the_direct_fetch(
    downloader: Downloader, fake_site: FakeCurlSite, tiers: dict[str, FakeTier]
) -> None:
    # given
    fake_site.serve_file(_PDF_URL, "canary.pdf")
    await tier_memory.record(_PDF_URL, "4a-patchright")

    # when
    outcome = await downloader.download(_TENANT, _request())

    # then
    assert outcome.meta.fetch_path == "browser_session"
    assert tiers["4-playwright_stealth"].calls == []
    assert len(tiers["4a-patchright"].calls) == 1
    assert len(fake_site.sent) == 1


async def test_a_remembered_human_tier_still_starts_at_the_direct_fetch(
    downloader: Downloader, fake_site: FakeCurlSite, tiers: dict[str, FakeTier]
) -> None:
    # given
    fake_site.serve_file(_PDF_URL, "canary.pdf")
    await tier_memory.record(_PDF_URL, NOVNC_STRATEGY_NAME)

    # when
    outcome = await downloader.download(_TENANT, _request())

    # then
    assert outcome.meta.fetch_path == "direct"
    assert tiers["4-playwright_stealth"].calls == []


async def test_a_tier_memory_failure_does_not_fail_the_download(
    downloader: Downloader, fake_site: FakeCurlSite, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given
    fake_site.serve_file(_PDF_URL, "canary.pdf")
    monkeypatch.setattr(cookie_manager, "redis_client", BrokenRedis())

    # when
    outcome = await downloader.download(_TENANT, _request())

    # then
    assert outcome.meta.fetch_path == "direct"


async def test_a_walled_pdf_address_never_routes_the_document_nor_touches_the_read_cache(
    downloader: Downloader,
    fake_site: FakeCurlSite,
    tiers: dict[str, FakeTier],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # given
    fake_site.serve(_PDF_URL, FakeAnswer(status=503, body=_WALL_PAGE))
    tiers["4-playwright_stealth"] = FakeTier(on_call=lambda: fake_site.serve_file(_PDF_URL, "canary.pdf"))
    route_document = AsyncMock()
    monkeypatch.setattr("src.reader.web_reader.route_document", route_document)
    for name in ("read_page", "read_linked_page", "read", "read_with_links"):
        monkeypatch.setattr(downloader.reader, name, AsyncMock(side_effect=AssertionError(name)))

    # when
    outcome = await downloader.download(_TENANT, _request())

    # then
    assert outcome.meta.fetch_path == "browser_session"
    route_document.assert_not_called()
    assert downloader.reader._memory_cache == {}


async def test_a_navigation_that_starts_a_download_goes_to_the_browser_download(
    downloader: Downloader,
    fake_site: FakeCurlSite,
    tiers: dict[str, FakeTier],
    browser_fetch: AsyncMock,
    temp_dir: Path,
) -> None:
    # given
    fake_site.serve(_PDF_URL, FakeAnswer(status=403, body=_WALL_PAGE))
    tiers["4-playwright_stealth"] = FakeTier(RuntimeError("Page.goto: Download is starting"))
    browser_fetch.side_effect = None
    browser_fetch.return_value = _browser_file(temp_dir)

    # when
    outcome = await downloader.download(_TENANT, _request())

    # then
    assert outcome.meta.fetch_path == "browser_download"
    assert outcome.meta.file_name == "canary.pdf"
    assert await tier_memory.get(_PDF_URL) is None
    browser_fetch.assert_awaited_once()
    assert browser_fetch.await_args is not None
    assert browser_fetch.await_args.args[2] == settings.DOWNLOAD_MAX_BYTES


async def test_a_captcha_met_by_every_tier_answers_human_intervention(
    downloader: Downloader, fake_site: FakeCurlSite, tiers: dict[str, FakeTier]
) -> None:
    # given
    fake_site.serve(_PDF_URL, FakeAnswer(status=403, body=_WALL_PAGE))
    for name in ("4-playwright_stealth", "4a-patchright", "4b-camoufox", "5-crawlee_adaptive"):
        tiers[name] = _walled()

    # when
    with pytest.raises(HumanInterventionRequiredException) as asked:
        await downloader.download(_TENANT, _request())

    # then
    assert asked.value.vnc_url == "http://vnc.example.test/vnc.html"
    assert tiers[NOVNC_STRATEGY_NAME].calls == [_PDF_URL]


async def test_every_window_taken_answers_novnc_busy(
    downloader: Downloader, fake_site: FakeCurlSite, tiers: dict[str, FakeTier]
) -> None:
    # given
    fake_site.serve(_PDF_URL, FakeAnswer(status=403, body=_WALL_PAGE))
    tiers["4-playwright_stealth"] = _walled()
    for name in ("4a-patchright", "4b-camoufox", "5-crawlee_adaptive"):
        tiers[name] = FakeTier(RuntimeError("browser closed"))
    tiers[NOVNC_STRATEGY_NAME] = FakeTier(
        NoVNCFlowBusyException("https://other.example.test/", "default", 4, 4)
    )

    # when / then
    with pytest.raises(NoVNCFlowBusyException):
        await downloader.download(_TENANT, _request())


async def test_a_second_call_after_a_captured_session_succeeds_at_the_direct_step(
    downloader: Downloader, fake_site: FakeCurlSite, tiers: dict[str, FakeTier]
) -> None:
    # given
    fake_site.serve(_PDF_URL, FakeAnswer(status=403, body=_WALL_PAGE))
    for name in ("4-playwright_stealth", "4a-patchright", "4b-camoufox", "5-crawlee_adaptive"):
        tiers[name] = _walled()
    with pytest.raises(HumanInterventionRequiredException):
        await downloader.download(_TENANT, _request())
    await cookie_manager.save_storage_state(
        _PDF_URL,
        {"cookies": [{"name": "cf_clearance", "value": "solved", "domain": ".example.test", "path": "/"}]},
        "Agent/4.0",
        produced_by=NOVNC_STRATEGY_NAME,
    )
    fake_site.serve_file(_PDF_URL, "canary.pdf")

    # when
    outcome = await downloader.download(_TENANT, _request())

    # then
    assert outcome.meta.fetch_path == "direct"
    assert fake_site.sent[-1].cookies == {"cf_clearance": "solved"}


async def test_a_tier_refusing_the_address_ends_the_download_as_unsafe(
    downloader: Downloader, fake_site: FakeCurlSite, tiers: dict[str, FakeTier]
) -> None:
    # given
    fake_site.serve(_PDF_URL, FakeAnswer(status=403, body=_WALL_PAGE))
    tiers["4-playwright_stealth"] = FakeTier(UnsafeUriError("browser request refused"))

    # when / then
    with pytest.raises(UnsafeUriError):
        await downloader.download(_TENANT, _request())


async def test_a_private_address_is_refused_before_any_request(
    downloader: Downloader, fake_site: FakeCurlSite
) -> None:
    # when
    with pytest.raises(UnsafeUriError):
        await downloader.download(_TENANT, _request("https://internal.example.test/a.pdf"))

    # then
    assert fake_site.sent == []


async def test_a_unicode_address_is_judged_fetched_and_recorded_in_the_form_a_browser_reaches(
    downloader: Downloader, fake_site: FakeCurlSite, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given a file served only under the ASCII name a browser reaches for fa\u00df.de
    monkeypatch.setitem(PUBLIC_ADDRESSES, "xn--fa-hia.de", "93.184.216.37")
    fake_site.serve_file("https://xn--fa-hia.de/files/canary.pdf", "canary.pdf")

    # when
    outcome = await downloader.download(_TENANT, _request("https://fa\u00df.de/files/canary.pdf"))

    # then
    assert outcome.meta.source_url == "https://xn--fa-hia.de/files/canary.pdf"
    assert outcome.meta.source_host == "xn--fa-hia.de"
    assert [sent.url for sent in fake_site.sent] == ["https://xn--fa-hia.de/files/canary.pdf"]


async def test_a_unicode_address_no_browser_reaches_is_refused_before_any_request(
    downloader: Downloader, fake_site: FakeCurlSite
) -> None:
    # when
    with pytest.raises(UnsafeUriError):
        await downloader.download(_TENANT, _request("https://\u0378.com/a.pdf"))

    # then
    assert fake_site.sent == []


async def test_an_invalid_caller_file_name_is_refused_before_any_request(
    downloader: Downloader, fake_site: FakeCurlSite
) -> None:
    # when
    with pytest.raises(InvalidFileNameError):
        await downloader.download(_TENANT, _request(file_name="../secret.pdf"))

    # then
    assert fake_site.sent == []


async def test_a_caller_name_and_a_server_name_both_get_the_sniffed_extension(
    downloader: Downloader, fake_site: FakeCurlSite
) -> None:
    # given
    zip_url = "https://files.example.test/get?id=7"
    fake_site.serve_file(zip_url, "canary.zip", {"Content-Disposition": 'attachment; filename="bundle.pdf"'})

    # when
    named = await downloader.download(_TENANT, _request(zip_url, file_name="parts.pdf"))
    served = await downloader.download("other", _request(zip_url))

    # then
    assert (named.meta.file_name, served.meta.file_name) == ("parts.zip", "bundle.zip")
    assert served.meta.source_url == "https://files.example.test/get"


async def test_a_web_page_that_is_not_a_wall_answers_not_a_file(
    downloader: Downloader, fake_site: FakeCurlSite
) -> None:
    # given
    fake_site.serve(_PDF_URL, FakeAnswer(headers={"Content-Type": "text/html"}, body=_LANDING_PAGE))

    # when / then
    with pytest.raises(NotAFileError):
        await downloader.download(_TENANT, _request())
    assert _temp_folder_is_empty()


async def test_a_wall_with_a_success_status_goes_on_to_the_browser_tiers(
    downloader: Downloader, fake_site: FakeCurlSite, tiers: dict[str, FakeTier]
) -> None:
    # given
    fake_site.serve(_PDF_URL, FakeAnswer(headers={"Content-Type": "text/html"}, body=_WALL_PAGE))
    tiers["4-playwright_stealth"] = FakeTier(on_call=lambda: fake_site.serve_file(_PDF_URL, "canary.pdf"))

    # when
    outcome = await downloader.download(_TENANT, _request())

    # then
    assert outcome.meta.fetch_path == "browser_session"


async def test_a_missing_file_answers_download_failed(
    downloader: Downloader, fake_site: FakeCurlSite
) -> None:
    # when / then
    with pytest.raises(DownloadFailedError, match="HTTP 404"):
        await downloader.download(_TENANT, _request())
    assert _temp_folder_is_empty()


async def test_a_wall_no_tier_passes_without_a_challenge_answers_download_failed(
    downloader: Downloader, fake_site: FakeCurlSite, tiers: dict[str, FakeTier]
) -> None:
    # given
    fake_site.serve(_PDF_URL, FakeAnswer(status=429, body=b"slow down"))
    for name in ("4-playwright_stealth", "4a-patchright", "4b-camoufox", "5-crawlee_adaptive"):
        tiers[name] = FakeTier(RuntimeError("browser crashed"))

    # when / then
    with pytest.raises(DownloadFailedError, match="no automated step"):
        await downloader.download(_TENANT, _request())
    assert tiers[NOVNC_STRATEGY_NAME].calls == []
    assert _temp_folder_is_empty()


async def test_a_challenge_without_a_human_tier_answers_download_failed(
    downloader: Downloader, fake_site: FakeCurlSite, tiers: dict[str, FakeTier]
) -> None:
    # given
    fake_site.serve(_PDF_URL, FakeAnswer(status=403, body=_WALL_PAGE))
    tiers.clear()
    tiers["4-playwright_stealth"] = _walled()

    # when / then
    with pytest.raises(DownloadFailedError):
        await downloader.download(_TENANT, _request())


async def test_a_human_tier_that_returns_answers_download_failed(
    downloader: Downloader, fake_site: FakeCurlSite, tiers: dict[str, FakeTier]
) -> None:
    # given
    fake_site.serve(_PDF_URL, FakeAnswer(status=403, body=_WALL_PAGE))
    tiers["4-playwright_stealth"] = _walled()
    for name in ("4a-patchright", "4b-camoufox", "5-crawlee_adaptive"):
        tiers.pop(name)
    tiers[NOVNC_STRATEGY_NAME] = FakeTier()

    # when / then
    with pytest.raises(DownloadFailedError):
        await downloader.download(_TENANT, _request())


@pytest.mark.usefixtures("fast_clock")
async def test_a_slow_body_answers_download_timeout_at_the_default_limit(
    downloader: Downloader, fake_site: FakeCurlSite
) -> None:
    # given
    assert settings.DOWNLOAD_TIMEOUT_SECONDS == 300
    body = (FIXTURE_FILES / "canary.pdf").read_bytes()
    fake_site.serve(_PDF_URL, FakeAnswer(body=body * 40, chunk_size=1024, chunk_delay_seconds=60))
    started = time.monotonic()

    # when
    with pytest.raises(DownloadTimeoutError):
        await downloader.download(_TENANT, _request())

    # then
    assert time.monotonic() - started < 1
    assert _temp_folder_is_empty()


async def test_an_outer_deadline_answers_download_timeout(
    downloader: Downloader,
    fake_site: FakeCurlSite,
    tiers: dict[str, FakeTier],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # given
    monkeypatch.setattr(settings, "DOWNLOAD_TIMEOUT_SECONDS", 0.05)
    fake_site.serve(_PDF_URL, FakeAnswer(status=403, body=_WALL_PAGE))

    async def _stuck() -> None:
        await asyncio.sleep(5)

    tiers["4-playwright_stealth"] = FakeTier()
    monkeypatch.setattr(tiers["4-playwright_stealth"], "get_html", lambda *_args: _stuck())

    # when / then
    with pytest.raises(DownloadTimeoutError):
        await downloader.download(_TENANT, _request())


async def test_a_third_download_answers_too_many_downloads_and_sends_no_request(
    downloader: Downloader, fake_site: FakeCurlSite, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given
    assert (settings.DOWNLOAD_MAX_CONCURRENT, settings.DOWNLOAD_BUSY_RETRY_AFTER_SECONDS) == (2, 10)
    body = (FIXTURE_FILES / "canary.pdf").read_bytes()
    fake_site.serve(_PDF_URL, FakeAnswer(body=body, chunk_size=64, chunk_delay_seconds=30))
    both_sent = asyncio.Event()
    real_get = FakeCurlSession.get

    async def counted_get(session: FakeCurlSession, url: str, **options: Any) -> FakeResponse:
        response = await real_get(session, url, **options)
        if len(fake_site.sent) == 2:
            both_sent.set()
        return response

    monkeypatch.setattr(FakeCurlSession, "get", counted_get)
    held = [asyncio.create_task(downloader.download(_TENANT, _request())) for _ in range(2)]
    await both_sent.wait()

    # when
    with pytest.raises(TooManyDownloadsError) as refused:
        await downloader.download(_TENANT, _request())

    # then
    assert refused.value.retry_after_seconds == 10
    assert len(fake_site.sent) == 2
    for task in held:
        task.cancel()
    await asyncio.gather(*held, return_exceptions=True)
    assert _temp_folder_is_empty()


async def test_a_file_over_the_size_limit_answers_file_too_large(
    downloader: Downloader, fake_site: FakeCurlSite, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given
    monkeypatch.setattr(settings, "DOWNLOAD_MAX_BYTES", 256)
    fake_site.serve_file(_PDF_URL, "oversized.pdf")

    # when / then
    with pytest.raises(DownloadTooLargeError):
        await downloader.download(_TENANT, _request())
    assert _temp_folder_is_empty()


async def test_a_file_over_the_budget_left_answers_download_budget_exceeded(
    downloader: Downloader, fake_site: FakeCurlSite, store: DownloadStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given
    monkeypatch.setattr(settings, "DOWNLOAD_MONTHLY_BUDGET_BYTES", 2048)
    await store.client.set(budget_key(_TENANT, "2026-11"), 1900)
    fake_site.serve_file(_PDF_URL, "oversized.pdf")

    # when / then
    with pytest.raises(DownloadBudgetExceededError):
        await downloader.download(_TENANT, _request())
    assert _temp_folder_is_empty()


async def test_a_browser_file_over_the_limit_answers_file_too_large(
    downloader: Downloader, fake_site: FakeCurlSite, tiers: dict[str, FakeTier], browser_fetch: AsyncMock
) -> None:
    # given
    fake_site.serve(_PDF_URL, FakeAnswer(status=403, body=_WALL_PAGE))
    tiers["4-playwright_stealth"] = FakeTier(RuntimeError("Download is starting"))
    browser_fetch.side_effect = DocumentTooLargeError(_PDF_URL)

    # when / then
    with pytest.raises(DownloadTooLargeError):
        await downloader.download(_TENANT, _request())


async def test_a_family_other_than_the_expected_one_answers_type_mismatch(
    downloader: Downloader, fake_site: FakeCurlSite
) -> None:
    # given
    fake_site.serve_file(_PDF_URL, "canary.png")

    # when / then
    with pytest.raises(TypeMismatchError):
        await downloader.download(_TENANT, _request(expected_type="pdf"))
    assert _temp_folder_is_empty()


@pytest.mark.parametrize("name", ["firmware.elf", "macro-doc.docm"])
async def test_a_refused_type_answers_file_type_not_allowed(
    downloader: Downloader, fake_site: FakeCurlSite, objects: MemoryObjectStore, name: str
) -> None:
    # given
    fake_site.serve_file(_PDF_URL, name)

    # when / then
    with pytest.raises(FileTypeNotAllowedError):
        await downloader.download(_TENANT, _request())
    assert objects.objects == {}
    assert _temp_folder_is_empty()


async def test_a_browser_download_of_a_web_page_answers_not_a_file(
    downloader: Downloader,
    fake_site: FakeCurlSite,
    tiers: dict[str, FakeTier],
    browser_fetch: AsyncMock,
    temp_dir: Path,
) -> None:
    # given
    fake_site.serve(_PDF_URL, FakeAnswer(status=403, body=_WALL_PAGE))
    tiers["4-playwright_stealth"] = FakeTier(RuntimeError("Download is starting"))
    page = temp_dir / "page.part"
    page.write_bytes(_LANDING_PAGE)
    browser_fetch.side_effect = None
    browser_fetch.return_value = FetchedFile(page, len(_LANDING_PAGE), _hash(_LANDING_PAGE), _PDF_URL, {})

    # when / then
    with pytest.raises(NotAFileError):
        await downloader.download(_TENANT, _request())
    assert _temp_folder_is_empty()


async def test_a_repeated_download_keeps_its_earlier_scan_result_and_counts_once(
    downloader: Downloader, fake_site: FakeCurlSite, store: DownloadStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given
    body = fake_site.serve_file(_PDF_URL, "canary.pdf")
    monkeypatch.setattr(downloader_module, "scan", AsyncMock(return_value="clean"))
    first = await downloader.download(_TENANT, _request())
    monkeypatch.setattr(downloader_module, "scan", AsyncMock(side_effect=AssertionError("scanned twice")))

    # when
    second = await downloader.download(_TENANT, _request())

    # then
    assert (first.deduplicated, second.deduplicated) == (False, True)
    assert second.meta.scan.status == "clean"
    assert second.meta.fetch_count == 2
    assert await store.client.get(budget_key(_TENANT, "2026-11")) == str(len(body))


async def test_malware_found_stores_nothing(
    downloader: Downloader,
    fake_site: FakeCurlSite,
    objects: MemoryObjectStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # given
    fake_site.serve_file(_PDF_URL, "canary.pdf")
    monkeypatch.setattr(downloader_module, "scan", AsyncMock(side_effect=MalwareDetectedError))

    # when / then
    with pytest.raises(MalwareDetectedError):
        await downloader.download(_TENANT, _request())
    assert objects.objects == {}
    assert _temp_folder_is_empty()


async def test_an_unreachable_scanner_counts_as_failed(
    downloader: Downloader, fake_site: FakeCurlSite, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given
    fake_site.serve_file(_PDF_URL, "canary.pdf")
    monkeypatch.setattr(downloader_module, "scan", AsyncMock(side_effect=ScannerUnavailableError("closed")))
    before = DOWNLOADS_TOTAL.labels(outcome="failed", fetch_path="direct")._value.get()

    # when
    with pytest.raises(ScannerUnavailableError):
        await downloader.download(_TENANT, _request())

    # then
    assert DOWNLOADS_TOTAL.labels(outcome="failed", fetch_path="direct")._value.get() == before + 1


async def test_outcomes_are_counted_by_their_fetch_path(
    downloader: Downloader, fake_site: FakeCurlSite
) -> None:
    # given
    fake_site.serve_file(_PDF_URL, "canary.pdf")
    fake_site.serve_file("https://files.example.test/elf", "firmware.elf")

    def counted(outcome: str, fetch_path: str) -> float:
        return float(DOWNLOADS_TOTAL.labels(outcome=outcome, fetch_path=fetch_path)._value.get())

    before = (counted("stored", "direct"), counted("deduplicated", "direct"), counted("refused", "none"))

    # when
    await downloader.download(_TENANT, _request())
    await downloader.download(_TENANT, _request())
    with pytest.raises(FileTypeNotAllowedError):
        await downloader.download(_TENANT, _request("https://files.example.test/elf"))

    # then
    after = (counted("stored", "direct"), counted("deduplicated", "direct"), counted("refused", "none"))
    assert after == (before[0] + 1, before[1] + 1, before[2] + 1)


def _sample(name: str, labels: dict[str, str] | None = None) -> float:
    return REGISTRY.get_sample_value(name, labels or {}) or 0.0


async def test_stored_and_deduplicated_downloads_observe_size_and_duration_and_a_refused_one_does_not(
    downloader: Downloader, fake_site: FakeCurlSite
) -> None:
    # given
    fake_site.serve_file(_PDF_URL, "canary.pdf")
    fake_site.serve_file("https://files.example.test/elf", "firmware.elf")
    size = (FIXTURE_FILES / "canary.pdf").stat().st_size
    direct = {"fetch_path": "direct"}
    before = (
        _sample("ascendwebhunter_download_bytes_count"),
        _sample("ascendwebhunter_download_bytes_sum"),
        _sample("ascendwebhunter_download_duration_seconds_count", direct),
    )

    # when
    await downloader.download(_TENANT, _request())
    await downloader.download(_TENANT, _request())
    with pytest.raises(FileTypeNotAllowedError):
        await downloader.download(_TENANT, _request("https://files.example.test/elf"))

    # then
    after = (
        _sample("ascendwebhunter_download_bytes_count"),
        _sample("ascendwebhunter_download_bytes_sum"),
        _sample("ascendwebhunter_download_duration_seconds_count", direct),
    )
    assert after == (before[0] + 2, before[1] + 2 * size, before[2] + 2)


async def test_a_running_download_is_counted_in_flight_until_it_ends(
    downloader: Downloader, fake_site: FakeCurlSite, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given
    fake_site.serve_file(_PDF_URL, "canary.pdf")
    before = _sample("ascendwebhunter_downloads_in_flight")
    seen: list[float] = []

    async def scanned(_path: Path, _safe_url: str) -> str:
        seen.append(_sample("ascendwebhunter_downloads_in_flight"))
        return "clean"

    monkeypatch.setattr(downloader_module, "scan", scanned)

    # when
    await downloader.download(_TENANT, _request())

    # then
    assert seen == [before + 1]
    assert _sample("ascendwebhunter_downloads_in_flight") == before


async def test_the_log_lines_name_the_address_without_its_token_and_the_digest_of_the_full_url(
    downloader: Downloader,
    fake_site: FakeCurlSite,
    tiers: dict[str, FakeTier],
    caplog: pytest.LogCaptureFixture,
) -> None:
    # given
    url = "https://cdn.example.test/files/a.pdf?token=abc123"
    fake_site.serve(url, FakeAnswer(status=403, body=_WALL_PAGE))
    tiers["4-playwright_stealth"] = FakeTier(RuntimeError(f"net::ERR_FAILED at {url}"))
    for name in ("4a-patchright", "4b-camoufox", "5-crawlee_adaptive"):
        tiers[name] = _walled()
    caplog.set_level(logging.DEBUG)

    # when
    with pytest.raises(HumanInterventionRequiredException):
        await downloader.download(_TENANT, _request(url))
    fake_site.serve_file(url, "canary.pdf")
    await cookie_manager.save_storage_state(
        url,
        {"cookies": [{"name": "cf_clearance", "value": "c", "domain": ".example.test", "path": "/"}]},
        "A/1",
    )
    await downloader.download(_TENANT, _request(url))

    # then
    assert "abc123" not in caplog.text
    assert "https://cdn.example.test/files/a.pdf" in caplog.text
    final_lines = [
        record.getMessage() for record in caplog.records if "download finished" in record.getMessage()
    ]
    assert len(final_lines) == 2
    assert all(f"url_digest={address_digest(url)}" in line for line in final_lines)
    assert "outcome=stored" in final_lines[-1]


@pytest.mark.parametrize(
    ("refusal", "raised"),
    [
        (FetchRefusal(RefusalKind.UNSAFE_URI), UnsafeUriError),
        (FetchRefusal(RefusalKind.DEADLINE), TimeoutError),
        (FetchRefusal(RefusalKind.TRANSPORT), DownloadFailedError),
        (
            FetchRefusal(RefusalKind.FIRST_BYTES, 200, {}, b"MZ", "file_type_not_allowed"),
            FileTypeNotAllowedError,
        ),
        (FetchRefusal(RefusalKind.ANSWER, 500, {}, b"broken"), DownloadFailedError),
    ],
)
def test_every_refusal_that_is_no_wall_raises_its_answer(
    refusal: FetchRefusal, raised: type[Exception]
) -> None:
    # when / then
    with pytest.raises(raised):
        _require_wall(refusal)


def test_a_reader_is_built_on_first_use(store: DownloadStore) -> None:
    # given
    built = Downloader(store)

    # when
    reader = built.reader

    # then
    assert isinstance(reader, WebReader)
    assert built.reader is reader


@pytest.mark.parametrize(
    ("page", "intervention_type"),
    [
        pytest.param(_LOGIN_PAGE, "login", id="login-page"),
        pytest.param(_WALL_PAGE.decode(), "captcha", id="challenge-page"),
    ],
)
async def test_a_tier_page_that_is_a_wall_or_a_login_reaches_the_human_step(
    downloader: Downloader,
    fake_site: FakeCurlSite,
    tiers: dict[str, FakeTier],
    page: str,
    intervention_type: str,
) -> None:
    # given
    fake_site.serve(_PDF_URL, FakeAnswer(status=403, body=_WALL_PAGE))
    for name in ("4-playwright_stealth", "4a-patchright", "4b-camoufox", "5-crawlee_adaptive"):
        tiers[name] = FakeTier(page=page)

    # when
    with pytest.raises(HumanInterventionRequiredException):
        await downloader.download(_TENANT, _request())

    # then
    handed = tiers[NOVNC_STRATEGY_NAME].verdicts
    assert len(handed) == 1
    assert handed[0] is not None
    assert handed[0].intervention_type == intervention_type
    assert len(fake_site.sent) == 1
    assert await tier_memory.get(_PDF_URL) is None


@pytest.mark.parametrize(
    "page",
    [
        pytest.param("", id="empty"),
        pytest.param(
            "<!doctype html><html><head><title>Files</title></head><body><main><article>"
            + "<p>Board files board files board files.</p>" * 20
            + "</article></main></body></html>",
            id="text-the-validator-refuses",
        ),
    ],
)
async def test_a_tier_page_without_readable_text_is_no_pass_and_the_next_tier_runs(
    downloader: Downloader, fake_site: FakeCurlSite, tiers: dict[str, FakeTier], page: str
) -> None:
    # given
    fake_site.serve(_PDF_URL, FakeAnswer(status=403, body=_WALL_PAGE))
    tiers["4-playwright_stealth"] = FakeTier(page=page)
    tiers["4a-patchright"] = FakeTier(on_call=lambda: fake_site.serve_file(_PDF_URL, "canary.pdf"))

    # when
    outcome = await downloader.download(_TENANT, _request())

    # then
    assert outcome.meta.fetch_path == "browser_session"
    assert await tier_memory.get(_PDF_URL) == "4a-patchright"


async def test_a_budget_count_failure_deletes_the_new_file_again(
    downloader: Downloader,
    fake_site: FakeCurlSite,
    store: DownloadStore,
    objects: MemoryObjectStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # given
    body = fake_site.serve_file(_PDF_URL, "canary.pdf")
    real_eval = store.client.eval

    async def count_fails(script: str, numkeys: int, *keys_and_args: Any) -> Any:
        if str(keys_and_args[0]).startswith("download_budget:"):
            raise RedisError("down")
        return await real_eval(script, numkeys, *keys_and_args)

    monkeypatch.setattr(store.client, "eval", count_fails)

    # when
    with pytest.raises(StorageUnavailableError):
        await downloader.download(_TENANT, _request())

    # then
    assert not [key for bucket, key in objects.objects if bucket == settings.DOWNLOAD_S3_BUCKET]
    assert await store.client.zscore(f"download_index:{_TENANT}", _hash(body)) is None
    assert _temp_folder_is_empty()


async def test_two_first_downloads_of_one_new_file_at_once_store_it_once_and_count_the_budget_once(
    downloader: Downloader, fake_site: FakeCurlSite, store: DownloadStore
) -> None:
    # given
    body = fake_site.serve_file(_PDF_URL, "canary.pdf")

    # when
    first, second = await asyncio.gather(
        downloader.download(_TENANT, _request()), downloader.download(_TENANT, _request())
    )

    # then
    assert sorted((first.deduplicated, second.deduplicated)) == [False, True]
    assert max(first.meta.fetch_count, second.meta.fetch_count) == 2
    assert await store.client.get(budget_key(_TENANT, "2026-11")) == str(len(body))
    assert await store.client.exists(file_lock_key(_TENANT, _hash(body))) == 0


async def test_a_budget_failure_of_one_first_download_never_deletes_the_file_the_other_one_answered(
    downloader: Downloader,
    fake_site: FakeCurlSite,
    store: DownloadStore,
    objects: MemoryObjectStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # given
    body = fake_site.serve_file(_PDF_URL, "canary.pdf")
    other_waits_or_ended = asyncio.Event()
    real_set = store.client.set
    real_eval = store.client.eval
    counts: list[str] = []

    async def set_noting_a_taken_lock(name: str, *args: Any, **kwargs: Any) -> Any:
        taken = await real_set(name, *args, **kwargs)
        if name.startswith("download_lock:") and not taken:
            other_waits_or_ended.set()
        return taken

    async def first_count_fails(script: str, numkeys: int, *keys_and_args: Any) -> Any:
        name = str(keys_and_args[0])
        if name.startswith("download_budget:"):
            counts.append(name)
        if len(counts) == 1 and name.startswith("download_budget:"):
            await other_waits_or_ended.wait()
            raise RedisError("down")
        return await real_eval(script, numkeys, *keys_and_args)

    async def download() -> Any:
        try:
            return await downloader.download(_TENANT, _request())
        finally:
            other_waits_or_ended.set()

    monkeypatch.setattr(store.client, "set", set_noting_a_taken_lock)
    monkeypatch.setattr(store.client, "eval", first_count_fails)

    # when
    async with asyncio.timeout(10):
        answers = await asyncio.gather(download(), download(), return_exceptions=True)

    # then
    failures = [answer for answer in answers if isinstance(answer, BaseException)]
    outcomes = [answer for answer in answers if not isinstance(answer, BaseException)]
    assert [type(failure) for failure in failures] == [StorageUnavailableError]
    assert [outcome.deduplicated for outcome in outcomes] == [False]
    prefix = f"tenant/{_TENANT}/downloads/{_hash(body)}/"
    assert objects.objects[(settings.DOWNLOAD_S3_BUCKET, prefix + "content")].body == body
    assert await store.find(_TENANT, _hash(body)) == outcomes[0].meta
    assert await store.client.zscore(f"download_index:{_TENANT}", _hash(body)) is not None
    assert await store.client.get(budget_key(_TENANT, "2026-11")) == str(len(body))
    assert await store.client.exists(file_lock_key(_TENANT, _hash(body))) == 0


async def test_a_deduplicated_file_never_scanned_is_scanned_once_scanning_is_on(
    downloader: Downloader,
    fake_site: FakeCurlSite,
    store: DownloadStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # given
    body = fake_site.serve_file(_PDF_URL, "canary.pdf")
    first = await downloader.download(_TENANT, _request())
    monkeypatch.setattr(settings, "DOWNLOAD_SCAN_MODE", "clamav")
    scanner = AsyncMock(return_value="clean")
    monkeypatch.setattr(downloader_module, "scan", scanner)

    # when
    second = await downloader.download(_TENANT, _request())
    third = await downloader.download(_TENANT, _request())

    # then
    assert first.meta.scan.status == "skipped"
    assert (second.deduplicated, second.meta.scan.status) == (True, "clean")
    assert third.meta.scan.status == "clean"
    scanner.assert_awaited_once()
    stored = await store.find(_TENANT, _hash(body))
    assert stored is not None
    assert stored.scan.status == "clean"


async def test_malware_found_in_a_deduplicated_file_deletes_the_stored_download(
    downloader: Downloader,
    fake_site: FakeCurlSite,
    store: DownloadStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # given
    body = fake_site.serve_file(_PDF_URL, "canary.pdf")
    await downloader.download(_TENANT, _request())
    monkeypatch.setattr(settings, "DOWNLOAD_SCAN_MODE", "clamav")
    monkeypatch.setattr(downloader_module, "scan", AsyncMock(side_effect=MalwareDetectedError))

    # when
    with pytest.raises(MalwareDetectedError):
        await downloader.download(_TENANT, _request())

    # then
    assert await store.find(_TENANT, _hash(body)) is None


async def test_the_file_type_is_sniffed_off_the_event_loop(
    downloader: Downloader, fake_site: FakeCurlSite, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given
    fake_site.serve_file(_PDF_URL, "canary.pdf")
    threads: list[threading.Thread] = []
    real_sniff = sniffing.sniff_file

    def recorded(*args: Any, **options: Any) -> Any:
        threads.append(threading.current_thread())
        return real_sniff(*args, **options)

    monkeypatch.setattr("src.download.downloader.sniff_file", recorded)

    # when
    await downloader.download(_TENANT, _request())

    # then
    assert threads
    assert threads[0] is not threading.main_thread()


async def test_a_zip_over_the_entry_limit_answers_file_type_not_allowed(
    downloader: Downloader, fake_site: FakeCurlSite, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given
    monkeypatch.setattr(settings, "DOWNLOAD_ZIP_MAX_ENTRIES", 1)
    many = _zip_of_entries(2)
    fake_site.serve("https://files.example.test/many.zip", FakeAnswer(body=many))

    # when / then
    with pytest.raises(FileTypeNotAllowedError):
        await downloader.download(_TENANT, _request("https://files.example.test/many.zip"))


async def test_a_zip_with_an_entry_above_the_entry_size_limit_is_refused_before_the_scan(
    downloader: Downloader, fake_site: FakeCurlSite, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given
    monkeypatch.setattr(settings, "DOWNLOAD_ZIP_MAX_ENTRY_BYTES", 4)
    monkeypatch.setattr(downloader_module, "scan", AsyncMock(side_effect=AssertionError("scanned")))
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive_file:
        archive_file.writestr("large.bin", b"x" * 5)
    fake_site.serve("https://files.example.test/large.zip", FakeAnswer(body=buffer.getvalue()))

    # when / then
    with pytest.raises(FileTypeNotAllowedError) as refused:
        await downloader.download(_TENANT, _request("https://files.example.test/large.zip"))
    assert str(refused.value) == (
        "The zip holds an entry that declares an unpacked size above DOWNLOAD_ZIP_MAX_ENTRY_BYTES (4 bytes)."
    )


@pytest.mark.parametrize(
    ("refusal", "detail"),
    [
        (
            sniffing.ZIP_ENTRY_TOO_LARGE_REFUSAL,
            "The zip holds an entry that declares an unpacked size above DOWNLOAD_ZIP_MAX_ENTRY_BYTES "
            "(419430400 bytes).",
        ),
        (
            sniffing.ZIP_ENTRY_INFLATES_TOO_LARGE_REFUSAL,
            "The zip holds an entry that unpacks to more than DOWNLOAD_ZIP_MAX_ENTRY_BYTES "
            "(419430400 bytes).",
        ),
        (
            sniffing.ZIP_ENTRY_SIZE_MISMATCH_REFUSAL,
            "The zip holds an entry that unpacks to another size than its central directory declares.",
        ),
        (
            sniffing.ZIP_INFLATED_TOO_LARGE_REFUSAL,
            "The entries of the zip unpack to more than 419430400 bytes together, the most the malware "
            "scanner checks.",
        ),
        (
            sniffing.ZIP_DIRECTORY_TOO_LARGE_REFUSAL,
            "The central directory of the zip is larger than DOWNLOAD_ZIP_MAX_DIRECTORY_BYTES "
            "(8388608 bytes).",
        ),
        (sniffing.TYPE_REFUSAL, "The file type is not allowed for downloads."),
    ],
)
async def test_every_zip_refusal_answers_file_type_not_allowed_with_its_own_detail(
    downloader: Downloader,
    fake_site: FakeCurlSite,
    monkeypatch: pytest.MonkeyPatch,
    refusal: str,
    detail: str,
) -> None:
    # given
    fake_site.serve_file(_PDF_URL, "canary.pdf")

    def refuse(*_args: Any, **_options: Any) -> Any:
        raise sniffing.RefusedTypeError(refusal)

    monkeypatch.setattr("src.download.downloader.sniff_file", refuse)

    # when / then
    with pytest.raises(FileTypeNotAllowedError) as refused:
        await downloader.download(_TENANT, _request())
    assert str(refused.value) == detail


async def test_a_zip_whose_directory_hides_an_entry_size_is_refused_before_the_scan_while_scanning_is_on(
    downloader: Downloader, fake_site: FakeCurlSite, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given
    monkeypatch.setattr(settings, "DOWNLOAD_SCAN_MODE", "clamav")
    monkeypatch.setattr(downloader_module, "scan", AsyncMock(side_effect=AssertionError("scanned")))
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive_file:
        archive_file.writestr("hidden.bin", b"x" * 500)
    lying = bytearray(buffer.getvalue())
    struct.pack_into("<L", lying, lying.find(b"PK\x01\x02") + 24, 5)
    fake_site.serve("https://files.example.test/hidden.zip", FakeAnswer(body=bytes(lying)))

    # when / then
    with pytest.raises(FileTypeNotAllowedError, match="another size than its central directory declares"):
        await downloader.download(_TENANT, _request("https://files.example.test/hidden.zip"))


async def test_a_zip_whose_directory_is_too_large_is_refused(
    downloader: Downloader, fake_site: FakeCurlSite, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given
    monkeypatch.setattr(settings, "DOWNLOAD_ZIP_MAX_DIRECTORY_BYTES", 10)
    fake_site.serve("https://files.example.test/many.zip", FakeAnswer(body=_zip_of_entries(2)))

    # when / then
    with pytest.raises(FileTypeNotAllowedError, match="DOWNLOAD_ZIP_MAX_DIRECTORY_BYTES"):
        await downloader.download(_TENANT, _request("https://files.example.test/many.zip"))


async def test_a_failed_managed_upload_answers_storage_unavailable_and_deletes_what_was_stored(
    downloader: Downloader,
    fake_site: FakeCurlSite,
    store: DownloadStore,
    objects: MemoryObjectStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # given
    body = fake_site.serve_file(_PDF_URL, "canary.pdf")
    monkeypatch.setattr(
        objects, "upload_file", AsyncMock(side_effect=S3UploadFailedError("Failed to upload: broken pipe"))
    )
    discard = AsyncMock(wraps=store.discard)
    monkeypatch.setattr(store, "discard", discard)

    # when
    with pytest.raises(StorageUnavailableError, match="object store"):
        await downloader.download(_TENANT, _request())

    # then
    discard.assert_awaited_once_with(_TENANT, _hash(body), ANY)
    assert await store.find(_TENANT, _hash(body)) is None
    assert _temp_folder_is_empty()


async def test_a_file_lock_lost_during_the_scan_stores_nothing_and_answers_storage_unavailable(
    downloader: Downloader,
    fake_site: FakeCurlSite,
    store: DownloadStore,
    objects: MemoryObjectStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # given
    body = fake_site.serve_file(_PDF_URL, "canary.pdf")

    async def scan_that_outlives_the_lease(_path: Path, _safe_url: str) -> str:
        await store.client.delete(file_lock_key(_TENANT, _hash(body)))
        return "clean"

    monkeypatch.setattr(downloader_module, "scan", scan_that_outlives_the_lease)

    # when
    with pytest.raises(StorageUnavailableError, match="download file lock"):
        await downloader.download(_TENANT, _request())

    # then
    assert [call for call in objects.calls if call[0] == "upload_file"] == []
    assert await store.client.get(budget_key(_TENANT, "2026-11")) == "0"


async def test_a_download_refused_for_load_never_rebuilds_a_missing_budget_counter(
    downloader: Downloader, fake_site: FakeCurlSite, store: DownloadStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given
    body = (FIXTURE_FILES / "canary.pdf").read_bytes()
    fake_site.serve(_PDF_URL, FakeAnswer(body=body, chunk_size=64, chunk_delay_seconds=30))
    both_sent = asyncio.Event()
    real_get = FakeCurlSession.get

    async def counted_get(session: FakeCurlSession, url: str, **options: Any) -> FakeResponse:
        response = await real_get(session, url, **options)
        if len(fake_site.sent) == 2:
            both_sent.set()
        return response

    monkeypatch.setattr(FakeCurlSession, "get", counted_get)
    held = [asyncio.create_task(downloader.download(_TENANT, _request())) for _ in range(2)]
    await both_sent.wait()
    await store.client.delete(budget_key(_TENANT, "2026-11"))
    rebuild = AsyncMock(side_effect=AssertionError("the budget was read"))
    monkeypatch.setattr(store, "records", rebuild)

    # when
    with pytest.raises(TooManyDownloadsError):
        await downloader.download(_TENANT, _request())

    # then
    assert await store.client.exists(budget_key(_TENANT, "2026-11")) == 0
    for task in held:
        task.cancel()
    await asyncio.gather(*held, return_exceptions=True)


def _zip_of_entries(count: int) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive_file:
        for number in range(count):
            archive_file.writestr(f"part-{number}.txt", b"")
    return buffer.getvalue()


_OTHER_TENANT = "e2e-dl-b"


async def _store_login_of_default(user_agent: str = "Agent/1.0") -> None:
    await cookie_manager.save_storage_state(
        _PDF_URL,
        {
            "cookies": [{"name": "sid", "value": "default-login", "domain": ".example.test", "path": "/"}],
            "origins": [],
        },
        user_agent,
        produced_by=PRODUCED_BY_IMPORT,
        replaces_login=True,
    )


async def test_the_direct_step_of_another_tenant_sends_no_stored_cookie_nor_stored_user_agent(
    downloader: Downloader, fake_site: FakeCurlSite
) -> None:
    # given
    fake_site.serve_file(_PDF_URL, "canary.pdf")
    await _store_login_of_default()

    # when
    outcome = await downloader.download(_OTHER_TENANT, _request())

    # then
    assert outcome.meta.fetch_path == "direct"
    assert fake_site.sent[0].cookies == {}
    assert fake_site.sent[0].headers.get("User-Agent") != "Agent/1.0"


async def test_the_browser_step_of_another_tenant_finds_no_stored_session(
    downloader: Downloader,
    fake_site: FakeCurlSite,
    tiers: dict[str, FakeTier],
    browser_fetch: AsyncMock,
    temp_dir: Path,
) -> None:
    # given
    fake_site.serve(_PDF_URL, FakeAnswer(status=403, body=_WALL_PAGE))
    await _store_login_of_default()
    tiers["4-playwright_stealth"] = FakeTier(RuntimeError("Page.goto: Download is starting"))
    states_seen: list[object] = []

    async def browser_download(url: str, profile: str | None, *_args: object) -> FetchedFile:
        states_seen.append(await cookie_manager.get_storage_state(url, profile))
        return _browser_file(temp_dir)

    browser_fetch.side_effect = browser_download

    # when
    outcome = await downloader.download(_OTHER_TENANT, _request())

    # then
    assert outcome.meta.fetch_path == "browser_download"
    assert states_seen == [None]
    assert await cookie_manager.get_storage_state(_PDF_URL) is not None


async def test_a_wall_met_for_another_tenant_answers_download_failed_without_human_help(
    downloader: Downloader, fake_site: FakeCurlSite, tiers: dict[str, FakeTier]
) -> None:
    # given
    fake_site.serve(_PDF_URL, FakeAnswer(status=403, body=_WALL_PAGE))
    for name in ("4-playwright_stealth", "4a-patchright", "4b-camoufox", "5-crawlee_adaptive"):
        tiers[name] = _walled()

    # when
    with pytest.raises(DownloadFailedError) as refused:
        await downloader.download(_OTHER_TENANT, _request())

    # then
    assert downloader_module.WALL_NOT_PASSED_WITHOUT_HUMAN_HELP in str(refused.value)
    assert tiers[NOVNC_STRATEGY_NAME].calls == []


async def test_an_expired_login_of_the_tenant_default_is_no_session_of_another_tenant(
    downloader: Downloader, fake_site: FakeCurlSite, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given
    fake_site.serve_file(_PDF_URL, "canary.pdf")
    await _store_login_of_default()
    monkeypatch.setattr("src.reader.web_reader.session_manager.validate", AsyncMock(return_value=False))

    # when
    with pytest.raises(DownloadSessionExpiredError):
        await downloader.download(_TENANT, _request())
    outcome = await downloader.download(_OTHER_TENANT, _request())

    # then
    assert outcome.meta.fetch_path == "direct"
    assert [sent.cookies for sent in fake_site.sent] == [{}]


async def test_a_browser_tier_of_another_tenant_saves_no_session(
    downloader: Downloader, fake_site: FakeCurlSite, tiers: dict[str, FakeTier]
) -> None:
    # given
    fake_site.serve(_PDF_URL, FakeAnswer(status=403, body=_WALL_PAGE))
    clearance = {"name": "cf_clearance", "value": "w2", "domain": ".example.test", "path": "/"}
    saves: list[asyncio.Task[WindowReplay]] = []

    def pass_the_wall() -> None:
        fake_site.serve_file(_PDF_URL, "canary.pdf")
        save = cookie_manager.save_storage_state(_PDF_URL, {"cookies": [clearance]}, "UA")
        saves.append(asyncio.get_running_loop().create_task(save))

    tiers["4-playwright_stealth"] = FakeTier(on_call=pass_the_wall)

    # when
    outcome = await downloader.download(_OTHER_TENANT, _request())
    await asyncio.gather(*saves)

    # then
    assert outcome.meta.fetch_path == "browser_session"
    assert await cookie_manager.get_storage_state(_PDF_URL) is None


async def test_a_server_name_ending_in_url_on_a_text_body_is_stored_as_txt(
    downloader: Downloader, fake_site: FakeCurlSite
) -> None:
    # given
    text_url = "https://files.example.test/get?id=9"
    fake_site.serve(
        text_url,
        FakeAnswer(
            headers={"Content-Type": "text/plain", "Content-Disposition": 'attachment; filename="a.url"'},
            body=b"[InternetShortcut]\nURL=https://example.org/\n",
        ),
    )

    # when
    outcome = await downloader.download(_TENANT, _request(text_url))

    # then
    assert (outcome.meta.family, outcome.meta.file_name) == ("text", "a.txt")


async def test_a_cloudflare_challenge_without_a_stored_session_is_retried_once_honestly_and_stored_as_direct(
    downloader: Downloader, fake_site: FakeCurlSite, tiers: dict[str, FakeTier], objects: MemoryObjectStore
) -> None:
    # given
    body = fake_site.serve_file(_PDF_URL, "canary.pdf")
    fake_site.challenge_browsers(_PDF_URL)

    # when
    outcome = await downloader.download(_TENANT, _request())

    # then
    assert outcome.meta.fetch_path == "direct"
    assert [sent.impersonate for sent in fake_site.sent] == [_BROWSER_IMPERSONATION, None]
    assert fake_site.sent[1].headers == {"User-Agent": _SERVICE_AGENT}
    assert fake_site.sent[1].cookies == {}
    assert objects.objects[(settings.DOWNLOAD_S3_BUCKET, _content_key(body))].body == body
    assert all(tier.calls == [] for tier in tiers.values())
    assert await tier_memory.get(_PDF_URL) is None
    assert _temp_folder_is_empty()


async def test_the_honest_retry_is_logged_with_the_service_agent_and_no_query(
    downloader: Downloader, fake_site: FakeCurlSite, caplog: pytest.LogCaptureFixture
) -> None:
    # given
    url = f"{_PDF_URL}?token=hunter2"
    fake_site.serve_file(url, "canary.pdf")
    fake_site.challenge_browsers(url)

    # when
    with caplog.at_level(logging.INFO):
        await downloader.download(_TENANT, _request(url))

    # then
    assert f"met a Cloudflare challenge, retried once as {_SERVICE_AGENT}" in caplog.text
    assert "hunter2" not in caplog.text


async def test_a_cloudflare_challenge_with_a_stored_session_is_never_retried_without_impersonation(
    downloader: Downloader, fake_site: FakeCurlSite, tiers: dict[str, FakeTier]
) -> None:
    # given
    fake_site.serve_file(_PDF_URL, "canary.pdf")
    fake_site.challenge_browsers(_PDF_URL)
    await cookie_manager.save_storage_state(
        _PDF_URL,
        {
            "cookies": [{"name": "cf_clearance", "value": "w1", "domain": ".example.test", "path": "/"}],
            "origins": [],
        },
        "Mozilla/5.0 (X11; Linux x86_64) Chrome/131.0.0.0",
    )
    for name in ("4-playwright_stealth", "4a-patchright", "4b-camoufox", "5-crawlee_adaptive"):
        tiers[name] = _walled()

    # when
    with pytest.raises(HumanInterventionRequiredException):
        await downloader.download(_TENANT, _request())

    # then
    assert [sent.impersonate for sent in fake_site.sent] == [_BROWSER_IMPERSONATION]
    assert fake_site.sent[0].cookies == {"cf_clearance": "w1"}
    assert all(sent.headers.get("User-Agent") != _SERVICE_AGENT for sent in fake_site.sent)


async def test_a_403_that_is_no_cloudflare_challenge_is_not_retried_without_impersonation(
    downloader: Downloader, fake_site: FakeCurlSite, tiers: dict[str, FakeTier]
) -> None:
    # given
    fake_site.serve(_PDF_URL, FakeAnswer(status=403, headers={"Content-Type": "text/html"}, body=_WALL_PAGE))
    tiers["4-playwright_stealth"] = FakeTier(on_call=lambda: fake_site.serve_file(_PDF_URL, "canary.pdf"))

    # when
    outcome = await downloader.download(_TENANT, _request())

    # then
    assert outcome.meta.fetch_path == "browser_session"
    assert [sent.impersonate for sent in fake_site.sent] == [_BROWSER_IMPERSONATION] * 2


async def test_another_vendors_challenge_header_is_not_retried_without_impersonation(
    downloader: Downloader, fake_site: FakeCurlSite, tiers: dict[str, FakeTier]
) -> None:
    # given
    fake_site.serve(
        _PDF_URL, FakeAnswer(status=403, headers={"x-amzn-waf-action": "challenge"}, body=_WALL_PAGE)
    )
    tiers["4-playwright_stealth"] = FakeTier(on_call=lambda: fake_site.serve_file(_PDF_URL, "canary.pdf"))

    # when
    outcome = await downloader.download(_TENANT, _request())

    # then
    assert outcome.meta.fetch_path == "browser_session"
    assert [sent.impersonate for sent in fake_site.sent] == [_BROWSER_IMPERSONATION] * 2


async def test_an_honest_retry_that_is_refused_too_goes_on_to_the_browser_tiers(
    downloader: Downloader, fake_site: FakeCurlSite, tiers: dict[str, FakeTier]
) -> None:
    # given
    fake_site.serve(_PDF_URL, cloudflare_challenge())
    for name in ("4-playwright_stealth", "4a-patchright", "4b-camoufox", "5-crawlee_adaptive"):
        tiers[name] = _walled()

    # when
    with pytest.raises(HumanInterventionRequiredException):
        await downloader.download(_TENANT, _request())

    # then
    assert [sent.impersonate for sent in fake_site.sent] == [_BROWSER_IMPERSONATION, None]
    assert tiers[NOVNC_STRATEGY_NAME].calls == [_PDF_URL]


async def test_an_honest_retry_redirected_to_a_private_address_ends_the_download_as_unsafe(
    downloader: Downloader, fake_site: FakeCurlSite, tiers: dict[str, FakeTier]
) -> None:
    # given
    fake_site.redirect(_PDF_URL, "https://internal.example.test/secret.pdf")
    fake_site.challenge_browsers(_PDF_URL)

    # when / then
    with pytest.raises(UnsafeUriError):
        await downloader.download(_TENANT, _request())
    assert [sent.url for sent in fake_site.sent] == [_PDF_URL, _PDF_URL]
    assert all(tier.calls == [] for tier in tiers.values())


async def test_an_honest_retry_that_meets_a_refused_type_ends_the_download_as_file_type_not_allowed(
    downloader: Downloader,
    fake_site: FakeCurlSite,
    tiers: dict[str, FakeTier],
    browser_fetch: AsyncMock,
    caplog: pytest.LogCaptureFixture,
) -> None:
    # given
    fake_site.serve_file(_PDF_URL, "firmware.elf")
    fake_site.challenge_browsers(_PDF_URL)

    # when
    with caplog.at_level(logging.INFO), pytest.raises(FileTypeNotAllowedError):
        await downloader.download(_TENANT, _request())

    # then
    assert [sent.impersonate for sent in fake_site.sent] == [_BROWSER_IMPERSONATION, None]
    assert "was refused too" not in caplog.text
    assert all(tier.calls == [] for tier in tiers.values())
    browser_fetch.assert_not_awaited()
    assert _temp_folder_is_empty()


@pytest.mark.usefixtures("fast_clock")
async def test_an_honest_retry_that_meets_the_deadline_ends_the_download_as_a_timeout(
    downloader: Downloader,
    fake_site: FakeCurlSite,
    tiers: dict[str, FakeTier],
    browser_fetch: AsyncMock,
    caplog: pytest.LogCaptureFixture,
) -> None:
    # given
    body = (FIXTURE_FILES / "canary.pdf").read_bytes()
    fake_site.serve(_PDF_URL, FakeAnswer(body=body * 40, chunk_size=1024, chunk_delay_seconds=60))
    fake_site.challenge_browsers(_PDF_URL)

    # when
    with caplog.at_level(logging.INFO), pytest.raises(DownloadTimeoutError):
        await downloader.download(_TENANT, _request())

    # then
    assert [sent.impersonate for sent in fake_site.sent] == [_BROWSER_IMPERSONATION, None]
    assert "was refused too" not in caplog.text
    assert all(tier.calls == [] for tier in tiers.values())
    browser_fetch.assert_not_awaited()
    assert _temp_folder_is_empty()


async def _bind_the_byte_limit(monkeypatch: pytest.MonkeyPatch, store: DownloadStore) -> None:
    monkeypatch.setattr(settings, "DOWNLOAD_MAX_BYTES", 256)


async def _bind_the_budget(monkeypatch: pytest.MonkeyPatch, store: DownloadStore) -> None:
    monkeypatch.setattr(settings, "DOWNLOAD_MONTHLY_BUDGET_BYTES", 2048)
    await store.client.set(budget_key(_TENANT, "2026-11"), 1900)


@pytest.mark.parametrize(
    ("binds", "refused"),
    [
        pytest.param(_bind_the_byte_limit, DownloadTooLargeError, id="byte-limit"),
        pytest.param(_bind_the_budget, DownloadBudgetExceededError, id="budget"),
    ],
)
async def test_an_honest_retry_over_the_allowance_ends_the_download_as_too_large(
    downloader: Downloader,
    fake_site: FakeCurlSite,
    tiers: dict[str, FakeTier],
    browser_fetch: AsyncMock,
    store: DownloadStore,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    binds: Callable[[pytest.MonkeyPatch, DownloadStore], Any],
    refused: type[Exception],
) -> None:
    # given
    await binds(monkeypatch, store)
    fake_site.serve_file(_PDF_URL, "oversized.pdf")
    fake_site.challenge_browsers(_PDF_URL)

    # when
    with caplog.at_level(logging.INFO), pytest.raises(refused):
        await downloader.download(_TENANT, _request())

    # then
    assert [sent.impersonate for sent in fake_site.sent] == [_BROWSER_IMPERSONATION, None]
    assert "was refused too" not in caplog.text
    assert all(tier.calls == [] for tier in tiers.values())
    browser_fetch.assert_not_awaited()
    assert _temp_folder_is_empty()


async def test_a_cloudflare_challenge_header_on_another_status_than_403_is_not_retried_without_impersonation(
    downloader: Downloader, fake_site: FakeCurlSite, tiers: dict[str, FakeTier]
) -> None:
    # given
    challenge = cloudflare_challenge()
    fake_site.serve(_PDF_URL, FakeAnswer(status=503, headers=challenge.headers, body=challenge.body))
    tiers["4-playwright_stealth"] = FakeTier(on_call=lambda: fake_site.serve_file(_PDF_URL, "canary.pdf"))

    # when
    outcome = await downloader.download(_TENANT, _request())

    # then
    assert outcome.meta.fetch_path == "browser_session"
    assert [sent.impersonate for sent in fake_site.sent] == [_BROWSER_IMPERSONATION] * 2


async def test_a_tier_pass_whose_retry_and_browser_download_give_no_file_is_not_remembered(
    downloader: Downloader, fake_site: FakeCurlSite, tiers: dict[str, FakeTier], browser_fetch: AsyncMock
) -> None:
    # given
    fake_site.serve(_PDF_URL, cloudflare_challenge())
    tiers["4-playwright_stealth"] = _walled()
    browser_fetch.side_effect = DownloadFailedError("the page started no download in the browser")

    # when
    with pytest.raises(DownloadFailedError):
        await downloader.download(_TENANT, _request())

    # then
    assert len(tiers["4a-patchright"].calls) == 1
    browser_fetch.assert_awaited_once()
    assert await tier_memory.get(_PDF_URL) is None


async def test_a_tier_pass_whose_file_the_store_refuses_is_not_remembered(
    downloader: Downloader, fake_site: FakeCurlSite, tiers: dict[str, FakeTier]
) -> None:
    # given
    fake_site.serve(_PDF_URL, FakeAnswer(status=403, body=_WALL_PAGE))
    tiers["4-playwright_stealth"] = FakeTier(on_call=lambda: fake_site.serve_file(_PDF_URL, "canary.pdf"))

    # when
    with pytest.raises(TypeMismatchError):
        await downloader.download(_TENANT, _request(expected_type="image"))

    # then
    assert len(fake_site.sent) == 2
    assert await tier_memory.get(_PDF_URL) is None


async def test_a_tier_pass_with_a_still_blocked_retry_stores_the_browser_download_and_is_remembered(
    downloader: Downloader,
    fake_site: FakeCurlSite,
    tiers: dict[str, FakeTier],
    browser_fetch: AsyncMock,
    objects: MemoryObjectStore,
    temp_dir: Path,
) -> None:
    # given
    fake_site.serve(_PDF_URL, cloudflare_challenge())
    browser_fetch.side_effect = None
    browser_fetch.return_value = _browser_file(temp_dir)
    body = (FIXTURE_FILES / "canary.pdf").read_bytes()

    # when
    outcome = await downloader.download(_TENANT, _request())

    # then
    assert outcome.meta.fetch_path == "browser_download"
    assert objects.objects[(settings.DOWNLOAD_S3_BUCKET, _content_key(body))].body == body
    assert len(tiers["4-playwright_stealth"].calls) == 1
    assert [sent.impersonate for sent in fake_site.sent] == [_BROWSER_IMPERSONATION, None] * 2
    assert await tier_memory.get(_PDF_URL) == "4-playwright_stealth"
    assert _temp_folder_is_empty()

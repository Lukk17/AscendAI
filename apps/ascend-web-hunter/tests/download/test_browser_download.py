import asyncio
import gc
import hashlib
import logging
import re
import shutil
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import playwright
import pytest
from ascend_python_common.uri_guard import UnsafeUriError
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import TimeoutError as PlaywrightTimeoutError

from src.config.config import settings
from src.download import browser_download
from src.download.browser_download import DOWNLOAD_STARTING, _entry_names, _own_bytes, fetch_through_browser
from src.download.errors import DownloadFailedError
from src.download.temp_files import browser_downloads_folder, download_folder
from src.fetch.byte_fetch import DocumentTooLargeError
from src.observability.safe_address import address_digest
from src.reader.browser_guard import browser_tunnel
from src.reader.cloudflare.cookie_manager import cookie_manager
from src.runtime.browser_pool import browser_pool
from src.session.tenant_sessions import stored_sessions_for
from tests.download.conftest import FIXTURE_FILES, folder_is_empty

_URL = "https://files.example.test/files/canary.pdf?token=t"
_BODY = (FIXTURE_FILES / "canary.pdf").read_bytes()
_DOWNLOAD_PORT = 4242
_MAIN_FRAME = "main-frame-1"
_REQUEST_ID = "interception-1"
_PDF_TYPE = {"name": "Content-Type", "value": "application/pdf"}


def _write(path: Path, body: bytes) -> None:
    path.write_bytes(body)


class FakeDownload:
    def __init__(self, body: bytes = _BODY, *, finishes: bool = True, failure: str | None = None) -> None:
        self.url = "https://cdn.example.test/files/canary.pdf?sig=s"
        self.suggested_filename = "canary datasheet.pdf"
        self.body = body
        self.finishes = finishes
        self.failure_reason = failure
        self.partial = browser_downloads_folder() / "8f2b-guid"
        self.cancelled = False
        self.deleted = False
        self.finished = asyncio.Event()
        self.released: asyncio.Event | None = None
        self.save_error: BaseException | None = None

    def grow(self, size: int) -> None:
        _write(self.partial, self.body[:size] if size <= len(self.body) else b"x" * size)

    async def failure(self) -> str | None:
        if self.finishes:
            if self.released is not None:
                await self.released.wait()
            _write(self.partial, self.body)
            return self.failure_reason
        await self.finished.wait()
        return "canceled"

    async def cancel(self) -> None:
        self.cancelled = True
        self.finished.set()

    async def save_as(self, path: Path) -> None:
        if self.save_error is not None:
            _write(path, b"half")
            raise self.save_error
        shutil.copyfile(self.partial, path)

    async def delete(self) -> None:
        self.deleted = True
        self.partial.unlink(missing_ok=True)


def _paused(
    headers: list[dict[str, str]],
    *,
    status: int | None = 200,
    frame: str = _MAIN_FRAME,
    url: str = _URL,
) -> dict[str, Any]:
    event: dict[str, Any] = {
        "requestId": _REQUEST_ID,
        "frameId": frame,
        "resourceType": "Document",
        "request": {"url": url},
        "responseHeaders": headers,
    }
    if status is None:
        event["responseErrorReason"] = "ConnectionRefused"
    else:
        event["responseStatusCode"] = status
    return event


class FakeCDPSession:
    """The Chrome DevTools Protocol session of the download page."""

    def __init__(self) -> None:
        self.sent: list[tuple[str, dict[str, Any]]] = []
        self.handlers: dict[str, Callable[[dict[str, Any]], None]] = {}
        self.refused_methods: set[str] = set()
        self.held_methods: set[str] = set()
        self.cancelled_methods: list[str] = []
        self.broken_methods: dict[str, BaseException] = {}
        self.timeline: list[str] = []
        self.detach_error: BaseException | None = None

    def on(self, event: str, handler: Callable[[dict[str, Any]], None]) -> None:
        self.handlers[event] = handler

    def remove_listener(self, event: str, handler: Callable[[dict[str, Any]], None]) -> None:
        if self.handlers.get(event) == handler:
            del self.handlers[event]
            self.timeline.append(f"removed {event}")

    async def detach(self) -> None:
        self.timeline.append("detached")
        if self.detach_error is not None:
            raise self.detach_error

    async def send(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        self.sent.append((method, params or {}))
        if method in self.held_methods:
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                self.cancelled_methods.append(method)
                self.timeline.append(f"cancelled {method}")
                raise
        if method in self.broken_methods:
            raise self.broken_methods[method]
        if method in self.refused_methods:
            raise PlaywrightError(f"Protocol error ({method}): Invalid InterceptionId. {_URL}")
        if method == "Page.getFrameTree":
            return {"frameTree": {"frame": {"id": _MAIN_FRAME, "url": "about:blank"}}}
        return {}

    def calls(self, method: str) -> list[dict[str, Any]]:
        return [params for name, params in self.sent if name == method]

    def pause(self, event: dict[str, Any]) -> None:
        self.handlers["Fetch.requestPaused"](event)


class _Started:
    def __init__(self, page: "FakePage") -> None:
        self._page = page

    @property
    def value(self) -> Any:
        async def _value() -> FakeDownload:
            assert self._page.download is not None
            return self._page.download

        return _value()


class _ExpectDownload:
    def __init__(self, page: "FakePage") -> None:
        self._page = page

    async def __aenter__(self) -> _Started:
        return _Started(self._page)

    async def __aexit__(self, kind: Any, *_rest: Any) -> None:
        if kind is None and self._page.download is None:
            raise PlaywrightTimeoutError("Timeout waiting for event download")


class FakePage:
    def __init__(self, download: FakeDownload | None) -> None:
        self.download = download
        self.wait_ms: list[float] = []

    def expect_download(self, timeout: float) -> _ExpectDownload:
        self.wait_ms.append(timeout)
        return _ExpectDownload(self)


class FakeContext:
    def __init__(self, page: FakePage) -> None:
        self.page = page
        self.closed = False
        self.session = FakeCDPSession()
        self.session_pages: list[FakePage] = []
        self.session_error: BaseException | None = None

    async def new_page(self) -> FakePage:
        return self.page

    async def new_cdp_session(self, page: FakePage) -> FakeCDPSession:
        self.session_pages.append(page)
        if self.session_error is not None:
            raise self.session_error
        return self.session

    async def close(self) -> None:
        self.closed = True


class FakeBrowser:
    def __init__(self, context: FakeContext) -> None:
        self.context = context
        self.options: dict[str, Any] = {}

    async def new_context(self, **options: Any) -> FakeContext:
        self.options = options
        return self.context


class Harness:
    def __init__(self, monkeypatch: pytest.MonkeyPatch, download: FakeDownload | None) -> None:
        self.refused: list[str] = []
        self.page = FakePage(download)
        self.context = FakeContext(self.page)
        self.browser = FakeBrowser(self.context)
        self.goto_error: BaseException | None = PlaywrightError("Page.goto: Download is starting")
        self.refuse_after_goto = False
        self.gotos: list[str] = []
        self.paused: list[dict[str, Any]] = []
        self.sent_before_goto: list[str] = []
        monkeypatch.setattr(browser_pool, "get_browser", AsyncMock(return_value=self.browser))
        monkeypatch.setattr(browser_download, "install_browser_guard", AsyncMock(return_value=self.refused))
        monkeypatch.setattr(browser_download, "guarded_goto", self._goto)

    async def _goto(self, _page: FakePage, url: str, **_options: Any) -> None:
        self.gotos.append(url)
        self.sent_before_goto = [method for method, _params in self.session.sent]
        for event in self.paused:
            self.session.pause(event)
        await asyncio.sleep(0)
        if self.refuse_after_goto:
            self.refused.append("https://internal.example.test/")
        if self.goto_error is not None:
            raise self.goto_error

    @property
    def session(self) -> FakeCDPSession:
        return self.context.session


@pytest.fixture(autouse=True)
def temp_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(settings, "DOWNLOAD_TEMP_DIR", str(tmp_path / "downloads"))
    browser_downloads_folder().mkdir(parents=True)
    monkeypatch.setattr(browser_tunnel, "_download_ports", {None: _DOWNLOAD_PORT})
    return download_folder()


def _deadline(seconds: float = 300) -> float:
    return asyncio.get_running_loop().time() + seconds


def _parts(folder: Path) -> list[Path]:
    return [entry for entry in folder.iterdir() if entry.is_file()]


async def test_a_browser_download_answers_the_finished_file_with_its_hash(
    monkeypatch: pytest.MonkeyPatch, temp_dir: Path
) -> None:
    # given
    download = FakeDownload()
    harness = Harness(monkeypatch, download)

    # when
    fetched = await fetch_through_browser(_URL, None, settings.DOWNLOAD_MAX_BYTES, _deadline())

    # then
    assert fetched.sha256 == hashlib.sha256(_BODY).hexdigest()
    assert fetched.size_bytes == len(_BODY)
    assert fetched.final_url == download.url
    assert fetched.headers == {"content-disposition": "attachment; filename*=UTF-8''canary%20datasheet.pdf"}
    assert fetched.path.read_bytes() == _BODY
    assert (download.deleted, harness.context.closed) == (True, True)
    assert harness.gotos == [_URL]
    fetched.path.unlink()
    assert folder_is_empty(browser_downloads_folder())


async def test_the_download_context_accepts_downloads_through_the_download_listener_with_the_stored_state(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # given
    harness = Harness(monkeypatch, FakeDownload())
    state = {"cookies": [{"name": "cf_clearance", "value": "c", "domain": ".example.test", "path": "/"}]}
    await cookie_manager.save_storage_state(_URL, state, "Agent/9")

    # when
    fetched = await fetch_through_browser(_URL, None, settings.DOWNLOAD_MAX_BYTES, _deadline())

    # then
    fetched.path.unlink()
    options = harness.browser.options
    assert options["accept_downloads"] is True
    assert options["proxy"] == {"server": f"http://127.0.0.1:{_DOWNLOAD_PORT}"}
    assert options["user_agent"] == "Agent/9"
    assert options["storage_state"]["cookies"][0]["value"] == "c"


async def test_a_context_without_a_stored_session_carries_no_storage_state(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # given
    harness = Harness(monkeypatch, FakeDownload())

    # when
    fetched = await fetch_through_browser(_URL, None, settings.DOWNLOAD_MAX_BYTES, _deadline())

    # then
    fetched.path.unlink()
    assert "storage_state" not in harness.browser.options


async def test_the_download_context_of_another_tenant_carries_no_stored_state_nor_stored_user_agent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # given
    harness = Harness(monkeypatch, FakeDownload())
    state = {"cookies": [{"name": "sid", "value": "default-login", "domain": ".example.test", "path": "/"}]}
    await cookie_manager.save_storage_state(_URL, state, "Agent/9")

    # when
    with stored_sessions_for("e2e-dl-b"):
        fetched = await fetch_through_browser(_URL, None, settings.DOWNLOAD_MAX_BYTES, _deadline())

    # then
    fetched.path.unlink()
    assert "storage_state" not in harness.browser.options
    assert harness.browser.options["user_agent"] != "Agent/9"


@pytest.mark.usefixtures("fast_clock")
async def test_the_watchdog_cancels_a_download_over_the_limit_at_its_interval(
    monkeypatch: pytest.MonkeyPatch, temp_dir: Path
) -> None:
    # given
    assert settings.DOWNLOAD_WATCHDOG_INTERVAL_SECONDS == 0.5
    download = FakeDownload(finishes=False)
    harness = Harness(monkeypatch, download)
    polls: list[float] = []
    loop = asyncio.get_running_loop()

    def measured(folder: Path, foreign: frozenset[str]) -> int:
        polls.append(loop.time())
        download.grow(512 * len(polls))
        return _own_bytes(folder, foreign)

    monkeypatch.setattr(browser_download, "_own_bytes", measured)
    started = loop.time()

    # when
    with pytest.raises(DocumentTooLargeError):
        await fetch_through_browser(_URL, None, 1024, _deadline())

    # then
    assert len(polls) == 3
    gaps = [later - earlier for earlier, later in zip([started, *polls], polls, strict=False)]
    assert all(gap >= settings.DOWNLOAD_WATCHDOG_INTERVAL_SECONDS for gap in gaps)
    assert (download.cancelled, download.deleted, harness.context.closed) == (True, True, True)
    assert _parts(temp_dir) == []


@pytest.mark.usefixtures("fast_clock")
async def test_the_watchdog_cancels_a_download_at_its_deadline(
    monkeypatch: pytest.MonkeyPatch, temp_dir: Path
) -> None:
    # given
    download = FakeDownload(finishes=False)
    Harness(monkeypatch, download)
    download.grow(10)

    # when
    with pytest.raises(TimeoutError):
        await fetch_through_browser(_URL, None, settings.DOWNLOAD_MAX_BYTES, _deadline(3))

    # then
    assert download.cancelled is True
    assert _parts(temp_dir) == []


async def test_a_refused_main_frame_navigation_ends_in_unsafe_uri(monkeypatch: pytest.MonkeyPatch) -> None:
    # given
    harness = Harness(monkeypatch, None)
    harness.refuse_after_goto = True
    harness.goto_error = PlaywrightError("net::ERR_BLOCKED_BY_CLIENT")

    # when / then
    with pytest.raises(UnsafeUriError):
        await fetch_through_browser(_URL, None, settings.DOWNLOAD_MAX_BYTES, _deadline())
    assert harness.context.closed is True


async def test_a_refusal_after_a_finished_navigation_ends_in_unsafe_uri(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # given
    harness = Harness(monkeypatch, None)
    harness.refuse_after_goto = True
    harness.goto_error = None

    # when / then
    with pytest.raises(UnsafeUriError):
        await fetch_through_browser(_URL, None, settings.DOWNLOAD_MAX_BYTES, _deadline())


async def test_a_page_that_starts_no_download_answers_download_failed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # given
    harness = Harness(monkeypatch, None)
    harness.goto_error = None

    # when / then
    with pytest.raises(DownloadFailedError, match="started no download"):
        await fetch_through_browser(_URL, None, settings.DOWNLOAD_MAX_BYTES, _deadline())
    assert harness.page.wait_ms == [settings.EXTRACT_TIMEOUT * 1000]


async def test_a_navigation_error_answers_download_failed(monkeypatch: pytest.MonkeyPatch) -> None:
    # given
    harness = Harness(monkeypatch, None)
    harness.goto_error = PlaywrightError("net::ERR_NAME_NOT_RESOLVED")

    # when / then
    with pytest.raises(DownloadFailedError, match="could not open"):
        await fetch_through_browser(_URL, None, settings.DOWNLOAD_MAX_BYTES, _deadline())


async def test_a_spent_deadline_still_waits_a_moment_for_the_download(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # given
    harness = Harness(monkeypatch, FakeDownload())

    # when
    fetched = await fetch_through_browser(_URL, None, settings.DOWNLOAD_MAX_BYTES, _deadline(-1))

    # then
    fetched.path.unlink()
    assert harness.page.wait_ms == [1.0]


async def test_a_download_that_does_not_finish_answers_download_failed(
    monkeypatch: pytest.MonkeyPatch, temp_dir: Path
) -> None:
    # given
    Harness(monkeypatch, FakeDownload(failure="canceled"))

    # when / then
    with pytest.raises(DownloadFailedError, match="did not finish"):
        await fetch_through_browser(_URL, None, settings.DOWNLOAD_MAX_BYTES, _deadline())
    assert _parts(temp_dir) == []


async def test_a_file_that_finished_over_the_limit_is_refused_and_removed(
    monkeypatch: pytest.MonkeyPatch, temp_dir: Path
) -> None:
    # given
    Harness(monkeypatch, FakeDownload())

    # when / then
    with pytest.raises(DocumentTooLargeError):
        await fetch_through_browser(_URL, None, len(_BODY) - 1, _deadline())
    assert _parts(temp_dir) == []


async def test_a_failed_copy_leaves_no_partial_file(monkeypatch: pytest.MonkeyPatch, temp_dir: Path) -> None:
    # given
    download = FakeDownload()
    download.save_error = OSError("disk full")
    Harness(monkeypatch, download)

    # when / then
    with pytest.raises(OSError, match="disk full"):
        await fetch_through_browser(_URL, None, settings.DOWNLOAD_MAX_BYTES, _deadline())
    assert _parts(temp_dir) == []
    assert download.cancelled is True


def test_a_missing_folder_holds_no_bytes(tmp_path: Path) -> None:
    # when / then
    assert _own_bytes(tmp_path / "missing", frozenset()) == 0


def test_a_file_that_vanishes_while_it_is_measured_counts_no_bytes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given
    (tmp_path / "gone").write_bytes(b"x" * 10)
    real_stat = Path.stat

    def vanished(path: Path, **options: Any) -> Any:
        if path.name == "gone":
            raise FileNotFoundError(path)
        return real_stat(path, **options)

    monkeypatch.setattr(Path, "stat", vanished)

    # when / then
    assert _own_bytes(tmp_path, frozenset()) == 0


@pytest.mark.usefixtures("fast_clock")
async def test_a_foreign_file_in_the_folder_does_not_cancel_a_download(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # given
    foreign = browser_downloads_folder() / "left-by-someone-else"
    foreign.write_bytes(b"x" * (len(_BODY) * 4))
    download = FakeDownload()
    released = asyncio.Event()
    download.released = released
    Harness(monkeypatch, download)
    measured: list[int] = []

    def own_bytes(folder: Path, earlier: frozenset[str]) -> int:
        download.grow(len(_BODY) // 2)
        measured.append(_own_bytes(folder, earlier))
        if len(measured) == 2:
            released.set()
        return measured[-1]

    monkeypatch.setattr(browser_download, "_own_bytes", own_bytes)

    # when
    fetched = await fetch_through_browser(_URL, None, len(_BODY), _deadline())

    # then
    assert measured == [len(_BODY) // 2, len(_BODY) // 2]
    assert download.cancelled is False
    assert fetched.size_bytes == len(_BODY)
    fetched.path.unlink()
    assert foreign.exists()


@pytest.mark.usefixtures("fast_clock")
async def test_the_byte_limit_warning_names_the_address_digest(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # given
    download = FakeDownload(finishes=False)
    Harness(monkeypatch, download)

    def grown(folder: Path, earlier: frozenset[str]) -> int:
        download.grow(4096)
        return _own_bytes(folder, earlier)

    monkeypatch.setattr(browser_download, "_own_bytes", grown)

    # when
    with caplog.at_level(logging.WARNING), pytest.raises(DocumentTooLargeError):
        await fetch_through_browser(_URL, None, 1024, _deadline())

    # then
    assert f"url_digest={address_digest(_URL)} passed its byte limit" in caplog.text
    assert "token=t" not in caplog.text


async def test_the_finished_file_is_hashed_off_the_event_loop(monkeypatch: pytest.MonkeyPatch) -> None:
    # given
    Harness(monkeypatch, FakeDownload())
    threads: list[threading.Thread] = []
    real_hash = browser_download._hash_file

    def recorded(path: Path) -> tuple[int, str]:
        threads.append(threading.current_thread())
        return real_hash(path)

    monkeypatch.setattr(browser_download, "_hash_file", recorded)

    # when
    fetched = await fetch_through_browser(_URL, None, settings.DOWNLOAD_MAX_BYTES, _deadline())

    # then
    fetched.path.unlink()
    assert threads
    assert threads[0] is not threading.main_thread()


def test_the_download_starting_text_is_the_one_the_installed_playwright_raises() -> None:
    # given
    bundle = Path(playwright.__file__).parent / "driver" / "package" / "lib" / "coreBundle.js"
    raised = re.compile(
        r"\.isDownload\)\s*throw new NavigationAbortedError\([^,()]+,\s*\""
        + re.escape(DOWNLOAD_STARTING)
        + r'"\)'
    )

    # when
    source = bundle.read_text("utf-8")

    # then
    assert raised.search(source) is not None


def test_a_download_folder_not_created_yet_holds_no_foreign_file(tmp_path: Path) -> None:
    # when
    names = _entry_names(tmp_path / "not-created-yet")

    # then
    assert names == frozenset()


async def test_the_download_page_pauses_every_document_answer_at_its_headers_before_it_navigates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # given
    harness = Harness(monkeypatch, FakeDownload())

    # when
    fetched = await fetch_through_browser(_URL, None, settings.DOWNLOAD_MAX_BYTES, _deadline())

    # then
    fetched.path.unlink()
    assert harness.context.session_pages == [harness.page]
    assert harness.sent_before_goto == ["Page.getFrameTree", "Fetch.enable"]
    patterns = [{"urlPattern": "*", "resourceType": "Document", "requestStage": "Response"}]
    assert harness.session.calls("Fetch.enable") == [{"patterns": patterns}]


async def test_a_pdf_the_main_frame_answers_inline_is_saved_as_an_attachment_with_the_server_name(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # given
    harness = Harness(monkeypatch, FakeDownload())
    disposition = 'inline; filename="board datasheet.pdf"'
    other = {"name": "Content-Length", "value": str(len(_BODY))}
    harness.paused = [_paused([_PDF_TYPE, {"name": "Content-Disposition", "value": disposition}, other])]

    # when
    with caplog.at_level(logging.INFO):
        fetched = await fetch_through_browser(_URL, None, settings.DOWNLOAD_MAX_BYTES, _deadline())

    # then
    attachment = {
        "name": "Content-Disposition",
        "value": "attachment; filename*=UTF-8''board%20datasheet.pdf",
    }
    rewritten = {
        "requestId": _REQUEST_ID,
        "responseCode": 200,
        "responseHeaders": [_PDF_TYPE, other, attachment],
    }
    assert harness.session.calls("Fetch.continueResponse") == [rewritten]
    assert harness.session.calls("Fetch.continueRequest") == []
    assert fetched.headers == {"content-disposition": disposition}
    assert fetched.path.read_bytes() == _BODY
    assert f"url_digest={address_digest(_URL)} answered a file to show, saved as a download" in caplog.text
    assert "token=t" not in caplog.text
    fetched.path.unlink()


async def test_a_shown_file_without_a_content_disposition_is_named_after_its_address_and_hands_on_no_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # given
    harness = Harness(monkeypatch, FakeDownload())
    harness.paused = [_paused([{"name": "content-type", "value": "application/pdf; qs=0.9"}])]

    # when
    fetched = await fetch_through_browser(_URL, None, settings.DOWNLOAD_MAX_BYTES, _deadline())

    # then
    headers = harness.session.calls("Fetch.continueResponse")[0]["responseHeaders"]
    assert headers[-1] == {"name": "Content-Disposition", "value": "attachment; filename*=UTF-8''canary.pdf"}
    assert fetched.headers == {}
    fetched.path.unlink()


async def test_the_rewritten_name_of_a_hostile_server_name_is_cleaned_and_percent_encoded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # given
    harness = Harness(monkeypatch, FakeDownload())
    hostile = "inline; filename*=UTF-8''..%2F..%2Fboard%0D%0ASet-Cookie%3A%20a%3Db%22%3B%20x=1.pdf"
    harness.paused = [_paused([_PDF_TYPE, {"name": "Content-Disposition", "value": hostile}])]

    # when
    fetched = await fetch_through_browser(_URL, None, settings.DOWNLOAD_MAX_BYTES, _deadline())

    # then
    headers = harness.session.calls("Fetch.continueResponse")[0]["responseHeaders"]
    value = headers[-1]["value"]
    assert value == "attachment; filename*=UTF-8''boardSet-Cookie%20a%3Db%3B%20x%3D1.pdf"
    assert re.fullmatch(r"attachment; filename\*=UTF-8''[A-Za-z0-9%._~-]+", value) is not None
    assert [entry["name"] for entry in headers].count("Content-Disposition") == 1
    fetched.path.unlink()


@pytest.mark.parametrize(
    "event",
    [
        pytest.param(
            _paused([{"name": "Content-Type", "value": "text/html; charset=utf-8"}]), id="html-page"
        ),
        pytest.param(_paused([{"name": "Content-Type", "value": "application/xhtml+xml"}]), id="xhtml-page"),
        pytest.param(_paused([_PDF_TYPE], status=403), id="refused-pdf"),
        pytest.param(_paused([{"name": "Location", "value": "/files/next.pdf"}], status=302), id="redirect"),
        pytest.param(_paused([_PDF_TYPE], frame="child-frame-7"), id="pdf-in-a-child-frame"),
        pytest.param(_paused([], status=None), id="failed-answer"),
        pytest.param(
            _paused([_PDF_TYPE, {"name": "Content-Disposition", "value": ' Attachment ; filename="b.pdf"'}]),
            id="already-an-attachment",
        ),
    ],
)
async def test_an_answer_that_is_no_shown_file_of_the_main_frame_goes_on_unchanged(
    monkeypatch: pytest.MonkeyPatch, event: dict[str, Any]
) -> None:
    # given
    download = FakeDownload()
    harness = Harness(monkeypatch, download)
    harness.paused = [event]

    # when
    fetched = await fetch_through_browser(_URL, None, settings.DOWNLOAD_MAX_BYTES, _deadline())

    # then
    assert harness.session.calls("Fetch.continueRequest") == [{"requestId": _REQUEST_ID}]
    assert harness.session.calls("Fetch.continueResponse") == []
    assert harness.session.calls("Fetch.failRequest") == []
    assert fetched.headers == {"content-disposition": "attachment; filename*=UTF-8''canary%20datasheet.pdf"}
    fetched.path.unlink()


@pytest.mark.parametrize(
    "entry",
    [
        pytest.param({"name": "Bad Name", "value": "x"}, id="name-with-a-space"),
        pytest.param(
            {"name": "X-Note", "value": "a\r\nSet-Cookie: sid=secret"}, id="value-with-a-line-break"
        ),
        pytest.param({"name": "X-Note", "value": "a\x00b"}, id="value-with-a-null-byte"),
        pytest.param({"name": "X-Note", "value": "a\x7fb"}, id="value-with-a-delete"),
    ],
)
async def test_a_shown_file_with_a_header_that_is_no_http_field_is_failed_and_answers_not_opened(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, entry: dict[str, str]
) -> None:
    # given
    harness = Harness(monkeypatch, None)
    harness.paused = [_paused([_PDF_TYPE, entry])]
    harness.goto_error = PlaywrightError(f"Page.goto: net::ERR_FAILED at {_URL}")

    # when
    with (
        caplog.at_level(logging.WARNING),
        pytest.raises(DownloadFailedError, match="could not open the address") as failed,
    ):
        await fetch_through_browser(_URL, None, settings.DOWNLOAD_MAX_BYTES, _deadline())

    # then
    assert harness.session.calls("Fetch.failRequest") == [{"requestId": _REQUEST_ID, "errorReason": "Failed"}]
    assert harness.session.calls("Fetch.continueResponse") == []
    assert (failed.value.__cause__, failed.value.__context__) == (None, None)
    assert f"url_digest={address_digest(_URL)} holds a header that is no HTTP field, failed" in caplog.text
    assert "token=t" not in caplog.text
    assert "secret" not in caplog.text
    assert harness.context.closed is True


@pytest.mark.parametrize(
    ("event", "refused"),
    [
        pytest.param(_paused([_PDF_TYPE]), {"Fetch.continueResponse"}, id="rewrite-refused"),
        pytest.param(_paused([], status=302), {"Fetch.continueRequest"}, id="continue-refused"),
        pytest.param(
            _paused([_PDF_TYPE]),
            {"Fetch.continueResponse", "Fetch.failRequest"},
            id="rewrite-and-fail-refused",
        ),
    ],
)
async def test_an_answer_the_browser_does_not_let_go_on_is_failed_and_logged_without_its_query(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    event: dict[str, Any],
    refused: set[str],
) -> None:
    # given
    harness = Harness(monkeypatch, None)
    harness.session.refused_methods = refused
    harness.paused = [event]
    harness.goto_error = PlaywrightError(f"Page.goto: net::ERR_FAILED at {_URL}")

    # when
    with caplog.at_level(logging.WARNING), pytest.raises(DownloadFailedError, match="could not open"):
        await fetch_through_browser(_URL, None, settings.DOWNLOAD_MAX_BYTES, _deadline())

    # then
    assert harness.session.calls("Fetch.failRequest") == [{"requestId": _REQUEST_ID, "errorReason": "Failed"}]
    assert f"url_digest={address_digest(_URL)} could not go on in the browser: Error" in caplog.text
    assert "token=t" not in caplog.text


async def test_an_answer_still_pending_when_the_step_ends_is_cancelled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # given
    harness = Harness(monkeypatch, FakeDownload())
    harness.session.held_methods = {"Fetch.continueRequest"}
    harness.paused = [_paused([], status=302)]

    # when
    fetched = await fetch_through_browser(_URL, None, settings.DOWNLOAD_MAX_BYTES, _deadline())

    # then
    fetched.path.unlink()
    assert harness.session.cancelled_methods == ["Fetch.continueRequest"]
    assert harness.context.closed is True


@pytest.mark.parametrize(
    ("goto_error", "refused", "raised"),
    [
        pytest.param(
            PlaywrightError(f"net::ERR_NAME_NOT_RESOLVED at {_URL}"),
            False,
            DownloadFailedError,
            id="not-opened",
        ),
        pytest.param(None, False, DownloadFailedError, id="no-download"),
        pytest.param(
            PlaywrightError(f"net::ERR_BLOCKED_BY_CLIENT at {_URL}"), True, UnsafeUriError, id="refused"
        ),
    ],
)
async def test_a_failed_or_refused_start_raises_without_the_browser_error_attached(
    monkeypatch: pytest.MonkeyPatch,
    goto_error: BaseException | None,
    refused: bool,
    raised: type[Exception],
) -> None:
    # given
    harness = Harness(monkeypatch, None)
    harness.goto_error = goto_error
    harness.refuse_after_goto = refused

    # when
    with pytest.raises(raised) as failed:
        await fetch_through_browser(_URL, None, settings.DOWNLOAD_MAX_BYTES, _deadline())

    # then
    assert (failed.value.__cause__, failed.value.__context__) == (None, None)
    assert "token=t" not in str(failed.value)


@pytest.mark.parametrize(
    "headers",
    [
        pytest.param([], id="no-content-type"),
        pytest.param([{"name": "Content-Type", "value": ""}], id="empty-content-type"),
    ],
)
async def test_a_main_frame_answer_without_a_media_type_is_saved_as_an_attachment(
    monkeypatch: pytest.MonkeyPatch, headers: list[dict[str, str]]
) -> None:
    # given
    harness = Harness(monkeypatch, FakeDownload())
    harness.paused = [_paused(headers)]

    # when
    fetched = await fetch_through_browser(_URL, None, settings.DOWNLOAD_MAX_BYTES, _deadline())

    # then
    attachment = {"name": "Content-Disposition", "value": "attachment; filename*=UTF-8''canary.pdf"}
    rewritten = {"requestId": _REQUEST_ID, "responseCode": 200, "responseHeaders": [*headers, attachment]}
    assert harness.session.calls("Fetch.continueResponse") == [rewritten]
    assert harness.session.calls("Fetch.continueRequest") == []
    assert fetched.headers == {}
    fetched.path.unlink()


@pytest.mark.parametrize(
    "dispositions",
    [
        pytest.param(['inline; filename="a.pdf"', 'attachment; filename="b.pdf"'], id="inline-first"),
        pytest.param(['attachment; filename="b.pdf"', 'inline; filename="a.pdf"'], id="attachment-first"),
    ],
)
async def test_a_file_answer_with_two_differing_content_dispositions_is_failed_in_either_order(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, dispositions: list[str]
) -> None:
    # given
    harness = Harness(monkeypatch, None)
    entries = [{"name": "Content-Disposition", "value": value} for value in dispositions]
    harness.paused = [_paused([_PDF_TYPE, *entries])]
    harness.goto_error = PlaywrightError(f"Page.goto: net::ERR_FAILED at {_URL}")

    # when
    with caplog.at_level(logging.WARNING), pytest.raises(DownloadFailedError, match="could not open"):
        await fetch_through_browser(_URL, None, settings.DOWNLOAD_MAX_BYTES, _deadline())

    # then
    assert harness.session.calls("Fetch.failRequest") == [{"requestId": _REQUEST_ID, "errorReason": "Failed"}]
    assert harness.session.calls("Fetch.continueResponse") == []
    assert harness.session.calls("Fetch.continueRequest") == []
    assert f"url_digest={address_digest(_URL)} holds Content-Disposition headers that differ, failed" in (
        caplog.text
    )
    assert "token=t" not in caplog.text


async def test_a_file_answer_with_two_equal_content_dispositions_is_saved_under_their_one_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # given
    harness = Harness(monkeypatch, FakeDownload())
    disposition = 'inline; filename="board.pdf"'
    entry = {"name": "Content-Disposition", "value": disposition}
    harness.paused = [_paused([_PDF_TYPE, entry, entry])]

    # when
    fetched = await fetch_through_browser(_URL, None, settings.DOWNLOAD_MAX_BYTES, _deadline())

    # then
    attachment = {"name": "Content-Disposition", "value": "attachment; filename*=UTF-8''board.pdf"}
    rewritten = {"requestId": _REQUEST_ID, "responseCode": 200, "responseHeaders": [_PDF_TYPE, attachment]}
    assert harness.session.calls("Fetch.continueResponse") == [rewritten]
    assert fetched.headers == {"content-disposition": disposition}
    fetched.path.unlink()


def _break_the_name(monkeypatch: pytest.MonkeyPatch, session: FakeCDPSession) -> None:
    monkeypatch.setattr(browser_download, "server_name", _raise_leaked_value_error)


def _break_the_rewrite(monkeypatch: pytest.MonkeyPatch, session: FakeCDPSession) -> None:
    session.broken_methods = {"Fetch.continueResponse": RuntimeError("leaked secret")}


def _raise_leaked_value_error(*_args: object) -> str:
    raise ValueError("leaked secret")


@pytest.mark.parametrize(
    ("breaks", "error_type"),
    [
        pytest.param(_break_the_name, "ValueError", id="error-before-the-send"),
        pytest.param(_break_the_rewrite, "RuntimeError", id="error-in-the-send"),
    ],
)
async def test_an_unexpected_error_of_an_answer_fails_it_and_logs_only_the_error_type(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    breaks: Callable[[pytest.MonkeyPatch, FakeCDPSession], None],
    error_type: str,
) -> None:
    # given
    harness = Harness(monkeypatch, None)
    breaks(monkeypatch, harness.session)
    harness.paused = [_paused([_PDF_TYPE])]
    harness.goto_error = PlaywrightError(f"Page.goto: net::ERR_FAILED at {_URL}")

    # when
    with caplog.at_level(logging.WARNING), pytest.raises(DownloadFailedError, match="could not open"):
        await fetch_through_browser(_URL, None, settings.DOWNLOAD_MAX_BYTES, _deadline())
    gc.collect()

    # then
    assert harness.session.calls("Fetch.failRequest") == [{"requestId": _REQUEST_ID, "errorReason": "Failed"}]
    assert f"url_digest={address_digest(_URL)} could not go on in the browser: {error_type}" in caplog.text
    assert "leaked secret" not in caplog.text
    assert "token=t" not in caplog.text
    assert "never retrieved" not in caplog.text


def _refuse_the_session(context: FakeContext) -> None:
    context.session_error = PlaywrightError(f"Target page, context or browser has been closed {_URL}")


def _refuse_the_frame_tree(context: FakeContext) -> None:
    context.session.refused_methods = {"Page.getFrameTree"}


def _refuse_the_pause(context: FakeContext) -> None:
    context.session.refused_methods = {"Fetch.enable"}


@pytest.mark.parametrize(
    "refuses",
    [
        pytest.param(_refuse_the_session, id="new-cdp-session"),
        pytest.param(_refuse_the_frame_tree, id="page-get-frame-tree"),
        pytest.param(_refuse_the_pause, id="fetch-enable"),
    ],
)
async def test_a_page_the_browser_cannot_prepare_answers_download_failed_without_the_browser_error(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    refuses: Callable[[FakeContext], None],
) -> None:
    # given
    harness = Harness(monkeypatch, FakeDownload())
    refuses(harness.context)

    # when
    with (
        caplog.at_level(logging.WARNING),
        pytest.raises(DownloadFailedError, match="could not prepare the page") as failed,
    ):
        await fetch_through_browser(_URL, None, settings.DOWNLOAD_MAX_BYTES, _deadline())

    # then
    assert (failed.value.__cause__, failed.value.__context__) == (None, None)
    assert "token=t" not in str(failed.value)
    assert harness.gotos == []
    assert harness.context.closed is True
    assert f"url_digest={address_digest(_URL)} could not be prepared for the download: Error" in caplog.text
    assert "token=t" not in caplog.text


async def test_the_step_end_removes_the_pause_listener_and_detaches_before_it_cancels_pending_answers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # given
    harness = Harness(monkeypatch, FakeDownload())
    harness.session.held_methods = {"Fetch.continueRequest"}
    harness.session.detach_error = PlaywrightError("Target closed")
    harness.paused = [_paused([], status=302)]

    # when
    fetched = await fetch_through_browser(_URL, None, settings.DOWNLOAD_MAX_BYTES, _deadline())

    # then
    fetched.path.unlink()
    assert harness.session.timeline == [
        "removed Fetch.requestPaused",
        "detached",
        "cancelled Fetch.continueRequest",
    ]
    assert "Fetch.requestPaused" not in harness.session.handlers

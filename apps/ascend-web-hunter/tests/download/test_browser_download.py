import asyncio
import hashlib
import logging
import re
import shutil
import threading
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

    async def new_page(self) -> FakePage:
        return self.page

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
        monkeypatch.setattr(browser_pool, "get_browser", AsyncMock(return_value=self.browser))
        monkeypatch.setattr(browser_download, "install_browser_guard", AsyncMock(return_value=self.refused))
        monkeypatch.setattr(browser_download, "guarded_goto", self._goto)

    async def _goto(self, _page: FakePage, url: str, **_options: Any) -> None:
        self.gotos.append(url)
        if self.refuse_after_goto:
            self.refused.append("https://internal.example.test/")
        if self.goto_error is not None:
            raise self.goto_error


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

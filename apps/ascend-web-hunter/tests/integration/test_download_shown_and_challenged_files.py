"""Downloads of a PDF the browser shows, a PDF sent as an attachment and a PDF behind a robot check.

A local test server answers these addresses. `/inline.pdf` sends the PDF with
`Content-Disposition: inline`, which Chromium would show in its built-in viewer, so the download
step rewrites that answer into an attachment and Chromium saves it. `/large.pdf` redirects to
`/large-inline.pdf`, which sends a PDF of about 30 MB built when the tests start, inline as well,
larger than the 10 to 25 MB the inspector cache of Chromium keeps of an answer. `/untyped.pdf`
sends the small PDF inline with no `Content-Type`, which Chromium sniffs and shows as well.
`/attachment.pdf` sends the small PDF as an attachment. `/guarded.pdf` plays a Cloudflare robot
check: any User-Agent holding `Chrome` or `Mozilla` gets a 403 with the header
`cf-mitigated: challenge`, any other User-Agent gets the PDF. The browser tests reach the server
through the `localhost` name and the direct fetch through `127.0.0.1`, both allow-listed for these
tests only.

The inline cases run Chromium headed, as production does, because only a headed Chromium shows a
PDF instead of saving it. They start an Xvfb screen of their own through the `x_screens` fixture of
`conftest.py`, which `test_automatic_browser_display.py` uses too, point `DISPLAY` at it and drop
`XAUTHORITY` and `DBUS_SESSION_BUS_ADDRESS`, so the browser never reaches the desktop of the
computer it runs on. They need `Xvfb` on PATH and are skipped without it. The two other cases run
headless.

Not part of the unit gate: excluded through `--ignore=tests/integration` in `pyproject.toml`, run
alone as `python -m pytest tests/integration/test_download_shown_and_challenged_files.py -q --no-cov`.
"""

import asyncio
import hashlib
import shutil
import threading
from collections.abc import AsyncIterator, Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.metadata import version as package_version
from pathlib import Path
from typing import TYPE_CHECKING, Final
from unittest.mock import AsyncMock

import pytest
import redis.asyncio as redis

from src.config.config import settings
from src.download.browser_download import fetch_through_browser
from src.download.download_store import DownloadStore
from src.download.downloader import Downloader
from src.download.models import DownloadRequest, server_name
from src.download.temp_files import browser_downloads_folder, download_folder
from src.reader.browser_guard import browser_tunnel
from src.reader.web_reader import WebReader
from src.runtime.browser_pool import BrowserPool, browser_pool
from tests.download.conftest import FIXTURE_FILES, MemoryObjectStore

if TYPE_CHECKING:
    from tests.integration.conftest import XScreens

pytestmark = [
    pytest.mark.filterwarnings("ignore:Implicitly cleaning up:ResourceWarning"),
    pytest.mark.usefixtures("downloads_on"),
]

_PDF: Final[bytes] = (FIXTURE_FILES / "canary.pdf").read_bytes()
_INLINE_NAME: Final[str] = "inline-board.pdf"
_INLINE_DISPOSITION: Final[str] = f'inline; filename="{_INLINE_NAME}"'
_UNTYPED_NAME: Final[str] = "untyped-board.pdf"
_UNTYPED_DISPOSITION: Final[str] = f'inline; filename="{_UNTYPED_NAME}"'
_PDF_TYPE: Final[str] = "application/pdf"
_ATTACHMENT_NAME: Final[str] = "board.pdf"
_LARGE_NAME: Final[str] = "large-board.pdf"
_LARGE_PDF_BYTES: Final[int] = 30 * 1024 * 1024
_BROWSER_AGENT_MARKERS: Final[tuple[str, ...]] = ("Chrome", "Mozilla")
_SERVICE_AGENT: Final[str] = f"ascend-web-hunter/{package_version('ascend-web-hunter')}"
_STEP_SECONDS: Final[float] = 60.0
_TENANT: Final[str] = "default"


class _FileServer(ThreadingHTTPServer):
    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), _FileHandler)
        self.agents: list[str] = []
        self.large_pdf = b""


class _FileHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        server = self.server
        assert isinstance(server, _FileServer)
        agent = self.headers.get("User-Agent", "")
        server.agents.append(agent)
        if self.path == "/inline.pdf":
            self._send_pdf(_INLINE_DISPOSITION)
        elif self.path == "/large.pdf":
            self._send_redirect("/large-inline.pdf")
        elif self.path == "/large-inline.pdf":
            self._send_pdf(f'inline; filename="{_LARGE_NAME}"', server.large_pdf)
        elif self.path == "/untyped.pdf":
            self._send_pdf(_UNTYPED_DISPOSITION, content_type=None)
        elif self.path == "/attachment.pdf":
            self._send_pdf(f'attachment; filename="{_ATTACHMENT_NAME}"')
        elif self.path == "/guarded.pdf" and any(marker in agent for marker in _BROWSER_AGENT_MARKERS):
            self._send_challenge()
        elif self.path == "/guarded.pdf":
            self._send_pdf(None)
        else:
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()

    def _send_pdf(
        self, disposition: str | None, body: bytes = _PDF, content_type: str | None = _PDF_TYPE
    ) -> None:
        self.send_response(200)
        if content_type is not None:
            self.send_header("Content-Type", content_type)
        if disposition is not None:
            self.send_header("Content-Disposition", disposition)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_redirect(self, location: str) -> None:
        self.send_response(302)
        self.send_header("Location", location)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _send_challenge(self) -> None:
        page = b"<!doctype html><html><head><title>Just a moment...</title></head><body></body></html>"
        self.send_response(403)
        self.send_header("Content-Type", "text/html")
        self.send_header("cf-mitigated", "challenge")
        self.send_header("Content-Length", str(len(page)))
        self.end_headers()
        self.wfile.write(page)

    def log_message(self, *_args: object) -> None:
        return


@pytest.fixture(scope="module")
def file_server() -> Iterator[_FileServer]:
    server = _FileServer()
    server.large_pdf = _PDF + b"%" + b"x" * (_LARGE_PDF_BYTES - len(_PDF) - 2) + b"\n"
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server
    server.shutdown()
    server.server_close()


@pytest.fixture
async def downloads_on(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(settings, "ALLOWED_PRIVATE_HOSTS", ("localhost", "127.0.0.1"))
    monkeypatch.setattr(settings, "ASCEND_MODULES", ("web-download",))
    monkeypatch.setattr(settings, "DOWNLOAD_TEMP_DIR", str(tmp_path))
    browser_downloads_folder().mkdir(parents=True)
    download_folder().mkdir(parents=True, exist_ok=True)
    await browser_tunnel.stop()
    await browser_tunnel.start()


@pytest.fixture(scope="module")
def headed_screen(x_screens: "XScreens") -> str:
    return x_screens.start_screen()


@pytest.fixture
async def headed_chromium(monkeypatch: pytest.MonkeyPatch, headed_screen: str) -> AsyncIterator[None]:
    try:
        monkeypatch.setenv("DISPLAY", headed_screen)
        monkeypatch.delenv("XAUTHORITY", raising=False)
        monkeypatch.delenv("DBUS_SESSION_BUS_ADDRESS", raising=False)
        monkeypatch.setattr(settings, "PLAYWRIGHT_HEADLESS", False)
        yield
    finally:
        await BrowserPool.stop(browser_pool)


def _address(server: _FileServer, host: str, path: str) -> str:
    return f"http://{host}:{server.server_address[1]}{path}"


def _deadline() -> float:
    return asyncio.get_running_loop().time() + _STEP_SECONDS


@pytest.mark.skipif(shutil.which("Xvfb") is None, reason="needs Xvfb on PATH")
@pytest.mark.usefixtures("headed_chromium")
async def test_a_pdf_a_headed_browser_shows_inline_is_downloaded_from_its_answer(
    file_server: _FileServer,
) -> None:
    # given
    url = _address(file_server, "localhost", "/inline.pdf")

    # when
    fetched = await fetch_through_browser(url, None, settings.DOWNLOAD_MAX_BYTES, _deadline())

    # then
    assert settings.PLAYWRIGHT_HEADLESS is False
    assert fetched.path.read_bytes() == _PDF
    assert fetched.headers == {"content-disposition": _INLINE_DISPOSITION}
    name = server_name(fetched.headers, fetched.final_url, settings.DOWNLOAD_FILE_NAME_MAX_LENGTH)
    assert name == _INLINE_NAME
    fetched.path.unlink()


@pytest.mark.skipif(shutil.which("Xvfb") is None, reason="needs Xvfb on PATH")
@pytest.mark.usefixtures("headed_chromium")
async def test_a_30_mb_pdf_a_headed_browser_shows_inline_after_a_redirect_is_stored_whole(
    file_server: _FileServer,
) -> None:
    # given
    url = _address(file_server, "localhost", "/large.pdf")
    large = file_server.large_pdf

    # when
    fetched = await fetch_through_browser(url, None, settings.DOWNLOAD_MAX_BYTES, _deadline())

    # then
    assert len(large) == _LARGE_PDF_BYTES
    assert (fetched.size_bytes, fetched.sha256) == (len(large), hashlib.sha256(large).hexdigest())
    assert fetched.path.read_bytes() == large
    assert fetched.final_url == _address(file_server, "localhost", "/large-inline.pdf")
    name = server_name(fetched.headers, fetched.final_url, settings.DOWNLOAD_FILE_NAME_MAX_LENGTH)
    assert name == _LARGE_NAME
    fetched.path.unlink()


@pytest.mark.skipif(shutil.which("Xvfb") is None, reason="needs Xvfb on PATH")
@pytest.mark.usefixtures("headed_chromium")
async def test_a_pdf_a_headed_browser_shows_inline_without_a_content_type_is_stored_whole(
    file_server: _FileServer,
) -> None:
    # given
    url = _address(file_server, "localhost", "/untyped.pdf")

    # when
    fetched = await fetch_through_browser(url, None, settings.DOWNLOAD_MAX_BYTES, _deadline())

    # then
    assert (fetched.size_bytes, fetched.sha256) == (len(_PDF), hashlib.sha256(_PDF).hexdigest())
    assert fetched.path.read_bytes() == _PDF
    assert fetched.headers == {"content-disposition": _UNTYPED_DISPOSITION}
    name = server_name(fetched.headers, fetched.final_url, settings.DOWNLOAD_FILE_NAME_MAX_LENGTH)
    assert name == _UNTYPED_NAME
    fetched.path.unlink()


async def test_a_pdf_sent_as_an_attachment_is_downloaded_by_the_browser(file_server: _FileServer) -> None:
    # given
    url = _address(file_server, "localhost", "/attachment.pdf")

    # when
    fetched = await fetch_through_browser(url, None, settings.DOWNLOAD_MAX_BYTES, _deadline())

    # then
    assert fetched.path.read_bytes() == _PDF
    assert fetched.headers == {"content-disposition": f"attachment; filename*=UTF-8''{_ATTACHMENT_NAME}"}
    fetched.path.unlink()


async def test_a_pdf_behind_a_robot_check_of_browser_agents_is_stored_from_the_honest_direct_fetch(
    file_server: _FileServer,
) -> None:
    # given
    objects = MemoryObjectStore()
    store = DownloadStore(
        objects, redis.Redis.from_url(settings.REDIS_URL.get_secret_value(), decode_responses=True)
    )
    no_browser_step = AsyncMock(side_effect=AssertionError("the browser download step was not expected"))
    downloader = Downloader(store, WebReader(), no_browser_step)
    url = _address(file_server, "127.0.0.1", "/guarded.pdf")
    file_server.agents.clear()

    # when
    outcome = await downloader.download(_TENANT, DownloadRequest(url=url))

    # then
    assert (outcome.meta.fetch_path, outcome.meta.family) == ("direct", "pdf")
    assert len(file_server.agents) == 2
    assert "Chrome" in file_server.agents[0]
    assert file_server.agents[1] == _SERVICE_AGENT
    key = (settings.DOWNLOAD_S3_BUCKET, f"tenant/{_TENANT}/downloads/{outcome.meta.sha256}/content")
    assert objects.objects[key].body == _PDF

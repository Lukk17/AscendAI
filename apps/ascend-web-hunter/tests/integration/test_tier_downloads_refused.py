"""A browser tier that navigates to an attachment saves nothing.

The `4-playwright_stealth` tier reads through the shared Chromium of the browser pool, which is
launched with the browser download folder while the module `web-download` is on. A local test
server answers an attachment, reached through the `localhost` name allow-listed for these tests
only. Playwright deletes the files of a context when the context closes, so the folder is looked
at just before each tier context closes, after the attachment had time to arrive. It must hold no
file, because every tier context refuses downloads. A bare Chromium context pins the navigation
error the download path recognises.
"""

import asyncio
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest
from playwright.async_api import Error as PlaywrightError

from src.api.exceptions import ExtractionFailedError
from src.download.browser_download import DOWNLOAD_STARTING
from src.download.temp_files import browser_downloads_folder
from src.reader.web_reader import WebReader
from src.runtime.browser_pool import browser_pool

pytestmark = pytest.mark.filterwarnings("ignore:Implicitly cleaning up:ResourceWarning")

_ATTACHMENT = b"%PDF-1.7\n" + b"x" * 4096 + b"\n%%EOF\n"
_ARRIVAL_WAIT_SECONDS = 1.0


class _AttachmentHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "application/pdf")
        self.send_header("Content-Disposition", 'attachment; filename="board.pdf"')
        self.send_header("Content-Length", str(len(_ATTACHMENT)))
        self.end_headers()
        self.wfile.write(_ATTACHMENT)

    def log_message(self, *_args: object) -> None:
        return


@pytest.fixture(scope="module")
def attachment_server() -> Iterator[str]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _AttachmentHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://localhost:{server.server_address[1]}/board.pdf"
    server.shutdown()
    server.server_close()


@pytest.fixture(autouse=True)
def downloads_on(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    monkeypatch.setattr("src.config.config.settings.ALLOWED_PRIVATE_HOSTS", ("localhost",))
    monkeypatch.setattr("src.config.config.settings.PLAYWRIGHT_HEADLESS", True)
    monkeypatch.setattr("src.config.config.settings.ASCEND_MODULES", ("web-download",))
    monkeypatch.setattr("src.config.config.settings.DOWNLOAD_TEMP_DIR", str(tmp_path))
    folder = browser_downloads_folder()
    folder.mkdir(parents=True)
    return folder


def _saved_files(folder: Path) -> list[Path]:
    return [entry for entry in folder.rglob("*") if entry.is_file()]


@pytest.mark.asyncio
async def test_the_playwright_tier_reading_an_attachment_saves_no_file(
    attachment_server: str, downloads_on: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given
    browser = await browser_pool.get_browser()
    opened = browser.new_context
    seen_before_close: list[list[Path]] = []

    async def watched_context(**options: Any) -> Any:
        context = await opened(**options)
        close = context.close

        async def close_after_looking(**close_options: Any) -> None:
            await asyncio.sleep(_ARRIVAL_WAIT_SECONDS)
            seen_before_close.append(_saved_files(downloads_on))
            await close(**close_options)

        monkeypatch.setattr(context, "close", close_after_looking)
        return context

    monkeypatch.setattr(browser, "new_context", watched_context)

    # when
    with pytest.raises(ExtractionFailedError):
        await WebReader().read(attachment_server, tier="4-playwright_stealth")

    # then
    assert seen_before_close
    assert seen_before_close == [[]] * len(seen_before_close)
    assert _saved_files(downloads_on) == []


@pytest.mark.asyncio
async def test_a_navigation_to_an_attachment_fails_with_the_download_starting_message(
    attachment_server: str, downloads_on: Path
) -> None:
    # given
    browser = await browser_pool.get_browser()
    context = await browser.new_context(accept_downloads=False, service_workers="block")

    # when
    try:
        page = await context.new_page()
        with pytest.raises(PlaywrightError) as navigation:
            await page.goto(attachment_server)
    finally:
        await context.close()

    # then
    assert DOWNLOAD_STARTING in navigation.value.message
    assert _saved_files(downloads_on) == []

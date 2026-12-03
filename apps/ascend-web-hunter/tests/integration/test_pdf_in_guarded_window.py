"""A PDF renders in a browser behind the guard, and the files the guard lets through for it open nothing else.

The browser is launched the way a NoVNC window launches it, only headless, from Patchright, which the
window uses, and from Playwright, which the automatic tiers use. A local test server is reached through
the `localhost` name, allow-listed for these tests only. The PDF is one page painted in one colour, so
the middle pixel of a screenshot tells whether the built-in viewer drew it.

A PDF link that covers the whole page is clicked to prove that the running viewer opens an allowed
address and none of the refused ones. A hostile page asks for local files, browser pages, another
extension and the files of the viewer in every way a page can.

The last test reads the PDF at an address without a `.pdf` suffix, with a stub of docling-serve. The page
of the PDF holds no text, so a read that succeeds while the route is off could only answer the menu of the
PDF viewer.

Not part of the unit gate: excluded through `--ignore=tests/integration` in
`pyproject.toml`, run alone as `python -m pytest tests/integration -q --no-cov`.
"""

import asyncio
import base64
import json
import threading
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Final
from unittest.mock import AsyncMock

import httpx
import patchright.async_api
import playwright.async_api
import pytest
import pytest_asyncio

from src.reader.browser_guard import BrowserFamily, guarded_goto, install_browser_guard
from src.reader.strategies.novnc_strategy import _launch_window_browser
from src.reader.strategies.patchright_strategy import PatchrightStrategy
from src.reader.web_reader import WebReader
from src.runtime.browser_pool import browser_pool
from src.validator.url_validator import url_validator
from tests.integration.test_novnc_window_address_block import _HeadlessChromium, _window

pytestmark = pytest.mark.filterwarnings("ignore:Implicitly cleaning up:ResourceWarning")

_DRIVERS: Final[dict[str, Any]] = {
    "patchright": patchright.async_api.async_playwright,
    "playwright": playwright.async_api.async_playwright,
}
_VIEWER: Final[str] = "chrome-extension://mhjfbmdgcfjbbpaeojofohoefgiehjai"
_OTHER_EXTENSION: Final[str] = "chrome-extension://nkeimhogjdpnpccoofpliimaahmaaome/background.html"
_LOCAL_FILE: Final[str] = "file:///etc/hostname"
_BROWSER_PAGE: Final[str] = "chrome://version/"
_HOSTILE_TARGETS: Final[tuple[str, ...]] = (
    _LOCAL_FILE,
    _BROWSER_PAGE,
    _OTHER_EXTENSION,
    "chrome://resources/js/assert.js",
    f"{_VIEWER}/index.html",
    f"{_VIEWER}/index.html?{_LOCAL_FILE}",
    f"{_VIEWER}/main.js",
    f"{_VIEWER}/pdf_embedder.css",
)
_PAGE_COLOUR: Final[list[int]] = [255, 0, 0]
_RENDER_SECONDS: Final[float] = 20.0
_POLL_SECONDS: Final[float] = 0.25
_REFUSAL_SETTLE_SECONDS: Final[float] = 2.0
_MIDDLE_PIXEL: Final[str] = """async source => {
    const image = new Image();
    image.src = source;
    await image.decode();
    const canvas = document.createElement('canvas');
    canvas.width = image.width;
    canvas.height = image.height;
    const drawing = canvas.getContext('2d');
    drawing.drawImage(image, 0, 0);
    return [...drawing.getImageData(image.width / 2, image.height / 2, 1, 1).data].slice(0, 3);
}"""
_HOSTILE_SCRIPT: Final[str] = """
    const read = [];
    const asked = [];
    for (const target of TARGETS) {
        asked.push(fetch(target).then(answer => answer.text()).then(text => read.push(target), () => {}));
        for (const [tag, source] of [['script', 'src'], ['img', 'src']]) {
            const element = document.createElement(tag);
            asked.push(new Promise(done => {
                element.onload = () => { read.push(tag + ' ' + target); done(); };
                element.onerror = done;
            }));
            element[source] = target;
            document.body.append(element);
        }
        const frame = document.createElement('iframe');
        frame.src = target;
        document.body.append(frame);
    }
    Promise.all(asked).then(() => { document.getElementById('read').textContent = JSON.stringify(read); });
"""


def _pdf(link: str = "") -> bytes:
    paint = b"1 0 0 rg 0 0 612 792 re f"
    annotation = (
        f"/Annots [<< /Type /Annot /Subtype /Link /Rect [0 0 612 792] /A << /S /URI /URI ({link}) >> >>]"
        if link
        else ""
    )
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R {annotation} >>".encode(),
        b"<< /Length %d >>\nstream\n%s\nendstream" % (len(paint), paint),
    ]
    document = b"%PDF-1.4\n"
    for number, body in enumerate(objects, start=1):
        document += b"%d 0 obj\n%s\nendobj\n" % (number, body)

    return document + b"trailer << /Size 5 /Root 1 0 R >>\n%%EOF\n"


@dataclass
class _Site:
    port: int = 0
    link: str = ""
    paths: list[str] = field(default_factory=list)

    def url(self, path: str, host: str = "localhost") -> str:
        return f"http://{host}:{self.port}{path}"


def _handler(site: _Site) -> type[BaseHTTPRequestHandler]:
    class _Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args: object) -> None:
            return

        def do_GET(self) -> None:
            site.paths.append(self.path)
            content_type, body = "text/html", b"<p>page</p>"
            match self.path:
                case "/page.pdf" | "/paper":
                    content_type, body = "application/pdf", _pdf(site.link)
                case "/embedding":
                    body = b"<iframe src='/page.pdf' style='position:fixed;inset:0;width:100%;height:100%'>"
                case "/hostile":
                    script = _HOSTILE_SCRIPT.replace("TARGETS", json.dumps(_HOSTILE_TARGETS))
                    body = f"<body><p id='read'></p><script>{script}</script></body>".encode()
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    return _Handler


@pytest.fixture
def site(monkeypatch: pytest.MonkeyPatch) -> Iterator[_Site]:
    monkeypatch.setattr("src.config.config.settings.ALLOWED_PRIVATE_HOSTS", ("localhost",))
    served = _Site()
    server = ThreadingHTTPServer(("127.0.0.1", 0), _handler(served))
    served.port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield served
    server.shutdown()
    server.server_close()


@asynccontextmanager
async def _guarded_page(driver: str) -> AsyncIterator[Any]:
    async with _DRIVERS[driver]() as started:
        browser = await _launch_window_browser(_HeadlessChromium(started.chromium), _window())
        try:
            context = await browser.new_context(service_workers="block", accept_downloads=False)
            await install_browser_guard(context, url_validator, family=BrowserFamily.CHROMIUM)
            yield await context.new_page()
        finally:
            await browser.close()


async def _middle_pixel(page: Any) -> list[int]:
    picture = base64.b64encode(await page.screenshot()).decode()
    reader = await page.context.new_page()
    try:
        pixel: list[int] = await reader.evaluate(_MIDDLE_PIXEL, f"data:image/png;base64,{picture}")
    finally:
        await reader.close()

    return pixel


async def _rendered_pixel(page: Any) -> list[int]:
    """The middle pixel of *page* once it shows the colour of the PDF, or the last one when it never does."""
    deadline = asyncio.get_running_loop().time() + _RENDER_SECONDS
    pixel = await _middle_pixel(page)
    while pixel != _PAGE_COLOUR and asyncio.get_running_loop().time() < deadline:
        await asyncio.sleep(_POLL_SECONDS)
        pixel = await _middle_pixel(page)

    return pixel


async def _click_the_link(page: Any, site: _Site, link: str) -> None:
    site.link = link
    await guarded_goto(page, site.url("/page.pdf"), wait_until="commit")
    assert await _rendered_pixel(page) == _PAGE_COLOUR
    size = page.viewport_size
    await page.mouse.click(size["width"] / 2, size["height"] / 2)
    await asyncio.sleep(_REFUSAL_SETTLE_SECONDS)


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["/page.pdf", "/embedding"])
@pytest.mark.parametrize("driver", _DRIVERS)
async def test_a_pdf_renders_through_the_guard(driver: str, path: str, site: _Site) -> None:
    # given
    async with _guarded_page(driver) as page:
        # when
        await guarded_goto(page, site.url(path), wait_until="commit")

        # then
        assert await _rendered_pixel(page) == _PAGE_COLOUR


@pytest.mark.asyncio
async def test_a_link_in_a_pdf_opens_an_allowed_address(site: _Site) -> None:
    # given
    async with _guarded_page("patchright") as page:
        # when
        await _click_the_link(page, site, site.url("/linked"))

        # then
        assert "/linked" in site.paths


@pytest.mark.asyncio
@pytest.mark.parametrize("link", [_LOCAL_FILE, _BROWSER_PAGE, _OTHER_EXTENSION, "private address"])
async def test_a_link_in_a_pdf_opens_no_refused_address(link: str, site: _Site) -> None:
    # given
    target = site.url("/secret", host="127.0.0.1") if link == "private address" else link

    async with _guarded_page("patchright") as page:
        # when
        await _click_the_link(page, site, target)

        # then
        opened = [frame.url for tab in page.context.pages for frame in tab.frames]
        assert target not in opened
        assert "/secret" not in site.paths


@pytest.mark.asyncio
@pytest.mark.parametrize("driver", _DRIVERS)
async def test_a_page_reads_no_local_file_browser_page_or_extension(driver: str, site: _Site) -> None:
    # given
    async with _guarded_page(driver) as page:
        # when
        await guarded_goto(page, site.url("/hostile"), wait_until="commit")
        await page.wait_for_function("document.getElementById('read')?.textContent")

        # then
        assert json.loads(await page.inner_text("#read")) == []
        framed = {frame.url for frame in page.frames} & set(_HOSTILE_TARGETS)
        assert framed <= {f"{_VIEWER}/pdf_embedder.css"}


@pytest.mark.asyncio
@pytest.mark.parametrize("query", ["", f"?{_LOCAL_FILE}"])
async def test_the_viewer_opened_by_its_own_address_gets_no_file(query: str, site: _Site) -> None:
    # given
    async with _guarded_page("patchright") as page:
        asked: list[str] = []
        loaded: list[str] = []
        page.on("request", lambda request: asked.append(request.url))
        page.on("requestfinished", lambda request: loaded.append(request.url))

        # when
        await page.goto(f"{_VIEWER}/index.html{query}")
        await asyncio.sleep(_REFUSAL_SETTLE_SECONDS)

        # then
        assert f"{_VIEWER}/main.js" in asked
        assert [url for url in loaded if not url.startswith(f"{_VIEWER}/index.html")] == []


@pytest_asyncio.fixture
async def chromium_with_a_viewer(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[None]:
    """The browser of the Playwright tier started as the pool starts it, so a PDF opens in its viewer."""
    async with playwright.async_api.async_playwright() as started:
        browser = await _launch_window_browser(_HeadlessChromium(started.chromium), _window())
        monkeypatch.setattr(browser_pool, "get_browser", AsyncMock(return_value=browser))
        yield
        await browser.close()


@pytest.mark.asyncio
@pytest.mark.usefixtures("chromium_with_a_viewer")
@pytest.mark.parametrize("method", ["read", "read_with_links"])
@pytest.mark.parametrize("tier", [None, "4-playwright_stealth", "4b-camoufox"])
@pytest.mark.parametrize("route_on", [True, False], ids=["route-on", "route-off"])
async def test_a_pdf_without_a_pdf_address_is_converted_once(
    route_on: bool, tier: str | None, method: str, site: _Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given
    monkeypatch.setattr("src.config.config.settings.PLAYWRIGHT_HEADLESS", True)
    monkeypatch.setattr("src.config.config.settings.DOCLING_SERVE_URL", "http://docling" if route_on else "")
    later_tier = AsyncMock()
    monkeypatch.setattr(PatchrightStrategy, "get_html", later_tier)
    converted: list[bytes] = []

    async def convert(request: httpx.Request) -> httpx.Response:
        converted.append(await request.aread())

        return httpx.Response(200, json={"document": {"md_content": "# Paper"}})

    # when
    async with httpx.AsyncClient(transport=httpx.MockTransport(convert)) as docling:
        monkeypatch.setattr("src.reader.document_router.shared_client", lambda: docling)
        answer = await getattr(WebReader(), method)(site.url("/paper"), tier=tier, allow_human_tier=False)

    # then
    expected = ("success", "# Paper", None) if route_on else ("error", "", "route_disabled")
    assert (answer["status"], answer["content"], answer.get("routing_error")) == expected
    assert [_pdf() in form for form in converted] == ([True] if route_on else [])
    later_tier.assert_not_awaited()

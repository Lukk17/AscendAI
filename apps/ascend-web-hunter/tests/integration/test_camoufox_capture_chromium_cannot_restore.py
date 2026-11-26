"""A Camoufox capture keeps a cookie Chromium refuses, and the save leaves only that cookie out.

Camoufox stores a tab inside a cookie value, set by a Set-Cookie header or by `document.cookie`, and
Chromium fails the whole context on such a cookie with "Invalid cookie fields". The page is served by a
Playwright route, so nothing leaves the machine.
Not part of the unit gate: excluded through `--ignore=tests/integration` in
`pyproject.toml`, run alone as `python -m pytest tests/integration -q --no-cov`.
"""

from collections.abc import AsyncIterator, Callable
from typing import TYPE_CHECKING, Any, cast

import pytest
from camoufox.async_api import AsyncCamoufox
from playwright.async_api import Browser, Route, async_playwright
from playwright.async_api import Error as PlaywrightError

from src.reader.cloudflare.cookie_manager import PRODUCED_BY_NOVNC, cookie_manager

if TYPE_CHECKING:
    from playwright.async_api import StorageState

_URL = "https://app.example.com/account"
_SET_COOKIE = "header_tab=one\ttwo; Secure; Path=/"
_SCRIPT_COOKIES = """() => {
    document.cookie = "session=plain; Secure; Path=/";
    document.cookie = "script_tab=three\\tfour; Secure; Path=/";
}"""


@pytest.fixture(autouse=True)
def memory_store(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cookie_manager, "redis_client", None)
    monkeypatch.setattr(cookie_manager, "_memory_store", {})


@pytest.fixture
async def chromium() -> AsyncIterator[Browser]:
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(headless=True)
        yield browser
        await browser.close()


async def _serve(route: Route) -> None:
    await route.fulfill(
        status=200,
        content_type="text/html",
        body="<html><body>account</body></html>",
        headers={"set-cookie": _SET_COOKIE},
    )


async def _camoufox_capture() -> dict[str, Any]:
    launch = cast("Callable[..., Any]", AsyncCamoufox)
    async with launch(headless=True) as browser:
        context = await browser.new_context()
        page = await context.new_page()
        await page.route("https://app.example.com/**", _serve)
        await page.goto(_URL)
        await page.evaluate(_SCRIPT_COOKIES)
        capture: dict[str, Any] = await context.storage_state()
        await context.close()

    return capture


async def test_a_camoufox_capture_chromium_refuses_is_saved_without_that_cookie_and_then_restores(
    chromium: Browser,
) -> None:
    # given
    capture = await _camoufox_capture()
    assert sorted(cookie["name"] for cookie in capture["cookies"]) == ["header_tab", "script_tab", "session"]
    with pytest.raises(PlaywrightError, match="Invalid cookie fields"):
        await chromium.new_context(storage_state=cast("StorageState", capture))

    # when
    await cookie_manager.save_storage_state(_URL, capture, None, None, PRODUCED_BY_NOVNC, replaces_login=True)

    # then
    stored = await cookie_manager.get_storage_state(_URL)
    assert stored is not None
    context = await chromium.new_context(storage_state=cast("StorageState", stored))
    restored = await context.cookies()
    await context.close()
    assert [(cookie["name"], cookie["value"]) for cookie in restored] == [("session", "plain")]

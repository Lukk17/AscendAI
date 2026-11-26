"""Why no session record may hold NaN or Infinity: Playwright's Node driver dies on it, with every page.

Playwright for Python writes a non-finite float as the bare token NaN or Infinity, which the driver's
JSON.parse refuses with no handler, so the driver process ends and every page it serves is closed.
Not part of the unit gate: excluded through `--ignore=tests/integration` in
`pyproject.toml`, run alone as `python -m pytest tests/integration -q --no-cov`.
"""

from typing import TYPE_CHECKING, Any, cast

import pytest
from playwright.async_api import async_playwright

if TYPE_CHECKING:
    from playwright.async_api import StorageState

_COOKIE: dict[str, Any] = {
    "name": "session",
    "value": "s",
    "domain": "app.example.com",
    "path": "/",
    "httpOnly": False,
    "secure": True,
    "sameSite": "Lax",
}


async def test_a_stored_nan_closes_every_page_of_the_driver() -> None:
    # given
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(headless=True)
        page = await (await browser.new_context()).new_page()
        nan_cookie = {**_COOKIE, "expires": float("nan")}

        # when
        with pytest.raises(Exception, match="Connection closed while reading from the driver"):
            await browser.new_context(storage_state=cast("StorageState", {"cookies": [nan_cookie]}))

        # then
        with pytest.raises(Exception, match="Connection closed while reading from the driver"):
            await page.evaluate("1 + 1")

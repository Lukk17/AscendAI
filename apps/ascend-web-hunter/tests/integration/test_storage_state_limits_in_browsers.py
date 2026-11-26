"""Every cookie and localStorage size the import accepts restores in a real Chromium and a real Camoufox.

The localStorage quota of both browsers is 5242880 UTF-16 code units of names and values per origin,
measured on 2026-11-26, and LOCAL_STORAGE_MAX_UNITS_PER_ORIGIN stays below it. Camoufox drops a cookie
that expires more than 400 days ahead without failing the context, and Chromium keeps it.
Not part of the unit gate: excluded through `--ignore=tests/integration` in
`pyproject.toml`, run alone as `python -m pytest tests/integration -q --no-cov`.
"""

import time
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any, cast

import pytest
from camoufox.async_api import AsyncCamoufox
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import async_playwright

from src.session.cookie_shape import LOCAL_STORAGE_MAX_UNITS_PER_ORIGIN
from tests.api.rest.test_session_import import _ACCEPTED_COOKIES, _STORAGE

_ORIGIN = "https://www.example.net"
_MEASURED_QUOTA_UNITS = 5_242_880
_FIREFOX_MAX_COOKIE_SECONDS = 400 * 24 * 60 * 60

NewContext = Callable[..., Awaitable[Any]]


@pytest.fixture(params=["chromium", "camoufox"])
def browser_name(request: pytest.FixtureRequest) -> str:
    name: str = request.param

    return name


@pytest.fixture
async def new_context(browser_name: str) -> AsyncIterator[NewContext]:
    if browser_name == "chromium":
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch(headless=True)
            yield browser.new_context
            await browser.close()
    else:
        launch = cast("Callable[..., Any]", AsyncCamoufox)
        async with launch(headless=True) as browser:
            yield browser.new_context


def _local_storage(units: int) -> dict[str, Any]:
    return {
        "cookies": [],
        "origins": [{"origin": _ORIGIN, "localStorage": [{"name": "k", "value": "x" * (units - 1)}]}],
    }


async def _restored_cookies(new_context: NewContext, cookie: dict[str, Any]) -> list[dict[str, Any]]:
    context = await new_context(storage_state={"cookies": [cookie], "origins": []})
    cookies: list[dict[str, Any]] = await context.cookies()
    await context.close()

    return cookies


@pytest.mark.parametrize("cookie", _ACCEPTED_COOKIES)
async def test_a_cookie_the_import_accepts_restores(
    new_context: NewContext, browser_name: str, cookie: dict[str, Any]
) -> None:
    # given
    imported = {**_STORAGE["cookies"][0], **cookie}
    too_far = browser_name == "camoufox" and imported["expires"] > time.time() + _FIREFOX_MAX_COOKIE_SECONDS
    expired = imported["expires"] == 0 or too_far

    # when
    restored = await _restored_cookies(new_context, imported)

    # then
    assert [(item["name"], item["value"]) for item in restored] == (
        [] if expired else [(imported["name"], imported["value"])]
    )


async def test_an_origin_at_the_local_storage_limit_restores(new_context: NewContext) -> None:
    # when
    context = await new_context(storage_state=_local_storage(LOCAL_STORAGE_MAX_UNITS_PER_ORIGIN))
    await context.close()


async def test_an_origin_over_the_measured_quota_fails_the_whole_context(new_context: NewContext) -> None:
    # when / then
    with pytest.raises(PlaywrightError, match="Error setting storage state"):
        await new_context(storage_state=_local_storage(_MEASURED_QUOTA_UNITS + 1))

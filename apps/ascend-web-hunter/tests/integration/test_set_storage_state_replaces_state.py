"""A second `set_storage_state` on a live Chromium context leaves nothing of the first state behind.

`5-crawlee_adaptive` restores the replay with `BrowserContext.set_storage_state` in a context Crawlee made and
may reuse, so a state restored for one read must not leak into the next.

Not part of the unit gate: excluded through `--ignore=tests/integration` in
`pyproject.toml`, run alone as `python -m pytest tests/integration -q --no-cov`.
"""

from typing import Any

from playwright.async_api import BrowserContext, Route, async_playwright

_FIRST_ORIGIN = "https://first-site.example"
_SHARED_ORIGIN = "https://shared-site.example"
_SECOND_ORIGIN = "https://second-site.example"
_PAGE_SCRIPT = """async () => ({
    localStorage: Object.keys(localStorage),
    databases: (await indexedDB.databases()).map((database) => database.name),
})"""


def _database(name: str) -> dict[str, Any]:
    return {
        "name": name,
        "version": 1,
        "stores": [
            {
                "name": "tokens",
                "autoIncrement": False,
                "keyPath": "id",
                "records": [{"value": {"id": "token", "value": name}}],
                "indexes": [],
            }
        ],
    }


def _origin(address: str, key: str) -> dict[str, Any]:
    return {
        "origin": address,
        "localStorage": [{"name": key, "value": f"{key}-value"}],
        "indexedDB": [_database(key)],
    }


def _cookie(name: str, address: str) -> dict[str, Any]:
    return {
        "name": name,
        "value": f"{name}-value",
        "domain": address.removeprefix("https://"),
        "path": "/",
        "expires": -1,
        "httpOnly": False,
        "secure": True,
        "sameSite": "Lax",
    }


_FIRST_STATE = {
    "cookies": [_cookie("first", _FIRST_ORIGIN), _cookie("first", _SHARED_ORIGIN)],
    "origins": [_origin(_FIRST_ORIGIN, "first"), _origin(_SHARED_ORIGIN, "first")],
}
_SECOND_STATE = {
    "cookies": [_cookie("second", _SECOND_ORIGIN)],
    "origins": [_origin(_SHARED_ORIGIN, "second"), _origin(_SECOND_ORIGIN, "second")],
}


async def _blank_page(route: Route) -> None:
    await route.fulfill(status=200, content_type="text/html", body="<html><body></body></html>")


async def _storage_on(context: BrowserContext, address: str) -> dict[str, list[str]]:
    page = await context.new_page()
    try:
        await page.goto(f"{address}/")
        storage: dict[str, list[str]] = await page.evaluate(_PAGE_SCRIPT)
    finally:
        await page.close()

    return storage


async def test_a_second_storage_state_leaves_no_cookie_local_storage_or_indexed_db_of_the_first() -> None:
    # given
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch()
        try:
            context = await browser.new_context()
            await context.route("**/*", _blank_page)
            await context.set_storage_state(_FIRST_STATE)  # type: ignore[arg-type]
            first = await _storage_on(context, _FIRST_ORIGIN)

            # when
            await context.set_storage_state(_SECOND_STATE)  # type: ignore[arg-type]

            # then
            cookies = await context.cookies()
            stored = {
                address: await _storage_on(context, address)
                for address in (_FIRST_ORIGIN, _SHARED_ORIGIN, _SECOND_ORIGIN)
            }
            await context.close()
        finally:
            await browser.close()

    assert first == {"localStorage": ["first"], "databases": ["first"]}
    assert [cookie["name"] for cookie in cookies] == ["second"]
    assert stored == {
        _FIRST_ORIGIN: {"localStorage": [], "databases": []},
        _SHARED_ORIGIN: {"localStorage": ["second"], "databases": ["second"]},
        _SECOND_ORIGIN: {"localStorage": ["second"], "databases": ["second"]},
    }

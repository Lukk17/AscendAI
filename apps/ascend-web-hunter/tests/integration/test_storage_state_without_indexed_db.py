"""A storage state read without `indexed_db=True` carries no `indexedDB` key on any origin.

The NoVNC whole read falls back to such a read when the IndexedDB of the window cannot be read, so a save of a
new login treats an origin without the key as one whose IndexedDB was not read.

Not part of the unit gate: excluded through `--ignore=tests/integration` in
`pyproject.toml`, run alone as `python -m pytest tests/integration -q --no-cov`.
"""

from typing import Any

from patchright.async_api import Route, async_playwright

_PROVIDER = "https://login.provider-site.example"
_STORE_BOTH = """async () => {
  localStorage.setItem("token", "old-account");
  await new Promise((resolve, reject) => {
    const opened = indexedDB.open("auth", 1);
    opened.onupgradeneeded = () => opened.result.createObjectStore("tokens", {keyPath: "id"});
    opened.onsuccess = () => {
      const write = opened.result.transaction("tokens", "readwrite");
      write.objectStore("tokens").put({id: "token", value: "old-account"});
      write.oncomplete = () => { opened.result.close(); resolve(null); };
      write.onerror = () => reject(write.error);
    };
    opened.onerror = () => reject(opened.error);
  });
}"""


async def _blank_page(route: Route) -> None:
    await route.fulfill(status=200, content_type="text/html", body="<html><body></body></html>")


def _provider_origin(state: dict[str, Any]) -> dict[str, Any]:
    origins: list[dict[str, Any]] = state["origins"]

    return next(origin for origin in origins if origin["origin"] == _PROVIDER)


async def test_a_read_without_indexed_db_has_no_indexed_db_key_on_an_origin_that_holds_one() -> None:
    # given
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch()
        try:
            context = await browser.new_context()
            await context.route("**/*", _blank_page)
            page = await context.new_page()
            await page.goto(f"{_PROVIDER}/")
            await page.evaluate(_STORE_BOTH)

            # when
            without = await context.storage_state()
            with_indexed_db = await context.storage_state(indexed_db=True)
            await context.close()
        finally:
            await browser.close()

    # then
    assert _provider_origin(dict(without)) == {
        "origin": _PROVIDER,
        "localStorage": [{"name": "token", "value": "old-account"}],
    }
    assert [database["name"] for database in _provider_origin(dict(with_indexed_db))["indexedDB"]] == ["auth"]

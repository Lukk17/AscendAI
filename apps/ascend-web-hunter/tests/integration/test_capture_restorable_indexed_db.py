"""A real Chromium capture of a falsy IndexedDB key is saved so Playwright restores it.

Playwright's capture writes neither `key` nor `keyEncoded` for a key of 0 or "" in a store with no key
path and no autoIncrement, and its own restore then fails the whole context. The saved session leaves
those records out and keeps the rest.
Not part of the unit gate: excluded through `--ignore=tests/integration` in
`pyproject.toml`, run alone as `python -m pytest tests/integration -q --no-cov`.
"""

from collections.abc import AsyncIterator
from typing import Any

import pytest
from playwright.async_api import Browser, async_playwright
from playwright.async_api import Error as PlaywrightError

from src.reader.browser_guard import BrowserFamily
from src.reader.cloudflare.cookie_manager import PRODUCED_BY_NOVNC, cookie_manager

_URL = "https://app.example.com/account"
_ORIGIN = "https://app.example.com"
_WRITE_FALSY_KEYS = """async () => {
  const open = indexedDB.open("app", 1);
  open.onupgradeneeded = () => open.result.createObjectStore("tokens");
  const database = await new Promise((resolve, reject) => {
    open.onsuccess = () => resolve(open.result);
    open.onerror = () => reject(open.error);
  });
  const transaction = database.transaction("tokens", "readwrite");
  const store = transaction.objectStore("tokens");
  store.put("value-of-key-zero", 0);
  store.put("value-of-the-empty-key", "");
  store.put("login-token", "login");
  await new Promise((resolve) => { transaction.oncomplete = resolve; });
  database.close();
}"""
_READ_TOKENS = """async () => {
  const open = indexedDB.open("app");
  const database = await new Promise((resolve, reject) => {
    open.onsuccess = () => resolve(open.result);
    open.onerror = () => reject(open.error);
  });
  const store = database.transaction("tokens").objectStore("tokens");
  const settle = (request) => new Promise((done) => { request.onsuccess = () => done(request.result); });
  const keys = await settle(store.getAllKeys());
  const values = await settle(store.getAll());
  database.close();
  return [keys, values];
}"""


async def _fulfil(route: Any) -> None:
    await route.fulfill(status=200, content_type="text/html", body="<html><body>account</body></html>")


@pytest.fixture
async def browser() -> AsyncIterator[Browser]:
    async with async_playwright() as playwright:
        launched = await playwright.chromium.launch(headless=True)
        yield launched
        await launched.close()


@pytest.fixture(autouse=True)
def memory_sessions(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cookie_manager, "redis_client", None)
    monkeypatch.setattr(cookie_manager, "_memory_store", {})


async def _capture_of_falsy_keys(browser: Browser) -> dict[str, Any]:
    context = await browser.new_context()
    await context.route("**/*", _fulfil)
    page = await context.new_page()
    await page.goto(_URL)
    await page.evaluate(_WRITE_FALSY_KEYS)
    capture: dict[str, Any] = dict(await context.storage_state(indexed_db=True))
    await context.close()

    return capture


async def _tokens_after_restore(browser: Browser, storage_state: dict[str, Any]) -> list[list[str]]:
    context = await browser.new_context(storage_state=storage_state)  # type: ignore[arg-type]
    await context.route("**/*", _fulfil)
    page = await context.new_page()
    await page.goto(_URL)
    tokens: list[list[str]] = await page.evaluate(_READ_TOKENS)
    await context.close()

    return tokens


async def test_the_raw_capture_of_a_falsy_key_fails_playwright_restore(browser: Browser) -> None:
    # given
    capture = await _capture_of_falsy_keys(browser)
    records = capture["origins"][0]["indexedDB"][0]["stores"][0]["records"]

    # when
    with pytest.raises(PlaywrightError, match="Unable to restore IndexedDB"):
        await _tokens_after_restore(browser, capture)

    # then
    assert sorted(record.get("key", "<none>") for record in records) == ["<none>", "<none>", "login"]


async def test_the_saved_capture_of_a_falsy_key_restores_with_its_other_records(browser: Browser) -> None:
    # given
    capture = await _capture_of_falsy_keys(browser)
    await cookie_manager.save_storage_state(_URL, capture, None, None, PRODUCED_BY_NOVNC, replaces_login=True)
    replay = await cookie_manager.get_replay(_URL, None, family=BrowserFamily.CHROMIUM)
    assert replay.storage_state is not None

    # when
    tokens = await _tokens_after_restore(browser, replay.storage_state)

    # then
    assert tokens == [["login"], ["login-token"]]

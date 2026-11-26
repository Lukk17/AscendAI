"""A NoVNC login poll reads the IndexedDB of a live site frame in a real Chromium.

Not part of the unit gate: excluded through `--ignore=tests/integration` in
`pyproject.toml`, run alone as `python -m pytest tests/integration -q --no-cov`.
"""

import asyncio
import json
import time
from collections.abc import AsyncIterator
from typing import Any

import pytest
from patchright.async_api import async_playwright

from src.config.config import settings
from src.reader.cloudflare.cookie_manager import site_indexed_db_entries
from src.reader.novnc.flow_registry import NoVNCFlow, flow_key_for
from src.reader.novnc.window_layout import rect_for_slot
from src.reader.strategies.main_frame_response import MainFrameResponses
from src.reader.strategies.novnc_strategy import (
    _LIVE_INDEXED_DB_MAX_DATABASES,
    _LIVE_INDEXED_DB_READ_BUDGET_CHARS,
    _FlowProgress,
    _live_site_storage,
    _on_site_indexed_db,
    _poll_once,
)

_SITE = "shop-site.com"
_MAIN_URL = "https://www.shop-site.com/account"
_AUTH_ORIGIN = "https://auth.shop-site.com"
_EVENT_SETTLE_SECONDS = 0.2
_KEY_JSON_CHARS = len('"k"')
_STRING_QUOTE_CHARS = len('""')
_LIST_A_DELETED_DATABASE = """() => {
  const listed = indexedDB.databases.bind(indexedDB);
  window.listedDatabases = listed;
  indexedDB.databases = async () => [...(await listed()), {name: "deleted-meanwhile", version: 1}];
}"""
_EXISTING_DATABASE_NAMES = "async () => (await window.listedDatabases()).map((database) => database.name)"
_SMALL_DATABASES = 1000
_POLL_MARGIN_SECONDS = 1.0
_PENDING_READ_TIMEOUT_SECONDS = 120.0
_LONG_NAME_CHARS = 10 * 1024 * 1024
_LARGE_DATABASES = 8
_LARGE_VALUE_CHARS = 200_000
_WRITE_MANY_DATABASES = """async ([count, longNameChars]) => {
  const write = (name) => new Promise((resolve, reject) => {
    const open = indexedDB.open(name, 1);
    open.onupgradeneeded = () => open.result.createObjectStore("store").put("v", "k");
    open.onsuccess = () => { open.result.close(); resolve(); };
    open.onerror = () => reject(open.error);
  });
  for (let index = 0; index < count; index += 1) {
    await write(`small-${index}`);
  }
  await write("n".repeat(longNameChars));
}"""
_LOGIN_PAGE = (
    "<html><head><title>Shop</title></head><body><form action='/session' method='post'>"
    "<input type='text' name='user'><input type='password' name='password'>"
    f"<button type='submit'>Go</button></form><iframe src='{_AUTH_ORIGIN}/widget'></iframe></body></html>"
)
_WRITE_DATABASE = """async ([name, keyPath, records]) => {
  const open = indexedDB.open(name, 1);
  open.onupgradeneeded = () => open.result.createObjectStore("store", keyPath ? {keyPath} : {});
  const database = await new Promise((resolve, reject) => {
    open.onsuccess = () => resolve(open.result);
    open.onerror = () => reject(open.error);
  });
  const transaction = database.transaction("store", "readwrite");
  for (const [key, value] of records) {
    const stored = value === "date" ? new Date(0) : value;
    const store = transaction.objectStore("store");
    keyPath ? store.put(stored) : store.put(stored, key);
  }
  await new Promise((resolve) => { transaction.oncomplete = resolve; });
  database.close();
}"""


def _flow() -> NoVNCFlow:
    window = rect_for_slot(
        0,
        settings.NOVNC_DISPLAY_SIZE,
        (settings.NOVNC_WINDOW_WIDTH_PX, settings.NOVNC_WINDOW_HEIGHT_PX),
        settings.NOVNC_WINDOW_CASCADE_OFFSET_PX,
    )

    return NoVNCFlow(
        flow_id="a7b8c9d0e1f2",
        key=flow_key_for(_MAIN_URL, "default"),
        url=_MAIN_URL,
        profile="default",
        intervention_type="login",
        window=window,
        vnc_url="http://vnc/vnc.html?autoconnect=true",
        started_at=time.time(),
        request_id="test-request",
        lease_started=time.monotonic(),
    )


async def _fulfil(route: Any) -> None:
    body = _LOGIN_PAGE if route.request.url == _MAIN_URL else "<html><body>widget</body></html>"
    await route.fulfill(status=200, content_type="text/html", body=body)


@pytest.fixture
async def window() -> AsyncIterator[tuple[Any, Any, Any]]:
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(headless=True)
        try:
            context = await browser.new_context()
            await context.route("**/*", _fulfil)
            page = await context.new_page()
            await page.goto(_MAIN_URL, wait_until="load")
            auth_frame = next(frame for frame in page.frames if frame.url == f"{_AUTH_ORIGIN}/widget")
            yield page, context, auth_frame
        finally:
            await browser.close()


async def _write(frame: Any, name: str, key_path: str | None, records: list[tuple[Any, Any]]) -> None:
    await frame.evaluate(_WRITE_DATABASE, [name, key_path, records])


async def test_a_live_frame_read_matches_the_whole_read_and_skips_the_firebase_non_login_databases(
    window: tuple[Any, Any, Any],
) -> None:
    # given
    page, context, auth_frame = window
    login = {"fbase_key": "firebase:authUser:key:[DEFAULT]", "value": {"uid": "u1"}}
    await _write(auth_frame, "firebaseLocalStorageDb", "fbase_key", [(None, login)])
    await _write(auth_frame, "firebase-heartbeat-database", None, [("app", {"heartbeats": []})])
    await _write(auth_frame, "dates", None, [("when", "date")])
    many = [(index, "x") for index in range(501)]
    await _write(auth_frame, "big-cache", None, many)

    # when
    live = await _live_site_storage(context, _flow(), _SITE, {})
    whole = await context.storage_state(indexed_db=True)

    # then
    live_auth = next(stored for stored in live if stored["origin"] == _AUTH_ORIGIN)
    names = sorted(database["name"] for database in live_auth["indexedDB"])
    assert names == ["big-cache", "dates", "firebaseLocalStorageDb"]
    assert next(db for db in live_auth["indexedDB"] if db["name"] == "big-cache") == {
        "name": "big-cache",
        "truncated": True,
    }
    comparable_whole = {
        "origins": [
            {"origin": _AUTH_ORIGIN, "indexedDB": databases}
            for origin, databases in _on_site_indexed_db(whole, _SITE).items()
            if origin == _AUTH_ORIGIN
        ]
    }
    kept = [db for db in live_auth["indexedDB"] if not db.get("truncated")]
    live_state = {"origins": [{"origin": _AUTH_ORIGIN, "indexedDB": kept}]}
    expected = {e for e in site_indexed_db_entries(comparable_whole, _SITE) if '"big-cache"' not in e[2]}
    assert site_indexed_db_entries(live_state, _SITE) == expected
    assert len(expected) == 2
    assert page.url == _MAIN_URL


async def test_an_indexed_db_login_in_a_live_frame_is_seen_without_a_new_address(
    window: tuple[Any, Any, Any],
) -> None:
    # given
    page, context, auth_frame = window
    flow = _flow()
    progress = _FlowProgress(site=_SITE)
    responses = MainFrameResponses(page)
    await _poll_once(page, responses, context, flow, progress)

    # when
    login = {"fbase_key": "firebase:authUser:key:[DEFAULT]", "value": {"uid": "u1"}}
    await _write(auth_frame, "firebaseLocalStorageDb", "fbase_key", [(None, login)])
    await _poll_once(page, responses, context, flow, progress)
    await asyncio.sleep(_EVENT_SETTLE_SECONDS)

    # then
    records = progress.site_indexed_db[_AUTH_ORIGIN][0]["stores"][0]["records"]
    assert records == [{"value": login}]
    assert progress.last_poll_address == _MAIN_URL


def _auth_databases(live: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    auth = next(stored for stored in live if stored["origin"] == _AUTH_ORIGIN)

    return {database["name"]: database for database in auth["indexedDB"]}


async def test_a_database_of_exactly_500_records_is_read_live(window: tuple[Any, Any, Any]) -> None:
    # given
    _, context, auth_frame = window
    await _write(auth_frame, "five-hundred", None, [(index, "x") for index in range(500)])

    # when
    databases = _auth_databases(await _live_site_storage(context, _flow(), _SITE, {}))

    # then
    assert len(databases["five-hundred"]["stores"][0]["records"]) == 500


@pytest.mark.parametrize(
    ("value_chars", "dropped"),
    [
        (262_144 - _KEY_JSON_CHARS - _STRING_QUOTE_CHARS, False),
        (262_145 - _KEY_JSON_CHARS - _STRING_QUOTE_CHARS, True),
    ],
    ids=["exactly-262144-characters", "262145-characters"],
)
async def test_a_database_is_dropped_from_the_live_read_only_above_262144_characters(
    window: tuple[Any, Any, Any], value_chars: int, dropped: bool
) -> None:
    # given
    _, context, auth_frame = window
    await _write(auth_frame, "sized", None, [("k", "x" * value_chars)])

    # when
    databases = _auth_databases(await _live_site_storage(context, _flow(), _SITE, {}))

    # then
    assert (databases["sized"] == {"name": "sized", "truncated": True}) is dropped


async def test_a_database_deleted_between_listing_and_reading_is_not_created_again(
    window: tuple[Any, Any, Any],
) -> None:
    # given a frame whose database list still names a database the site deleted
    _, context, auth_frame = window
    login = {"fbase_key": "firebase:authUser:key:[DEFAULT]", "value": {"uid": "u1"}}
    await _write(auth_frame, "firebaseLocalStorageDb", "fbase_key", [(None, login)])
    await auth_frame.evaluate(_LIST_A_DELETED_DATABASE)

    # when
    databases = _auth_databases(await _live_site_storage(context, _flow(), _SITE, {}))

    # then
    assert sorted(databases) == ["firebaseLocalStorageDb"]
    assert await auth_frame.evaluate(_EXISTING_DATABASE_NAMES) == ["firebaseLocalStorageDb"]


async def test_a_live_read_of_a_thousand_databases_and_a_ten_megabyte_name_stays_within_its_budget(
    window: tuple[Any, Any, Any],
) -> None:
    # given a page whose database list alone takes the browser longer than one poll interval
    _, context, auth_frame = window
    await auth_frame.evaluate(_WRITE_MANY_DATABASES, [_SMALL_DATABASES, _LONG_NAME_CHARS])
    pending: dict[str, asyncio.Future[Any]] = {}

    # when
    started = time.monotonic()
    first = await _live_site_storage(context, _flow(), _SITE, pending)
    first_seconds = time.monotonic() - started
    running = pending[_AUTH_ORIGIN]
    started = time.monotonic()
    second = await _live_site_storage(context, _flow(), _SITE, pending)
    second_seconds = time.monotonic() - started
    answer = await asyncio.wait_for(running, timeout=_PENDING_READ_TIMEOUT_SECONDS)

    # then the poll answers within its interval and the origin is not read twice at once
    assert first_seconds < settings.NOVNC_COOKIE_SYNC_POLL_SECONDS + _POLL_MARGIN_SECONDS
    assert second_seconds < _POLL_MARGIN_SECONDS
    assert all(stored["origin"] != _AUTH_ORIGIN for stored in [*first, *second])
    assert pending[_AUTH_ORIGIN] is running
    # and the late answer holds at most the database cap, never the long name, under the budget
    assert len(answer["indexedDB"]) == _LIVE_INDEXED_DB_MAX_DATABASES
    assert all(database["name"].startswith("small-") for database in answer["indexedDB"])
    assert answer["indexedDBComplete"] is False
    assert len(json.dumps(answer)) < _LIVE_INDEXED_DB_READ_BUDGET_CHARS


async def test_a_live_read_stops_once_its_character_budget_is_spent(window: tuple[Any, Any, Any]) -> None:
    # given databases each under the per-database limit, together above the budget of one read
    _, context, auth_frame = window
    for index in range(_LARGE_DATABASES):
        await _write(auth_frame, f"large-{index}", None, [("k", "x" * _LARGE_VALUE_CHARS)])

    # when
    databases = _auth_databases(await _live_site_storage(context, _flow(), _SITE, {}))

    # then
    assert 0 < len(databases) < _LARGE_DATABASES
    assert (
        sum(len(json.dumps(database)) for database in databases.values())
        <= _LIVE_INDEXED_DB_READ_BUDGET_CHARS + 1024
    )


def _auth_read(read: list[dict[str, Any]]) -> dict[str, Any]:
    return next(stored for stored in read if stored["origin"] == _AUTH_ORIGIN)


async def _write_local_storage(frame: Any, chars: int) -> None:
    await frame.evaluate("([chars]) => localStorage.setItem('k', 'x'.repeat(chars - 1))", [chars])


async def test_a_local_storage_above_the_read_budget_is_not_read_live_and_no_indexed_db_either(
    window: tuple[Any, Any, Any],
) -> None:
    # given
    _, context, auth_frame = window
    await _write(auth_frame, "accounts", None, [("k", "v")])
    await _write_local_storage(auth_frame, _LIVE_INDEXED_DB_READ_BUDGET_CHARS + 1)

    # when
    stored = _auth_read(await _live_site_storage(context, _flow(), _SITE, {}))

    # then
    assert stored == {"origin": _AUTH_ORIGIN, "localStorage": None}


async def test_the_local_storage_of_a_live_read_spends_its_character_budget_first(
    window: tuple[Any, Any, Any],
) -> None:
    # given a localStorage under the budget that leaves too little of it for one database
    _, context, auth_frame = window
    await _write_local_storage(auth_frame, _LIVE_INDEXED_DB_READ_BUDGET_CHARS - _LARGE_VALUE_CHARS)
    await _write(auth_frame, "large", None, [("k", "x" * _LARGE_VALUE_CHARS)])

    # when
    stored = _auth_read(await _live_site_storage(context, _flow(), _SITE, {}))

    # then
    assert (
        len(stored["localStorage"][0]["value"]) == _LIVE_INDEXED_DB_READ_BUDGET_CHARS - _LARGE_VALUE_CHARS - 1
    )
    assert (stored["indexedDB"], stored["indexedDBComplete"]) == ([], False)

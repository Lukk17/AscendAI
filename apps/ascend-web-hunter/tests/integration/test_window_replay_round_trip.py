"""Chromium hands back each cookie, localStorage item and IndexedDB record of a restored storage state under
the identity and with the value `WindowReplay` read when it was restored.

A save of a new login drops what the replay gave its window by those identities, and on the site itself by
their values too, so a round trip that changed either would keep data of the old login.

Not part of the unit gate: excluded through `--ignore=tests/integration` in
`pyproject.toml`, run alone as `python -m pytest tests/integration -q --no-cov`.
"""

from typing import Any

from patchright.async_api import Route, async_playwright

from src.reader.cloudflare.cookie_manager import StoredReplay, WindowReplay, window_replay_of
from src.session.replay_context import without_indexed_db

_SITE = "shop-site.example"
_OWN_ORIGIN = "https://www.shop-site.example"
_PROVIDER = "https://login.provider-site.example"
_ISSUED = "2026-01-01T00:00:00.000Z"


def _cookie(name: str, value: str, domain: str) -> dict[str, Any]:
    return {
        "name": name,
        "value": value,
        "domain": domain,
        "path": "/",
        "expires": -1,
        "httpOnly": True,
        "secure": True,
        "sameSite": "Lax",
    }


def _databases() -> list[dict[str, Any]]:
    in_line = [
        {"value": {"id": "user", "account": "old-account"}},
        {"valueEncoded": {"o": [{"k": "id", "v": "refresh"}, {"k": "issued", "v": {"d": _ISSUED}}], "id": 1}},
    ]
    out_of_line = [
        {"key": "plain", "value": {"account": "old-account"}},
        {"key": "dated-value", "valueEncoded": {"d": _ISSUED}},
        {"keyEncoded": {"d": _ISSUED}, "value": "dated-key"},
    ]

    return [
        {
            "name": "auth",
            "version": 1,
            "stores": [
                {
                    "name": "in-line",
                    "keyPath": "id",
                    "autoIncrement": False,
                    "records": in_line,
                    "indexes": [],
                },
                {"name": "out-of-line", "autoIncrement": False, "records": out_of_line, "indexes": []},
            ],
        }
    ]


def _restored_state() -> dict[str, Any]:
    return {
        "cookies": [
            _cookie("SID", "old-account", ".provider-site.example"),
            _cookie("sid", "old-account", "legacy.shop-site.example"),
            _cookie("session", "old-account", ".shop-site.example"),
        ],
        "origins": [
            {
                "origin": _OWN_ORIGIN,
                "localStorage": [{"name": "account", "value": "old-account"}],
                "indexedDB": _databases(),
            },
            {
                "origin": _PROVIDER,
                "localStorage": [{"name": "token", "value": "old-account"}],
                "indexedDB": _databases(),
            },
        ],
    }


async def _blank_page(route: Route) -> None:
    await route.fulfill(status=200, content_type="text/html", body="<html><body></body></html>")


async def _round_trip(state: dict[str, Any]) -> dict[str, Any]:
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch()
        try:
            context = await browser.new_context(storage_state=state)  # type: ignore[arg-type]
            await context.route("**/*", _blank_page)
            page = await context.new_page()
            for address in (_OWN_ORIGIN, _PROVIDER):
                await page.goto(f"{address}/")
            read = await context.storage_state(indexed_db=True)
            await context.close()
        finally:
            await browser.close()

    return dict(read)


def _given(state: dict[str, Any]) -> WindowReplay:
    return window_replay_of(StoredReplay(), _SITE, state)


async def test_a_restored_cookie_comes_back_under_the_same_identity_and_value() -> None:
    # given
    restored = _restored_state()

    # when
    read = await _round_trip(restored)

    # then
    assert _given(read).restored_cookies == _given(restored).restored_cookies


async def test_a_restored_local_storage_item_comes_back_under_the_same_identity_and_value() -> None:
    # given
    restored = _restored_state()

    # when
    read = await _round_trip(restored)

    # then
    assert _given(read).restored_local_storage == _given(restored).restored_local_storage


async def test_a_restored_indexed_db_record_comes_back_under_the_same_identity_and_value() -> None:
    # given
    restored = _restored_state()

    # when
    read = await _round_trip(restored)

    # then
    assert _given(read).restored_records == _given(restored).restored_records


def _state_in_another_form() -> dict[str, Any]:
    database = {
        "name": "auth",
        "version": 1,
        "stores": [
            {
                "name": "generated",
                "autoIncrement": True,
                "records": [{"value": "old-account"}],
                "indexes": [],
            },
            {
                "name": "in-line",
                "keyPath": "id",
                "autoIncrement": False,
                "records": [{"value": {"id": "user", "version": 1.0}}],
                "indexes": [],
            },
        ],
    }

    return {
        "cookies": [],
        "origins": [
            {
                "origin": "https://WWW.Shop-Site.example:443",
                "localStorage": [{"name": "account", "value": "old-account"}],
                "indexedDB": [database],
            }
        ],
    }


async def _reads_at_open_and_after_navigation(state: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch()
        try:
            context = await browser.new_context(storage_state=state)  # type: ignore[arg-type]
            await context.route("**/*", _blank_page)
            at_open = await context.storage_state(indexed_db=True)
            page = await context.new_page()
            await page.goto(f"{_OWN_ORIGIN}/")
            after_navigation = await context.storage_state(indexed_db=True)
            await context.close()
        finally:
            await browser.close()

    return dict(at_open), dict(after_navigation)


async def test_a_read_at_open_names_each_item_a_later_read_holds_even_when_restored_in_another_form() -> None:
    # given
    restored = _state_in_another_form()

    # when
    at_open, after_navigation = await _reads_at_open_and_after_navigation(restored)

    # then
    assert _given(after_navigation).restored_local_storage == _given(at_open).restored_local_storage
    assert _given(after_navigation).restored_local_storage == _given(restored).restored_local_storage


async def test_a_read_at_open_names_each_record_a_later_read_holds_even_when_restored_in_another_form() -> (
    None
):
    # given
    restored = _state_in_another_form()

    # when
    at_open, after_navigation = await _reads_at_open_and_after_navigation(restored)

    # then
    assert _given(after_navigation).restored_records == _given(at_open).restored_records
    assert _given(after_navigation).restored_records != _given(restored).restored_records


def _one_record_state() -> dict[str, Any]:
    store = {
        "name": "tokens",
        "keyPath": "id",
        "autoIncrement": False,
        "records": [{"value": {"id": "refresh", "account": "old-account", "expires": 1767225600}}],
        "indexes": [],
    }

    return {
        "cookies": [],
        "origins": [
            {
                "origin": _OWN_ORIGIN,
                "localStorage": [],
                "indexedDB": [{"name": "auth", "version": 1, "stores": [store]}],
            }
        ],
    }


async def test_a_record_a_window_holds_only_through_the_state_it_was_sent_comes_back_identical() -> None:
    # given a window whose own IndexedDB read failed, so its record of the replay is the union of what it
    # read without IndexedDB and the state it was sent
    sent = _one_record_state()

    # when
    read = await _round_trip(sent)

    # then
    union = window_replay_of(StoredReplay(), _SITE, without_indexed_db(read), sent)
    assert _given(read).restored_records == union.restored_records
    assert len(union.restored_records) == 1

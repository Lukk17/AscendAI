"""Data of an old login never mixes into a new login: a window save that keeps the login keeps a login that
landed since the window opened, and a save of a new login drops what the replay gave the window."""

from dataclasses import replace
from typing import Any
from unittest.mock import AsyncMock

from playwright.async_api import Error as PlaywrightError

from src.config.config import settings
from src.reader.browser_guard import BrowserFamily
from src.reader.cloudflare.cookie_manager import (
    PRODUCED_BY_IMPORT,
    PRODUCED_BY_NOVNC,
    CookieManager,
    WindowReplay,
    at_login_wall,
    cookie_manager,
    replay_origins,
    window_replay_of,
)
from src.session.replay_context import ReplayBasis, restore_replay, without_indexed_db

_URL = "https://app.example.com/dashboard"
_SITE = "example.com"
_SITE_ORIGIN = "https://app.example.com"
_PROVIDER = "https://accounts.provider.net"
_MEMORY_KEY = f"{_SITE}:{settings.SESSION_DEFAULT_PROFILE}"


def _fresh() -> CookieManager:
    CookieManager._instance = None
    manager = CookieManager()
    manager._memory_store = {}
    manager.redis_client = None

    return manager


def _cookie(name: str, value: str, domain: str = "app.example.com") -> dict[str, Any]:
    return {"name": name, "value": value, "domain": domain, "path": "/"}


def _login(account: str) -> dict[str, Any]:
    return {
        "cookies": [_cookie("session", account)],
        "origins": [{"origin": _SITE_ORIGIN, "localStorage": [{"name": "token", "value": account}]}],
    }


def _clearance() -> dict[str, Any]:
    return _cookie("cf_clearance", "solved", ".example.com")


async def _open_window(manager: CookieManager) -> WindowReplay:
    replay = await manager.get_replay(_URL, family=BrowserFamily.CHROMIUM, with_auth_digest=True)
    stored = replay.storage_state or {}

    return window_replay_of(replay, _SITE, {**stored, "origins": replay_origins(stored, _SITE).replayed})


async def _save(
    manager: CookieManager, state: dict[str, Any], *, replaces_login: bool, window: WindowReplay | None
) -> WindowReplay:
    return await manager.save_storage_state(
        _URL, state, "ua", None, PRODUCED_BY_NOVNC, replaces_login=replaces_login, window_replay=window
    )


async def _import(manager: CookieManager, state: dict[str, Any]) -> None:
    await manager.save_storage_state(_URL, state, "ua", None, PRODUCED_BY_IMPORT, replaces_login=True)


def _stored(manager: CookieManager) -> dict[str, Any]:
    record: dict[str, Any] = manager._memory_store[_MEMORY_KEY]

    return record


async def test_a_captcha_save_of_a_window_opened_on_an_older_login_keeps_the_login_imported_since() -> None:
    # given
    manager = _fresh()
    await _import(manager, _login("l1"))
    window = await _open_window(manager)
    await _import(manager, _login("l2"))
    capture = _login("l1")
    capture["cookies"] = [*capture["cookies"], _clearance()]

    # when
    await _save(manager, capture, replaces_login=False, window=window)

    # then
    stored = _stored(manager)
    assert stored["auth"]["storage_state"] == _login("l2")
    assert stored["waf"]["storage_state"]["cookies"] == [_clearance()]


async def test_a_second_captcha_save_of_a_window_that_kept_a_newer_login_keeps_it_too() -> None:
    # given
    manager = _fresh()
    await _import(manager, _login("l1"))
    window = await _open_window(manager)
    await _import(manager, _login("l2"))
    handed_back = await _save(manager, _login("l1"), replaces_login=False, window=window)

    # when
    await _save(manager, _login("l1"), replaces_login=False, window=handed_back)

    # then
    assert _stored(manager)["auth"]["storage_state"] == _login("l2")


async def test_a_captcha_save_of_a_window_whose_login_was_cleared_since_stores_only_the_waf_entry() -> None:
    # given
    manager = _fresh()
    await _import(manager, _login("l1"))
    window = await _open_window(manager)
    await manager.clear_session(_URL)
    capture = _login("l1")
    capture["cookies"] = [*capture["cookies"], _clearance()]

    # when
    handed_back = await _save(manager, capture, replaces_login=False, window=window)

    # then
    stored = _stored(manager)
    assert "auth" not in stored
    assert stored["waf"]["storage_state"]["cookies"] == [_clearance()]
    assert handed_back.lost is True


async def test_a_captcha_save_of_a_window_whose_login_a_waf_only_save_replaced_keeps_that_record() -> None:
    # given
    manager = _fresh()
    await _import(manager, _login("l1"))
    window = await _open_window(manager)
    await manager.clear_session(_URL)
    await manager.save_storage_state(
        _URL, {"cookies": [_clearance()], "origins": []}, "ua", None, "4a-patchright"
    )
    waf_only_auth = _stored(manager)["auth"]

    # when
    await _save(manager, _login("l1"), replaces_login=False, window=window)

    # then
    assert _stored(manager)["auth"] == waf_only_auth


async def test_a_captcha_save_of_a_window_whose_login_left_the_store_stores_no_auth_entry() -> None:
    # given
    manager = _fresh()
    await _import(manager, _login("l1"))
    window = await _open_window(manager)
    del manager._memory_store[_MEMORY_KEY]

    # when
    await _save(manager, _login("l1"), replaces_login=False, window=window)

    # then
    assert "auth" not in manager._memory_store.get(_MEMORY_KEY, {})


async def test_a_second_captcha_save_after_the_kept_newer_login_was_cleared_stores_no_auth_entry() -> None:
    # given
    manager = _fresh()
    await _import(manager, _login("l1"))
    window = await _open_window(manager)
    await _import(manager, _login("l2"))
    handed_back = await _save(manager, _login("l1"), replaces_login=False, window=window)
    await manager.clear_session(_URL)
    capture = _login("l1")
    capture["cookies"] = [*capture["cookies"], _clearance()]

    # when
    await _save(manager, capture, replaces_login=False, window=handed_back)

    # then
    stored = _stored(manager)
    assert "auth" not in stored
    assert stored["waf"]["storage_state"]["cookies"] == [_clearance()]


async def test_a_new_login_save_of_a_window_that_lost_its_login_stores_the_new_login() -> None:
    # given
    manager = _fresh()
    await _import(manager, _login("l1"))
    window = await _open_window(manager)
    await manager.clear_session(_URL)
    lost = await _save(manager, _login("l1"), replaces_login=False, window=window)

    # when
    handed_back = await _save(manager, _login("l3"), replaces_login=True, window=lost)

    # then
    assert _stored(manager)["auth"]["storage_state"] == _login("l3")
    assert handed_back.lost is False


_DATA_FAILURE = PlaywrightError(
    "Browser.new_context: Error setting storage state:\nError: Unable to restore IndexedDB: "
    "Failed to execute 'add' on 'IDBObjectStore': The parameter is not a valid key.\n    at restore (utility)"
)


async def test_a_captcha_save_after_the_window_restore_forgot_its_indexed_db_stores_the_capture() -> None:
    # given
    database = {"name": "auth", "version": 1, "stores": []}
    login = _login("l1")
    login["origins"] = [{**login["origins"][0], "indexedDB": [database]}]
    await cookie_manager.save_storage_state(_URL, login, "ua", None, PRODUCED_BY_IMPORT, replaces_login=True)
    replay = await cookie_manager.get_replay(_URL, family=BrowserFamily.CHROMIUM, with_auth_digest=True)
    assert replay.storage_state is not None
    basis = ReplayBasis(replay.auth_digest)
    restore = AsyncMock(side_effect=[_DATA_FAILURE, "context"])
    await restore_replay(
        restore, replay.storage_state, _URL, None, family=BrowserFamily.CHROMIUM, basis=basis
    )
    window = window_replay_of(
        replace(replay, auth_digest=basis.digest), _SITE, without_indexed_db(replay.storage_state)
    )
    capture = _login("l1")
    capture["cookies"] = [*capture["cookies"], _cookie("csrf", "fresh")]

    # when
    await cookie_manager.save_storage_state(
        _URL, capture, "ua", None, PRODUCED_BY_NOVNC, window_replay=window
    )

    # then
    stored = await cookie_manager.get_storage_state(_URL)
    assert stored is not None
    assert [cookie["name"] for cookie in stored["cookies"]] == ["session", "csrf"]


async def test_a_save_without_a_window_over_a_login_with_the_same_names_writes_the_capture() -> None:
    # given
    manager = _fresh()
    await _import(manager, _login("l1"))

    # when
    await _save(manager, _login("l2"), replaces_login=False, window=None)

    # then
    assert _stored(manager)["auth"]["storage_state"] == _login("l2")


def _provider_database(*records: dict[str, Any]) -> dict[str, Any]:
    return {
        "name": "auth",
        "version": 1,
        "stores": [{"name": "tokens", "keyPath": "id", "autoIncrement": False, "records": list(records)}],
    }


def _encoded_record(record_id: str, issued: str) -> dict[str, Any]:
    return {
        "valueEncoded": {
            "o": [{"k": "id", "v": record_id}, {"k": "issued", "v": {"d": issued}}],
            "id": 1,
        }
    }


def _plain_record(record_id: str, account: str) -> dict[str, Any]:
    return {"value": {"id": record_id, "account": account}}


def _provider_origin(items: list[tuple[str, str]], *records: dict[str, Any]) -> dict[str, Any]:
    origin: dict[str, Any] = {
        "origin": _PROVIDER,
        "localStorage": [{"name": name, "value": value} for name, value in items],
    }
    if records:
        origin["indexedDB"] = [_provider_database(*records)]

    return origin


async def _new_login_over(old: dict[str, Any], new: dict[str, Any]) -> dict[str, Any]:
    manager = _fresh()
    await _import(manager, old)
    window = await _open_window(manager)
    await _save(manager, new, replaces_login=True, window=window)
    state: dict[str, Any] = _stored(manager)["auth"]["storage_state"]

    return state


def _with(
    state: dict[str, Any], *, cookies: list[dict[str, Any]], origins: list[dict[str, Any]]
) -> dict[str, Any]:
    return {**state, "cookies": [*state["cookies"], *cookies], "origins": [*state["origins"], *origins]}


async def test_a_new_login_drops_an_other_site_cookie_the_replay_gave_whatever_its_value_now() -> None:
    # given
    rotated = _cookie("SIDTS", "rotated", ".provider.net")
    added = _cookie("NID", "new", ".provider.net")
    old = _with(_login("l1"), cookies=[_cookie("SIDTS", "old", ".provider.net")], origins=[])
    new = _with(_login("l2"), cookies=[rotated, added], origins=[])

    # when
    saved = await _new_login_over(old, new)

    # then
    assert saved["cookies"] == [_cookie("session", "l2"), added]


async def test_a_new_login_drops_an_other_site_item_the_replay_gave_whatever_its_value_now() -> None:
    # given
    old = _with(_login("l1"), cookies=[], origins=[_provider_origin([("token", "old"), ("user", "old")])])
    new = _with(
        _login("l2"), cookies=[], origins=[_provider_origin([("token", "rotated"), ("added", "new")])]
    )

    # when
    saved = await _new_login_over(old, new)

    # then
    assert saved["origins"][1:] == [_provider_origin([("added", "new")])]


async def test_a_new_login_drops_an_other_site_record_the_replay_gave_by_its_key_whatever_its_value() -> None:
    # given
    old_records = (_encoded_record("refresh", "2026-01-01T00:00:00.000Z"), _plain_record("user", "old"))
    new_records = (
        _encoded_record("refresh", "2026-02-02T00:00:00.000Z"),
        _plain_record("user", "rotated"),
        _plain_record("added", "new"),
    )
    old = _with(_login("l1"), cookies=[], origins=[_provider_origin([], *old_records)])
    new = _with(_login("l2"), cookies=[], origins=[_provider_origin([], *new_records)])

    # when
    saved = await _new_login_over(old, new)

    # then
    assert saved["origins"][1:] == [_provider_origin([], _plain_record("added", "new"))]


async def test_a_new_login_drops_an_other_site_origin_it_leaves_empty() -> None:
    # given
    old = _with(
        _login("l1"), cookies=[], origins=[_provider_origin([("token", "old")], _plain_record("u", "a"))]
    )
    new = _with(
        _login("l2"), cookies=[], origins=[_provider_origin([("token", "new")], _plain_record("u", "b"))]
    )

    # when
    saved = await _new_login_over(old, new)

    # then
    assert [origin["origin"] for origin in saved["origins"]] == [_SITE_ORIGIN]


async def test_a_new_login_drops_an_own_site_cookie_the_replay_gave_that_is_unchanged() -> None:
    # given
    legacy = _cookie("sid", "old", "legacy.example.com")
    old = _with(_login("l1"), cookies=[legacy], origins=[])
    new = _with(_login("l2"), cookies=[legacy], origins=[])

    # when
    saved = await _new_login_over(old, new)

    # then
    assert saved["cookies"] == [_cookie("session", "l2")]


async def test_a_new_login_keeps_an_own_site_cookie_with_a_new_value_or_one_the_replay_never_gave() -> None:
    # given
    old = _with(_login("l1"), cookies=[_cookie("sid", "old", "legacy.example.com")], origins=[])
    renewed = _cookie("sid", "new", "legacy.example.com")
    added = _cookie("csrf", "new")
    new = _with(_login("l2"), cookies=[renewed, added], origins=[])

    # when
    saved = await _new_login_over(old, new)

    # then
    assert saved["cookies"] == [_cookie("session", "l2"), renewed, added]


async def test_a_new_login_drops_the_unchanged_own_site_items_and_records_and_keeps_the_changed() -> None:
    # given
    def own(items: list[tuple[str, str]], *records: dict[str, Any]) -> dict[str, Any]:
        return {**_provider_origin(items, *records), "origin": "https://data.example.com"}

    old = _with(
        _login("l1"),
        cookies=[],
        origins=[
            own([("theme", "dark"), ("account", "l1")], _plain_record("a", "l1"), _plain_record("b", "x"))
        ],
    )
    new = _with(
        _login("l2"),
        cookies=[],
        origins=[
            own([("theme", "dark"), ("account", "l2")], _plain_record("a", "l2"), _plain_record("b", "x"))
        ],
    )

    # when
    saved = await _new_login_over(old, new)

    # then
    assert saved["origins"][1:] == [own([("account", "l2")], _plain_record("a", "l2"))]


async def test_a_new_login_keeps_an_own_site_record_whose_key_the_replay_never_gave() -> None:
    # given
    def own(*records: dict[str, Any]) -> dict[str, Any]:
        return {**_provider_origin([], *records), "origin": "https://data.example.com"}

    old = _with(_login("l1"), cookies=[], origins=[own(_plain_record("a", "l1"))])
    new = _with(_login("l2"), cookies=[], origins=[own(_plain_record("a", "l1"), _plain_record("c", "l1"))])

    # when
    saved = await _new_login_over(old, new)

    # then
    assert saved["origins"][1:] == [own(_plain_record("c", "l1"))]


async def test_a_new_login_keeps_a_database_that_held_no_record_before_the_save() -> None:
    # given
    empty = {"origin": _PROVIDER, "localStorage": [], "indexedDB": [_provider_database()]}
    new = _with(_login("l2"), cookies=[], origins=[empty])

    # when
    saved = await _new_login_over(_login("l1"), new)

    # then
    assert saved["origins"][1:] == [empty]


def test_a_window_replay_shows_no_left_out_origin_in_its_repr() -> None:
    # when
    shown = repr(WindowReplay(left_out=("https://secret-provider.net",)))

    # then
    assert "secret-provider" not in shown


def _own_origin(*items: tuple[str, str]) -> dict[str, Any]:
    return {"origin": _SITE_ORIGIN, "localStorage": [{"name": name, "value": value} for name, value in items]}


def _own_records(*records: dict[str, Any]) -> dict[str, Any]:
    return {**_provider_origin([], *records), "origin": _SITE_ORIGIN}


async def _new_login_after_a_wall(
    old: dict[str, Any], walls: list[dict[str, Any]], new: dict[str, Any]
) -> dict[str, Any]:
    manager = _fresh()
    await _import(manager, old)
    window = await _open_window(manager)
    for wall in walls:
        window = at_login_wall(window, wall, _SITE)
    await _save(manager, new, replaces_login=True, window=window)
    state: dict[str, Any] = _stored(manager)["auth"]["storage_state"]

    return state


async def test_a_new_login_drops_an_own_site_token_the_window_rotated_before_the_login() -> None:
    # given
    old = _with(_login("l1"), cookies=[_cookie("refresh", "old")], origins=[])
    wall = _with(_login("l1"), cookies=[_cookie("refresh", "rotated")], origins=[])
    new = _with(_login("l2"), cookies=[_cookie("refresh", "rotated")], origins=[])

    # when
    saved = await _new_login_after_a_wall(old, [wall], new)

    # then
    assert saved["cookies"] == [_cookie("session", "l2")]


async def test_a_new_login_drops_a_last_user_key_the_window_rewrote_before_the_login() -> None:
    # given
    wall = {
        "cookies": [_cookie("session", "l1")],
        "origins": [_own_origin(("token", "l1"), ("last_user", "l1"))],
    }
    new = {
        "cookies": [_cookie("session", "l2")],
        "origins": [_own_origin(("token", "l2"), ("last_user", "l1"))],
    }

    # when
    saved = await _new_login_after_a_wall(_login("l1"), [wall], new)

    # then
    assert saved["origins"] == [_own_origin(("token", "l2"))]


async def test_a_new_login_drops_an_own_site_record_the_window_held_unchanged_at_the_login_wall() -> None:
    # given
    wall = _with(_login("l1"), cookies=[], origins=[_own_records(_plain_record("device", "l1"))])
    new = _with(
        _login("l2"),
        cookies=[],
        origins=[_own_records(_plain_record("device", "l1"), _plain_record("user", "l2"))],
    )

    # when
    saved = await _new_login_after_a_wall(_login("l1"), [wall], new)

    # then
    assert saved["origins"][1:] == [_own_records(_plain_record("user", "l2"))]


async def test_a_new_login_keeps_a_session_cookie_the_login_set_or_changed() -> None:
    # given
    wall = {"cookies": [_cookie("anonymous", "a1"), _cookie("visitor", "v1")], "origins": []}
    new = {
        "cookies": [_cookie("session", "l2"), _cookie("visitor", "v2"), _cookie("anonymous", "a1")],
        "origins": [],
    }

    # when
    saved = await _new_login_after_a_wall({"cookies": [], "origins": []}, [wall], new)

    # then
    assert saved["cookies"] == [_cookie("session", "l2"), _cookie("visitor", "v2")]


async def test_a_new_login_judges_only_the_last_login_wall_the_window_showed() -> None:
    # given
    first_wall = {"cookies": [_cookie("step", "one")], "origins": []}
    last_wall = {"cookies": [_cookie("step", "two")], "origins": []}
    new = {"cookies": [_cookie("session", "l2"), _cookie("step", "one")], "origins": []}

    # when
    saved = await _new_login_after_a_wall({"cookies": [], "origins": []}, [first_wall, last_wall], new)

    # then
    assert saved["cookies"] == [_cookie("session", "l2"), _cookie("step", "one")]


async def test_a_new_login_keeps_an_other_site_entry_the_login_wall_showed_that_the_replay_never_gave() -> (
    None
):
    # given
    provider = _cookie("SID", "provider", ".provider.net")
    wall = {"cookies": [provider], "origins": [_provider_origin([("token", "provider")])]}
    new = _with(_login("l2"), cookies=[provider], origins=[_provider_origin([("token", "provider")])])

    # when
    saved = await _new_login_after_a_wall(_login("l1"), [wall], new)

    # then
    assert saved["cookies"] == [_cookie("session", "l2"), provider]
    assert saved["origins"][1:] == [_provider_origin([("token", "provider")])]


def test_a_window_replay_shows_no_login_wall_entry_in_its_repr() -> None:
    # given
    wall = {
        "cookies": [_cookie("refresh", "secret-cookie")],
        "origins": [
            {
                **_own_records(_plain_record("u", "secret-record")),
                "localStorage": [{"name": "last_user", "value": "secret-item"}],
            }
        ],
    }

    # when
    shown = repr(at_login_wall(WindowReplay(), wall, _SITE))

    # then
    assert "secret" not in shown

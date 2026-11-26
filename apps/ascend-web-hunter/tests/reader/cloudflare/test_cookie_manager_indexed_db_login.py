"""A login the site keeps only in IndexedDB counts as a saved login.

Covered in the store, the auth and WAF split, the session status and the read path.
"""

import time
from typing import Any
from unittest.mock import patch

import pytest

from src.reader.cloudflare.cookie_manager import (
    PRODUCED_BY_NOVNC,
    CookieManager,
    holds_login_state,
    site_indexed_db_entries,
)
from src.session.session_manager import SessionManager

_URL = "https://app.example.com/dashboard"
_SITE = "example.com"
_SITE_ORIGIN = "https://app.example.com"
_THIRD_PARTY_ORIGIN = "https://widgets.thirdparty.net"
_FIREBASE_DB = "firebaseLocalStorageDb"
_FIREBASE_STORE = "firebaseLocalStorage"


def _fresh() -> CookieManager:
    CookieManager._instance = None
    manager = CookieManager()
    manager._memory_store = {}
    manager.redis_client = None

    return manager


def _in_line_record(key: str, token: str) -> dict[str, Any]:
    return {"value": {"fbase_key": key, "value": {"stsTokenManager": {"refreshToken": token}}}}


def _firebase_db(*records: dict[str, Any]) -> dict[str, Any]:
    return {
        "name": _FIREBASE_DB,
        "version": 1,
        "stores": [
            {
                "name": _FIREBASE_STORE,
                "autoIncrement": False,
                "keyPath": "fbase_key",
                "records": list(records),
                "indexes": [],
            }
        ],
    }


def _origin(address: str, *databases: dict[str, Any]) -> dict[str, Any]:
    return {"origin": address, "localStorage": [], "indexedDB": list(databases)}


def _state(*origins: dict[str, Any], cookies: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    return {"cookies": cookies or [], "origins": list(origins)}


def _firebase_login(*keys: str) -> dict[str, Any]:
    return _state(
        _origin(_SITE_ORIGIN, _firebase_db(*(_in_line_record(key, f"{key}-token") for key in keys)))
    )


async def _save_login(manager: CookieManager, state: dict[str, Any]) -> None:
    await manager.save_storage_state(_URL, state, "ua", None, PRODUCED_BY_NOVNC, replaces_login=True)


async def test_an_indexed_db_only_login_is_valid_and_restored_whole() -> None:
    # given
    manager = _fresh()
    state = _firebase_login("firebase:authUser:key:[DEFAULT]")
    await _save_login(manager, state)

    # when
    ttl_remaining = await manager.get_auth_ttl_remaining(_URL)
    restored = await manager.get_storage_state(_URL)

    # then
    assert ttl_remaining > 0
    assert restored == state
    assert await manager.has_valid_login(_URL) is True
    assert await manager.has_auth_state(_URL) is True


async def test_the_waf_split_and_merge_keep_the_indexed_db_beside_the_clearance() -> None:
    # given
    manager = _fresh()
    clearance = {"name": "cf_clearance", "value": "c", "domain": ".example.com", "path": "/"}
    state = _firebase_login("firebase:authUser:key:[DEFAULT]")
    state["cookies"] = [clearance]
    await _save_login(manager, state)

    # when
    record = manager._memory_store["example.com:default"]
    restored = await manager.get_storage_state(_URL)

    # then
    assert record["auth"]["storage_state"]["origins"] == state["origins"]
    assert record["waf"]["storage_state"] == {"cookies": [clearance], "origins": []}
    assert restored == {"cookies": [clearance], "origins": state["origins"]}


@pytest.mark.parametrize(
    "origins",
    [
        [_origin(_THIRD_PARTY_ORIGIN, _firebase_db(_in_line_record("firebase:authUser:k", "t")))],
        [_origin(_SITE_ORIGIN, _firebase_db())],
        [_origin(_SITE_ORIGIN, {"name": "empty", "version": 1, "stores": []})],
        [_origin(_SITE_ORIGIN)],
    ],
    ids=["third-party-origin", "store-without-records", "database-without-stores", "no-database"],
)
async def test_indexed_db_the_site_did_not_fill_is_no_session(origins: list[dict[str, Any]]) -> None:
    # given
    manager = _fresh()
    await _save_login(manager, _state(*origins))

    # when
    ttl_remaining = await manager.get_auth_ttl_remaining(_URL)

    # then
    assert ttl_remaining == 0.0
    assert await manager.get_storage_state(_URL) is None
    assert await manager.has_valid_login(_URL) is False
    assert await manager.has_auth_state(_URL) is False


async def test_an_indexed_db_only_login_still_lapses_at_the_ceiling() -> None:
    # given
    manager = _fresh()
    await _save_login(manager, _firebase_login("firebase:authUser:key:[DEFAULT]"))
    manager._memory_store["example.com:default"]["auth"]["saved_at"] = time.time() - 10_000_000

    # when
    ttl_remaining = await manager.get_auth_ttl_remaining(_URL)

    # then
    assert ttl_remaining == 0.0
    assert await manager.has_auth_state(_URL) is True


async def test_a_capture_without_the_indexed_db_login_keeps_the_stored_login() -> None:
    # given
    manager = _fresh()
    login = _firebase_login("firebase:authUser:key:[DEFAULT]")
    await _save_login(manager, login)

    # when
    await manager.save_storage_state(_URL, _state(_origin(_SITE_ORIGIN)), "ua")

    # then
    assert await manager.has_valid_login(_URL) is True
    assert manager._memory_store["example.com:default"]["auth"]["storage_state"] == login


async def test_a_capture_that_drops_one_of_two_in_line_records_keeps_the_stored_login() -> None:
    # given
    manager = _fresh()
    login = _firebase_login("firebase:authUser:key:[DEFAULT]", "firebase:authUser:key:[SECOND]")
    await _save_login(manager, login)

    # when
    await manager.save_storage_state(_URL, _firebase_login("firebase:authUser:key:[DEFAULT]"), "ua")

    # then
    assert manager._memory_store["example.com:default"]["auth"]["storage_state"] == login


async def test_a_capture_carrying_the_indexed_db_login_forward_replaces_it() -> None:
    # given
    manager = _fresh()
    await _save_login(manager, _firebase_login("firebase:authUser:key:[DEFAULT]"))
    renewed = _firebase_login("firebase:authUser:key:[DEFAULT]")
    renewed["origins"][0]["indexedDB"][0]["stores"][0]["records"][0]["value"]["value"] = {"renewed": True}

    # when
    await manager.save_storage_state(_URL, renewed, "ua")

    # then
    assert manager._memory_store["example.com:default"]["auth"]["storage_state"] == renewed
    assert await manager.has_valid_login(_URL) is True


async def test_session_status_and_validate_accept_an_indexed_db_only_login() -> None:
    # given
    manager = _fresh()
    await _save_login(manager, _firebase_login("firebase:authUser:key:[DEFAULT]"))
    session_manager = SessionManager()

    # when
    with patch("src.session.session_manager.cookie_manager", manager):
        info = await session_manager.status(_URL)
        valid = await session_manager.validate(_URL)

    # then
    assert info.status == "active"
    assert valid is True


async def test_the_read_path_does_not_gate_a_valid_indexed_db_only_login() -> None:
    # given
    from src.reader.web_reader import WebReader

    manager = _fresh()
    await _save_login(manager, _firebase_login("firebase:authUser:key:[DEFAULT]"))

    # when
    with (
        patch("src.reader.web_reader.cookie_manager", manager),
        patch("src.session.session_manager.cookie_manager", manager),
    ):
        expired = await WebReader._session_expired(_URL, None)

    # then
    assert expired is False


def test_an_out_of_line_key_names_the_record() -> None:
    # given
    database = {
        "name": "auth",
        "version": 3,
        "stores": [
            {
                "name": "tokens",
                "autoIncrement": True,
                "records": [{"key": 7, "value": "a"}, {"keyEncoded": {"d": 1}, "valueEncoded": {"v": 2}}],
                "indexes": [],
            }
        ],
    }

    # when
    entries = site_indexed_db_entries(_state(_origin(_SITE_ORIGIN, database)), _SITE)

    # then
    assert entries == {
        ("indexedDB", _SITE_ORIGIN, '["auth", "tokens", 7]', '"a"'),
        ("indexedDB", _SITE_ORIGIN, '["auth", "tokens", {"d": 1}]', '{"v": 2}'),
    }


@pytest.mark.parametrize(
    ("store_key_path", "value", "expected_key"),
    [
        pytest.param({"keyPath": "user.id"}, {"user": {"id": "u1"}}, '"u1"', id="dotted-path"),
        pytest.param({"keyPathArray": ["a", "b"]}, {"a": 1, "b": 2}, "[1, 2]", id="compound-path"),
        pytest.param({"keyPath": "missing"}, {"other": 1}, "null", id="absent-key"),
        pytest.param({"keyPath": "id"}, "not-an-object", "null", id="scalar-value"),
        pytest.param({}, {"id": 1}, "null", id="no-key-at-all"),
    ],
)
def test_an_in_line_key_is_read_from_the_value(
    store_key_path: dict[str, Any], value: Any, expected_key: str
) -> None:
    # given
    store = {
        "name": "s",
        "autoIncrement": False,
        "records": [{"value": value}],
        "indexes": [],
        **store_key_path,
    }
    state = _state(_origin(_SITE_ORIGIN, {"name": "d", "version": 1, "stores": [store]}))

    # when
    entries = site_indexed_db_entries(state, _SITE)

    # then
    assert {entry[2] for entry in entries} == {f'["d", "s", {expected_key}]'}


def test_an_origin_with_a_null_indexed_db_holds_no_login_state() -> None:
    # given
    state = _state({"origin": _SITE_ORIGIN, "localStorage": [], "indexedDB": None})

    # when / then
    assert holds_login_state(state, _SITE) is False


def _plain_db(name: str) -> dict[str, Any]:
    return {
        "name": name,
        "version": 1,
        "stores": [
            {
                "name": "store",
                "autoIncrement": False,
                "records": [{"key": "entry", "value": {"heartbeats": [{"date": "2026-11-26"}]}}],
                "indexes": [],
            }
        ],
    }


_FIREBASE_NON_LOGIN_DATABASES = [
    "firebase-heartbeat-database",
    "firebase-installations-database",
    "firebase-messaging-database",
    "fcm_token_details_db",
    "fcm_vapid_details_db",
    "firebase-app-check-database",
    "firebase_remote_config",
    "validate-browser-context-for-indexeddb-analytics-module",
    "firestore/[DEFAULT]/shop-project/main",
]


@pytest.mark.parametrize("database_name", _FIREBASE_NON_LOGIN_DATABASES)
async def test_a_firebase_database_that_holds_no_login_is_no_session(database_name: str) -> None:
    # given
    manager = _fresh()
    state = _state(_origin(_SITE_ORIGIN, _plain_db(database_name)))
    await _save_login(manager, state)

    # when
    ttl_remaining = await manager.get_auth_ttl_remaining(_URL)

    # then
    assert holds_login_state(state, _SITE) is False
    assert site_indexed_db_entries(state, _SITE) == set()
    assert ttl_remaining == 0.0
    assert await manager.get_storage_state(_URL) is None
    assert await manager.has_valid_login(_URL) is False


@pytest.mark.parametrize(
    "database_name",
    [
        pytest.param("firebase-heartbeat", id="name-cut-short"),
        pytest.param("my-firestore/cache", id="prefix-inside-the-name"),
        pytest.param("app-session", id="site-database"),
    ],
)
def test_a_database_named_like_but_not_as_a_firebase_one_still_counts(database_name: str) -> None:
    # given
    state = _state(_origin(_SITE_ORIGIN, _plain_db(database_name)))

    # when / then
    assert holds_login_state(state, _SITE) is True


async def test_the_firebase_login_database_beside_the_non_login_ones_is_a_session() -> None:
    # given
    manager = _fresh()
    state = _state(
        _origin(
            _SITE_ORIGIN,
            _plain_db("firebase-heartbeat-database"),
            _plain_db("firebase-installations-database"),
            _firebase_db(_in_line_record("firebase:authUser:key:[DEFAULT]", "t")),
        )
    )
    await _save_login(manager, state)

    # when
    entries = site_indexed_db_entries(state, _SITE)

    # then
    assert {entry[2] for entry in entries} == {
        f'["{_FIREBASE_DB}", "{_FIREBASE_STORE}", "firebase:authUser:key:[DEFAULT]"]'
    }
    assert await manager.has_valid_login(_URL) is True
    assert await manager.get_storage_state(_URL) == state


async def test_a_capture_without_the_heartbeat_database_still_replaces_the_login() -> None:
    # given
    manager = _fresh()
    login = _firebase_login("firebase:authUser:key:[DEFAULT]")
    login["origins"][0]["indexedDB"].append(_plain_db("firebase-heartbeat-database"))
    await _save_login(manager, login)
    renewed = _firebase_login("firebase:authUser:key:[DEFAULT]")

    # when
    await manager.save_storage_state(_URL, renewed, "ua")

    # then
    assert manager._memory_store["example.com:default"]["auth"]["storage_state"] == renewed


def test_holds_login_state_stops_at_the_first_login_record_without_serializing_the_rest() -> None:
    # given a site record, then a record no JSON encoder can write
    unserializable = {"value": {"fbase_key": "other", "value": object()}}
    state = {
        "cookies": [],
        "origins": [_origin(_SITE_ORIGIN, _firebase_db(_in_line_record("k", "t"), unserializable))],
    }

    # when
    held = holds_login_state(state, _SITE)

    # then
    assert held is True

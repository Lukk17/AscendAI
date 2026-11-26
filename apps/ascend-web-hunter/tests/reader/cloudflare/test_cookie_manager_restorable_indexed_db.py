"""A saved capture holds only the IndexedDB records Playwright can restore, whichever path saved it."""

import logging
from typing import Any

import pytest

from src.config.config import settings
from src.reader.cloudflare.cookie_manager import PRODUCED_BY_NOVNC, CookieManager

_URL = "https://app.example.com/dashboard"
_ORIGIN = "https://app.example.com"
_LOGIN_RECORD = {"key": "login", "value": "secret-login-token"}
_FALSY_KEY_RECORD = {"value": "secret-value-of-key-zero"}


def _fresh() -> CookieManager:
    CookieManager._instance = None
    manager = CookieManager()
    manager._memory_store = {}
    manager.redis_client = None

    return manager


def _database(name: str, records: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "name": name,
        "version": 1,
        "stores": [{"name": "store", "autoIncrement": False, "records": records, "indexes": []}],
    }


def _capture(*databases: dict[str, Any]) -> dict[str, Any]:
    return {
        "cookies": [{"name": "session", "value": "s", "domain": "app.example.com", "path": "/"}],
        "origins": [{"origin": _ORIGIN, "localStorage": [], "indexedDB": list(databases)}],
    }


def _stored_databases(manager: CookieManager) -> list[dict[str, Any]]:
    record = manager._memory_store[f"example.com:{settings.SESSION_DEFAULT_PROFILE}"]
    databases: list[dict[str, Any]] = record["auth"]["storage_state"]["origins"][0]["indexedDB"]

    return databases


async def test_a_capture_is_saved_without_the_records_playwright_cannot_restore(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # given
    manager = _fresh()
    capture = _capture(
        _database("first", [_FALSY_KEY_RECORD, _LOGIN_RECORD]),
        _database("second", [dict(_FALSY_KEY_RECORD)]),
        _database("clean", [_LOGIN_RECORD]),
    )

    # when
    with caplog.at_level(logging.WARNING, logger="src.reader.cloudflare.cookie_manager"):
        await manager.save_storage_state(_URL, capture, None, None, PRODUCED_BY_NOVNC, replaces_login=True)

    # then
    assert [database["stores"][0]["records"] for database in _stored_databases(manager)] == [
        [_LOGIN_RECORD],
        [],
        [_LOGIN_RECORD],
    ]
    warnings = [record for record in caplog.records if "IndexedDB" in record.getMessage()]
    assert len(warnings) == 1
    assert "example.com" in warnings[0].getMessage()
    assert " 2 " in warnings[0].getMessage()
    assert "secret" not in caplog.text


async def test_a_capture_playwright_restores_whole_is_saved_whole_and_logs_nothing(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # given
    manager = _fresh()
    capture = _capture(_database("clean", [_LOGIN_RECORD]))

    # when
    with caplog.at_level(logging.WARNING, logger="src.reader.cloudflare.cookie_manager"):
        await manager.save_storage_state(_URL, capture, None, None, PRODUCED_BY_NOVNC, replaces_login=True)

    # then
    assert _stored_databases(manager) == capture["origins"][0]["indexedDB"]
    assert "IndexedDB" not in caplog.text


def _stored_auth(manager: CookieManager) -> dict[str, Any]:
    auth: dict[str, Any] = manager._memory_store[f"example.com:{settings.SESSION_DEFAULT_PROFILE}"]["auth"]

    return auth


async def test_a_replay_playwright_could_not_restore_removes_that_indexed_db_and_keeps_the_rest(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # given
    manager = _fresh()
    capture = _capture(_database("first", [_LOGIN_RECORD]))
    capture["origins"][0]["localStorage"] = [{"name": "token", "value": "secret-local-storage"}]
    capture["origins"].append({"origin": "https://auth.example.com", "localStorage": [], "indexedDB": []})
    await manager.save_storage_state(_URL, capture, None, None, PRODUCED_BY_NOVNC, replaces_login=True)
    before = dict(_stored_auth(manager))
    replayed = await manager.get_storage_state(_URL)
    assert replayed is not None

    # when
    with caplog.at_level(logging.WARNING, logger="src.reader.cloudflare.cookie_manager"):
        await manager.forget_unrestorable_indexed_db(_URL, None, replayed)

    # then
    after = _stored_auth(manager)
    assert after["storage_state"] == {
        "cookies": capture["cookies"],
        "origins": [
            {"origin": _ORIGIN, "localStorage": [{"name": "token", "value": "secret-local-storage"}]},
            {"origin": "https://auth.example.com", "localStorage": [], "indexedDB": []},
        ],
    }
    assert {name: value for name, value in after.items() if name != "storage_state"} == {
        name: value for name, value in before.items() if name != "storage_state"
    }
    assert await manager.has_valid_login(_URL) is True
    warnings = [record.getMessage() for record in caplog.records if "IndexedDB" in record.getMessage()]
    assert len(warnings) == 1
    assert "example.com" in warnings[0]
    assert " 1 origins" in warnings[0]
    assert "secret" not in caplog.text


async def test_an_indexed_db_saved_since_the_failed_replay_is_kept(caplog: pytest.LogCaptureFixture) -> None:
    # given
    manager = _fresh()
    await manager.save_storage_state(
        _URL,
        _capture(_database("first", [_LOGIN_RECORD])),
        None,
        None,
        PRODUCED_BY_NOVNC,
        replaces_login=True,
    )
    replayed = await manager.get_storage_state(_URL)
    assert replayed is not None
    newer = _capture(_database("first", [{"key": "login", "value": "newer-login"}]))
    await manager.save_storage_state(_URL, newer, None, None, PRODUCED_BY_NOVNC, replaces_login=True)

    # when
    with caplog.at_level(logging.WARNING, logger="src.reader.cloudflare.cookie_manager"):
        await manager.forget_unrestorable_indexed_db(_URL, None, replayed)

    # then
    assert _stored_databases(manager) == newer["origins"][0]["indexedDB"]
    assert "IndexedDB" not in caplog.text


@pytest.mark.parametrize(
    "record",
    [None, {"waf": {"storage_state": {"cookies": [], "origins": []}}}],
    ids=["no-stored-session", "no-stored-login"],
)
async def test_a_failed_replay_with_no_stored_login_changes_nothing(record: dict[str, Any] | None) -> None:
    # given
    manager = _fresh()
    key = f"example.com:{settings.SESSION_DEFAULT_PROFILE}"
    if record is not None:
        manager._memory_store[key] = record

    # when
    await manager.forget_unrestorable_indexed_db(_URL, None, _capture(_database("first", [_LOGIN_RECORD])))

    # then
    assert manager._memory_store.get(key) == record

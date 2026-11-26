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

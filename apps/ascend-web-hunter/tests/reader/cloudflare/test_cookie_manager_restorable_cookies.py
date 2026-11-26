"""A saved capture holds only the cookies Chromium and Camoufox can both restore."""

import logging
from typing import Any

import pytest

from src.reader.cloudflare.cookie_manager import PRODUCED_BY_NOVNC, CookieManager

_URL = "https://app.example.com/dashboard"
_PROFILE = "work"


def _fresh() -> CookieManager:
    CookieManager._instance = None
    manager = CookieManager()
    manager._memory_store = {}
    manager.redis_client = None

    return manager


def _cookie(name: str, value: str, **fields: Any) -> dict[str, Any]:
    return {
        "name": name,
        "value": value,
        "domain": ".example.com",
        "path": "/",
        "expires": -1,
        "httpOnly": False,
        "secure": True,
        "sameSite": "Lax",
        **fields,
    }


def _stored_cookie_names(manager: CookieManager, entry: str) -> list[str]:
    record = manager._memory_store[f"example.com:{_PROFILE}"]

    return [cookie["name"] for cookie in record[entry]["storage_state"]["cookies"]]


async def test_a_capture_is_saved_without_the_cookies_a_browser_cannot_restore(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # given
    manager = _fresh()
    capture = {
        "cookies": [
            _cookie("session", "s"),
            _cookie("tabbed", "secret-one\tsecret-two"),
            _cookie("__Http-token", "secret-http"),
            _cookie("cf_clearance", "c"),
            _cookie("__cf_bm", " secret-spaced"),
        ],
        "origins": [],
    }

    # when
    with caplog.at_level(logging.WARNING, logger="src.reader.cloudflare.cookie_manager"):
        await manager.save_storage_state(
            _URL, capture, None, _PROFILE, PRODUCED_BY_NOVNC, replaces_login=True
        )

    # then
    assert _stored_cookie_names(manager, "auth") == ["session"]
    assert _stored_cookie_names(manager, "waf") == ["cf_clearance"]
    warnings = [record.getMessage() for record in caplog.records if "cookies" in record.getMessage()]
    assert len(warnings) == 1
    assert "example.com" in warnings[0]
    assert f"profile={_PROFILE}" in warnings[0]
    assert " 3 " in warnings[0]
    assert "secret" not in caplog.text


async def test_a_capture_whose_cookies_all_restore_is_saved_whole_and_logs_nothing(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # given
    manager = _fresh()
    capture = {
        "cookies": [_cookie("session", 'a b, "c" \\ zażółć'), _cookie("cf_clearance", "c")],
        "origins": [],
    }

    # when
    with caplog.at_level(logging.WARNING, logger="src.reader.cloudflare.cookie_manager"):
        await manager.save_storage_state(
            _URL, capture, None, _PROFILE, PRODUCED_BY_NOVNC, replaces_login=True
        )

    # then
    record = manager._memory_store[f"example.com:{_PROFILE}"]
    assert record["auth"]["storage_state"]["cookies"] == [capture["cookies"][0]]
    assert record["waf"]["storage_state"]["cookies"] == [capture["cookies"][1]]
    assert "cookies" not in caplog.text


async def test_a_capture_without_a_restorable_cookie_keeps_the_stored_login() -> None:
    # given
    manager = _fresh()
    login = {"cookies": [_cookie("session", "s")], "origins": []}
    await manager.save_storage_state(_URL, login, None, _PROFILE, PRODUCED_BY_NOVNC, replaces_login=True)

    # when
    await manager.save_storage_state(
        _URL, {"cookies": [_cookie("session", "s\tt")], "origins": []}, None, _PROFILE, PRODUCED_BY_NOVNC
    )

    # then
    stored = manager._memory_store[f"example.com:{_PROFILE}"]["auth"]["storage_state"]["cookies"]
    assert stored == login["cookies"]

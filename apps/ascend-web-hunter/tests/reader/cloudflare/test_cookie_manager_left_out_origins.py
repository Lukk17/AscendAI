"""A save that does not replace the login keeps the origins of other sites a replay left out."""

import json
import logging
import time
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import fakeredis
import fakeredis.aioredis
import pytest

from src.config.config import settings
from src.reader.cloudflare import cookie_manager as cookie_manager_module
from src.reader.cloudflare.cookie_manager import PRODUCED_BY_NOVNC, CookieManager

_URL = "https://app.example.com/dashboard"
_SITE_ORIGIN = "https://app.example.com"
_OLD_OWN_SITE_ORIGIN = "https://old.example.com"
_COOKIE = {"name": "session", "value": "s", "domain": "app.example.com", "path": "/"}
_OTHER_SITE_CAP = "src.reader.cloudflare.cookie_manager.settings.SESSION_REPLAY_MAX_OTHER_SITE_ORIGINS"
_MEMORY_KEY = f"example.com:{settings.SESSION_DEFAULT_PROFILE}"
_REDIS_KEY = f"session:example.com:{settings.SESSION_DEFAULT_PROFILE}"
_CAP = 1


def _fresh() -> CookieManager:
    CookieManager._instance = None
    manager = CookieManager()
    manager._memory_store = {}
    manager.redis_client = None

    return manager


def _with_redis() -> tuple[CookieManager, fakeredis.FakeRedis]:
    server = fakeredis.FakeServer()
    manager = _fresh()
    manager.redis_client = fakeredis.aioredis.FakeRedis(server=server, decode_responses=True)

    return manager, fakeredis.FakeRedis(server=server, decode_responses=True)


def _origin(address: str, value: str = "stored") -> dict[str, Any]:
    return {"origin": address, "localStorage": [{"name": "token", "value": value}]}


def _other_site(number: int, value: str = "stored") -> dict[str, Any]:
    return _origin(f"https://login{number}.provider{number}.net", value)


def _stored_login() -> dict[str, Any]:
    return {
        "cookies": [_COOKIE],
        "origins": [
            _origin(_SITE_ORIGIN),
            {"origin": _OLD_OWN_SITE_ORIGIN, "localStorage": [{"name": "_ga", "value": "stored"}]},
            _other_site(0),
            _other_site(1),
            _other_site(2),
        ],
    }


def _window_state(*origins: dict[str, Any]) -> dict[str, Any]:
    return {"cookies": [_COOKIE], "origins": [_origin(_SITE_ORIGIN, "window"), *origins]}


async def _save(manager: CookieManager, state: dict[str, Any], *, replaces_login: bool) -> None:
    with patch(_OTHER_SITE_CAP, _CAP):
        await manager.save_storage_state(
            _URL, state, "ua", None, PRODUCED_BY_NOVNC, replaces_login=replaces_login
        )


def _stored_origins(record: dict[str, Any]) -> list[dict[str, Any]]:
    origins: list[dict[str, Any]] = record["auth"]["storage_state"]["origins"]

    return origins


async def test_a_captcha_save_keeps_the_other_sites_the_replay_left_out_after_the_window_origins() -> None:
    # given
    manager = _fresh()
    await _save(manager, _stored_login(), replaces_login=True)

    # when
    await _save(manager, _window_state(_other_site(0, "window")), replaces_login=False)

    # then
    assert _stored_origins(manager._memory_store[_MEMORY_KEY]) == [
        _origin(_SITE_ORIGIN, "window"),
        _other_site(0, "window"),
        _other_site(1),
        _other_site(2),
    ]


async def test_a_captcha_save_takes_an_origin_the_window_holds_from_the_window_only() -> None:
    # given
    manager = _fresh()
    await _save(manager, _stored_login(), replaces_login=True)

    # when
    await _save(
        manager, _window_state(_other_site(0, "window"), _other_site(2, "window")), replaces_login=False
    )

    # then
    assert _stored_origins(manager._memory_store[_MEMORY_KEY]) == [
        _origin(_SITE_ORIGIN, "window"),
        _other_site(0, "window"),
        _other_site(2, "window"),
        _other_site(1),
    ]


async def test_a_captcha_save_carries_no_origin_the_replay_restored_and_the_window_lost() -> None:
    # given
    manager = _fresh()
    await _save(manager, _stored_login(), replaces_login=True)

    # when
    await _save(manager, _window_state(), replaces_login=False)

    # then
    assert _other_site(0) not in _stored_origins(manager._memory_store[_MEMORY_KEY])


async def test_a_captcha_save_takes_the_origins_of_the_own_site_from_the_window_only() -> None:
    # given
    manager = _fresh()
    await _save(manager, _stored_login(), replaces_login=True)

    # when
    await _save(manager, _window_state(_other_site(0, "window")), replaces_login=False)

    # then
    addresses = [origin["origin"] for origin in _stored_origins(manager._memory_store[_MEMORY_KEY])]
    assert _OLD_OWN_SITE_ORIGIN not in addresses
    assert addresses.count(_SITE_ORIGIN) == 1


async def test_a_save_of_a_new_login_keeps_no_origin_the_replay_left_out() -> None:
    # given
    manager = _fresh()
    await _save(manager, _stored_login(), replaces_login=True)
    window = _window_state(_other_site(0, "window"))

    # when
    await _save(manager, window, replaces_login=True)

    # then
    assert _stored_origins(manager._memory_store[_MEMORY_KEY]) == window["origins"]


async def test_a_captcha_save_over_an_expired_login_keeps_no_origin_of_it() -> None:
    # given
    manager = _fresh()
    await _save(manager, _stored_login(), replaces_login=True)
    manager._memory_store[_MEMORY_KEY]["auth"]["saved_at"] = (
        time.time() - settings.SESSION_AUTH_TTL_SECONDS - 1
    )
    window = _window_state(_other_site(0, "window"))

    # when
    await _save(manager, window, replaces_login=False)

    # then
    assert _stored_origins(manager._memory_store[_MEMORY_KEY]) == window["origins"]


async def test_a_captcha_save_logs_how_many_origins_it_kept_and_no_key_or_value(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # given
    manager = _fresh()
    await _save(manager, _stored_login(), replaces_login=True)

    # when
    with caplog.at_level(logging.INFO, logger="src.reader.cloudflare.cookie_manager"):
        await _save(manager, _window_state(_other_site(0, "window")), replaces_login=False)

    # then
    kept = [record.getMessage() for record in caplog.records if "left out" in record.getMessage()]
    assert kept == [
        "[CookieManager] Kept 2 origins of other sites the replay of example.com "
        f"(profile={settings.SESSION_DEFAULT_PROFILE}) left out"
    ]
    assert "token" not in caplog.text
    assert "stored" not in caplog.text


def _raw(direct: fakeredis.FakeRedis) -> str:
    raw = direct.get(_REDIS_KEY)
    assert isinstance(raw, str)

    return raw


async def test_a_captcha_save_in_redis_keeps_the_left_out_origins_and_the_session_lifetime() -> None:
    # given
    manager, direct = _with_redis()
    await _save(manager, _stored_login(), replaces_login=True)
    direct.expire(_REDIS_KEY, 600)

    # when
    await _save(manager, _window_state(_other_site(0, "window")), replaces_login=False)

    # then
    assert _stored_origins(json.loads(_raw(direct)))[2:] == [_other_site(1), _other_site(2)]
    assert 600 < direct.ttl(_REDIS_KEY) <= settings.SESSION_AUTH_TTL_SECONDS


async def test_a_save_that_lands_while_a_captcha_save_merges_in_redis_is_kept() -> None:
    # given
    manager, direct = _with_redis()
    await _save(manager, _stored_login(), replaces_login=True)
    landed = json.loads(_raw(direct))
    landed["auth"]["storage_state"]["origins"].append(_other_site(3, "landed"))
    landed["waf"] = {"storage_state": {"cookies": [], "origins": []}, "saved_at": time.time()}
    real = CookieManager._left_out_origins
    landings: list[str] = []

    def a_save_lands_first(stored_auth: dict[str, Any] | None, *args: Any) -> list[dict[str, Any]]:
        if not landings:
            landings.append(json.dumps(landed))
            direct.set(_REDIS_KEY, landings[0])

        return real(stored_auth, *args)

    # when
    with patch.object(CookieManager, "_left_out_origins", side_effect=a_save_lands_first):
        await _save(manager, _window_state(_other_site(0, "window")), replaces_login=False)

    # then
    stored = json.loads(_raw(direct))
    assert _stored_origins(stored)[2:] == [_other_site(1), _other_site(2), _other_site(3, "landed")]
    assert stored["waf"] == landed["waf"]


async def test_a_captcha_save_over_a_session_that_changes_on_every_attempt_saves_over_it(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # given
    manager, direct = _with_redis()
    await _save(manager, _stored_login(), replaces_login=True)
    real = CookieManager._left_out_origins
    stored = json.loads(_raw(direct))
    landings: list[str] = []

    def a_save_lands_each_time(stored_auth: dict[str, Any] | None, *args: Any) -> list[dict[str, Any]]:
        landings.append(json.dumps({**stored, "landed": len(landings)}))
        direct.set(_REDIS_KEY, landings[-1])

        return real(stored_auth, *args)

    # when
    with (
        caplog.at_level(logging.WARNING, logger="src.reader.cloudflare.cookie_manager"),
        patch.object(CookieManager, "_left_out_origins", side_effect=a_save_lands_each_time),
    ):
        await _save(manager, _window_state(_other_site(0, "window")), replaces_login=False)

    # then
    saved = json.loads(_raw(direct))
    assert _stored_origins(saved)[0] == _origin(_SITE_ORIGIN, "window")
    assert _stored_origins(saved)[2:] == [_other_site(1), _other_site(2)]
    assert "landed" not in saved
    warnings = [record.getMessage() for record in caplog.records if record.levelno >= logging.WARNING]
    assert warnings == [
        "[CookieManager] Saved the session of example.com "
        f"(profile={settings.SESSION_DEFAULT_PROFILE}) over the stored one: it changed during each of "
        f"{cookie_manager_module.SAVE_UNCHANGED_ATTEMPTS} attempts to merge it"
    ]


async def test_a_redis_failure_while_a_captcha_save_merges_saves_to_memory(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # given
    manager = _fresh()
    await _save(manager, _stored_login(), replaces_login=True)
    broken = MagicMock()
    broken.get = AsyncMock(side_effect=ConnectionError("redis is down"))
    broken.set = AsyncMock(side_effect=ConnectionError("redis is down"))
    manager.redis_client = broken

    # when
    with caplog.at_level(logging.WARNING, logger="src.reader.cloudflare.cookie_manager"):
        await _save(manager, _window_state(_other_site(0, "window")), replaces_login=False)

    # then
    assert _stored_origins(manager._memory_store[_MEMORY_KEY])[2:] == [_other_site(1), _other_site(2)]
    assert "redis is down" in caplog.text

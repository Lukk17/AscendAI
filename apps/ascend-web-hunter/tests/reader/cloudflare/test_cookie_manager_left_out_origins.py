"""A save that does not replace the login keeps the origins of other sites its window's replay left out,
and a save of a new login keeps nothing of the old one the window was given."""

import json
import logging
import time
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import fakeredis
import fakeredis.aioredis
import pytest

from src.config.config import settings
from src.reader.browser_guard import BrowserFamily
from src.reader.cloudflare import cookie_manager as cookie_manager_module
from src.reader.cloudflare.cookie_manager import (
    PRODUCED_BY_IMPORT,
    PRODUCED_BY_NOVNC,
    CookieManager,
    WindowReplay,
    _Capture,
    replay_origins,
    window_replay_of,
)
from src.session.tenant_sessions import stored_sessions_for

_URL = "https://app.example.com/dashboard"
_SITE = "example.com"
_SITE_ORIGIN = "https://app.example.com"
_OLD_OWN_SITE_ORIGIN = "https://old.example.com"
_COOKIE = {"name": "session", "value": "s", "domain": "app.example.com", "path": "/"}
_OTHER_SITE_CAP = "src.reader.cloudflare.cookie_manager.settings.SESSION_REPLAY_MAX_OTHER_SITE_ORIGINS"
_MEMORY_KEY = f"{_SITE}:{settings.SESSION_DEFAULT_PROFILE}"
_REDIS_KEY = f"session:{_SITE}:{settings.SESSION_DEFAULT_PROFILE}"
_CAP = 2
_DATABASE = {"name": "auth", "version": 1, "stores": []}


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


def _other_site(number: int, value: str = "stored", provider: str = "provider") -> dict[str, Any]:
    return _origin(f"https://login{number}.{provider}{number}.net", value)


def _stored_login(other_sites: int = 4, provider: str = "provider", value: str = "stored") -> dict[str, Any]:
    return {
        "cookies": [_COOKIE],
        "origins": [
            _origin(_SITE_ORIGIN, value),
            {"origin": _OLD_OWN_SITE_ORIGIN, "localStorage": [{"name": "_ga", "value": value}]},
            *(_other_site(number, value, provider) for number in range(other_sites)),
        ],
    }


def _window_state(*origins: dict[str, Any]) -> dict[str, Any]:
    return {"cookies": [_COOKIE], "origins": [_origin(_SITE_ORIGIN, "window"), *origins]}


async def _open_window(manager: CookieManager) -> WindowReplay:
    with patch(_OTHER_SITE_CAP, _CAP):
        replay = await manager.get_replay(_URL, family=BrowserFamily.CHROMIUM)
        stored = replay.storage_state or {}

        return window_replay_of(replay, _SITE, {**stored, "origins": replay_origins(stored, _SITE).replayed})


async def _save(
    manager: CookieManager,
    state: dict[str, Any],
    *,
    replaces_login: bool,
    window: WindowReplay | None = None,
) -> None:
    with patch(_OTHER_SITE_CAP, _CAP):
        await manager.save_storage_state(
            _URL, state, "ua", None, PRODUCED_BY_NOVNC, replaces_login=replaces_login, window_replay=window
        )


async def _captcha_save(manager: CookieManager, state: dict[str, Any]) -> None:
    await _save(manager, state, replaces_login=False, window=await _open_window(manager))


def _stored_origins(record: dict[str, Any]) -> list[dict[str, Any]]:
    origins: list[dict[str, Any]] = record["auth"]["storage_state"]["origins"]

    return origins


def _addresses(record: dict[str, Any]) -> list[str]:
    return [origin["origin"] for origin in _stored_origins(record)]


async def test_a_captcha_save_keeps_the_other_sites_the_replay_left_out_after_the_window_origins() -> None:
    # given
    manager = _fresh()
    await _save(manager, _stored_login(), replaces_login=True)

    # when
    await _captcha_save(manager, _window_state(_other_site(0, "window"), _other_site(1, "window")))

    # then
    assert _stored_origins(manager._memory_store[_MEMORY_KEY]) == [
        _origin(_SITE_ORIGIN, "window"),
        _other_site(0, "window"),
        _other_site(1, "window"),
        _other_site(2),
        _other_site(3),
    ]


async def test_a_captcha_save_takes_an_origin_the_window_holds_from_the_window_only() -> None:
    # given
    manager = _fresh()
    await _save(manager, _stored_login(), replaces_login=True)

    # when
    await _captcha_save(manager, _window_state(_other_site(0, "window"), _other_site(2, "window")))

    # then
    assert _stored_origins(manager._memory_store[_MEMORY_KEY]) == [
        _origin(_SITE_ORIGIN, "window"),
        _other_site(0, "window"),
        _other_site(2, "window"),
        _other_site(3),
    ]


async def test_a_captcha_save_carries_no_origin_the_replay_restored_and_the_window_lost() -> None:
    # given
    manager = _fresh()
    await _save(manager, _stored_login(), replaces_login=True)

    # when
    await _captcha_save(manager, _window_state())

    # then
    stored = _stored_origins(manager._memory_store[_MEMORY_KEY])
    assert _other_site(0) not in stored
    assert _other_site(1) not in stored


async def test_a_captcha_save_takes_the_origins_of_the_own_site_from_the_window_only() -> None:
    # given
    manager = _fresh()
    await _save(manager, _stored_login(), replaces_login=True)

    # when
    await _captcha_save(manager, _window_state(_other_site(0, "window")))

    # then
    addresses = _addresses(manager._memory_store[_MEMORY_KEY])
    assert _OLD_OWN_SITE_ORIGIN not in addresses
    assert addresses.count(_SITE_ORIGIN) == 1


async def test_a_captcha_save_carries_at_most_the_other_site_cap_of_left_out_origins_in_stored_order() -> (
    None
):
    # given
    manager = _fresh()
    await _save(manager, _stored_login(other_sites=6), replaces_login=True)

    # when
    await _captcha_save(manager, _window_state(_other_site(0, "window"), _other_site(1, "window")))

    # then
    assert _stored_origins(manager._memory_store[_MEMORY_KEY])[3:] == [_other_site(2), _other_site(3)]


async def test_a_captcha_save_without_a_window_replay_carries_nothing() -> None:
    # given
    manager = _fresh()
    await _save(manager, _stored_login(), replaces_login=True)
    window = _window_state(_other_site(0, "window"))

    # when
    await _save(manager, window, replaces_login=False)

    # then
    assert _stored_origins(manager._memory_store[_MEMORY_KEY]) == window["origins"]


async def test_a_captcha_save_after_a_forget_of_the_replayed_indexed_db_carries_nothing() -> None:
    # given
    manager = _fresh()
    login = _stored_login()
    login["origins"][0] = {**login["origins"][0], "indexedDB": [_DATABASE]}
    await _save(manager, login, replaces_login=True)
    window = await _open_window(manager)
    await manager.forget_unrestorable_indexed_db(_URL, None, login)
    state = _window_state(_other_site(0, "window"))

    # when
    await _save(manager, state, replaces_login=False, window=window)

    # then
    assert _stored_origins(manager._memory_store[_MEMORY_KEY]) == state["origins"]


async def test_a_captcha_save_after_another_login_landed_carries_none_of_its_origins() -> None:
    # given
    manager = _fresh()
    await _save(manager, _stored_login(), replaces_login=True)
    window = await _open_window(manager)
    await _save(manager, _stored_login(value="another-account"), replaces_login=True)
    state = _window_state(_other_site(0, "window"))

    # when
    await _save(manager, state, replaces_login=False, window=window)

    # then
    assert _stored_origins(manager._memory_store[_MEMORY_KEY]) == state["origins"]


async def test_a_save_of_a_new_login_keeps_no_origin_the_replay_left_out() -> None:
    # given
    manager = _fresh()
    await _save(manager, _stored_login(), replaces_login=True)
    window = _window_state(_other_site(0, "window"))

    # when
    await _save(manager, window, replaces_login=True, window=await _open_window(manager))

    # then
    assert _stored_origins(manager._memory_store[_MEMORY_KEY]) == window["origins"]


async def test_a_save_of_a_new_login_leaves_out_an_other_site_origin_the_window_kept_as_replayed() -> None:
    # given
    manager = _fresh()
    await _save(manager, _stored_login(other_sites=2), replaces_login=True)
    window = await _open_window(manager)
    new_login = _window_state(_other_site(0), _other_site(1, "new-account"))

    # when
    await _save(manager, new_login, replaces_login=True, window=window)

    # then
    assert _stored_origins(manager._memory_store[_MEMORY_KEY]) == [
        _origin(_SITE_ORIGIN, "window"),
        _other_site(1, "new-account"),
    ]


async def test_a_save_of_a_new_login_leaves_out_a_replayed_origin_whose_keys_only_changed_order() -> None:
    # given
    manager = _fresh()
    provider = {
        "origin": "https://login.provider.net",
        "localStorage": [{"name": "token", "value": "old"}, {"name": "user", "value": "old"}],
    }
    await _save(manager, {"cookies": [_COOKIE], "origins": [provider]}, replaces_login=True)
    window = await _open_window(manager)
    reordered = {**provider, "localStorage": list(reversed(provider["localStorage"]))}

    # when
    await _save(manager, _window_state(reordered), replaces_login=True, window=window)

    # then
    assert _addresses(manager._memory_store[_MEMORY_KEY]) == [_SITE_ORIGIN]


async def test_a_save_of_a_new_login_keeps_a_replayed_origin_that_gained_an_indexed_db() -> None:
    # given
    manager = _fresh()
    await _save(manager, _stored_login(other_sites=1), replaces_login=True)
    window = await _open_window(manager)
    grown = {**_other_site(0), "indexedDB": [_DATABASE]}

    # when
    await _save(manager, _window_state(grown), replaces_login=True, window=window)

    # then
    assert _stored_origins(manager._memory_store[_MEMORY_KEY])[1:] == [grown]


async def test_a_captcha_save_over_an_expired_login_keeps_no_origin_of_it() -> None:
    # given
    manager = _fresh()
    await _save(manager, _stored_login(), replaces_login=True)
    window = await _open_window(manager)
    manager._memory_store[_MEMORY_KEY]["auth"]["saved_at"] = (
        time.time() - settings.SESSION_AUTH_TTL_SECONDS - 1
    )
    state = _window_state(_other_site(0, "window"))

    # when
    await _save(manager, state, replaces_login=False, window=window)

    # then
    assert _stored_origins(manager._memory_store[_MEMORY_KEY]) == state["origins"]


def test_a_window_replay_of_a_replay_without_a_stored_state_holds_nothing() -> None:
    # when
    window = window_replay_of(cookie_manager_module.StoredReplay(), _SITE, None)

    # then
    assert window == WindowReplay()


async def test_a_captcha_save_logs_how_many_origins_it_kept_and_no_key_or_value(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # given
    manager = _fresh()
    await _save(manager, _stored_login(), replaces_login=True)

    # when
    with caplog.at_level(logging.INFO, logger="src.reader.cloudflare.cookie_manager"):
        await _captcha_save(manager, _window_state(_other_site(0, "window")))

    # then
    kept = [record.getMessage() for record in caplog.records if "left out" in record.getMessage()]
    assert kept == [
        f"[CookieManager] Kept 2 origins of other sites the replay of {_SITE} "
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
    await _captcha_save(manager, _window_state(_other_site(0, "window")))

    # then
    assert _stored_origins(json.loads(_raw(direct)))[2:] == [_other_site(2), _other_site(3)]
    assert 600 < direct.ttl(_REDIS_KEY) <= settings.SESSION_AUTH_TTL_SECONDS


def _landed_waf() -> dict[str, Any]:
    return {"storage_state": {"cookies": [], "origins": []}, "saved_at": time.time()}


async def test_a_save_that_lands_while_a_captcha_save_merges_in_redis_is_kept() -> None:
    # given
    manager, direct = _with_redis()
    await _save(manager, _stored_login(), replaces_login=True)
    window = await _open_window(manager)
    landed = json.loads(_raw(direct))
    landed["auth"]["saved_at"] = time.time()
    landed["waf"] = _landed_waf()
    real = CookieManager._left_out_origins
    landings: list[str] = []

    def a_save_lands_first(*args: Any) -> list[dict[str, Any]]:
        if not landings:
            landings.append(json.dumps(landed))
            direct.set(_REDIS_KEY, landings[0])

        return real(*args)

    # when
    with patch.object(CookieManager, "_left_out_origins", side_effect=a_save_lands_first):
        await _save(manager, _window_state(_other_site(0, "window")), replaces_login=False, window=window)

    # then
    stored = json.loads(_raw(direct))
    assert _stored_origins(stored)[2:] == [_other_site(2), _other_site(3)]
    assert stored["waf"] == landed["waf"]


def _login_b() -> dict[str, Any]:
    return {
        "auth": {
            "storage_state": {
                "cookies": [{"name": "account_b", "value": "b", "domain": "app.example.com", "path": "/"}],
                "origins": [_origin(_SITE_ORIGIN, "b"), _other_site(7, "b", "account-b")],
            },
            "user_agent": "ua",
            "saved_at": time.time(),
            "produced_by": PRODUCED_BY_IMPORT,
            "is_login": True,
        }
    }


async def test_a_captcha_save_over_a_session_that_changes_on_every_attempt_writes_the_last_read_login(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # given
    manager, direct = _with_redis()
    await _save(manager, _stored_login(), replaces_login=True)
    window = await _open_window(manager)
    login_a = json.loads(_raw(direct))
    landings = [
        json.dumps({**login_a, "waf": _landed_waf()}),
        json.dumps(_login_b()),
        json.dumps({**_login_b(), "waf": _landed_waf()}),
    ]
    client = manager.redis_client
    assert client is not None
    real_eval = client.eval

    async def a_save_lands_first(*args: Any) -> Any:
        direct.set(_REDIS_KEY, landings.pop(0))

        return await real_eval(*args)

    # when
    with (
        caplog.at_level(logging.WARNING, logger="src.reader.cloudflare.cookie_manager"),
        patch.object(client, "eval", new=a_save_lands_first),
    ):
        await _save(manager, _window_state(_other_site(0, "window")), replaces_login=False, window=window)

    # then
    saved = json.loads(_raw(direct))
    assert saved["auth"]["storage_state"] == _login_b()["auth"]["storage_state"]
    assert not {_other_site(2)["origin"], _other_site(3)["origin"]} & set(_addresses(saved))
    warnings = [record.getMessage() for record in caplog.records if record.levelno >= logging.WARNING]
    assert warnings == [
        f"[CookieManager] Saved the session of {_SITE} "
        f"(profile={settings.SESSION_DEFAULT_PROFILE}) over the stored one: it changed during each of "
        f"{cookie_manager_module.SAVE_UNCHANGED_ATTEMPTS} attempts to merge it"
    ]


async def test_a_redis_failure_while_a_captcha_save_merges_saves_to_memory(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # given
    manager = _fresh()
    await _save(manager, _stored_login(), replaces_login=True)
    window = await _open_window(manager)
    broken = MagicMock()
    broken.get = AsyncMock(side_effect=ConnectionError("redis is down"))
    broken.set = AsyncMock(side_effect=ConnectionError("redis is down"))
    manager.redis_client = broken

    # when
    with caplog.at_level(logging.WARNING, logger="src.reader.cloudflare.cookie_manager"):
        await _save(manager, _window_state(_other_site(0, "window")), replaces_login=False, window=window)

    # then
    assert _stored_origins(manager._memory_store[_MEMORY_KEY])[2:] == [_other_site(2), _other_site(3)]
    assert "redis is down" in caplog.text


async def test_a_redis_failure_after_another_login_landed_while_a_captcha_save_merges_saves_that_login() -> (
    None
):
    # given
    manager, direct = _with_redis()
    await _save(manager, _stored_login(), replaces_login=True)
    window = await _open_window(manager)
    client = manager.redis_client
    assert client is not None
    real_eval = client.eval
    merges: list[int] = []

    async def another_login_lands_then_redis_fails(*args: Any) -> Any:
        merges.append(len(merges))
        if len(merges) > 1:
            raise ConnectionError("redis is down")
        direct.set(_REDIS_KEY, json.dumps(_login_b()))

        return await real_eval(*args)

    # when
    with patch.object(client, "eval", new=another_login_lands_then_redis_fails):
        await _save(manager, _window_state(_other_site(0, "window")), replaces_login=False, window=window)

    # then
    saved = json.loads(_raw(direct))
    assert saved["auth"]["storage_state"] == _login_b()["auth"]["storage_state"]


async def test_a_merge_for_another_tenant_writes_nothing() -> None:
    # given
    manager, direct = _with_redis()
    await _save(manager, _stored_login(), replaces_login=True)
    before = _raw(direct)
    capture = _Capture(
        auth_state=_window_state(),
        waf_state={"cookies": [], "origins": []},
        user_agent="ua",
        family=BrowserFamily.CHROMIUM,
        produced_by=PRODUCED_BY_NOVNC,
        replaces_login=False,
        saved_at=time.time(),
        window_replay=WindowReplay(),
    )

    # when
    with stored_sessions_for("another-tenant"):
        _, carried = await manager._saved_unless_changed(
            _SITE, settings.SESSION_DEFAULT_PROFILE, capture, {}, 2
        )

    # then
    assert carried == 0
    assert _raw(direct) == before


async def test_a_second_captcha_save_of_one_window_keeps_the_left_out_origins_it_was_handed_back() -> None:
    # given
    manager = _fresh()
    await _save(manager, _stored_login(), replaces_login=True)
    opened = await _open_window(manager)
    state = _window_state(_other_site(0, "window"), _other_site(1, "window"))
    with patch(_OTHER_SITE_CAP, _CAP):
        after_first = await manager.save_storage_state(
            _URL, state, "ua", None, PRODUCED_BY_NOVNC, window_replay=opened
        )

    # when
    await _save(manager, state, replaces_login=False, window=after_first)

    # then
    assert _stored_origins(manager._memory_store[_MEMORY_KEY])[3:] == [_other_site(2), _other_site(3)]


async def test_a_second_captcha_save_with_the_record_of_the_opened_window_carries_nothing() -> None:
    # given
    manager = _fresh()
    await _save(manager, _stored_login(), replaces_login=True)
    opened = await _open_window(manager)
    state = _window_state(_other_site(0, "window"), _other_site(1, "window"))
    await _save(manager, state, replaces_login=False, window=opened)

    # when
    await _save(manager, state, replaces_login=False, window=opened)

    # then
    assert _stored_origins(manager._memory_store[_MEMORY_KEY]) == state["origins"]

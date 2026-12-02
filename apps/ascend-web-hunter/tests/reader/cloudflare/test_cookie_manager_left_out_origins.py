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
    return {"cookies": [_COOKIE], "origins": [_origin(_SITE_ORIGIN), *origins]}


def _new_account_state() -> dict[str, Any]:
    return {
        "cookies": [{**_COOKIE, "value": "new-account"}],
        "origins": [_origin(_SITE_ORIGIN, "new-account"), _other_site(9, "new-account", "new-provider")],
    }


async def _open_window(manager: CookieManager) -> WindowReplay:
    with patch(_OTHER_SITE_CAP, _CAP):
        replay = await manager.get_replay(_URL, family=BrowserFamily.CHROMIUM, with_auth_digest=True)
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
        _origin(_SITE_ORIGIN),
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
        _origin(_SITE_ORIGIN),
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


async def test_a_captcha_save_carries_no_left_out_origin_the_window_holds_in_its_browser_form() -> None:
    # given
    manager = _fresh()
    login = _stored_login(other_sites=_CAP)
    login["origins"].append(_origin("https://IdP.example:443"))
    await _save(manager, login, replaces_login=True)
    held = _window_state(
        _other_site(0, "window"), _other_site(1, "window"), _origin("https://idp.example", "window")
    )

    # when
    await _captcha_save(manager, held)

    # then
    assert _stored_origins(manager._memory_store[_MEMORY_KEY]) == held["origins"]


async def test_a_captcha_save_after_a_forget_of_the_replayed_indexed_db_keeps_the_stored_login() -> None:
    # given
    manager = _fresh()
    login = _stored_login()
    login["origins"][0] = {**login["origins"][0], "indexedDB": [_DATABASE]}
    await _save(manager, login, replaces_login=True)
    window = await _open_window(manager)
    await manager.forget_unrestorable_indexed_db(_URL, None, login)
    forgotten = manager._memory_store[_MEMORY_KEY]["auth"]

    # when
    await _save(manager, _window_state(_other_site(0, "window")), replaces_login=False, window=window)

    # then
    assert manager._memory_store[_MEMORY_KEY]["auth"] == forgotten


async def test_a_captcha_save_after_another_login_landed_keeps_that_login_whole() -> None:
    # given
    manager = _fresh()
    await _save(manager, _stored_login(), replaces_login=True)
    window = await _open_window(manager)
    await _save(manager, _stored_login(value="another-account"), replaces_login=True)

    # when
    await _save(manager, _window_state(_other_site(0, "window")), replaces_login=False, window=window)

    # then
    assert (
        _stored_origins(manager._memory_store[_MEMORY_KEY])
        == _stored_login(value="another-account")["origins"]
    )


async def test_a_save_of_a_new_login_keeps_no_origin_the_replay_left_out() -> None:
    # given
    manager = _fresh()
    await _save(manager, _stored_login(), replaces_login=True)
    window = _new_account_state()

    # when
    await _save(manager, window, replaces_login=True, window=await _open_window(manager))

    # then
    assert _stored_origins(manager._memory_store[_MEMORY_KEY]) == window["origins"]


async def test_a_new_login_leaves_out_every_other_site_origin_the_replay_gave_whatever_its_value() -> None:
    # given
    manager = _fresh()
    await _save(manager, _stored_login(other_sites=2), replaces_login=True)
    window = await _open_window(manager)
    new_login = {
        "cookies": [_COOKIE],
        "origins": [_origin(_SITE_ORIGIN, "new-account"), _other_site(0), _other_site(1, "new-account")],
    }

    # when
    await _save(manager, new_login, replaces_login=True, window=window)

    # then
    assert _stored_origins(manager._memory_store[_MEMORY_KEY]) == [_origin(_SITE_ORIGIN, "new-account")]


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


async def test_a_save_of_a_new_login_keeps_only_the_indexed_db_a_replayed_origin_gained() -> None:
    # given
    manager = _fresh()
    await _save(manager, _stored_login(other_sites=1), replaces_login=True)
    window = await _open_window(manager)
    grown = {**_other_site(0), "indexedDB": [_DATABASE]}

    # when
    await _save(manager, _window_state(grown), replaces_login=True, window=window)

    # then
    assert _stored_origins(manager._memory_store[_MEMORY_KEY]) == [
        {"origin": _other_site(0)["origin"], "localStorage": [], "indexedDB": [_DATABASE]}
    ]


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


def _clearance() -> dict[str, Any]:
    return {"name": "cf_clearance", "value": "new-clearance", "domain": ".example.com", "path": "/"}


def _landing_on_every_merge(manager: CookieManager, direct: fakeredis.FakeRedis, landings: list[str]) -> Any:
    client = manager.redis_client
    assert client is not None
    real_eval = client.eval

    async def a_save_lands_first(*args: Any) -> Any:
        if landings:
            direct.set(_REDIS_KEY, landings.pop(0))

        return await real_eval(*args)

    return patch.object(client, "eval", new=a_save_lands_first)


async def _login_a_then_b_on_every_merge(
    manager: CookieManager, direct: fakeredis.FakeRedis
) -> tuple[WindowReplay, list[str]]:
    await _save(manager, _stored_login(), replaces_login=True)
    window = await _open_window(manager)
    login_a = json.loads(_raw(direct))
    landings = [
        json.dumps({**login_a, "waf": _landed_waf()}),
        json.dumps(_login_b()),
        json.dumps({**_login_b(), "waf": _landed_waf()}),
    ]

    return window, landings


async def _login_a_with_a_new_waf_entry_on_every_merge(
    manager: CookieManager, direct: fakeredis.FakeRedis
) -> tuple[WindowReplay, list[str]]:
    await _save(manager, _stored_login(), replaces_login=True)
    window = await _open_window(manager)
    login_a = json.loads(_raw(direct))
    landings = [
        json.dumps({**login_a, "waf": {**_landed_waf(), "saved_at": float(landing)}})
        for landing in range(cookie_manager_module.SAVE_UNCHANGED_ATTEMPTS)
    ]

    return window, landings


async def test_a_captcha_save_over_a_session_that_changes_on_every_attempt_writes_nothing_without_waf_cookies(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # given
    manager, direct = _with_redis()
    window, landings = await _login_a_with_a_new_waf_entry_on_every_merge(manager, direct)
    last_landing = landings[-1]

    # when
    with (
        caplog.at_level(logging.WARNING, logger="src.reader.cloudflare.cookie_manager"),
        _landing_on_every_merge(manager, direct, landings),
    ):
        await _save(manager, _window_state(_other_site(0, "window")), replaces_login=False, window=window)

    # then
    assert _raw(direct) == last_landing
    warnings = [record.getMessage() for record in caplog.records if record.levelno >= logging.WARNING]
    assert warnings == [
        f"[CookieManager] Saved nothing of the session of {_SITE} "
        f"(profile={settings.SESSION_DEFAULT_PROFILE}): it changed during each of "
        f"{cookie_manager_module.SAVE_UNCHANGED_ATTEMPTS} attempts to merge it"
    ]


async def test_a_captcha_save_over_a_session_that_changes_on_every_attempt_merges_only_its_waf_entry(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # given
    manager, direct = _with_redis()
    window, landings = await _login_a_then_b_on_every_merge(manager, direct)
    state = _window_state(_other_site(0, "window"))
    state["cookies"] = [*state["cookies"], _clearance()]

    # when
    with (
        caplog.at_level(logging.WARNING, logger="src.reader.cloudflare.cookie_manager"),
        _landing_on_every_merge(manager, direct, landings),
    ):
        await _save(manager, state, replaces_login=False, window=window)

    # then
    saved = json.loads(_raw(direct))
    assert saved["auth"] == _login_b()["auth"] | {"saved_at": saved["auth"]["saved_at"]}
    assert saved["waf"]["storage_state"]["cookies"] == [_clearance()]
    assert "Saved only the WAF clearance of the session of" in caplog.text


async def test_a_captcha_save_whose_waf_merge_also_changes_on_every_attempt_writes_nothing() -> None:
    # given
    manager, direct = _with_redis()
    window, landings = await _login_a_then_b_on_every_merge(manager, direct)
    landings = landings * 2
    last_landing = landings[-1]
    state = _window_state(_other_site(0, "window"))
    state["cookies"] = [*state["cookies"], _clearance()]

    # when
    with _landing_on_every_merge(manager, direct, landings):
        await _save(manager, state, replaces_login=False, window=window)

    # then
    assert _raw(direct) == last_landing


async def test_a_new_login_save_over_a_session_that_changes_on_every_attempt_writes_the_new_login() -> None:
    # given
    manager, direct = _with_redis()
    window, landings = await _login_a_then_b_on_every_merge(manager, direct)
    new_login = _new_account_state()

    # when
    with _landing_on_every_merge(manager, direct, landings):
        await _save(manager, new_login, replaces_login=True, window=window)

    # then
    saved = json.loads(_raw(direct))
    assert saved["auth"]["storage_state"] == new_login
    assert "waf" not in saved


async def test_a_redis_failure_while_a_captcha_save_merges_writes_nothing_anywhere(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # given
    manager = _fresh()
    await _save(manager, _stored_login(), replaces_login=True)
    window = await _open_window(manager)
    stored = manager._memory_store[_MEMORY_KEY]
    broken = MagicMock()
    broken.get = AsyncMock(side_effect=ConnectionError("redis is down"))
    broken.set = AsyncMock(side_effect=ConnectionError("redis is down"))
    manager.redis_client = broken

    # when
    with caplog.at_level(logging.WARNING, logger="src.reader.cloudflare.cookie_manager"):
        await _save(manager, _window_state(_other_site(0, "window")), replaces_login=False, window=window)

    # then
    assert manager._memory_store[_MEMORY_KEY] is stored
    broken.set.assert_not_awaited()
    assert "redis is down" not in caplog.text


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
        saved = await manager._saved_capture(_SITE, settings.SESSION_DEFAULT_PROFILE, capture)

    # then
    assert saved is None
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


async def test_a_second_captcha_save_with_the_record_of_the_opened_window_keeps_what_the_first_stored() -> (
    None
):
    # given
    manager = _fresh()
    await _save(manager, _stored_login(), replaces_login=True)
    opened = await _open_window(manager)
    await _save(
        manager,
        _window_state(_other_site(0, "window"), _other_site(1, "window")),
        replaces_login=False,
        window=opened,
    )
    first = manager._memory_store[_MEMORY_KEY]["auth"]

    # when
    await _save(manager, _window_state(_other_site(0, "second")), replaces_login=False, window=opened)

    # then
    assert manager._memory_store[_MEMORY_KEY]["auth"] == first


_PROVIDER = "https://accounts.provider.net"
_PROVIDER_COOKIE = {"name": "SID", "value": "old-account", "domain": ".provider.net", "path": "/"}


def _provider_record(key: str, value: str) -> dict[str, Any]:
    return {"key": key, "value": {"account": value}}


def _provider_database(name: str, *stores: tuple[str, list[dict[str, Any]]]) -> dict[str, Any]:
    return {
        "name": name,
        "version": 1,
        "stores": [
            {"name": store, "autoIncrement": False, "records": records, "indexes": []}
            for store, records in stores
        ],
    }


def _provider_origin(
    local_storage: list[tuple[str, str]], databases: list[dict[str, Any]] | None = None
) -> dict[str, Any]:
    origin: dict[str, Any] = {
        "origin": _PROVIDER,
        "localStorage": [{"name": name, "value": value} for name, value in local_storage],
    }
    if databases is not None:
        origin["indexedDB"] = databases

    return origin


async def _new_login_over(stored_provider: dict[str, Any], captured_provider: dict[str, Any] | None) -> Any:
    manager = _fresh()
    await _save(
        manager,
        {"cookies": [_COOKIE, _PROVIDER_COOKIE], "origins": [_origin(_SITE_ORIGIN), stored_provider]},
        replaces_login=True,
    )
    window = await _open_window(manager)
    origins = [_origin(_SITE_ORIGIN, "new-account")]
    if captured_provider is not None:
        origins.append(captured_provider)
    await _save(manager, {"cookies": [_COOKIE], "origins": origins}, replaces_login=True, window=window)

    return manager._memory_store[_MEMORY_KEY]["auth"]["storage_state"]


_OLD_DATABASE = _provider_database("auth", ("tokens", [_provider_record("token", "old-account")]))


async def test_a_new_login_whose_indexed_db_was_not_read_keeps_no_unchanged_item_of_a_replayed_origin() -> (
    None
):
    # given the whole read fell back to no IndexedDB, so the provider origin has no indexedDB key
    stored = _provider_origin([("token", "old-account")], [_OLD_DATABASE])

    # when
    saved = await _new_login_over(stored, _provider_origin([("token", "old-account")]))

    # then
    assert [origin["origin"] for origin in saved["origins"]] == [_SITE_ORIGIN]


async def test_a_new_login_whose_indexed_db_was_not_read_keeps_a_new_item_and_no_indexed_db_key() -> None:
    # given
    stored = _provider_origin([("token", "old-account"), ("user", "old-account")], [_OLD_DATABASE])

    # when
    saved = await _new_login_over(stored, _provider_origin([("token", "new-account"), ("added", "new")]))

    # then
    assert saved["origins"][1:] == [_provider_origin([("added", "new")])]


async def test_a_new_login_keeps_only_the_local_storage_items_the_replay_never_gave() -> None:
    # given
    stored = _provider_origin([("token", "old-account"), ("user", "old-account")])

    # when
    saved = await _new_login_over(
        stored, _provider_origin([("user", "old-account"), ("token", "new-account"), ("added", "new")])
    )

    # then
    assert saved["origins"][1:] == [_provider_origin([("added", "new")])]


async def test_a_new_login_keeps_only_the_indexed_db_records_of_a_replayed_database_that_changed() -> None:
    # given
    stored = _provider_origin([], [_OLD_DATABASE])
    captured = _provider_origin(
        [],
        [
            _provider_database(
                "auth",
                (
                    "tokens",
                    [_provider_record("token", "old-account"), _provider_record("refresh", "new-account")],
                ),
            )
        ],
    )

    # when
    saved = await _new_login_over(stored, captured)

    # then
    assert saved["origins"][1:] == [
        _provider_origin(
            [], [_provider_database("auth", ("tokens", [_provider_record("refresh", "new-account")]))]
        )
    ]


async def test_a_new_login_drops_a_replayed_database_whose_stores_and_records_only_changed_order() -> None:
    # given
    first = ("first", [_provider_record("a", "old-account"), _provider_record("b", "old-account")])
    second = ("second", [_provider_record("c", "old-account")])
    stored = _provider_origin([("token", "old-account")], [_provider_database("auth", first, second)])
    reordered_first = (first[0], list(reversed(first[1])))
    captured = _provider_origin(
        [("token", "new-account")], [_provider_database("auth", second, reordered_first)]
    )

    # when
    saved = await _new_login_over(stored, captured)

    # then
    assert saved["origins"][1:] == []


async def test_a_new_login_keeps_the_databases_the_replay_did_not_restore_in_the_order_captured() -> None:
    # given
    stored = _provider_origin([], [_OLD_DATABASE])
    zulu = _provider_database("zulu", ("items", [_provider_record("z", "new-account")]))
    alpha = _provider_database("alpha", ("items", [_provider_record("a", "new-account")]))

    # when
    saved = await _new_login_over(stored, _provider_origin([], [zulu, _OLD_DATABASE, alpha]))

    # then
    assert saved["origins"][1:] == [_provider_origin([], [zulu, alpha])]


async def test_a_new_login_drops_every_other_site_cookie_the_window_holds_as_the_replay_restored_it() -> None:
    # given
    manager = _fresh()
    await _save(manager, {"cookies": [_COOKIE, _PROVIDER_COOKIE], "origins": []}, replaces_login=True)
    window = await _open_window(manager)
    renewed = {**_COOKIE, "value": "new-account"}

    # when
    await _save(
        manager, {"cookies": [renewed, _PROVIDER_COOKIE], "origins": []}, replaces_login=True, window=window
    )

    # then
    assert manager._memory_store[_MEMORY_KEY]["auth"]["storage_state"]["cookies"] == [renewed]


async def test_a_new_login_keeps_an_other_site_cookie_the_replay_never_gave_and_a_renewed_own_site_one() -> (
    None
):
    # given
    manager = _fresh()
    await _save(manager, {"cookies": [_COOKIE, _PROVIDER_COOKIE], "origins": []}, replaces_login=True)
    window = await _open_window(manager)
    renewed = {**_COOKIE, "value": "new-account"}
    provider = {**_PROVIDER_COOKIE, "name": "NID", "value": "new-account"}

    # when
    await _save(manager, {"cookies": [renewed, provider], "origins": []}, replaces_login=True, window=window)

    # then
    assert manager._memory_store[_MEMORY_KEY]["auth"]["storage_state"]["cookies"] == [renewed, provider]


def test_a_window_replay_shows_no_restored_cookie_or_storage_value_in_its_repr() -> None:
    # given
    restored = {
        "cookies": [_PROVIDER_COOKIE],
        "origins": [_provider_origin([("token", "secret-token")], [_OLD_DATABASE])],
    }

    # when
    shown = repr(window_replay_of(cookie_manager_module.StoredReplay(), _SITE, restored))

    # then
    assert "old-account" not in shown
    assert "secret-token" not in shown


async def test_a_captcha_save_after_the_window_changed_account_carries_nothing() -> None:
    # given
    manager = _fresh()
    await _save(manager, _stored_login(), replaces_login=True)
    window = await _open_window(manager)
    state = _window_state(_other_site(0, "window"))
    state["cookies"] = [{**_COOKIE, "value": "another-account"}]

    # when
    await _save(manager, state, replaces_login=False, window=window)

    # then
    assert _stored_origins(manager._memory_store[_MEMORY_KEY]) == state["origins"]


async def test_a_captcha_save_after_the_window_changed_an_own_site_storage_value_carries_nothing() -> None:
    # given
    manager = _fresh()
    await _save(manager, _stored_login(), replaces_login=True)
    window = await _open_window(manager)
    state = {"cookies": [_COOKIE], "origins": [_origin(_SITE_ORIGIN, "another-account"), _other_site(0)]}

    # when
    await _save(manager, state, replaces_login=False, window=window)

    # then
    assert _stored_origins(manager._memory_store[_MEMORY_KEY]) == state["origins"]


def test_a_database_with_an_empty_name_is_no_login_storage() -> None:
    # then
    assert cookie_manager_module.is_login_state_database("") is False


def test_an_other_site_origin_holding_only_a_database_with_an_empty_name_ranks_after_login_origins() -> None:
    # given
    unnamed = {"origin": "https://a.unnamed.net", "indexedDB": [{"name": "", "version": 1, "stores": []}]}
    login = _other_site(0)
    state = {"cookies": [], "origins": [unnamed, login]}

    # when
    with patch(_OTHER_SITE_CAP, 1):
        replayed = replay_origins(state, _SITE).replayed

    # then
    assert replayed == [login]


def _old_login_record() -> dict[str, Any]:
    return {
        "auth": {
            "storage_state": _stored_login(),
            "user_agent": "ua",
            "saved_at": time.time(),
            "produced_by": PRODUCED_BY_IMPORT,
            "is_login": True,
        }
    }


def _waf_capture() -> dict[str, Any]:
    return {"cookies": [_clearance()], "origins": []}


async def test_a_waf_save_racing_a_new_login_in_redis_never_brings_back_the_old_login() -> None:
    # given
    manager, direct = _with_redis()
    direct.set(_REDIS_KEY, json.dumps(_old_login_record()))
    real = CookieManager._record_with_capture
    landings: list[str] = []

    def a_new_login_lands_first(*args: Any) -> Any:
        if not landings:
            landings.append(json.dumps(_login_b()))
            direct.set(_REDIS_KEY, landings[0])

        return real(*args)

    # when
    with patch.object(CookieManager, "_record_with_capture", side_effect=a_new_login_lands_first):
        await manager.save_storage_state(_URL, _waf_capture(), "ua", None, "4-playwright_stealth")

    # then
    saved = json.loads(_raw(direct))
    assert saved["auth"] == json.loads(landings[0])["auth"]
    assert saved["waf"]["storage_state"]["cookies"] == [_clearance()]


async def test_a_waf_save_racing_a_new_login_in_memory_never_brings_back_the_old_login() -> None:
    # given
    manager = _fresh()
    manager._memory_store[_MEMORY_KEY] = _old_login_record()
    new_login = _login_b()
    real = CookieManager._record_with_capture
    landed: list[bool] = []

    def a_new_login_lands_first(*args: Any) -> Any:
        if not landed:
            landed.append(True)
            manager._memory_store[_MEMORY_KEY] = new_login

        return real(*args)

    # when
    with patch.object(CookieManager, "_record_with_capture", side_effect=a_new_login_lands_first):
        await manager.save_storage_state(_URL, _waf_capture(), "ua", None, "4-playwright_stealth")

    # then
    saved = manager._memory_store[_MEMORY_KEY]
    assert saved["auth"] == new_login["auth"]
    assert saved["waf"]["storage_state"]["cookies"] == [_clearance()]


async def test_a_slide_racing_a_new_login_in_redis_never_brings_back_the_old_login() -> None:
    # given
    manager, direct = _with_redis()
    direct.set(_REDIS_KEY, json.dumps(_old_login_record()))
    client = manager.redis_client
    assert client is not None
    real_eval = client.eval
    landings = [json.dumps(_login_b())]

    async def a_new_login_lands_first(*args: Any) -> Any:
        if landings:
            direct.set(_REDIS_KEY, landings.pop(0))

        return await real_eval(*args)

    # when
    with patch.object(client, "eval", new=a_new_login_lands_first):
        await manager.slide_auth_ttl(_URL)

    # then
    saved = json.loads(_raw(direct))
    assert saved["auth"]["storage_state"] == _login_b()["auth"]["storage_state"]


def _changing_on_every_build(manager: CookieManager) -> Any:
    real = CookieManager._record_with_capture
    builds: list[int] = []

    def another_save_lands_first(*args: Any) -> Any:
        builds.append(len(builds))
        manager._memory_store[_MEMORY_KEY] = {**_login_b(), "landing": len(builds)}

        return real(*args)

    return patch.object(CookieManager, "_record_with_capture", side_effect=another_save_lands_first)


async def test_a_new_login_save_in_memory_over_a_record_changing_on_every_attempt_writes_it() -> None:
    # given
    manager = _fresh()
    manager._memory_store[_MEMORY_KEY] = _old_login_record()
    new_login = _window_state(_other_site(0, "new-account"))

    # when
    with _changing_on_every_build(manager):
        await _save(manager, new_login, replaces_login=True, window=WindowReplay())

    # then
    saved = manager._memory_store[_MEMORY_KEY]
    assert saved["auth"]["storage_state"] == new_login
    assert saved["landing"] == cookie_manager_module.SAVE_UNCHANGED_ATTEMPTS - 1


async def test_a_new_login_save_whose_last_write_to_redis_fails_writes_nothing_anywhere(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # given
    manager, direct = _with_redis()
    window, landings = await _login_a_then_b_on_every_merge(manager, direct)
    client = manager.redis_client
    assert client is not None
    new_login = _new_account_state()

    # when
    with (
        caplog.at_level(logging.WARNING, logger="src.reader.cloudflare.cookie_manager"),
        _landing_on_every_merge(manager, direct, landings),
        patch.object(client, "set", new=AsyncMock(side_effect=ConnectionError("redis refused the write"))),
    ):
        await _save(manager, new_login, replaces_login=True, window=window)

    # then
    assert manager._memory_store == {}
    assert json.loads(_raw(direct))["auth"]["storage_state"] != new_login
    assert "redis refused the write" not in caplog.text


async def test_a_plain_write_for_another_tenant_writes_nothing() -> None:
    # given
    manager = _fresh()

    # when
    with stored_sessions_for("another-tenant"):
        await manager._save_record(_SITE, settings.SESSION_DEFAULT_PROFILE, _old_login_record())

    # then
    assert manager._memory_store == {}


async def test_a_slide_for_another_tenant_writes_nothing() -> None:
    # given
    manager = _fresh()
    record = _old_login_record()
    manager._memory_store[_MEMORY_KEY] = record

    # when
    with stored_sessions_for("another-tenant"):
        await manager.slide_auth_ttl(_URL)

    # then
    assert manager._memory_store[_MEMORY_KEY] is record


async def test_a_slide_over_a_record_that_changes_on_every_attempt_keeps_its_lifetime(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # given
    manager, direct = _with_redis()
    landings = [json.dumps({**_login_b(), "landing": number}) for number in range(3)]
    direct.set(_REDIS_KEY, json.dumps(_old_login_record()))

    # when
    with (
        caplog.at_level(logging.WARNING, logger="src.reader.cloudflare.cookie_manager"),
        _landing_on_every_merge(manager, direct, list(landings)),
    ):
        await manager.slide_auth_ttl(_URL)

    # then
    assert _raw(direct) == landings[-1]
    assert (
        f"[CookieManager] Kept the lifetime of the session of {_SITE} "
        f"(profile={settings.SESSION_DEFAULT_PROFILE}): it changed during each of "
        f"{cookie_manager_module.SAVE_UNCHANGED_ATTEMPTS} attempts to slide it"
    ) in caplog.text

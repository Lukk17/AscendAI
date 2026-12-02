"""The memory store holds a session only until Redis takes a write again, and of a Redis record and a memory
record the one whose auth entry was saved last wins. A slide never re-dates an expired auth entry."""

import json
import time
from typing import Any
from unittest.mock import patch

import fakeredis
import fakeredis.aioredis

from src.config.config import settings
from src.reader.browser_guard import BrowserFamily
from src.reader.cloudflare.cookie_manager import PRODUCED_BY_IMPORT, CookieManager

_URL = "https://app.example.com/dashboard"
_SITE = "example.com"
_MEMORY_KEY = f"{_SITE}:{settings.SESSION_DEFAULT_PROFILE}"
_REDIS_KEY = f"session:{_SITE}:{settings.SESSION_DEFAULT_PROFILE}"


def _with_redis() -> tuple[CookieManager, fakeredis.FakeRedis]:
    server = fakeredis.FakeServer()
    CookieManager._instance = None
    manager = CookieManager()
    manager._memory_store = {}
    manager.redis_client = fakeredis.aioredis.FakeRedis(server=server, decode_responses=True)

    return manager, fakeredis.FakeRedis(server=server, decode_responses=True)


def _login(account: str, saved_at: float) -> dict[str, Any]:
    return {
        "auth": {
            "storage_state": {
                "cookies": [{"name": "session", "value": account, "domain": "app.example.com", "path": "/"}],
                "origins": [],
            },
            "user_agent": "ua",
            "saved_at": saved_at,
            "produced_by": PRODUCED_BY_IMPORT,
            "is_login": True,
        }
    }


def _state(account: str) -> dict[str, Any]:
    state: dict[str, Any] = _login(account, 0)["auth"]["storage_state"]

    return state


def _stored_in_redis(direct: fakeredis.FakeRedis) -> dict[str, Any]:
    raw = direct.get(_REDIS_KEY)
    assert isinstance(raw, str)
    record: dict[str, Any] = json.loads(raw)

    return record


async def test_a_save_that_reaches_redis_removes_the_session_from_the_memory_store() -> None:
    # given
    manager, _ = _with_redis()
    manager._memory_store[_MEMORY_KEY] = _login("old", time.time() - 60)

    # when
    await manager.save_storage_state(_URL, _state("new"), "ua", None, PRODUCED_BY_IMPORT, replaces_login=True)

    # then
    assert _MEMORY_KEY not in manager._memory_store


async def test_a_plain_write_that_reaches_redis_removes_the_session_from_the_memory_store() -> None:
    # given
    manager, direct = _with_redis()
    manager._memory_store[_MEMORY_KEY] = _login("old", time.time() - 60)

    # when
    await manager._save_record(_SITE, settings.SESSION_DEFAULT_PROFILE, _login("new", time.time()))

    # then
    assert _MEMORY_KEY not in manager._memory_store
    assert _stored_in_redis(direct)["auth"]["storage_state"] == _state("new")


async def test_a_forget_that_reaches_redis_removes_the_session_from_the_memory_store() -> None:
    # given
    manager, direct = _with_redis()
    database = {"name": "auth", "version": 1, "stores": []}
    origin = {"origin": "https://app.example.com", "localStorage": [], "indexedDB": [database]}
    record = _login("new", time.time())
    record["auth"]["storage_state"]["origins"] = [origin]
    direct.set(_REDIS_KEY, json.dumps(record))
    manager._memory_store[_MEMORY_KEY] = _login("old", time.time() - 60)

    # when
    await manager.forget_unrestorable_indexed_db(_URL, None, record["auth"]["storage_state"])

    # then
    assert _MEMORY_KEY not in manager._memory_store
    assert "indexedDB" not in _stored_in_redis(direct)["auth"]["storage_state"]["origins"][0]


async def test_a_read_serves_the_redis_record_over_an_older_memory_record_and_drops_the_memory_one() -> None:
    # given
    manager, direct = _with_redis()
    direct.set(_REDIS_KEY, json.dumps(_login("new", time.time())))
    manager._memory_store[_MEMORY_KEY] = _login("old", time.time() - 60)

    # when
    replay = await manager.get_replay(_URL, family=BrowserFamily.CHROMIUM)

    # then
    assert replay.storage_state == _state("new")
    assert _MEMORY_KEY not in manager._memory_store


async def test_a_read_serves_a_newer_memory_record_and_moves_it_into_redis() -> None:
    # given
    manager, direct = _with_redis()
    direct.set(_REDIS_KEY, json.dumps(_login("old", time.time() - 60)))
    newer = _login("new", time.time())
    manager._memory_store[_MEMORY_KEY] = newer

    # when
    replay = await manager.get_replay(_URL, family=BrowserFamily.CHROMIUM)

    # then
    assert replay.storage_state == _state("new")
    assert _stored_in_redis(direct) == newer
    assert _MEMORY_KEY not in manager._memory_store


async def test_a_read_whose_move_into_redis_meets_a_new_write_serves_that_write() -> None:
    # given
    manager, direct = _with_redis()
    direct.set(_REDIS_KEY, json.dumps(_login("old", time.time() - 60)))
    manager._memory_store[_MEMORY_KEY] = _login("memory", time.time() - 30)
    client = manager.redis_client
    assert client is not None
    real_eval = client.eval
    landed = json.dumps(_login("landed", time.time()))

    async def a_write_lands_first(*args: Any) -> Any:
        direct.set(_REDIS_KEY, landed)

        return await real_eval(*args)

    # when
    with patch.object(client, "eval", new=a_write_lands_first):
        replay = await manager.get_replay(_URL, family=BrowserFamily.CHROMIUM)

    # then
    assert replay.storage_state == _state("landed")
    assert direct.get(_REDIS_KEY) == landed


async def test_a_slide_never_pushes_an_older_memory_login_back_into_redis() -> None:
    # given
    manager, direct = _with_redis()
    direct.set(_REDIS_KEY, json.dumps(_login("new", time.time())))
    manager._memory_store[_MEMORY_KEY] = _login("old", time.time() - 60)

    # when
    await manager.slide_auth_ttl(_URL)

    # then
    assert _stored_in_redis(direct)["auth"]["storage_state"] == _state("new")
    assert _MEMORY_KEY not in manager._memory_store


async def test_a_save_over_an_empty_redis_key_never_keeps_the_memory_record_it_wrote_into_redis() -> None:
    # given
    manager, direct = _with_redis()
    manager._memory_store[_MEMORY_KEY] = _login("old", time.time() - 60)

    # when
    await manager.save_storage_state(_URL, {"cookies": [], "origins": []}, "ua", None, "4-playwright_stealth")

    # then
    assert _stored_in_redis(direct)["auth"]["storage_state"] == _state("old")
    assert _MEMORY_KEY not in manager._memory_store


async def test_a_slide_of_an_expired_auth_entry_writes_nothing() -> None:
    # given
    manager, direct = _with_redis()
    expired = _login("old", time.time() - settings.SESSION_AUTH_TTL_SECONDS - 1)
    raw = json.dumps(expired)
    direct.set(_REDIS_KEY, raw)

    # when
    await manager.slide_auth_ttl(_URL)

    # then
    assert direct.get(_REDIS_KEY) == raw

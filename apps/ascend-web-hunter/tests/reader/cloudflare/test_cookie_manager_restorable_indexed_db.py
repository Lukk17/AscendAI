"""A saved capture holds only the IndexedDB records Playwright can restore, whichever path saved it."""

import json
import logging
import time
from typing import Any
from unittest.mock import patch

import fakeredis
import fakeredis.aioredis
import pytest

from src.config.config import settings
from src.reader.browser_guard import BrowserFamily
from src.reader.cloudflare import cookie_manager as cookie_manager_module
from src.reader.cloudflare.cookie_manager import (
    PRODUCED_BY_NOVNC,
    CookieManager,
    StoredReplay,
    storage_state_digest,
)
from src.session.tenant_sessions import stored_sessions_for
from tests.shared_encoded_arrays import doubling_encoded_array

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


async def test_a_capture_with_a_key_of_40_doubling_levels_loses_that_record_within_one_second() -> None:
    # given
    manager = _fresh()
    capture = _capture(
        _database("first", [{"keyEncoded": doubling_encoded_array(40), "value": "v"}, _LOGIN_RECORD])
    )
    started = time.perf_counter()

    # when
    await manager.save_storage_state(_URL, capture, None, None, PRODUCED_BY_NOVNC, replaces_login=True)

    # then
    assert time.perf_counter() - started < 1.0
    assert [database["stores"][0]["records"] for database in _stored_databases(manager)] == [[_LOGIN_RECORD]]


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


_WITHOUT_FAILED = "src.reader.cloudflare.cookie_manager._without_failed_indexed_db"
_REDIS_KEY = f"session:example.com:{settings.SESSION_DEFAULT_PROFILE}"
_MEMORY_KEY = f"example.com:{settings.SESSION_DEFAULT_PROFILE}"
_NEWER_CAPTURE = _capture(_database("first", [{"key": "login", "value": "newer-login"}]))


def _with_redis() -> tuple[CookieManager, fakeredis.FakeRedis]:
    server = fakeredis.FakeServer()
    manager = _fresh()
    manager.redis_client = fakeredis.aioredis.FakeRedis(server=server, decode_responses=True)

    return manager, fakeredis.FakeRedis(server=server, decode_responses=True)


def _raw(direct: fakeredis.FakeRedis) -> str:
    raw = direct.get(_REDIS_KEY)
    assert isinstance(raw, str)

    return raw


async def _save(manager: CookieManager, capture: dict[str, Any]) -> None:
    await manager.save_storage_state(_URL, capture, None, None, PRODUCED_BY_NOVNC, replaces_login=True)


async def _replayed_and_newer_in_redis(
    manager: CookieManager, direct: fakeredis.FakeRedis
) -> tuple[dict[str, Any], str, str]:
    await _save(manager, _capture(_database("first", [_LOGIN_RECORD])))
    replayed = await manager.get_storage_state(_URL)
    assert replayed is not None
    older = _raw(direct)
    await _save(manager, _NEWER_CAPTURE)
    newer = _raw(direct)
    direct.set(_REDIS_KEY, older)

    return replayed, older, newer


async def test_a_save_that_lands_while_redis_removes_the_failed_indexed_db_is_kept() -> None:
    # given
    manager, direct = _with_redis()
    replayed, older, newer = await _replayed_and_newer_in_redis(manager, direct)
    real = cookie_manager_module._without_failed_indexed_db

    def a_save_lands_first(stored: dict[str, Any], replayed_state: dict[str, Any]) -> tuple[Any, int]:
        if direct.get(_REDIS_KEY) == older:
            direct.set(_REDIS_KEY, newer)

        return real(stored, replayed_state)

    # when
    with patch(_WITHOUT_FAILED, side_effect=a_save_lands_first):
        await manager.forget_unrestorable_indexed_db(_URL, None, replayed)

    # then
    assert direct.get(_REDIS_KEY) == newer


async def test_redis_removes_the_failed_indexed_db_and_keeps_the_session_lifetime() -> None:
    # given
    manager, direct = _with_redis()
    await _save(manager, _capture(_database("first", [_LOGIN_RECORD])))
    replayed = await manager.get_storage_state(_URL)
    assert replayed is not None

    # when
    await manager.forget_unrestorable_indexed_db(_URL, None, replayed)

    # then
    stored = json.loads(_raw(direct))
    assert stored["auth"]["storage_state"]["origins"] == [{"origin": _ORIGIN, "localStorage": []}]
    assert 0 < direct.ttl(_REDIS_KEY) <= settings.SESSION_AUTH_TTL_SECONDS


async def test_redis_removes_the_failed_indexed_db_and_keeps_the_remaining_session_lifetime() -> None:
    # given
    manager, direct = _with_redis()
    await _save(manager, _capture(_database("first", [_LOGIN_RECORD])))
    replayed = await manager.get_storage_state(_URL)
    assert replayed is not None
    remaining = 600
    direct.expire(_REDIS_KEY, remaining)

    # when
    await manager.forget_unrestorable_indexed_db(_URL, None, replayed)

    # then
    assert json.loads(_raw(direct))["auth"]["storage_state"]["origins"] == [
        {"origin": _ORIGIN, "localStorage": []}
    ]
    assert 0 < direct.ttl(_REDIS_KEY) <= remaining


async def test_a_stored_session_that_changes_on_every_attempt_keeps_its_indexed_db(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # given
    manager, direct = _with_redis()
    replayed, older, _ = await _replayed_and_newer_in_redis(manager, direct)
    real = cookie_manager_module._without_failed_indexed_db
    saves: list[str] = []

    def a_save_lands_each_time(stored: dict[str, Any], replayed_state: dict[str, Any]) -> tuple[Any, int]:
        saves.append(json.dumps({**json.loads(older), "saved": len(saves)}))
        direct.set(_REDIS_KEY, saves[-1])

        return real(stored, replayed_state)

    # when
    with (
        caplog.at_level(logging.WARNING, logger="src.reader.cloudflare.cookie_manager"),
        patch(_WITHOUT_FAILED, side_effect=a_save_lands_each_time),
    ):
        await manager.forget_unrestorable_indexed_db(_URL, None, replayed)

    # then
    assert direct.get(_REDIS_KEY) == saves[-1]
    assert len(saves) == 3
    warnings = [record.getMessage() for record in caplog.records if record.levelno >= logging.WARNING]
    assert len(warnings) == 1
    assert "Kept the IndexedDB" in warnings[0]
    assert "secret" not in caplog.text


async def test_a_forget_with_a_redis_client_never_touches_a_memory_record() -> None:
    # given
    manager, direct = _with_redis()
    await _save(manager, _capture(_database("first", [_LOGIN_RECORD])))
    replayed = await manager.get_storage_state(_URL)
    assert replayed is not None
    memory_record = json.loads(_raw(direct))
    manager._memory_store[_MEMORY_KEY] = memory_record
    direct.delete(_REDIS_KEY)

    # when
    rebased = await manager.forget_unrestorable_indexed_db(_URL, None, replayed)

    # then
    assert rebased is None
    assert manager._memory_store[_MEMORY_KEY] is memory_record
    assert direct.get(_REDIS_KEY) is None


async def _replay_for_a_window(manager: CookieManager) -> StoredReplay:
    await _save(manager, _capture(_database("first", [_LOGIN_RECORD])))
    replay = await manager.get_replay(_URL, family=BrowserFamily.CHROMIUM, with_auth_digest=True)
    assert replay.storage_state is not None

    return replay


async def test_a_forget_in_redis_hands_back_the_digest_it_wrote_over_the_state_of_its_basis() -> None:
    # given
    manager, direct = _with_redis()
    replay = await _replay_for_a_window(manager)
    assert replay.storage_state is not None

    # when
    rebased = await manager.forget_unrestorable_indexed_db(
        _URL, None, replay.storage_state, basis=replay.auth_digest
    )

    # then
    assert rebased == storage_state_digest(json.loads(_raw(direct))["auth"]["storage_state"])
    assert rebased != replay.auth_digest


async def test_a_forget_in_memory_hands_back_the_digest_it_wrote_over_the_state_of_its_basis() -> None:
    # given
    manager = _fresh()
    replay = await _replay_for_a_window(manager)
    assert replay.storage_state is not None

    # when
    rebased = await manager.forget_unrestorable_indexed_db(
        _URL, None, replay.storage_state, basis=replay.auth_digest
    )

    # then
    assert rebased == storage_state_digest(_stored_auth(manager)["storage_state"])


async def test_a_forget_over_a_state_other_than_its_basis_hands_back_no_digest() -> None:
    # given
    manager, direct = _with_redis()
    replay = await _replay_for_a_window(manager)
    assert replay.storage_state is not None

    # when
    rebased = await manager.forget_unrestorable_indexed_db(_URL, None, replay.storage_state, basis="another")

    # then
    assert rebased is None
    stored_origins = json.loads(_raw(direct))["auth"]["storage_state"]["origins"]
    assert stored_origins == [{"origin": _ORIGIN, "localStorage": []}]


@pytest.mark.parametrize("with_basis", [False, True], ids=["no-basis", "basis"])
async def test_a_forget_that_removes_nothing_hands_back_no_digest(with_basis: bool) -> None:
    # given
    manager = _fresh()
    replay = await _replay_for_a_window(manager)

    # when
    rebased = await manager.forget_unrestorable_indexed_db(
        _URL, None, {"cookies": [], "origins": []}, basis=replay.auth_digest if with_basis else None
    )

    # then
    assert rebased is None


async def test_a_failed_replay_of_another_tenant_changes_no_stored_session() -> None:
    # given
    manager = _fresh()
    await _save(manager, _capture(_database("first", [_LOGIN_RECORD])))
    replayed = await manager.get_storage_state(_URL)
    assert replayed is not None
    before = json.loads(json.dumps(manager._memory_store[_MEMORY_KEY]))

    # when
    with stored_sessions_for("e2e-dl-b"):
        await manager.forget_unrestorable_indexed_db(_URL, None, replayed)

    # then
    assert manager._memory_store[_MEMORY_KEY] == before

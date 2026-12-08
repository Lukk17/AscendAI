"""A Redis failure during a read, a save, a slide or a forget writes nothing, and a read after Redis is back
serves only what Redis holds. A slide never re-dates an expired auth entry. A failed read answers no stored
session only on the read path: every other reader, and every save, refuses with
SessionStoreUnavailableError."""

import json
import logging
import time
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from typing import Any
from unittest.mock import AsyncMock, patch

import fakeredis
import fakeredis.aioredis
import pytest

from src.api.exceptions import SessionStoreUnavailableError
from src.config.config import settings
from src.reader.browser_guard import BrowserFamily
from src.reader.cloudflare.cookie_manager import (
    PRODUCED_BY_IMPORT,
    CookieManager,
    _Read,
    _RedisFailedError,
    recording_replayed_logins,
)

_URL = "https://app.example.com/dashboard"
_SITE = "example.com"
_PROFILE = settings.SESSION_DEFAULT_PROFILE
_REDIS_KEY = f"session:{_SITE}:{_PROFILE}"
_SECRET = "redis://:hunter2@redis.internal:6379"
_LOGGER = "src.reader.cloudflare.cookie_manager"


def _with_redis() -> tuple[CookieManager, fakeredis.FakeRedis]:
    server = fakeredis.FakeServer()
    CookieManager._instance = None
    manager = CookieManager()
    manager.redis_client = fakeredis.aioredis.FakeRedis(server=server, decode_responses=True)

    return manager, fakeredis.FakeRedis(server=server, decode_responses=True)


def _login(account: str, saved_at: float) -> dict[str, Any]:
    return {
        "auth": {
            "storage_state": _state(account),
            "user_agent": "ua",
            "saved_at": saved_at,
            "produced_by": PRODUCED_BY_IMPORT,
            "is_login": True,
        }
    }


def _state(account: str) -> dict[str, Any]:
    return {
        "cookies": [{"name": "session", "value": account, "domain": "app.example.com", "path": "/"}],
        "origins": [],
    }


def _with_indexed_db(record: dict[str, Any]) -> dict[str, Any]:
    database = {"name": "auth", "version": 1, "stores": []}
    origin = {"origin": "https://app.example.com", "localStorage": [], "indexedDB": [database]}
    record["auth"]["storage_state"]["origins"] = [origin]

    return record


@contextmanager
def _redis_fails(manager: CookieManager, *calls: str) -> Iterator[None]:
    client = manager.redis_client
    assert client is not None
    failing = AsyncMock(side_effect=ConnectionError(f"lost the connection to {_SECRET}"))
    with patch.multiple(client, **dict.fromkeys(calls, failing)):
        yield


def _error_lines(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [record.getMessage() for record in caplog.records if record.levelno >= logging.ERROR]


def _assert_one_error_line_naming_only_the_session_and_the_failure(caplog: pytest.LogCaptureFixture) -> None:
    lines = _error_lines(caplog)
    assert len(lines) == 1
    assert _SITE in lines[0]
    assert f"profile={_PROFILE}" in lines[0]
    assert "ConnectionError" in lines[0]
    assert "hunter2" not in caplog.text


def _assert_refused_with_no_redis_text(refusal: SessionStoreUnavailableError) -> None:
    assert refusal.__cause__ is None
    assert refusal.__context__ is None
    assert "hunter2" not in str(refusal)


async def test_a_redis_failure_while_reading_answers_no_stored_session(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # given
    manager, direct = _with_redis()
    direct.set(_REDIS_KEY, json.dumps(_login("l1", time.time())))

    # when
    with caplog.at_level(logging.WARNING, logger=_LOGGER), _redis_fails(manager, "get"):
        replay = await manager.get_replay(_URL, family=BrowserFamily.CHROMIUM)

    # then
    assert replay.storage_state is None
    _assert_one_error_line_naming_only_the_session_and_the_failure(caplog)


async def test_a_redis_failure_while_a_recording_read_replays_records_no_login() -> None:
    # given
    manager, direct = _with_redis()
    direct.set(_REDIS_KEY, json.dumps(_login("l1", time.time())))

    # when
    with recording_replayed_logins() as replayed, _redis_fails(manager, "get"):
        replay = await manager.get_replay(_URL, family=BrowserFamily.CHROMIUM, with_auth_digest=True)

    # then
    assert replayed == [""]
    assert replay.auth_digest is None


async def test_a_redis_failure_while_the_read_path_asks_for_a_login_answers_none_is_stored(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # given
    manager, direct = _with_redis()
    direct.set(_REDIS_KEY, json.dumps(_login("l1", time.time())))

    # when
    with caplog.at_level(logging.WARNING, logger=_LOGGER), _redis_fails(manager, "get"):
        stored = await manager.has_auth_state(_URL)

    # then
    assert stored is False
    _assert_one_error_line_naming_only_the_session_and_the_failure(caplog)


@pytest.mark.parametrize(
    "reader",
    [
        "get_storage_state",
        "has_valid_login",
        "has_session_record",
        "get_auth_saved_at",
        "get_auth_ttl_remaining",
        "require_session_store",
    ],
)
async def test_a_redis_failure_while_reading_for_a_session_answer_refuses_it(
    reader: str, caplog: pytest.LogCaptureFixture
) -> None:
    # given
    manager, direct = _with_redis()
    direct.set(_REDIS_KEY, json.dumps(_login("l1", time.time())))

    # when
    with (
        caplog.at_level(logging.WARNING, logger=_LOGGER),
        _redis_fails(manager, "get"),
        pytest.raises(SessionStoreUnavailableError) as raised,
    ):
        await getattr(manager, reader)(_URL)

    # then
    _assert_refused_with_no_redis_text(raised.value)
    _assert_one_error_line_naming_only_the_session_and_the_failure(caplog)


async def test_a_reachable_session_store_lets_an_establish_go_on(caplog: pytest.LogCaptureFixture) -> None:
    # given
    manager, _ = _with_redis()

    # when
    with caplog.at_level(logging.WARNING, logger=_LOGGER):
        await manager.require_session_store(_URL)

    # then
    assert _error_lines(caplog) == []


@pytest.mark.parametrize("failing_call", ["get", "eval"])
async def test_a_redis_failure_while_saving_writes_nothing_anywhere(
    failing_call: str, caplog: pytest.LogCaptureFixture
) -> None:
    # given
    manager, direct = _with_redis()
    stored = json.dumps(_login("l1", time.time()))
    direct.set(_REDIS_KEY, stored)

    # when
    with (
        caplog.at_level(logging.WARNING, logger=_LOGGER),
        _redis_fails(manager, failing_call),
        pytest.raises(SessionStoreUnavailableError) as raised,
    ):
        await manager.save_storage_state(
            _URL, _state("l2"), "ua", None, PRODUCED_BY_IMPORT, replaces_login=True
        )

    # then
    _assert_refused_with_no_redis_text(raised.value)
    assert direct.get(_REDIS_KEY) == stored
    _assert_one_error_line_naming_only_the_session_and_the_failure(caplog)


async def test_a_redis_failure_on_the_last_write_of_a_new_login_writes_nothing_anywhere(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # given
    manager, direct = _with_redis()
    direct.set(_REDIS_KEY, json.dumps(_login("l1", time.time())))
    client = manager.redis_client
    assert client is not None
    real_eval = client.eval
    landings: list[str] = []

    async def another_save_lands_first(*args: Any) -> Any:
        landings.append(json.dumps(_login(f"landing-{len(landings)}", time.time())))
        direct.set(_REDIS_KEY, landings[-1])

        return await real_eval(*args)

    # when
    with (
        caplog.at_level(logging.WARNING, logger=_LOGGER),
        patch.object(client, "eval", new=another_save_lands_first),
        _redis_fails(manager, "set"),
        pytest.raises(SessionStoreUnavailableError),
    ):
        await manager.save_storage_state(
            _URL, _state("l2"), "ua", None, PRODUCED_BY_IMPORT, replaces_login=True
        )

    # then
    assert direct.get(_REDIS_KEY) == landings[-1]
    _assert_one_error_line_naming_only_the_session_and_the_failure(caplog)


async def test_a_read_after_redis_is_back_serves_only_what_redis_holds() -> None:
    # given
    manager, direct = _with_redis()
    direct.set(_REDIS_KEY, json.dumps(_login("l1", time.time())))
    with _redis_fails(manager, "eval"), pytest.raises(SessionStoreUnavailableError):
        await manager.save_storage_state(
            _URL, _state("l2"), "ua", None, PRODUCED_BY_IMPORT, replaces_login=True
        )

    # when
    replay = await manager.get_replay(_URL, family=BrowserFamily.CHROMIUM)

    # then
    assert replay.storage_state == _state("l1")


async def test_a_redis_failure_while_sliding_writes_nothing_anywhere(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # given
    manager, direct = _with_redis()
    stored = json.dumps(_login("l1", time.time() - 60))
    direct.set(_REDIS_KEY, stored)

    # when
    with caplog.at_level(logging.WARNING, logger=_LOGGER), _redis_fails(manager, "eval"):
        await manager.slide_auth_ttl(_URL)

    # then
    assert direct.get(_REDIS_KEY) == stored
    _assert_one_error_line_naming_only_the_session_and_the_failure(caplog)


@pytest.mark.parametrize("failing_call", ["get", "eval"])
async def test_a_redis_failure_while_forgetting_indexed_db_writes_nothing_anywhere(
    failing_call: str, caplog: pytest.LogCaptureFixture
) -> None:
    # given
    manager, direct = _with_redis()
    record = _with_indexed_db(_login("l1", time.time()))
    stored = json.dumps(record)
    direct.set(_REDIS_KEY, stored)

    # when
    with caplog.at_level(logging.WARNING, logger=_LOGGER), _redis_fails(manager, failing_call):
        rebased = await manager.forget_unrestorable_indexed_db(_URL, None, record["auth"]["storage_state"])

    # then
    assert rebased is None
    assert direct.get(_REDIS_KEY) == stored
    _assert_one_error_line_naming_only_the_session_and_the_failure(caplog)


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


async def test_a_redis_failure_while_clearing_refuses_the_clear_and_logs_one_error_line_and_no_cleared_line(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # given
    manager, direct = _with_redis()
    stored = json.dumps(_login("l1", time.time()))
    direct.set(_REDIS_KEY, stored)

    # when
    with (
        caplog.at_level(logging.INFO, logger=_LOGGER),
        _redis_fails(manager, "delete"),
        pytest.raises(SessionStoreUnavailableError) as raised,
    ):
        await manager.clear_session(_URL)

    # then
    assert raised.value.__cause__ is None
    assert raised.value.__context__ is None
    assert "hunter2" not in str(raised.value)
    assert direct.get(_REDIS_KEY) == stored
    assert "Cleared session" not in caplog.text
    _assert_one_error_line_naming_only_the_session_and_the_failure(caplog)


@pytest.mark.parametrize("failing_call", ["get", "eval"])
async def test_a_redis_failure_while_importing_a_login_refuses_the_import_and_writes_nothing_anywhere(
    failing_call: str, caplog: pytest.LogCaptureFixture
) -> None:
    # given
    manager, direct = _with_redis()
    stored = json.dumps(_login("l1", time.time()))
    direct.set(_REDIS_KEY, stored)

    # when
    with (
        caplog.at_level(logging.WARNING, logger=_LOGGER),
        _redis_fails(manager, failing_call),
        pytest.raises(SessionStoreUnavailableError) as raised,
    ):
        await manager.import_login(_URL, _state("l2"), "ua", None)

    # then
    assert raised.value.__cause__ is None
    assert raised.value.__context__ is None
    assert "hunter2" not in str(raised.value)
    assert direct.get(_REDIS_KEY) == stored
    _assert_one_error_line_naming_only_the_session_and_the_failure(caplog)


async def test_an_imported_login_is_stored_as_an_import_that_replaces_the_stored_login() -> None:
    # given
    manager, direct = _with_redis()
    direct.set(_REDIS_KEY, json.dumps(_login("l1", time.time())))

    # when
    await manager.import_login(_URL, _state("l2"), "ua", None)

    # then
    raw = direct.get(_REDIS_KEY)
    assert isinstance(raw, str)
    auth = json.loads(raw)["auth"]
    assert auth["storage_state"] == _state("l2")
    assert auth["produced_by"] == PRODUCED_BY_IMPORT
    assert auth["is_login"] is True
    assert auth["user_agent"] == "ua"


@pytest.mark.parametrize(
    ("raw", "type_name"),
    [("[]", "list"), ('"text"', "str"), ("7", "int"), ("[" * 100_000 + "]" * 100_000, "RecursionError")],
    ids=["list", "string", "number", "nested-too-deep"],
)
async def test_a_redis_record_that_is_no_json_object_reads_as_none_with_one_warning_naming_its_type(
    raw: str, type_name: str, caplog: pytest.LogCaptureFixture
) -> None:
    # given
    manager, direct = _with_redis()
    direct.set(_REDIS_KEY, raw)

    # when
    with caplog.at_level(logging.WARNING, logger=_LOGGER):
        replay = await manager.get_replay(_URL, family=BrowserFamily.CHROMIUM)

    # then
    assert replay.storage_state is None
    warnings = [record.getMessage() for record in caplog.records if record.levelno == logging.WARNING]
    assert len(warnings) == 1
    assert warnings[0].endswith(f"as none: {type_name}")


async def test_a_save_replaces_a_redis_record_that_is_no_json_object() -> None:
    # given
    manager, direct = _with_redis()
    direct.set(_REDIS_KEY, "[]")

    # when
    await manager.import_login(_URL, _state("l2"), "ua", None)

    # then
    raw = direct.get(_REDIS_KEY)
    assert isinstance(raw, str)
    assert json.loads(raw)["auth"]["storage_state"] == _state("l2")


@pytest.mark.parametrize(
    ("failing_call", "operation"),
    [
        ("get", "read_for_update"),
        ("eval", "write_unchanged"),
        ("eval", "replace_unchanged"),
        ("set", "save_record"),
    ],
)
async def test_a_failed_redis_call_names_only_its_type_and_carries_no_cause_or_context(
    failing_call: str, operation: str
) -> None:
    # given
    manager, _ = _with_redis()
    read = _Read({}, "{}")
    calls: dict[str, Callable[[], Awaitable[object]]] = {
        "read_for_update": lambda: manager._read_for_update(_SITE, _PROFILE),
        "write_unchanged": lambda: manager._write_unchanged(_SITE, _PROFILE, read, {}),
        "replace_unchanged": lambda: manager._replace_unchanged(_SITE, _PROFILE, read, {}),
        "save_record": lambda: manager._save_record(_SITE, _PROFILE, {}),
    }

    # when
    with _redis_fails(manager, failing_call), pytest.raises(_RedisFailedError) as raised:
        await calls[operation]()

    # then
    assert str(raised.value) == "ConnectionError"
    assert raised.value.__cause__ is None
    assert raised.value.__context__ is None

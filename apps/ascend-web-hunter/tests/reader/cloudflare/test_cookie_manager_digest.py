"""The digest of a stored auth state is computed only where a NoVNC window or its save needs it, off the event
loop."""

import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from itertools import chain, repeat
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from playwright.async_api import Error as PlaywrightError

from src.config.config import settings
from src.reader.browser_guard import BrowserFamily
from src.reader.cloudflare import cookie_manager as cookie_manager_module
from src.reader.cloudflare.cookie_manager import (
    PRODUCED_BY_NOVNC,
    CookieManager,
    WindowReplay,
    recording_replayed_logins,
    storage_state_digest,
)
from src.session.replay_context import failed_restores, restore_replay
from tests.reader.cloudflare.stored_session_records import change_stored_auth

_URL = "https://app.example.com/dashboard"
_COOKIE = {"name": "session", "value": "s", "domain": "app.example.com", "path": "/"}
_LOGIN = {"cookies": [_COOKIE], "origins": [{"origin": "https://app.example.com", "localStorage": []}]}


def _fresh() -> CookieManager:
    CookieManager._instance = None

    return CookieManager()


@contextmanager
def _digest_threads(target: str) -> Iterator[list[int]]:
    threads: list[int] = []
    real: Callable[..., str] = storage_state_digest

    def recording(storage_state: Any) -> str:
        threads.append(threading.get_ident())

        return real(storage_state)

    with patch(target, side_effect=recording):
        yield threads


async def _stored_login(manager: CookieManager) -> None:
    await manager.save_storage_state(_URL, _LOGIN, "ua", None, PRODUCED_BY_NOVNC, replaces_login=True)


async def test_a_replay_for_a_tier_computes_no_digest() -> None:
    # given
    manager = _fresh()
    await _stored_login(manager)

    # when
    with _digest_threads("src.reader.cloudflare.cookie_manager.storage_state_digest") as threads:
        replay = await manager.get_replay(_URL, family=BrowserFamily.CHROMIUM)

    # then
    assert threads == []
    assert replay.auth_digest is None


async def test_a_replay_for_a_window_computes_the_digest_of_the_stored_auth_off_the_event_loop() -> None:
    # given
    manager = _fresh()
    await _stored_login(manager)

    # when
    with _digest_threads("src.reader.cloudflare.cookie_manager.storage_state_digest") as threads:
        replay = await manager.get_replay(_URL, family=BrowserFamily.CHROMIUM, with_auth_digest=True)

    # then
    assert replay.auth_digest == storage_state_digest(_LOGIN)
    assert threads
    assert threading.get_ident() not in threads


async def test_a_replay_for_a_recording_read_records_the_stored_auth_digest_off_the_event_loop() -> None:
    # given
    manager = _fresh()
    await _stored_login(manager)

    # when
    with (
        _digest_threads("src.reader.cloudflare.cookie_manager.storage_state_digest") as threads,
        recording_replayed_logins() as replayed,
    ):
        replay = await manager.get_replay(_URL, family=BrowserFamily.CHROMIUM)

    # then
    assert replayed == [storage_state_digest(_LOGIN)]
    assert replay.auth_digest is None
    assert threads
    assert threading.get_ident() not in threads


async def test_a_replay_for_a_recording_read_with_no_stored_login_records_no_login() -> None:
    # given
    manager = _fresh()

    # when
    with recording_replayed_logins() as replayed:
        await manager.get_replay(_URL, family=BrowserFamily.CHROMIUM, with_auth_digest=True)

    # then
    assert replayed == [""]


@pytest.mark.parametrize(
    ("field", "value"),
    [("saved_at", 0), ("storage_state", {"cookies": [], "origins": []})],
    ids=["expired", "no-login-state"],
)
async def test_a_replay_for_a_recording_read_that_drops_the_stored_auth_records_no_login(
    field: str, value: object
) -> None:
    # given
    manager = _fresh()
    await _stored_login(manager)
    change_stored_auth(field, value)

    # when
    with recording_replayed_logins() as replayed:
        replay = await manager.get_replay(_URL, family=BrowserFamily.CHROMIUM)

    # then
    assert replayed == [""]
    assert replay.storage_state is None


async def test_a_login_that_expires_during_a_replay_is_recorded_and_replayed_alike() -> None:
    # given
    manager = _fresh()
    await _stored_login(manager)
    now = time.time()
    moments = chain([now], repeat(now + settings.SESSION_AUTH_TTL_SECONDS + 1))

    # when
    with (
        patch.object(cookie_manager_module, "time", SimpleNamespace(time=lambda: next(moments))),
        recording_replayed_logins() as replayed,
    ):
        replay = await manager.get_replay(_URL, family=BrowserFamily.CHROMIUM)

    # then
    assert replayed == [storage_state_digest(_LOGIN)]
    assert replay.storage_state is not None
    assert replay.storage_state["cookies"] == [_COOKIE]


@pytest.mark.parametrize(
    "origins",
    [[], [{"origin": "https://login.provider.test", "localStorage": [{"name": "session", "value": "p"}]}]],
    ids=["cookies-only", "with-an-origin-of-another-site"],
)
async def test_a_login_whose_every_cookie_a_replay_drops_is_neither_recorded_nor_replayed(
    origins: list[dict[str, Any]],
) -> None:
    # given
    manager = _fresh()
    await _stored_login(manager)
    change_stored_auth("storage_state", {"cookies": [{**_COOKIE, "value": "a;b"}], "origins": origins})

    # when
    with recording_replayed_logins() as replayed:
        replay = await manager.get_replay(_URL, family=BrowserFamily.CHROMIUM)

    # then
    assert replayed == [""]
    assert replay.storage_state is None


async def test_a_save_without_a_window_replay_computes_no_digest() -> None:
    # given
    manager = _fresh()

    # when
    with _digest_threads("src.reader.cloudflare.cookie_manager.storage_state_digest") as threads:
        handed_back = await manager.save_storage_state(_URL, _LOGIN, "ua", None, PRODUCED_BY_NOVNC)

    # then
    assert threads == []
    assert handed_back == WindowReplay()


async def test_a_save_of_a_window_hands_back_the_digest_it_stored_computed_off_the_event_loop() -> None:
    # given
    manager = _fresh()

    # when
    with _digest_threads("src.reader.cloudflare.cookie_manager.storage_state_digest") as threads:
        handed_back = await manager.save_storage_state(
            _URL, _LOGIN, "ua", None, PRODUCED_BY_NOVNC, replaces_login=True, window_replay=WindowReplay()
        )

    # then
    assert handed_back == WindowReplay(basis=storage_state_digest(_LOGIN))
    assert threads
    assert threading.get_ident() not in threads


async def test_a_save_that_writes_nothing_hands_back_the_window_record_unchanged() -> None:
    # given
    manager = _fresh()
    opened = WindowReplay(basis="opened")

    # when
    with patch.object(cookie_manager_module, "stored_sessions_allowed", return_value=False):
        handed_back = await manager.save_storage_state(
            _URL, _LOGIN, "ua", None, PRODUCED_BY_NOVNC, window_replay=opened
        )

    # then
    assert handed_back == opened


async def test_a_new_login_save_that_writes_nothing_hands_back_the_window_record_as_lost() -> None:
    # given
    manager = _fresh()

    # when
    with patch.object(cookie_manager_module, "stored_sessions_allowed", return_value=False):
        handed_back = await manager.save_storage_state(
            _URL,
            _LOGIN,
            "ua",
            None,
            PRODUCED_BY_NOVNC,
            replaces_login=True,
            window_replay=WindowReplay(basis="opened"),
        )

    # then
    assert handed_back == WindowReplay(basis="opened", lost=True)


async def test_a_replay_for_a_window_hands_back_the_digest_of_an_expired_stored_login() -> None:
    # given
    manager = _fresh()
    await _stored_login(manager)
    change_stored_auth("saved_at", 0)

    # when
    replay = await manager.get_replay(_URL, family=BrowserFamily.CHROMIUM, with_auth_digest=True)

    # then
    assert replay.storage_state is None
    assert replay.auth_digest == storage_state_digest(_LOGIN)


async def test_a_restore_of_a_state_without_indexed_db_computes_no_digest() -> None:
    # given
    restore = AsyncMock(return_value="context")

    # when
    with _digest_threads("src.session.replay_context.storage_state_digest") as threads:
        await restore_replay(restore, _LOGIN, _URL, None, family=BrowserFamily.CHROMIUM)

    # then
    assert threads == []
    restore.assert_awaited_once()


async def test_a_restore_of_a_state_with_indexed_db_computes_its_digest_off_the_event_loop() -> None:
    # given
    failed_restores.clear()
    state = {
        "cookies": [_COOKIE],
        "origins": [
            {
                "origin": "https://app.example.com",
                "localStorage": [],
                "indexedDB": [{"name": "app", "version": 1, "stores": []}],
            }
        ],
    }
    restore = AsyncMock(return_value="context")

    # when
    with _digest_threads("src.session.replay_context.storage_state_digest") as threads:
        await restore_replay(restore, state, _URL, None, family=BrowserFamily.CHROMIUM)

    # then
    assert threads
    assert threading.get_ident() not in threads


async def test_a_failed_restore_without_indexed_db_remembers_its_digest_computed_off_the_event_loop() -> None:
    # given
    failed_restores.clear()
    failure = PlaywrightError("Error setting storage state:\nError: Unable to restore IndexedDB: unknown")
    restore = AsyncMock(side_effect=[failure, "context"])

    # when
    with _digest_threads("src.session.replay_context.storage_state_digest") as threads:
        context = await restore_replay(restore, _LOGIN, _URL, None, family=BrowserFamily.CHROMIUM)

    # then
    assert context == "context"
    assert threads
    assert threading.get_ident() not in threads
    remembered = failed_restores.holds(
        ("example.com", "default", BrowserFamily.CHROMIUM), storage_state_digest(_LOGIN)
    )
    assert remembered == frozenset()

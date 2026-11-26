"""A context made from a stored replay is retried once without IndexedDB when Playwright cannot restore it."""

import logging
from typing import Any
from unittest.mock import AsyncMock, call, patch

import pytest
from patchright.async_api import Error as PatchrightError
from playwright.async_api import Error as PlaywrightError

from src.session.replay_context import new_replay_context, restore_replay, without_indexed_db

_FORGET = "src.session.replay_context.cookie_manager.forget_unrestorable_indexed_db"

_URL = "https://app.example.com/dashboard"
_PROFILE = "work"
_RESTORE_FAILURE = (
    "Browser.new_context: Error setting storage state:\n"
    "Error: Unable to restore IndexedDB: Failed to execute 'add' on 'IDBObjectStore': secret-detail"
)


def _state() -> dict[str, Any]:
    return {
        "cookies": [{"name": "session", "value": "secret-cookie", "domain": "app.example.com", "path": "/"}],
        "origins": [
            {
                "origin": "https://app.example.com",
                "localStorage": [{"name": "token", "value": "t"}],
                "indexedDB": [{"name": "app", "version": 1, "stores": []}],
            },
            {"origin": "https://auth.example.com", "localStorage": []},
        ],
    }


def _without_indexed_db() -> dict[str, Any]:
    state = _state()
    del state["origins"][0]["indexedDB"]

    return state


def test_without_indexed_db_keeps_the_cookies_and_local_storage_and_leaves_the_state_unchanged() -> None:
    # given
    state = _state()

    # when
    trimmed = without_indexed_db(state)

    # then
    assert trimmed == _without_indexed_db()
    assert state == _state()


async def test_a_replay_without_a_stored_state_makes_one_context_with_no_storage_state() -> None:
    # given
    new_context = AsyncMock(return_value="context")

    # when
    context = await new_replay_context(new_context, _URL, _PROFILE, None, locale="en-US")

    # then
    assert context == "context"
    new_context.assert_awaited_once_with(locale="en-US")


async def test_a_replay_playwright_restores_makes_one_context_with_the_whole_state() -> None:
    # given
    new_context = AsyncMock(return_value="context")

    # when
    with patch(_FORGET, new=AsyncMock()) as forget:
        context = await new_replay_context(new_context, _URL, _PROFILE, _state(), locale="en-US")

    # then
    assert context == "context"
    forget.assert_not_awaited()
    new_context.assert_awaited_once_with(locale="en-US", storage_state=_state())


@pytest.mark.parametrize("error_type", [PlaywrightError, PatchrightError], ids=["playwright", "patchright"])
async def test_an_indexed_db_restore_failure_is_retried_once_without_the_indexed_db(
    error_type: type[Exception], caplog: pytest.LogCaptureFixture
) -> None:
    # given
    new_context = AsyncMock(side_effect=[error_type(_RESTORE_FAILURE), "context"])

    # when
    with (
        caplog.at_level(logging.WARNING, logger="src.session.replay_context"),
        patch(_FORGET, new=AsyncMock()) as forget,
    ):
        context = await new_replay_context(new_context, _URL, _PROFILE, _state(), locale="en-US")

    # then
    assert context == "context"
    forget.assert_awaited_once_with(_URL, _PROFILE, _state())
    assert new_context.await_args_list == [
        call(locale="en-US", storage_state=_state()),
        call(locale="en-US", storage_state=_without_indexed_db()),
    ]
    assert [record.getMessage() for record in caplog.records] == [
        "[ReplayContext] Replayed the stored session of example.com without its IndexedDB, "
        "Playwright could not restore it: Error"
    ]


@pytest.mark.parametrize(
    "error",
    [
        PlaywrightError("Browser.new_context: Error setting storage state:\nError: Cookie should have a url"),
        PlaywrightError("Browser.new_context: Target page, context or browser has been closed"),
        RuntimeError("Unable to restore IndexedDB"),
    ],
    ids=["another-storage-state-failure", "another-playwright-failure", "not-a-playwright-error"],
)
async def test_any_other_failure_is_raised_without_a_retry(error: Exception) -> None:
    # given
    new_context = AsyncMock(side_effect=error)

    # when / then
    with pytest.raises(type(error)), patch(_FORGET, new=AsyncMock()) as forget:
        await new_replay_context(new_context, _URL, _PROFILE, _state())
    new_context.assert_awaited_once()
    forget.assert_not_awaited()


async def test_a_second_indexed_db_restore_failure_is_raised() -> None:
    # given
    restore = AsyncMock(side_effect=[PlaywrightError(_RESTORE_FAILURE), PlaywrightError(_RESTORE_FAILURE)])

    # when / then
    with (
        pytest.raises(PlaywrightError, match="Unable to restore IndexedDB"),
        patch(_FORGET, new=AsyncMock()) as forget,
    ):
        await restore_replay(restore, _state(), _URL, _PROFILE)
    assert restore.await_args_list == [call(_state()), call(_without_indexed_db())]
    forget.assert_awaited_once_with(_URL, _PROFILE, _state())

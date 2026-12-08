"""A context made from a stored replay is retried once without IndexedDB when Playwright cannot restore it."""

import asyncio
import gc
import logging
from collections.abc import Awaitable, Callable
from typing import Any
from unittest.mock import AsyncMock, MagicMock, call, patch

import pytest
from patchright.async_api import Error as PatchrightError
from playwright.async_api import Error as PlaywrightError

from src.reader.browser_guard import BrowserFamily
from src.session.replay_context import (
    FAILED_RESTORE_MEMORY_SECONDS,
    FAILED_RESTORES_MAX_RECORDS,
    ReplayBasis,
    failed_restores,
    new_replay_context,
    replayed_storage_state,
    restore_replay,
    without_indexed_db,
)

_FORGET = "src.session.replay_context.cookie_manager.forget_unrestorable_indexed_db"

_URL = "https://app.example.com/dashboard"
_PROFILE = "work"
_ADD = "Failed to execute 'add' on 'IDBObjectStore': "
_RESTORE_FAILURE_PREFIX = (
    "Browser.new_context: Error setting storage state:\nError: Unable to restore IndexedDB: "
)
_RESTORE_FAILURE = (
    f"{_RESTORE_FAILURE_PREFIX}{_ADD}The parameter is not a valid key.\n    at restore (utility)"
)
_FORGOTTEN = (
    "[ReplayContext] Replayed the stored session of example.com without its IndexedDB, "
    "Playwright could not restore it: Error"
)
_KEPT = (
    "[ReplayContext] Replayed the stored session of example.com without its IndexedDB for this read only "
    "and kept the stored IndexedDB, the restore failed for a reason other than its data: Error"
)

_CHROMIUM_DATA_ERRORS: list[Any] = [
    pytest.param(
        f"{_ADD}Evaluating the object store's key path did not yield a value.", id="key-path-no-value"
    ),
    pytest.param(
        f"{_ADD}The object store uses out-of-line keys and has no key generator and the key parameter was "
        "not provided.",
        id="out-of-line-key-missing",
    ),
    pytest.param(f"{_ADD}The parameter is not a valid key.", id="invalid-key"),
    pytest.param(
        f"{_ADD}The object store uses in-line keys and the key parameter was provided.",
        id="key-beside-key-path",
    ),
    pytest.param(
        f"{_ADD}Evaluating the object store's key path yielded a value that is not a valid key.",
        id="key-path-invalid-key",
    ),
    pytest.param(f"{_ADD}A generated key could not be inserted into the value.", id="generated-key"),
    pytest.param(f"{_ADD}URL object could not be cloned.", id="value-that-cannot-be-cloned"),
    pytest.param("Key already exists in the object store.", id="repeated-key"),
    pytest.param(
        "Unable to add key to index 'email': at least one key does not satisfy the uniqueness requirements.",
        id="repeated-unique-index-key",
    ),
    pytest.param("TypedArrayConstructor is not a constructor", id="unknown-typed-array"),
    pytest.param("Cannot read properties of null (reading 'b')", id="missing-binary-field"),
    pytest.param("Cannot read properties of null (reading 'm')", id="missing-error-field"),
    pytest.param("Cannot read properties of undefined (reading 'p')", id="missing-regular-expression-field"),
    pytest.param("value.a is not iterable", id="array-that-is-no-list"),
    pytest.param("value.o is not iterable", id="object-that-is-no-list"),
    pytest.param("Failed to construct 'URL': Invalid URL", id="invalid-address"),
    pytest.param("Cannot convert x to a BigInt", id="invalid-big-integer"),
    pytest.param("Invalid regular expression: /(/: Unterminated group", id="invalid-regular-expression"),
]

_OTHER_RESTORE_FAILURES: list[Any] = [
    pytest.param(f"{_ADD}The current transaction exceeded its quota limitations.", id="quota-exceeded"),
    pytest.param("Internal error opening backing store for indexedDB.open.", id="unknown-error"),
    pytest.param("The transaction was aborted, so the request cannot be fulfilled.", id="abort-error"),
    pytest.param(
        "Failed to execute 'transaction' on 'IDBDatabase': The database connection is closing.",
        id="invalid-state-error",
    ),
    pytest.param(f"{_ADD}The transaction is not active.", id="transaction-inactive"),
    pytest.param(
        "Failed to execute 'atob' on 'Window': The string to be decoded is not correctly encoded.",
        id="invalid-character-error",
    ),
    pytest.param(
        f"{_ADD}The parameter is not a valid key. And more", id="data-error-text-with-more-after-it"
    ),
    pytest.param("", id="no-detail"),
    pytest.param("Cannot read properties of null (reading 'databases')", id="no-indexed-db-in-the-page"),
    pytest.param(
        "Version change transaction was aborted in upgradeneeded event handler.",
        id="upgrade-aborted-with-a-layout-chromium-creates",
    ),
]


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
    context = await new_replay_context(
        new_context, _URL, _PROFILE, None, family=BrowserFamily.CHROMIUM, locale="en-US"
    )

    # then
    assert context == "context"
    new_context.assert_awaited_once_with(locale="en-US")


async def test_a_replay_playwright_restores_makes_one_context_with_the_whole_state() -> None:
    # given
    new_context = AsyncMock(return_value="context")

    # when
    with patch(_FORGET, new=AsyncMock()) as forget:
        context = await new_replay_context(
            new_context, _URL, _PROFILE, _state(), family=BrowserFamily.CHROMIUM, locale="en-US"
        )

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
        context = await new_replay_context(
            new_context, _URL, _PROFILE, _state(), family=BrowserFamily.CHROMIUM, locale="en-US"
        )

    # then
    assert context == "context"
    forget.assert_awaited_once_with(_URL, _PROFILE, _state(), basis=None)
    assert new_context.await_args_list == [
        call(locale="en-US", storage_state=_state()),
        call(locale="en-US", storage_state=_without_indexed_db()),
    ]
    assert [record.getMessage() for record in caplog.records] == [_FORGOTTEN]


@pytest.mark.parametrize(("written", "basis_after"), [("written", "written"), (None, "read")])
async def test_a_forget_moves_the_basis_of_a_window_only_onto_a_state_it_wrote_over_that_basis(
    written: str | None, basis_after: str
) -> None:
    # given
    basis = ReplayBasis("read")
    new_context = AsyncMock(side_effect=[PlaywrightError(_RESTORE_FAILURE), "context"])

    # when
    with patch(_FORGET, new=AsyncMock(return_value=written)) as forget:
        await new_replay_context(
            new_context, _URL, _PROFILE, _state(), family=BrowserFamily.CHROMIUM, basis=basis, locale="en-US"
        )

    # then
    forget.assert_awaited_once_with(_URL, _PROFILE, _state(), basis="read")
    assert basis.digest == basis_after
    assert new_context.await_args_list == [
        call(locale="en-US", storage_state=_state()),
        call(locale="en-US", storage_state=_without_indexed_db()),
    ]


@pytest.mark.parametrize("detail", _CHROMIUM_DATA_ERRORS)
async def test_a_chromium_restore_failure_on_the_stored_data_forgets_the_stored_indexed_db(
    detail: str, caplog: pytest.LogCaptureFixture
) -> None:
    # given
    restore = AsyncMock(
        side_effect=[PlaywrightError(f"{_RESTORE_FAILURE_PREFIX}{detail}\nCall log:"), "context"]
    )

    # when
    with (
        caplog.at_level(logging.WARNING, logger="src.session.replay_context"),
        patch(_FORGET, new=AsyncMock()) as forget,
    ):
        context = await restore_replay(restore, _state(), _URL, _PROFILE, family=BrowserFamily.CHROMIUM)

    # then
    assert context == "context"
    forget.assert_awaited_once_with(_URL, _PROFILE, _state(), basis=None)
    assert restore.await_args_list == [call(_state()), call(_without_indexed_db())]
    assert [record.getMessage() for record in caplog.records] == [_FORGOTTEN]


@pytest.mark.parametrize("detail", _OTHER_RESTORE_FAILURES)
async def test_a_chromium_restore_failure_for_another_reason_replays_without_indexed_db_and_keeps_it_stored(
    detail: str, caplog: pytest.LogCaptureFixture
) -> None:
    # given
    restore = AsyncMock(side_effect=[PlaywrightError(f"{_RESTORE_FAILURE_PREFIX}{detail}"), "context"])

    # when
    with (
        caplog.at_level(logging.WARNING, logger="src.session.replay_context"),
        patch(_FORGET, new=AsyncMock()) as forget,
    ):
        context = await restore_replay(restore, _state(), _URL, _PROFILE, family=BrowserFamily.CHROMIUM)

    # then
    assert context == "context"
    forget.assert_not_awaited()
    assert restore.await_args_list == [call(_state()), call(_without_indexed_db())]
    assert [record.getMessage() for record in caplog.records] == [_KEPT]


@pytest.mark.parametrize(
    "detail",
    [
        pytest.param("Data provided to an operation does not meet requirements.", id="camoufox-data-error"),
        pytest.param(
            "A mutation operation in the transaction failed because a constraint was not satisfied.",
            id="camoufox-constraint-error",
        ),
        pytest.param(f"{_ADD}The parameter is not a valid key.", id="chromium-data-error-text"),
    ],
)
async def test_a_camoufox_restore_failure_replays_without_indexed_db_and_keeps_it_stored(
    detail: str, caplog: pytest.LogCaptureFixture
) -> None:
    # given
    new_context = AsyncMock(side_effect=[PlaywrightError(f"{_RESTORE_FAILURE_PREFIX}{detail}"), "context"])

    # when
    with (
        caplog.at_level(logging.WARNING, logger="src.session.replay_context"),
        patch(_FORGET, new=AsyncMock()) as forget,
    ):
        context = await new_replay_context(
            new_context, _URL, _PROFILE, _state(), family=BrowserFamily.FIREFOX
        )

    # then
    assert context == "context"
    forget.assert_not_awaited()
    assert new_context.await_args_list == [
        call(storage_state=_state()),
        call(storage_state=_without_indexed_db()),
    ]
    assert [record.getMessage() for record in caplog.records] == [_KEPT]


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
        await new_replay_context(new_context, _URL, _PROFILE, _state(), family=BrowserFamily.CHROMIUM)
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
        await restore_replay(restore, _state(), _URL, _PROFILE, family=BrowserFamily.CHROMIUM)
    assert restore.await_args_list == [call(_state()), call(_without_indexed_db())]
    forget.assert_awaited_once_with(_URL, _PROFILE, _state(), basis=None)


_UPGRADE_ABORTED = "Version change transaction was aborted in upgradeneeded event handler."


def _store(**shape: Any) -> dict[str, Any]:
    return {"name": "store", "autoIncrement": False, "records": [], "indexes": [], **shape}


def _index(**shape: Any) -> dict[str, Any]:
    return {"name": "by_a", "keyPath": "a", "multiEntry": False, "unique": False, **shape}


def _state_of_stores(*stores: dict[str, Any]) -> dict[str, Any]:
    state = _state()
    state["origins"][0]["indexedDB"] = [{"name": "app", "version": 1, "stores": list(stores)}]

    return state


@pytest.mark.parametrize(
    "stores",
    [
        pytest.param([_store(), _store()], id="repeated-store-name"),
        pytest.param([_store(indexes=[_index(), _index()])], id="repeated-index-name"),
        pytest.param([_store(autoIncrement=True, keyPath="")], id="auto-increment-over-an-empty-key-path"),
        pytest.param(
            [_store(autoIncrement=True, keyPathArray=["a"])], id="auto-increment-over-a-key-path-array"
        ),
        pytest.param([_store(keyPath="a b")], id="store-key-path-syntax"),
        pytest.param([_store(keyPathArray=["a", "b c"])], id="store-key-path-array-item-syntax"),
        pytest.param([_store(keyPathArray=[])], id="empty-store-key-path-array"),
        pytest.param([_store(indexes=[_index(keyPath="1x")])], id="index-key-path-syntax"),
        pytest.param(
            [_store(indexes=[{"name": "i", "keyPathArray": [], "multiEntry": False, "unique": False}])],
            id="empty-index-key-path-array",
        ),
        pytest.param(
            [
                _store(
                    indexes=[{"name": "i", "keyPathArray": ["a", "b"], "multiEntry": True, "unique": False}]
                )
            ],
            id="multi-entry-over-a-key-path-array",
        ),
    ],
)
async def test_an_aborted_upgrade_of_a_layout_chromium_cannot_create_forgets_the_stored_indexed_db(
    stores: list[dict[str, Any]],
) -> None:
    # given
    state = _state_of_stores(*stores)
    restore = AsyncMock(
        side_effect=[PlaywrightError(f"{_RESTORE_FAILURE_PREFIX}{_UPGRADE_ABORTED}"), "context"]
    )

    # when
    with patch(_FORGET, new=AsyncMock()) as forget:
        context = await restore_replay(restore, state, _URL, _PROFILE, family=BrowserFamily.CHROMIUM)

    # then
    assert context == "context"
    forget.assert_awaited_once_with(_URL, _PROFILE, state, basis=None)


@pytest.mark.parametrize(
    "stores",
    [
        pytest.param([], id="no-store"),
        pytest.param(
            [
                _store(
                    keyPath="a.b",
                    indexes=[_index(), _index(name="by_pair", keyPath=None, keyPathArray=["a", "c"])],
                ),
                _store(
                    name="second",
                    autoIncrement=True,
                    keyPath="id",
                    indexes=[{"name": "i", "multiEntry": True, "unique": True}],
                ),
            ],
            id="stores-and-indexes-chromium-creates",
        ),
    ],
)
async def test_an_aborted_upgrade_of_a_layout_chromium_creates_keeps_the_stored_indexed_db(
    stores: list[dict[str, Any]],
) -> None:
    # given
    state = _state_of_stores(*stores)
    restore = AsyncMock(
        side_effect=[PlaywrightError(f"{_RESTORE_FAILURE_PREFIX}{_UPGRADE_ABORTED}"), "context"]
    )

    # when
    with patch(_FORGET, new=AsyncMock()) as forget:
        context = await restore_replay(restore, state, _URL, _PROFILE, family=BrowserFamily.CHROMIUM)

    # then
    assert context == "context"
    forget.assert_not_awaited()


_SITE_ORIGIN = "https://app.example.com"
_FRAME_ORIGIN = "https://widgets.example.net"
_DATA_ERROR = PlaywrightError(f"{_RESTORE_FAILURE}\nCall log:")
_OTHER_ERROR = PlaywrightError(f"{_RESTORE_FAILURE_PREFIX}Internal error.")


def _database(name: str) -> list[dict[str, Any]]:
    return [{"name": name, "version": 1, "stores": []}]


def _two_origins() -> dict[str, Any]:
    return {
        "cookies": [{"name": "session", "value": "secret-cookie", "domain": "app.example.com", "path": "/"}],
        "origins": [
            {
                "origin": _SITE_ORIGIN,
                "localStorage": [{"name": "token", "value": "t"}],
                "indexedDB": _database("site"),
            },
            {"origin": _FRAME_ORIGIN, "localStorage": [], "indexedDB": _database("frame")},
        ],
    }


def _keeping(*origins: str) -> dict[str, Any]:
    state = _two_origins()
    for origin in state["origins"]:
        if origin["origin"] not in origins:
            del origin["indexedDB"]

    return state


def _restoring(failing: dict[str, Exception], made: list[MagicMock]) -> AsyncMock:
    async def restore(state: dict[str, Any]) -> MagicMock:
        for origin in state["origins"]:
            if origin.get("indexedDB") and origin["origin"] in failing:
                raise failing[origin["origin"]]
        context = MagicMock(close=AsyncMock())
        made.append(context)

        return context

    return AsyncMock(side_effect=restore)


async def _close(context: MagicMock) -> None:
    await context.close()


async def test_a_data_error_of_one_origin_forgets_only_that_origin_and_replays_the_others() -> None:
    # given
    made: list[MagicMock] = []
    restore = _restoring({_FRAME_ORIGIN: _DATA_ERROR}, made)

    # when
    with patch(_FORGET, new=AsyncMock()) as forget:
        context = await restore_replay(
            restore, _two_origins(), _URL, _PROFILE, family=BrowserFamily.CHROMIUM, discard=_close
        )

    # then
    forget.assert_awaited_once_with(_URL, _PROFILE, _keeping(_FRAME_ORIGIN), basis=None)
    assert restore.await_args_list == [
        call(_two_origins()),
        call(_alone(_SITE_ORIGIN)),
        call(_alone(_FRAME_ORIGIN)),
        call(_keeping(_SITE_ORIGIN)),
    ]
    assert context is made[-1]
    made[0].close.assert_awaited_once()
    context.close.assert_not_awaited()


async def test_an_origin_that_fails_alone_for_another_reason_is_left_out_of_this_read_and_kept() -> None:
    # given
    made: list[MagicMock] = []
    restore = _restoring({_SITE_ORIGIN: _DATA_ERROR, _FRAME_ORIGIN: _OTHER_ERROR}, made)

    # when
    with patch(_FORGET, new=AsyncMock()) as forget:
        context = await restore_replay(
            restore, _two_origins(), _URL, _PROFILE, family=BrowserFamily.CHROMIUM, discard=_close
        )

    # then
    forget.assert_awaited_once_with(_URL, _PROFILE, _keeping(_SITE_ORIGIN), basis=None)
    assert restore.await_args_list[-1] == call(_keeping())
    assert context is made[-1]


async def test_origins_that_restore_alone_but_fail_together_keep_their_indexed_db_and_replay_without_it(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # given
    made: list[MagicMock] = []

    async def fails_together(state: dict[str, Any]) -> MagicMock:
        if sum(bool(origin.get("indexedDB")) for origin in state["origins"]) > 1:
            raise _DATA_ERROR
        context = MagicMock(close=AsyncMock())
        made.append(context)

        return context

    restore = AsyncMock(side_effect=fails_together)

    # when
    with (
        caplog.at_level(logging.WARNING, logger="src.session.replay_context"),
        patch(_FORGET, new=AsyncMock()) as forget,
    ):
        context = await restore_replay(
            restore, _two_origins(), _URL, _PROFILE, family=BrowserFamily.CHROMIUM, discard=_close
        )

    # then
    forget.assert_not_awaited()
    assert restore.await_args_list[-2:] == [
        call(_alone(_FRAME_ORIGIN)),
        call(without_indexed_db(_two_origins())),
    ]
    assert context is made[-1]
    assert [made[0].close.await_count, made[1].close.await_count, context.close.await_count] == [1, 1, 0]
    assert [record.getMessage() for record in caplog.records] == [_KEPT]


async def test_a_restore_that_returns_nothing_needs_nothing_discarded() -> None:
    # given
    async def set_storage_state(state: dict[str, Any]) -> None:
        if any(origin.get("indexedDB") and origin["origin"] == _FRAME_ORIGIN for origin in state["origins"]):
            raise _DATA_ERROR

    restore = AsyncMock(side_effect=set_storage_state)

    # when
    with patch(_FORGET, new=AsyncMock()) as forget:
        restored = await restore_replay(
            restore, _two_origins(), _URL, _PROFILE, family=BrowserFamily.CHROMIUM
        )

    # then
    assert restored is None
    forget.assert_awaited_once_with(_URL, _PROFILE, _keeping(_FRAME_ORIGIN), basis=None)
    assert restore.await_args_list[-1] == call(_keeping(_SITE_ORIGIN))


async def test_a_probe_that_fails_for_a_reason_other_than_indexed_db_is_raised() -> None:
    # given
    restore = AsyncMock(
        side_effect=[_DATA_ERROR, PlaywrightError("Target page, context or browser has been closed")]
    )

    # when / then
    with pytest.raises(PlaywrightError, match="has been closed"), patch(_FORGET, new=AsyncMock()) as forget:
        await restore_replay(restore, _two_origins(), _URL, _PROFILE, family=BrowserFamily.CHROMIUM)
    forget.assert_not_awaited()


async def test_a_replay_of_the_origins_left_that_fails_again_replays_without_indexed_db() -> None:
    # given
    restore = AsyncMock(side_effect=[_DATA_ERROR, "site-alone", _DATA_ERROR, _OTHER_ERROR, "context"])

    # when
    with patch(_FORGET, new=AsyncMock()) as forget:
        context = await restore_replay(
            restore, _two_origins(), _URL, _PROFILE, family=BrowserFamily.CHROMIUM, discard=AsyncMock()
        )

    # then
    assert context == "context"
    forget.assert_awaited_once_with(_URL, _PROFILE, _keeping(_FRAME_ORIGIN), basis=None)
    assert restore.await_args_list[-2:] == [
        call(_keeping(_SITE_ORIGIN)),
        call(without_indexed_db(_two_origins())),
    ]


async def test_a_replay_context_closes_each_context_it_made_only_to_find_the_failing_origin() -> None:
    # given
    made: list[MagicMock] = []
    restoring = _restoring({_FRAME_ORIGIN: _DATA_ERROR}, made)

    async def new_context(**options: Any) -> MagicMock:
        context: MagicMock = await restoring(options["storage_state"])

        return context

    # when
    with patch(_FORGET, new=AsyncMock()):
        context = await new_replay_context(
            new_context, _URL, _PROFILE, _two_origins(), family=BrowserFamily.CHROMIUM
        )

    # then
    assert context is made[-1]
    made[0].close.assert_awaited_once()
    context.close.assert_not_awaited()


async def test_a_replay_of_the_origins_left_that_fails_for_another_reason_is_raised() -> None:
    # given
    closed = PlaywrightError("Target page, context or browser has been closed")
    restore = AsyncMock(side_effect=[_DATA_ERROR, "site-alone", _DATA_ERROR, closed])

    # when / then
    with pytest.raises(PlaywrightError, match="has been closed"), patch(_FORGET, new=AsyncMock()):
        await restore_replay(
            restore, _two_origins(), _URL, _PROFILE, family=BrowserFamily.CHROMIUM, discard=AsyncMock()
        )
    assert restore.await_args_list[-1] == call(_keeping(_SITE_ORIGIN))


_CAP = "src.session.replay_context.settings.SESSION_REPLAY_MAX_ORIGINS_RESTORED_ALONE"
_SUBDOMAIN_ORIGINS = 500


def _many_origins(count: int) -> dict[str, Any]:
    return {
        "cookies": [{"name": "session", "value": "secret-cookie", "domain": "app.example.com", "path": "/"}],
        "origins": [
            {
                "origin": f"https://s{number}.example.com",
                "localStorage": [],
                "indexedDB": _database(f"d{number}"),
            }
            for number in range(count)
        ],
    }


def _counting_restore(failing_origin: str | None, error: Exception = _DATA_ERROR) -> AsyncMock:
    async def restore(state: dict[str, Any]) -> MagicMock:
        if any(origin.get("indexedDB") and origin["origin"] == failing_origin for origin in state["origins"]):
            raise error

        return MagicMock(close=AsyncMock())

    return AsyncMock(side_effect=restore)


async def test_a_state_with_more_origins_than_the_cap_replays_without_indexed_db_and_removes_nothing() -> (
    None
):
    # given
    cap = 8
    state = _many_origins(_SUBDOMAIN_ORIGINS)
    restore = _counting_restore("https://s250.example.com")

    # when
    with patch(_CAP, cap), patch(_FORGET, new=AsyncMock()) as forget:
        await restore_replay(restore, state, _URL, _PROFILE, family=BrowserFamily.CHROMIUM, discard=_close)

    # then
    assert restore.await_count <= cap + 2
    assert restore.await_args_list == [call(state), call(without_indexed_db(state))]
    forget.assert_not_awaited()


async def test_a_state_with_as_many_origins_as_the_cap_restores_each_origin_alone() -> None:
    # given
    cap = 3
    state = _many_origins(cap)
    restore = _counting_restore("https://s1.example.com")

    # when
    with patch(_CAP, cap), patch(_FORGET, new=AsyncMock()) as forget:
        await restore_replay(restore, state, _URL, _PROFILE, family=BrowserFamily.CHROMIUM, discard=_close)

    # then
    assert restore.await_count == cap + 2
    forget.assert_awaited_once()


@pytest.mark.parametrize(
    ("state", "error", "family"),
    [
        pytest.param(
            _many_origins(_SUBDOMAIN_ORIGINS), _DATA_ERROR, BrowserFamily.CHROMIUM, id="above-the-cap"
        ),
        pytest.param(_two_origins(), _OTHER_ERROR, BrowserFamily.CHROMIUM, id="another-reason"),
        pytest.param(_two_origins(), _DATA_ERROR, BrowserFamily.FIREFOX, id="camoufox"),
    ],
)
async def test_a_second_read_of_a_stored_state_whose_indexed_db_failed_makes_one_context(
    state: dict[str, Any], error: Exception, family: BrowserFamily
) -> None:
    # given
    failing = state["origins"][-1]["origin"]
    with patch(_FORGET, new=AsyncMock()):
        await restore_replay(
            _counting_restore(failing, error), state, _URL, _PROFILE, family=family, discard=_close
        )
    restore = _counting_restore(failing, error)

    # when
    with patch(_FORGET, new=AsyncMock()) as forget:
        await restore_replay(restore, state, _URL, _PROFILE, family=family, discard=_close)

    # then
    assert restore.await_args_list == [call(without_indexed_db(state))]
    forget.assert_not_awaited()


async def test_a_new_save_of_the_record_restores_its_indexed_db_again() -> None:
    # given
    with patch(_FORGET, new=AsyncMock()):
        await restore_replay(
            _counting_restore(_FRAME_ORIGIN, _OTHER_ERROR),
            _two_origins(),
            _URL,
            _PROFILE,
            family=BrowserFamily.CHROMIUM,
            discard=_close,
        )
    saved_again = _two_origins()
    saved_again["origins"][0]["localStorage"] = [{"name": "token", "value": "new"}]
    restore = _counting_restore(None)

    # when
    await restore_replay(restore, saved_again, _URL, _PROFILE, family=BrowserFamily.CHROMIUM, discard=_close)

    # then
    assert restore.await_args_list == [call(saved_again)]


async def test_a_failed_restore_of_one_profile_leaves_the_same_state_of_another_profile_whole() -> None:
    # given
    with patch(_FORGET, new=AsyncMock()):
        await restore_replay(
            _counting_restore(_FRAME_ORIGIN, _OTHER_ERROR),
            _two_origins(),
            _URL,
            _PROFILE,
            family=BrowserFamily.CHROMIUM,
            discard=_close,
        )
    restore = _counting_restore(None)

    # when
    await restore_replay(restore, _two_origins(), _URL, "home", family=BrowserFamily.CHROMIUM, discard=_close)

    # then
    assert restore.await_args_list == [call(_two_origins())]


async def test_a_failed_restore_is_tried_again_once_its_memory_runs_out(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # given
    now = [1000.0]
    monkeypatch.setattr(failed_restores, "clock", lambda: now[0])
    with patch(_FORGET, new=AsyncMock()):
        await restore_replay(
            _counting_restore(_FRAME_ORIGIN, _OTHER_ERROR),
            _two_origins(),
            _URL,
            _PROFILE,
            family=BrowserFamily.CHROMIUM,
            discard=_close,
        )
    now[0] += FAILED_RESTORE_MEMORY_SECONDS
    restore = _counting_restore(None)

    # when
    await restore_replay(
        restore, _two_origins(), _URL, _PROFILE, family=BrowserFamily.CHROMIUM, discard=_close
    )

    # then
    assert restore.await_args_list == [call(_two_origins())]


async def test_the_memory_of_failed_restores_keeps_only_the_latest_records() -> None:
    # given
    with patch(_FORGET, new=AsyncMock()):
        for number in range(FAILED_RESTORES_MAX_RECORDS + 1):
            await restore_replay(
                _counting_restore(_FRAME_ORIGIN, _OTHER_ERROR),
                _two_origins(),
                f"https://site{number}.com/",
                _PROFILE,
                family=BrowserFamily.CHROMIUM,
                discard=_close,
            )
    oldest, latest = _counting_restore(None), _counting_restore(None)

    # when
    await restore_replay(
        oldest, _two_origins(), "https://site0.com/", _PROFILE, family=BrowserFamily.CHROMIUM, discard=_close
    )
    await restore_replay(
        latest,
        _two_origins(),
        f"https://site{FAILED_RESTORES_MAX_RECORDS}.com/",
        _PROFILE,
        family=BrowserFamily.CHROMIUM,
        discard=_close,
    )

    # then
    assert oldest.await_args_list == [call(_two_origins())]
    assert latest.await_args_list == [call(without_indexed_db(_two_origins()))]


def _held_restore(
    failing: str | None, started: asyncio.Event, release: asyncio.Event, made: list[MagicMock]
) -> Callable[[dict[str, Any]], Awaitable[MagicMock]]:
    async def restore(state: dict[str, Any]) -> MagicMock:
        if any(origin.get("indexedDB") and origin["origin"] == failing for origin in state["origins"]):
            raise _DATA_ERROR
        started.set()
        await release.wait()
        context = MagicMock(close=AsyncMock())
        made.append(context)

        return context

    return restore


@pytest.mark.parametrize(
    ("failing", "held_call"),
    [
        pytest.param(None, 0, id="the-first-restore"),
        pytest.param(_FRAME_ORIGIN, 1, id="an-origin-restored-alone"),
        pytest.param(_FRAME_ORIGIN, 3, id="the-last-restore"),
    ],
)
async def test_a_read_cancelled_while_a_restore_runs_closes_the_context_that_restore_makes(
    failing: str | None, held_call: int
) -> None:
    # given
    made: list[MagicMock] = []
    started, release = asyncio.Event(), asyncio.Event()
    calls = 0
    held = _held_restore(failing, started, release, made)

    async def restore(state: dict[str, Any]) -> MagicMock:
        nonlocal calls
        calls += 1
        if calls - 1 == held_call:
            return await held(state)
        if any(origin.get("indexedDB") and origin["origin"] == failing for origin in state["origins"]):
            raise _DATA_ERROR
        context = MagicMock(close=AsyncMock())
        made.append(context)

        return context

    with patch(_FORGET, new=AsyncMock()):
        read = asyncio.ensure_future(
            restore_replay(
                restore, _two_origins(), _URL, _PROFILE, family=BrowserFamily.CHROMIUM, discard=_close
            )
        )
        await started.wait()

        # when
        read.cancel()
        with pytest.raises(asyncio.CancelledError):
            await read
        release.set()
        for _ in range(5):
            await asyncio.sleep(0)

    # then
    assert made
    assert all(context.close.await_count == 1 for context in made)


async def test_a_read_cancelled_while_a_context_made_alone_closes_finishes_that_close() -> None:
    # given
    closing, release = asyncio.Event(), asyncio.Event()
    made: list[MagicMock] = []
    restoring = _restoring({_FRAME_ORIGIN: _DATA_ERROR}, made)

    async def slow_close(context: MagicMock) -> None:
        closing.set()
        await release.wait()
        await context.close()

    with patch(_FORGET, new=AsyncMock()):
        read = asyncio.ensure_future(
            restore_replay(
                restoring, _two_origins(), _URL, _PROFILE, family=BrowserFamily.CHROMIUM, discard=slow_close
            )
        )
        await closing.wait()

        # when
        read.cancel()
        with pytest.raises(asyncio.CancelledError):
            await read
        release.set()
        for _ in range(5):
            await asyncio.sleep(0)

    # then
    made[0].close.assert_awaited_once()


async def test_a_read_cancelled_while_a_failing_restore_runs_leaves_nothing_to_close() -> None:
    # given
    started, release = asyncio.Event(), asyncio.Event()

    async def restore(state: dict[str, Any]) -> MagicMock:
        started.set()
        await release.wait()
        raise _OTHER_ERROR

    discard = AsyncMock()
    read = asyncio.ensure_future(
        restore_replay(
            restore, _two_origins(), _URL, _PROFILE, family=BrowserFamily.CHROMIUM, discard=discard
        )
    )
    await started.wait()

    # when
    read.cancel()
    with pytest.raises(asyncio.CancelledError):
        await read
    release.set()
    for _ in range(5):
        await asyncio.sleep(0)

    # then
    discard.assert_not_awaited()


@pytest.mark.parametrize("error_type", [PlaywrightError, PatchrightError, RuntimeError])
async def test_a_context_a_cancelled_read_made_that_fails_to_close_is_logged_by_its_error_type(
    error_type: type[Exception], caplog: pytest.LogCaptureFixture
) -> None:
    # given
    started, release = asyncio.Event(), asyncio.Event()

    async def restore(state: dict[str, Any]) -> MagicMock:
        started.set()
        await release.wait()

        return MagicMock()

    discard = AsyncMock(side_effect=error_type("Target page, context or browser has been closed"))
    read = asyncio.ensure_future(
        restore_replay(
            restore, _two_origins(), _URL, _PROFILE, family=BrowserFamily.CHROMIUM, discard=discard
        )
    )
    await started.wait()

    # when
    with caplog.at_level(logging.WARNING, logger="src.session.replay_context"):
        read.cancel()
        with pytest.raises(asyncio.CancelledError):
            await read
        release.set()
        for _ in range(5):
            await asyncio.sleep(0)

    # then
    assert [record.getMessage() for record in caplog.records] == [
        f"[ReplayContext] Could not close a context a cancelled read made: {error_type.__name__}"
    ]


@pytest.mark.parametrize(
    ("failed_in", "read_in"),
    [
        pytest.param(BrowserFamily.FIREFOX, BrowserFamily.CHROMIUM, id="camoufox-then-chromium"),
        pytest.param(BrowserFamily.CHROMIUM, BrowserFamily.FIREFOX, id="chromium-then-camoufox"),
    ],
)
async def test_a_failed_restore_in_one_browser_family_leaves_the_same_state_whole_in_the_other(
    failed_in: BrowserFamily, read_in: BrowserFamily
) -> None:
    # given
    with patch(_FORGET, new=AsyncMock()):
        await restore_replay(
            _counting_restore(_FRAME_ORIGIN, _OTHER_ERROR),
            _two_origins(),
            _URL,
            _PROFILE,
            family=failed_in,
            discard=_close,
        )
    restore = _counting_restore(None)

    # when
    await restore_replay(restore, _two_origins(), _URL, _PROFILE, family=read_in, discard=_close)

    # then
    assert restore.await_args_list == [call(_two_origins())]


def _failing_whole_and_frame_alone(
    whole: Exception, frame_alone: Exception, site_alone: Exception | None = None
) -> Callable[[dict[str, Any]], Awaitable[MagicMock]]:
    async def restore(state: dict[str, Any]) -> MagicMock:
        holding = {origin["origin"] for origin in state["origins"] if origin.get("indexedDB")}
        if holding == {_SITE_ORIGIN, _FRAME_ORIGIN}:
            raise whole
        if holding == {_FRAME_ORIGIN}:
            raise frame_alone
        if holding == {_SITE_ORIGIN} and site_alone is not None:
            raise site_alone

        return MagicMock(close=AsyncMock())

    return restore


async def test_a_second_read_of_a_failed_state_restores_the_indexed_db_of_the_origins_that_restored() -> None:
    # given
    restore = _failing_whole_and_frame_alone(_DATA_ERROR, _OTHER_ERROR)
    with patch(_FORGET, new=AsyncMock()) as forget:
        await restore_replay(
            AsyncMock(side_effect=restore),
            _two_origins(),
            _URL,
            _PROFILE,
            family=BrowserFamily.CHROMIUM,
            discard=_close,
        )
    second = AsyncMock(side_effect=restore)

    # when
    await restore_replay(
        second, _two_origins(), _URL, _PROFILE, family=BrowserFamily.CHROMIUM, discard=_close
    )

    # then
    forget.assert_not_awaited()
    assert second.await_args_list == [call(_keeping(_SITE_ORIGIN))]


async def test_a_remembered_origin_that_fails_again_replays_without_indexed_db_from_then_on() -> None:
    # given
    with patch(_FORGET, new=AsyncMock()):
        await restore_replay(
            AsyncMock(side_effect=_failing_whole_and_frame_alone(_DATA_ERROR, _OTHER_ERROR)),
            _two_origins(),
            _URL,
            _PROFILE,
            family=BrowserFamily.CHROMIUM,
            discard=_close,
        )
    failing_now = _failing_whole_and_frame_alone(_DATA_ERROR, _OTHER_ERROR, site_alone=_OTHER_ERROR)
    second, third = AsyncMock(side_effect=failing_now), AsyncMock(side_effect=failing_now)

    # when
    await restore_replay(
        second, _two_origins(), _URL, _PROFILE, family=BrowserFamily.CHROMIUM, discard=_close
    )
    await restore_replay(third, _two_origins(), _URL, _PROFILE, family=BrowserFamily.CHROMIUM, discard=_close)

    # then
    assert second.await_args_list == [call(_keeping(_SITE_ORIGIN)), call(without_indexed_db(_two_origins()))]
    assert third.await_args_list == [call(without_indexed_db(_two_origins()))]


def _alone(origin: str) -> dict[str, Any]:
    state = _two_origins()

    return {**state, "origins": [entry for entry in state["origins"] if entry["origin"] == origin]}


async def test_each_origin_restored_alone_is_restored_with_only_its_own_state_and_the_cookies() -> None:
    # given
    made: list[MagicMock] = []
    restore = _restoring({_FRAME_ORIGIN: _DATA_ERROR}, made)

    # when
    with patch(_FORGET, new=AsyncMock()):
        await restore_replay(
            restore, _two_origins(), _URL, _PROFILE, family=BrowserFamily.CHROMIUM, discard=_close
        )

    # then
    assert restore.await_args_list[1:3] == [call(_alone(_SITE_ORIGIN)), call(_alone(_FRAME_ORIGIN))]


_CLEANUP_LIMIT = "src.session.replay_context.BACKGROUND_CLOSE_SECONDS"
_SHORT_LIMIT_SECONDS = 0.05
_PAST_THE_LIMIT_SECONDS = 0.3


def _other_tasks() -> list[asyncio.Task[Any]]:
    return [task for task in asyncio.all_tasks() if task is not asyncio.current_task()]


async def test_a_close_a_cancelled_read_hands_on_that_never_finishes_is_given_up_after_its_time_limit(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # given
    started, release = asyncio.Event(), asyncio.Event()

    async def restore(state: dict[str, Any]) -> MagicMock:
        started.set()
        await release.wait()

        return MagicMock()

    async def never_closes(_context: MagicMock) -> None:
        await asyncio.Event().wait()

    with patch(_CLEANUP_LIMIT, _SHORT_LIMIT_SECONDS):
        read = asyncio.ensure_future(
            restore_replay(
                restore, _two_origins(), _URL, _PROFILE, family=BrowserFamily.CHROMIUM, discard=never_closes
            )
        )
        await started.wait()

        # when
        with caplog.at_level(logging.WARNING, logger="src.session.replay_context"):
            read.cancel()
            with pytest.raises(asyncio.CancelledError):
                await read
            release.set()
            await asyncio.sleep(_PAST_THE_LIMIT_SECONDS)

    # then
    assert [record.getMessage() for record in caplog.records] == [
        "[ReplayContext] Could not close a context a cancelled read made: TimeoutError"
    ]
    assert _other_tasks() == []


async def test_a_restore_a_cancelled_read_left_that_never_finishes_is_given_up_after_its_time_limit() -> None:
    # given
    started = asyncio.Event()

    async def never_restores(state: dict[str, Any]) -> MagicMock:
        started.set()
        await asyncio.Event().wait()

        return MagicMock()

    discard = AsyncMock()
    with patch(_CLEANUP_LIMIT, _SHORT_LIMIT_SECONDS):
        read = asyncio.ensure_future(
            restore_replay(
                never_restores, _two_origins(), _URL, _PROFILE, family=BrowserFamily.CHROMIUM, discard=discard
            )
        )
        await started.wait()

        # when
        read.cancel()
        with pytest.raises(asyncio.CancelledError):
            await read
        await asyncio.sleep(_PAST_THE_LIMIT_SECONDS)

    # then
    discard.assert_not_awaited()
    assert _other_tasks() == []


@pytest.mark.parametrize(
    ("ending", "logged"),
    [
        pytest.param("fails", "RuntimeError", id="a-close-that-fails"),
        pytest.param("hangs", "TimeoutError", id="a-close-that-never-finishes"),
    ],
)
async def test_a_close_of_a_context_made_alone_that_ends_badly_after_the_read_is_cancelled_is_logged(
    caplog: pytest.LogCaptureFixture, ending: str, logged: str
) -> None:
    # given
    loop_errors: list[dict[str, Any]] = []
    asyncio.get_running_loop().set_exception_handler(lambda _loop, context: loop_errors.append(context))
    closing, release = asyncio.Event(), asyncio.Event()
    made: list[MagicMock] = []
    restoring = _restoring({_FRAME_ORIGIN: _DATA_ERROR}, made)

    async def bad_close(_context: MagicMock) -> None:
        closing.set()
        await release.wait()
        if ending == "hangs":
            await asyncio.Event().wait()
        raise RuntimeError("close failed")

    with patch(_FORGET, new=AsyncMock()), patch(_CLEANUP_LIMIT, _SHORT_LIMIT_SECONDS):
        read = asyncio.ensure_future(
            restore_replay(
                restoring, _two_origins(), _URL, _PROFILE, family=BrowserFamily.CHROMIUM, discard=bad_close
            )
        )
        await closing.wait()

        # when
        with caplog.at_level(logging.WARNING, logger="src.session.replay_context"):
            read.cancel()
            with pytest.raises(asyncio.CancelledError):
                await read
            release.set()
            await asyncio.sleep(_PAST_THE_LIMIT_SECONDS)
            gc.collect()
            await asyncio.sleep(0)

    # then
    assert [record.getMessage() for record in caplog.records] == [
        f"[ReplayContext] Could not close a context a cancelled read made: {logged}"
    ]
    assert loop_errors == []
    assert _other_tasks() == []


async def test_a_context_a_cancelled_read_with_nothing_to_close_it_made_leaves_no_task_and_no_error() -> None:
    # given
    loop_errors: list[dict[str, Any]] = []
    asyncio.get_running_loop().set_exception_handler(lambda _loop, context: loop_errors.append(context))
    started, release = asyncio.Event(), asyncio.Event()

    async def restore(state: dict[str, Any]) -> MagicMock:
        started.set()
        await release.wait()

        return MagicMock()

    read = asyncio.ensure_future(
        restore_replay(restore, _two_origins(), _URL, _PROFILE, family=BrowserFamily.CHROMIUM)
    )
    await started.wait()

    # when
    read.cancel()
    with pytest.raises(asyncio.CancelledError):
        await read
    release.set()
    await asyncio.sleep(0)
    await asyncio.sleep(0)

    # then
    assert loop_errors == []
    assert _other_tasks() == []


async def test_a_remembered_replay_that_fails_for_another_reason_is_raised() -> None:
    # given
    with patch(_FORGET, new=AsyncMock()):
        await restore_replay(
            AsyncMock(side_effect=_failing_whole_and_frame_alone(_DATA_ERROR, _OTHER_ERROR)),
            _two_origins(),
            _URL,
            _PROFILE,
            family=BrowserFamily.CHROMIUM,
            discard=_close,
        )
    closed = PlaywrightError("Target page, context or browser has been closed")
    second = AsyncMock(side_effect=closed)

    # when
    with pytest.raises(PlaywrightError) as raised:
        await restore_replay(
            second, _two_origins(), _URL, _PROFILE, family=BrowserFamily.CHROMIUM, discard=_close
        )

    # then
    assert raised.value is closed
    assert second.await_args_list == [call(_keeping(_SITE_ORIGIN))]


_OTHER_SITE_CAP = "src.session.replay_context.settings.SESSION_REPLAY_MAX_OTHER_SITE_ORIGINS"
_OTHER_SITE_ORIGINS = 500
_LOCAL_STORAGE_KEY = "login-key"
_LOCAL_STORAGE_VALUE = "login-value"


def _local_storage() -> list[dict[str, str]]:
    return [{"name": _LOCAL_STORAGE_KEY, "value": _LOCAL_STORAGE_VALUE}]


def _other_site_origin(number: int) -> dict[str, Any]:
    return {"origin": f"https://login{number}.example-provider{number}.net", "localStorage": _local_storage()}


def _with_other_sites(count: int, *extra: dict[str, Any]) -> dict[str, Any]:
    return {
        "cookies": [{"name": "session", "value": "secret-cookie", "domain": "app.example.com", "path": "/"}],
        "origins": [
            {"origin": _SITE_ORIGIN, "localStorage": _local_storage()},
            *extra,
            *(_other_site_origin(number) for number in range(count)),
        ],
    }


def _skipped_message(count: int, cap: int) -> str:
    return (
        f"[ReplayContext] Replayed the stored session of example.com (profile={_PROFILE}) without "
        f"{count} origins of other sites, more than the {cap} a replay restores"
    )


async def test_a_replay_restores_the_local_storage_of_every_origin_of_its_own_site(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # given
    state = {
        "cookies": [],
        "origins": [
            {"origin": f"https://s{number}.example.com", "localStorage": _local_storage()}
            for number in range(_OTHER_SITE_ORIGINS)
        ],
    }
    restore = AsyncMock(return_value="context")

    # when
    with caplog.at_level(logging.WARNING, logger="src.session.replay_context"), patch(_OTHER_SITE_CAP, 2):
        await restore_replay(restore, state, _URL, _PROFILE, family=BrowserFamily.CHROMIUM)

    # then
    restore.assert_awaited_once_with(state)
    assert caplog.records == []


async def test_a_replay_restores_the_local_storage_of_other_sites_up_to_the_cap_in_the_stored_order(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # given
    cap = 3
    state = _with_other_sites(_OTHER_SITE_ORIGINS)
    restore = AsyncMock(return_value="context")

    # when
    with (
        caplog.at_level(logging.WARNING, logger="src.session.replay_context"),
        patch(_OTHER_SITE_CAP, cap),
    ):
        await restore_replay(restore, state, _URL, _PROFILE, family=BrowserFamily.CHROMIUM)

    # then
    expected = _with_other_sites(cap)
    restore.assert_awaited_once_with(expected)
    assert state == _with_other_sites(_OTHER_SITE_ORIGINS)
    assert [record.getMessage() for record in caplog.records] == [
        _skipped_message(_OTHER_SITE_ORIGINS - cap, cap)
    ]


async def test_the_warning_of_a_capped_replay_names_no_local_storage_key_or_value(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # given
    restore = AsyncMock(return_value="context")

    # when
    with caplog.at_level(logging.DEBUG, logger="src.session.replay_context"), patch(_OTHER_SITE_CAP, 1):
        await restore_replay(restore, _with_other_sites(4), _URL, _PROFILE, family=BrowserFamily.CHROMIUM)

    # then
    logged = " ".join(f"{record.getMessage()} {record.args}" for record in caplog.records)
    assert _LOCAL_STORAGE_KEY not in logged
    assert _LOCAL_STORAGE_VALUE not in logged


def _indexed_db_only_origin(number: int) -> dict[str, Any]:
    return {
        "origin": f"https://idp{number}.example-identity{number}.org",
        "localStorage": [],
        "indexedDB": _database(f"idp{number}"),
    }


def _with_indexed_db_only_other_sites(count: int) -> dict[str, Any]:
    return {
        "cookies": [{"name": "session", "value": "secret-cookie", "domain": "app.example.com", "path": "/"}],
        "origins": [
            {"origin": _SITE_ORIGIN, "localStorage": _local_storage()},
            *(_indexed_db_only_origin(number) for number in range(count)),
        ],
    }


async def test_an_other_site_origin_past_the_cap_is_left_out_whole_with_its_indexed_db() -> None:
    # given
    past_the_cap = {
        "origin": "https://late.example-idp.org",
        "localStorage": _local_storage(),
        "indexedDB": _database("idp"),
    }
    state = _with_other_sites(1)
    state["origins"].append(past_the_cap)
    restore = AsyncMock(return_value="context")

    # when
    with patch(_OTHER_SITE_CAP, 1):
        await restore_replay(restore, state, _URL, _PROFILE, family=BrowserFamily.CHROMIUM)

    # then
    restore.assert_awaited_once_with(_with_other_sites(1))


async def test_an_other_site_origin_holding_only_indexed_db_takes_a_place_under_the_cap() -> None:
    # given
    indexed_db_only = _indexed_db_only_origin(0)
    state = _with_other_sites(2, indexed_db_only)
    restore = AsyncMock(return_value="context")

    # when
    with patch(_OTHER_SITE_CAP, 2):
        await restore_replay(restore, state, _URL, _PROFILE, family=BrowserFamily.CHROMIUM)

    # then
    restore.assert_awaited_once_with(_with_other_sites(1, indexed_db_only))


async def test_a_replay_restores_the_indexed_db_of_other_sites_up_to_the_cap_in_the_stored_order(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # given
    cap = 3
    state = _with_indexed_db_only_other_sites(_OTHER_SITE_ORIGINS)
    restore = AsyncMock(return_value="context")

    # when
    with (
        caplog.at_level(logging.WARNING, logger="src.session.replay_context"),
        patch(_OTHER_SITE_CAP, cap),
    ):
        await restore_replay(restore, state, _URL, _PROFILE, family=BrowserFamily.CHROMIUM)

    # then
    restore.assert_awaited_once_with(_with_indexed_db_only_other_sites(cap))
    assert state == _with_indexed_db_only_other_sites(_OTHER_SITE_ORIGINS)
    assert [record.getMessage() for record in caplog.records] == [
        _skipped_message(_OTHER_SITE_ORIGINS - cap, cap)
    ]


async def test_the_warning_of_a_capped_replay_counts_every_origin_of_another_site_left_out(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # given
    state = _with_other_sites(2, _indexed_db_only_origin(0), _indexed_db_only_origin(1))
    state["origins"].append({**_indexed_db_only_origin(2), "localStorage": _local_storage()})
    restore = AsyncMock(return_value="context")

    # when
    with (
        caplog.at_level(logging.WARNING, logger="src.session.replay_context"),
        patch(_OTHER_SITE_CAP, 1),
    ):
        await restore_replay(restore, state, _URL, _PROFILE, family=BrowserFamily.CHROMIUM)

    # then
    restore.assert_awaited_once_with(_with_other_sites(0, _indexed_db_only_origin(0)))
    assert [record.getMessage() for record in caplog.records] == [_skipped_message(4, 1)]


async def test_an_other_site_origin_holding_nothing_is_left_out_and_takes_no_place_under_the_cap(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # given
    holding_nothing = {"origin": "https://empty.example-idp.org", "localStorage": []}
    state = _with_other_sites(2, holding_nothing)
    restore = AsyncMock(return_value="context")

    # when
    with (
        caplog.at_level(logging.WARNING, logger="src.session.replay_context"),
        patch(_OTHER_SITE_CAP, 2),
    ):
        await restore_replay(restore, state, _URL, _PROFILE, family=BrowserFamily.CHROMIUM)

    # then
    restore.assert_awaited_once_with(_with_other_sites(2))
    assert caplog.records == []


async def test_a_replay_of_a_state_already_capped_restores_it_as_it_is_and_logs_nothing(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # given
    with patch(_OTHER_SITE_CAP, 2):
        capped = replayed_storage_state(_with_other_sites(5), _URL, _PROFILE)
    caplog.clear()
    restore = AsyncMock(return_value="context")

    # when
    with (
        caplog.at_level(logging.WARNING, logger="src.session.replay_context"),
        patch(_OTHER_SITE_CAP, 2),
    ):
        await restore_replay(restore, capped, _URL, _PROFILE, family=BrowserFamily.CHROMIUM)

    # then
    assert capped == _with_other_sites(2)
    restore.assert_awaited_once_with(capped)
    assert caplog.records == []


async def test_a_stored_state_changed_only_past_the_cap_replays_as_its_failure_was_remembered() -> None:
    # given
    state = _with_indexed_db_only_other_sites(2)
    state["origins"][0]["indexedDB"] = _database("site")
    changed_past_the_cap = _with_indexed_db_only_other_sites(2)
    changed_past_the_cap["origins"][0]["indexedDB"] = _database("site")
    changed_past_the_cap["origins"][-1]["indexedDB"] = _database("saved-since")
    capped = _with_indexed_db_only_other_sites(1)
    capped["origins"][0]["indexedDB"] = _database("site")
    restore = _restoring({_SITE_ORIGIN: _OTHER_ERROR}, [])

    # when
    with patch(_OTHER_SITE_CAP, 1), patch(_FORGET, new=AsyncMock()):
        await restore_replay(restore, state, _URL, _PROFILE, family=BrowserFamily.CHROMIUM)
        await restore_replay(restore, changed_past_the_cap, _URL, _PROFILE, family=BrowserFamily.CHROMIUM)

    # then
    assert restore.await_args_list == [
        call(capped),
        call(without_indexed_db(capped)),
        call(without_indexed_db(capped)),
    ]


async def test_a_data_error_restores_alone_only_the_origins_the_replay_restores() -> None:
    # given
    other_sites = 10
    cap = 2
    state = _with_indexed_db_only_other_sites(other_sites)
    state["origins"][0]["indexedDB"] = _database("site")
    capped = _with_indexed_db_only_other_sites(cap)
    capped["origins"][0]["indexedDB"] = _database("site")
    restore = _restoring({_SITE_ORIGIN: _DATA_ERROR}, [])

    # when
    with patch(_OTHER_SITE_CAP, cap), patch(_CAP, 8), patch(_FORGET, new=AsyncMock()) as forget:
        await restore_replay(restore, state, _URL, _PROFILE, family=BrowserFamily.CHROMIUM, discard=_close)

    # then
    restored_alone = [
        [origin["origin"] for origin in replayed.args[0]["origins"]]
        for replayed in restore.await_args_list[1:-1]
    ]
    assert restored_alone == [[origin["origin"]] for origin in capped["origins"]]
    forget.assert_awaited_once_with(_URL, _PROFILE, _keeping_indexed_db_of_site(capped), basis=None)
    assert restore.await_args_list[-1] == call(_keeping_indexed_db_of_others(capped))


def _keeping_indexed_db_of_site(state: dict[str, Any]) -> dict[str, Any]:
    return {
        **state,
        "origins": [
            origin if origin["origin"] == _SITE_ORIGIN else _without_key(origin, "indexedDB")
            for origin in state["origins"]
        ],
    }


def _keeping_indexed_db_of_others(state: dict[str, Any]) -> dict[str, Any]:
    return {
        **state,
        "origins": [
            _without_key(origin, "indexedDB") if origin["origin"] == _SITE_ORIGIN else origin
            for origin in state["origins"]
        ],
    }


def _without_key(origin: dict[str, Any], key: str) -> dict[str, Any]:
    return {name: value for name, value in origin.items() if name != key}


async def test_every_context_of_a_failed_indexed_db_replay_skips_the_same_other_site_origins(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # given
    cap = 2
    state = _with_other_sites(5)
    state["origins"][0]["indexedDB"] = _database("site")
    made: list[MagicMock] = []
    restore = _restoring({_SITE_ORIGIN: _DATA_ERROR}, made)
    capped = _with_other_sites(cap)
    capped["origins"][0]["indexedDB"] = _database("site")

    # when
    with (
        caplog.at_level(logging.WARNING, logger="src.session.replay_context"),
        patch(_OTHER_SITE_CAP, cap),
        patch(_FORGET, new=AsyncMock()) as forget,
    ):
        await restore_replay(restore, state, _URL, _PROFILE, family=BrowserFamily.CHROMIUM, discard=_close)
        await restore_replay(restore, state, _URL, _PROFILE, family=BrowserFamily.CHROMIUM, discard=_close)

    # then
    assert restore.await_args_list == [
        call(capped),
        call(without_indexed_db(capped)),
        call(without_indexed_db(capped)),
    ]
    forget.assert_awaited_once_with(_URL, _PROFILE, capped, basis=None)
    skipped = [
        record.getMessage() for record in caplog.records if "origins of other sites" in record.getMessage()
    ]
    assert skipped == [_skipped_message(5 - cap, cap)] * 2


async def test_a_new_replay_context_restores_other_site_local_storage_only_up_to_the_cap() -> None:
    # given
    new_context = AsyncMock(return_value="context")

    # when
    with patch(_OTHER_SITE_CAP, 1):
        await new_replay_context(
            new_context, _URL, _PROFILE, _with_other_sites(3), family=BrowserFamily.FIREFOX, locale="en-US"
        )

    # then
    new_context.assert_awaited_once_with(locale="en-US", storage_state=_with_other_sites(1))


def _tracking_only_origin(number: int) -> dict[str, Any]:
    return {
        "origin": f"https://ads{number}.example-tracker{number}.com",
        "localStorage": [{"name": "_ga", "value": f"tracking-{number}"}],
    }


async def test_a_replay_restores_first_the_other_sites_holding_login_state_in_the_stored_order(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # given
    first_tracking, second_tracking = _tracking_only_origin(0), _tracking_only_origin(1)
    local_storage_login, indexed_db_login = _other_site_origin(0), _indexed_db_only_origin(0)
    state = _with_other_sites(0, first_tracking, local_storage_login, second_tracking, indexed_db_login)
    restore = AsyncMock(return_value="context")

    # when
    with (
        caplog.at_level(logging.WARNING, logger="src.session.replay_context"),
        patch(_OTHER_SITE_CAP, 3),
    ):
        await restore_replay(restore, state, _URL, _PROFILE, family=BrowserFamily.CHROMIUM)

    # then
    restore.assert_awaited_once_with(
        _with_other_sites(0, first_tracking, local_storage_login, indexed_db_login)
    )
    assert [record.getMessage() for record in caplog.records] == [_skipped_message(1, 3)]


async def test_a_replay_leaves_out_an_other_site_without_login_state_before_one_with_it() -> None:
    # given
    tracking = _tracking_only_origin(0)
    login = _other_site_origin(0)
    restore = AsyncMock(return_value="context")

    # when
    with patch(_OTHER_SITE_CAP, 1):
        await restore_replay(
            restore, _with_other_sites(0, tracking, login), _URL, _PROFILE, family=BrowserFamily.CHROMIUM
        )

    # then
    restore.assert_awaited_once_with(_with_other_sites(0, login))


def _firebase_only_origin() -> dict[str, Any]:
    return {
        "origin": "https://push.example-messaging.com",
        "localStorage": [],
        "indexedDB": [
            *_database("firebase-heartbeat-database"),
            *_database("firestore/[DEFAULT]/app/main"),
        ],
    }


def test_a_replay_ranks_an_other_site_with_only_firebase_databases_after_one_with_login_state() -> None:
    # given
    firebase = _firebase_only_origin()
    login = _other_site_origin(0)

    # when
    with patch(_OTHER_SITE_CAP, 1):
        replayed = replayed_storage_state(_with_other_sites(0, firebase, login), _URL, _PROFILE)

    # then
    assert replayed == _with_other_sites(0, login)


def test_a_replay_ranks_an_other_site_with_one_login_database_beside_firebase_ones_first() -> None:
    # given
    tracking = _tracking_only_origin(0)
    mixed = {
        **_firebase_only_origin(),
        "indexedDB": [*_firebase_only_origin()["indexedDB"], *_database("auth")],
    }

    # when
    with patch(_OTHER_SITE_CAP, 1):
        replayed = replayed_storage_state(_with_other_sites(0, tracking, mixed), _URL, _PROFILE)

    # then
    assert replayed == _with_other_sites(0, mixed)


def test_a_replay_keeps_every_own_site_origin_above_the_cap_mixed_in_order_with_other_sites() -> None:
    # given
    own_sites = [
        {"origin": f"https://s{number}.example.com", "localStorage": _local_storage()} for number in range(3)
    ]
    other_sites = [_other_site_origin(number) for number in range(3)]
    state = {
        "cookies": [],
        "origins": [origin for pair in zip(own_sites, other_sites, strict=True) for origin in pair],
    }

    # when
    with patch(_OTHER_SITE_CAP, 1):
        replayed = replayed_storage_state(state, _URL, _PROFILE)

    # then
    assert replayed["origins"] == [own_sites[0], other_sites[0], own_sites[1], own_sites[2]]


def test_a_state_already_capped_comes_back_as_the_same_object_and_logs_nothing(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # given
    state = _with_other_sites(3, _tracking_only_origin(0), _indexed_db_only_origin(0))
    with patch(_OTHER_SITE_CAP, 2):
        capped = replayed_storage_state(state, _URL, _PROFILE)
    caplog.clear()

    # when
    with (
        caplog.at_level(logging.DEBUG, logger="src.session.replay_context"),
        patch(_OTHER_SITE_CAP, 2),
    ):
        replayed = replayed_storage_state(capped, _URL, _PROFILE)

    # then
    assert replayed is capped
    assert caplog.records == []

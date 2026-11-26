"""A context made from a stored replay is retried once without IndexedDB when Playwright cannot restore it."""

import logging
from typing import Any
from unittest.mock import AsyncMock, MagicMock, call, patch

import pytest
from patchright.async_api import Error as PatchrightError
from playwright.async_api import Error as PlaywrightError

from src.reader.browser_guard import BrowserFamily
from src.session.replay_context import new_replay_context, restore_replay, without_indexed_db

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
    forget.assert_awaited_once_with(_URL, _PROFILE, _state())
    assert new_context.await_args_list == [
        call(locale="en-US", storage_state=_state()),
        call(locale="en-US", storage_state=_without_indexed_db()),
    ]
    assert [record.getMessage() for record in caplog.records] == [_FORGOTTEN]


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
    forget.assert_awaited_once_with(_URL, _PROFILE, _state())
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
    forget.assert_awaited_once_with(_URL, _PROFILE, _state())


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
    forget.assert_awaited_once_with(_URL, _PROFILE, state)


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
    forget.assert_awaited_once_with(_URL, _PROFILE, _keeping(_FRAME_ORIGIN))
    assert restore.await_args_list == [
        call(_two_origins()),
        call(_keeping(_SITE_ORIGIN)),
        call(_keeping(_FRAME_ORIGIN)),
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
    forget.assert_awaited_once_with(_URL, _PROFILE, _keeping(_SITE_ORIGIN))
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
        call(_keeping(_FRAME_ORIGIN)),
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
    forget.assert_awaited_once_with(_URL, _PROFILE, _keeping(_FRAME_ORIGIN))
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
    forget.assert_awaited_once_with(_URL, _PROFILE, _keeping(_FRAME_ORIGIN))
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

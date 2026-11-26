"""A browser context made from a stored replay, made again without IndexedDB when its restore fails.

Every tier that replays a stored session creates its context here, so a stored IndexedDB that no rule
in `src.session.indexed_db_shape` refuses still never fails the read: the cookies and localStorage go on.
When a Chromium tier fails on the stored data itself, with one of the DataError, DataCloneError,
ConstraintError, SyntaxError, TypeError or InvalidAccessError messages Chromium 148 was measured to give,
each origin's IndexedDB is restored alone, and the stored login loses the IndexedDB of each origin that
fails alone on its data, so the next read restores the rest whole. The aborted upgrade counts as such a
failure only when the stored layout is one Chromium cannot create. Any other failure, and every failure in
Camoufox, replays without IndexedDB for that read only and keeps the stored IndexedDB.
"""

import logging
import re
from collections.abc import Awaitable, Callable, Collection, Mapping
from typing import Any, Final, Protocol

from patchright.async_api import Error as PatchrightError
from playwright.async_api import Error as PlaywrightError

from src.reader.browser_guard import BrowserFamily
from src.reader.cloudflare.cookie_manager import CookieManager, cookie_manager
from src.session.indexed_db_shape import holds_an_uncreatable_layout

logger = logging.getLogger(__name__)

INDEXED_DB_RESTORE_FAILURE: Final[str] = "Unable to restore IndexedDB"

_DETAIL_START: Final[str] = f"{INDEXED_DB_RESTORE_FAILURE}: "
_DETAIL_END: Final[str] = "\n"
_ADD_FAILURE: Final[str] = re.escape("Failed to execute 'add' on 'IDBObjectStore': ")
_CHROMIUM_DATA_ERRORS: Final[tuple[re.Pattern[str], ...]] = tuple(
    re.compile(pattern)
    for pattern in (
        _ADD_FAILURE + re.escape("Evaluating the object store's key path did not yield a value."),
        _ADD_FAILURE
        + re.escape(
            "The object store uses out-of-line keys and has no key generator and the key parameter was "
            "not provided."
        ),
        _ADD_FAILURE + re.escape("The parameter is not a valid key."),
        _ADD_FAILURE + re.escape("The object store uses in-line keys and the key parameter was provided."),
        _ADD_FAILURE
        + re.escape("Evaluating the object store's key path yielded a value that is not a valid key."),
        _ADD_FAILURE + re.escape("A generated key could not be inserted into the value."),
        _ADD_FAILURE + r".+ could not be cloned\.",
        re.escape("Key already exists in the object store."),
        r"Unable to add key to index '.*': at least one key does not satisfy the uniqueness requirements\.",
        r"\w+ is not a constructor",
        r"Cannot read properties of (?:null|undefined) \(reading '[mpb]'\)",
        r"value\.\w+ is not iterable",
        re.escape("Failed to construct 'URL': Invalid URL"),
        r"Cannot convert .* to a BigInt",
        r"Invalid regular expression: .*",
    )
)


_UPGRADE_ABORTED: Final[str] = "Version change transaction was aborted in upgradeneeded event handler."
_RESTORE_ERRORS: Final[tuple[type[Exception], ...]] = (PlaywrightError, PatchrightError)


class _Closable(Protocol):
    async def close(self) -> None: ...


def _fails_on_the_stored_data(
    error: Exception, family: BrowserFamily, storage_state: Mapping[str, Any]
) -> bool:
    detail = str(error).partition(_DETAIL_START)[2].partition(_DETAIL_END)[0]
    if family is not BrowserFamily.CHROMIUM:
        return False
    if detail == _UPGRADE_ABORTED:
        return holds_an_uncreatable_layout(storage_state)

    return any(pattern.fullmatch(detail) for pattern in _CHROMIUM_DATA_ERRORS)


def _is_indexed_db_failure(error: Exception) -> bool:
    return INDEXED_DB_RESTORE_FAILURE in str(error)


def _keeping_indexed_db_of(storage_state: Mapping[str, Any], origins: Collection[object]) -> dict[str, Any]:
    """*storage_state* with the IndexedDB of *origins* only, *storage_state* unchanged."""
    return {
        **storage_state,
        "origins": [
            origin
            if origin.get("origin") in origins
            else {name: value for name, value in origin.items() if name != "indexedDB"}
            for origin in storage_state.get("origins", [])
        ],
    }


def without_indexed_db(storage_state: Mapping[str, Any]) -> dict[str, Any]:
    """*storage_state* with its cookies and localStorage and no IndexedDB, *storage_state* unchanged."""
    return _keeping_indexed_db_of(storage_state, ())


def _origins_with_indexed_db(storage_state: Mapping[str, Any]) -> list[object]:
    return [origin.get("origin") for origin in storage_state.get("origins", []) if origin.get("indexedDB")]


async def _origins_failing_alone[ResultT](
    restore: Callable[[dict[str, Any]], Awaitable[ResultT]],
    storage_state: dict[str, Any],
    origins: list[object],
    family: BrowserFamily,
    discard: Callable[[ResultT], Awaitable[object]] | None,
) -> tuple[set[object], set[object]]:
    """The origins whose IndexedDB fails alone on its data, and all whose IndexedDB fails alone."""
    on_the_data: set[object] = set()
    failing: set[object] = set()
    for origin in origins:
        alone = _keeping_indexed_db_of(storage_state, (origin,))
        try:
            restored = await restore(alone)
        except _RESTORE_ERRORS as error:
            if not _is_indexed_db_failure(error):
                raise
            failing.add(origin)
            if _fails_on_the_stored_data(error, family, alone):
                on_the_data.add(origin)
            continue
        if discard is not None:
            await discard(restored)

    return on_the_data, failing


async def _close(context: _Closable) -> None:
    await context.close()


async def restore_replay[ResultT](
    restore: Callable[[dict[str, Any]], Awaitable[ResultT]],
    storage_state: dict[str, Any],
    url: str,
    profile: str | None,
    *,
    family: BrowserFamily,
    discard: Callable[[ResultT], Awaitable[object]] | None = None,
) -> ResultT:
    """Restore *storage_state* through *restore*, then without the IndexedDB Playwright cannot restore.

    When a *family* Chromium browser failed on the stored data, each origin's IndexedDB is restored alone,
    every such result handed to *discard*, and the stored session of *url* and *profile* loses the
    IndexedDB of each origin that fails alone on its data, see the module docstring.

    Raises:
        PlaywrightError: when the restore fails for another reason, or fails again without IndexedDB.
    """
    try:
        return await restore(storage_state)
    except _RESTORE_ERRORS as error:
        if not _is_indexed_db_failure(error):
            raise
        failure = error
    site = CookieManager.registrable_domain(url)
    origins = _origins_with_indexed_db(storage_state)
    on_the_data: set[object] = set()
    failing: set[object] = set(origins)
    if _fails_on_the_stored_data(failure, family, storage_state):
        on_the_data, failing = (
            (set(origins), set(origins))
            if len(origins) == 1
            else await _origins_failing_alone(restore, storage_state, origins, family, discard)
        )
    if on_the_data:
        logger.warning(
            "[ReplayContext] Replayed the stored session of %s without its IndexedDB, "
            "Playwright could not restore it: %s",
            site,
            type(failure).__name__,
        )
        await cookie_manager.forget_unrestorable_indexed_db(
            url, profile, _keeping_indexed_db_of(storage_state, on_the_data)
        )
    else:
        logger.warning(
            "[ReplayContext] Replayed the stored session of %s without its IndexedDB for this read only "
            "and kept the stored IndexedDB, the restore failed for a reason other than its data: %s",
            site,
            type(failure).__name__,
        )
    restorable = [origin for origin in origins if origin not in failing]
    if not failing or not restorable:
        return await restore(without_indexed_db(storage_state))
    try:
        return await restore(_keeping_indexed_db_of(storage_state, restorable))
    except _RESTORE_ERRORS as error:
        if not _is_indexed_db_failure(error):
            raise

    return await restore(without_indexed_db(storage_state))


async def new_replay_context[ContextT: _Closable](
    new_context: Callable[..., Awaitable[ContextT]],
    url: str,
    profile: str | None,
    storage_state: dict[str, Any] | None,
    *,
    family: BrowserFamily,
    **options: Any,
) -> ContextT:
    """A context from *new_context* with *options* and the stored *storage_state* of *url* and *profile*,
    in a *family* browser.

    See `restore_replay`.

    Raises:
        PlaywrightError: when the context cannot be made, see `restore_replay`.
    """
    if storage_state is None:
        return await new_context(**options)

    return await restore_replay(
        lambda state: new_context(**options, storage_state=state),
        storage_state,
        url,
        profile,
        family=family,
        discard=_close,
    )
